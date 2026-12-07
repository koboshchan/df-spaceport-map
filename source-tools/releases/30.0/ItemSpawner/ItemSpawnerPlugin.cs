using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using CounterStrikeSharp.API;
using CounterStrikeSharp.API.Core;
using CounterStrikeSharp.API.Modules.Commands;
using CounterStrikeSharp.API.Modules.Entities.Constants;
using CounterStrikeSharp.API.Modules.Timers;
using CounterStrikeSharp.API.Modules.Utils;

public sealed partial class ItemSpawner : BasePlugin
{
    public override string ModuleName => "ItemSpawner";
    public override string ModuleVersion => "1.6.0-highlights-deploy-debit";
    public override string ModuleAuthor => "koboshchan";
    private bool pluginUnloaded;

    private const string CatalogDirectory = "/debugtest/itemspawner";
    private const string InventoryHudResource = "panorama/layout/custom_game/raid_inventory.vxml_c";
    private const string InventoryRootId = "RaidInvRoot";
    private const string ShopHudResource = "panorama/layout/custom_game/raid_shop.vxml_c";
    private const string ShopRootId = "RaidShopRoot";
    private const string InvLiteHudResource = "panorama/layout/custom_game/raid_inv_lite.vxml_c";
    private const string InvLiteRootId = "InvLiteRoot";
    private const int MaxWorldItems = 128;
    private const int MaxInvCallsPerTick = 16;

    private sealed class WorldLootItem
    {
        public required int Id;
        public required ItemSelection Spec;
        public required CBaseModelEntity Anchor;
        public required uint AnchorRaw;
        public float LastBumpAt = float.NegativeInfinity;
        public bool PickedUp;
    }

    private sealed class HudDiffCache
    {
        public readonly Dictionary<string, string> AppliedIconClasses = new(StringComparer.Ordinal);
        public readonly Dictionary<(string Panel, string Class), bool> LastClasses = new();
        public readonly Dictionary<string, string> LastTexts = new(StringComparer.Ordinal);
    }

    private sealed class InventoryUiSession
    {
        public required CCSPlayerController Player;
        public required ulong SteamId;
        public required uint PlayerRaw;
        public float OpenedAt;
        public int? SelectedItemInstanceId;
        public string StatusMessage = "Click any item to select, then click any empty cell to move.";
    }

    private sealed class UseEdgeTracker
    {
        private readonly Dictionary<int, (nint Pawn, bool Down, float PressedAt)> state = new();

        public void Observe(int slot, nint pawn, bool down, float now)
        {
            if (!float.IsFinite(now)) return;
            if (!state.TryGetValue(slot, out var prev) || prev.Pawn != pawn)
            {
                state[slot] = (pawn, down, float.NegativeInfinity);
            }
            else
            {
                state[slot] = (pawn, down, (down && !prev.Down) ? now : prev.PressedAt);
            }
        }

        public bool Fresh(int slot, nint pawn, bool down, float now)
        {
            return down && float.IsFinite(now) &&
                   state.TryGetValue(slot, out var s) &&
                   s.Pawn == pawn && s.Down &&
                   now >= s.PressedAt && (now - s.PressedAt) <= 0.22f;
        }

        public void Consume(int slot)
        {
            if (state.TryGetValue(slot, out var s))
                state[slot] = (s.Pawn, s.Down, float.NegativeInfinity);
        }

        public void Remove(int slot) => state.Remove(slot);
        public void Clear() => state.Clear();
    }

    private ItemCatalog? catalog;
    private ItemPackingProof? packingProof;
    private string catalogStatus = "not validated";
    private bool resourcesRegistered;
    private readonly HashSet<string> registeredModels = new(StringComparer.Ordinal);

    private int nextWorldLootId = 1;
    private readonly List<WorldLootItem> worldItems = new();
    private readonly UseEdgeTracker useTracker = new();
    private readonly Dictionary<int, float> lastBuyKeyAt = new();

    // Minimal A/B diagnostic HUD (!invtest)
    private CCSCustomHudLayout? invLiteHud;
    private readonly HashSet<int> invLiteOpenSlots = new();

    // Per-SteamID block-grid inventory
    private readonly Dictionary<ulong, PlayerBlockInventory> inventories = new();

    // Persistent in-game DF Inventory Panorama HUD with gentle throttled render queue (zero netchannel overflow)
    private CCSCustomHudLayout? invHud;
    private readonly Dictionary<int, InventoryUiSession> invSessions = new();
    private readonly Dictionary<int, HudDiffCache> hudCaches = new();
    private readonly Dictionary<int, Queue<Action>> invRenderQueues = new();

    public override void Load(bool hotReload)
    {
        LoadCatalogInputs();

        RegisterListener<Listeners.OnServerPrecacheResources>(OnPrecacheResources);
        RegisterListener<Listeners.OnMapStart>(_ =>
        {
            ResetWorldState();
            CloseAllInventoryUis(destroyHud: true);
            CloseAllArmoryUis(destroyHud: true);
            CloseAllContainerUis(destroyHud: true);
            DestroyInvLiteHud();
            lastSyncedHealthshotCount.Clear();
            lastBuyKeyAt.Clear();
            ApplySpaceportRaidCvars();
            OnRaidMapStart();
            OnContainersMapStart();
            // Pre-spawn invHud + shopHud right after map start (before players join) -> zero Overflow error!
            AddTimer(1.5f, () =>
            {
                try
                {
                    CCSCustomHudLayout h = EnsureInventoryHud(out bool fresh);
                    Log($"INV_PRESPAWN idx={h.Index} fresh={fresh} map={Server.MapName}");
                }
                catch (Exception ex)
                {
                    Log("INV_PRESPAWN ERR " + ex.Message);
                }
                try
                {
                    CCSCustomHudLayout sh = EnsureArmoryHud(out bool freshShop);
                    Log($"SHOP_PRESPAWN idx={sh.Index} fresh={freshShop} map={Server.MapName}");
                }
                catch (Exception ex)
                {
                    Log("SHOP_PRESPAWN ERR " + ex.Message);
                }
            });
        });
        RegisterListener<Listeners.OnMapEnd>(() =>
        {
            ResetWorldState();
            CloseAllInventoryUis(destroyHud: true);
            CloseAllArmoryUis(destroyHud: true);
            CloseAllContainerUis(destroyHud: true);
            ClearWorldContainers();
            DestroyInvLiteHud();
            lastSyncedHealthshotCount.Clear();
            OnRaidMapEnd();
            resourcesRegistered = false;
            registeredModels.Clear();
        });
        RegisterListener<Listeners.OnClientDisconnect>(slot =>
        {
            useTracker.Remove(slot);
            invLiteOpenSlots.Remove(slot);
            CloseInventoryForSlot(slot);
            CloseArmoryForSlot(slot);
            CloseContainerForSlot(slot);
            hudCaches.Remove(slot);
            invRenderQueues.Remove(slot);
            shopCaches.Remove(slot);
            shopRenderQueues.Remove(slot);
            lastSyncedHealthshotCount.Remove(slot);
            lastBuyKeyAt.Remove(slot);
            OnRaidClientDisconnect(slot);
        });
        RegisterListener<Listeners.OnTick>(OnTick);
        RegisterListener<Listeners.OnEntitySpawned>(OnWeaponEntitySpawned);
        RegisterListener<Listeners.OnCustomHudClicked>(OnInventoryHudClicked);
        RegisterListener<Listeners.CheckTransmit>(OnRaidCheckTransmit);

        RegisterEventHandler<EventBulletImpact>(OnBulletImpact);
        RegisterEventHandler<EventPlayerSpawn>((ev, _) =>
        {
            CCSPlayerController? p = ev.Userid;
            if (p != null && p.IsValid && !p.IsBot && !p.IsHLTV)
            {
                AddTimer(0.35f, () =>
                {
                    if (p.IsValid && p.PawnIsAlive) SyncPlayerMediShots(p);
                });
            }
            return HookResult.Continue;
        });

        AddCommandListener("cancelselect", (player, _) =>
        {
            if (pluginUnloaded) return HookResult.Continue;
            if (player != null && player.IsValid)
            {
                bool handled = false;
                bool invCaptured = invHud != null && invHud.IsValid && NativeAPI.IsInputCaptureEnabled(invHud.Handle, player.Handle);
                if (invSessions.ContainsKey(player.Slot) || invCaptured)
                {
                    CloseInventoryUi(player);
                    handled = true;
                }
                bool shopCaptured = shopHud != null && shopHud.IsValid && NativeAPI.IsInputCaptureEnabled(shopHud.Handle, player.Handle);
                if ((shopSessions.ContainsKey(player.Slot) || shopCaptured) && !IsArmoryPreGameLocked())
                {
                    CloseArmoryUi(player);
                    handled = true;
                }
                bool cntCaptured = containerHud != null && containerHud.IsValid && NativeAPI.IsInputCaptureEnabled(containerHud.Handle, player.Handle);
                if (containerSessions.ContainsKey(player.Slot) || cntCaptured)
                {
                    CloseContainerSearchUi(player);
                    handled = true;
                }
                if (invLiteOpenSlots.Contains(player.Slot))
                {
                    CloseInvLiteUi(player);
                    handled = true;
                }
                if (lobbyOpenSlots.Contains(player.Slot) && !IsLobbyPreGameLocked())
                {
                    CloseLobbyUi(player);
                    handled = true;
                }
                if (handled) return HookResult.Handled;
            }
            return HookResult.Continue;
        });

        // [B] key (buymenu / open_buymenu) opens Obsidian Inventory GUI; native CS2 buying is blocked
        AddCommandListener("open_buymenu", OnBuyMenuKeyCommand, HookMode.Pre);
        AddCommandListener("buymenu", OnBuyMenuKeyCommand, HookMode.Pre);
        AddCommandListener("buy", OnBlockNativeBuyCommand, HookMode.Pre);
        AddCommandListener("autobuy", OnBlockNativeBuyCommand, HookMode.Pre);
        AddCommandListener("rebuy", OnBlockNativeBuyCommand, HookMode.Pre);
        AddCommandListener("buyrandom", OnBlockNativeBuyCommand, HookMode.Pre);
        AddCommandListener("drop", OnBlockTacticalAndZeusDrop, HookMode.Pre);

        // Convenience aliases for RaidPrimary4211 native two-primary switching
        AddCommand("css_swap", "Swap between Primary 1 and Primary 2 (keybind: bind \"1\" \"css_raid_primary\")", (p, c) =>
        {
            if (p == null || !p.IsValid || p.IsBot) { c.ReplyToCommand("Human player required."); return; }
            p.ExecuteClientCommand("css_raid_primary");
        });
        AddCommand("css_p", "Swap between Primary 1 and Primary 2", (p, c) =>
        {
            if (p == null || !p.IsValid || p.IsBot) { c.ReplyToCommand("Human player required."); return; }
            p.ExecuteClientCommand("css_raid_primary");
        });
        AddCommand("css_akawp", "Give AK-47 + AWP to test native dual primary", CmdGiveAkAwp);

        AddCommand("css_item", "Spawn a DF item with physics: !item <ID or name> [--amount 1..8]", (p, c) => CmdSpawnItem(p, c, 1));
        AddCommand("css_itemone", "Spawn one DF item with physics", (p, c) => CmdSpawnItem(p, c, 1));
        AddCommand("css_itemfull", "Spawn 8 DF items with physics", (p, c) => CmdSpawnItem(p, c, 8));
        AddCommand("css_itemat", "Spawn a DF item at exact XYZ: !itemat <ID or name> <x> <y> <z>", CmdSpawnItemAt);
        AddCommand("css_itemclear", "Clear all spawned world loot items", CmdClearItems);
        AddCommand("css_itemcheck", "Inspect spawned world loot items (origin, velocity, physics, model)", CmdCheckItems);
        AddCommand("css_iteminventory", "Print your current block backpack inventory in chat", CmdPrintInventory);
        AddCommand("css_itemprecache_status", "Show catalog and precache status", CmdPrecacheStatus);

        AddCommand("css_inv", "Open or close the Obsidian 6x9 tactical inventory", CmdToggleInventory);
        AddCommand("css_bag", "Open or close the Obsidian 6x9 tactical inventory", CmdToggleInventory);
        AddCommand("css_inventory", "Open or close the Obsidian 6x9 tactical inventory", CmdToggleInventory);
        AddCommand("css_buy", "Open or close the Obsidian Armory & Field Supply", CmdToggleArmory);
        AddCommand("css_checkammo", "Inspect alive players weapon reserve ammo and physical mag limits", CmdCheckAmmo);
        AddCommand("css_armory", "Open or close the Obsidian Armory & Field Supply", CmdToggleArmory);
        AddCommand("css_shop", "Open or close the Obsidian Armory & Field Supply", CmdToggleArmory);
        AddCommand("css_med", "Add a MediShot to Pockets/Belt (synced to CS2 [X] key)", CmdGiveMediShot);
        AddCommand("css_invtest", "Toggle minimal A/B diagnostic Panorama HUD (zero icons, zero dialog vars)", CmdToggleInvLite);
        AddCommand("css_dbgline", "Draw persistent networked debug beam: css_dbgline x1 y1 z1 x2 y2 z2 [r g b width]", CmdDebugLine);
        AddCommand("css_dbgclear", "Clear all persistent debug beams", CmdDebugClear);
        AddCommand("css_close", "Close open Raid HUDs (in-raid / sandbox)", (p, _) =>
        {
            if (p != null && p.IsValid)
            {
                CloseInventoryUi(p);
                CloseContainerSearchUi(p);
                if (!IsArmoryPreGameLocked()) CloseArmoryUi(p);
                CloseInvLiteUi(p);
                if (!IsLobbyPreGameLocked()) CloseLobbyUi(p);
            }
        });

        InitializeRaidLoop();
        InitializeContainerSystem();
    }

    public override void Unload(bool hotReload)
    {
        pluginUnloaded = true;
        try { RemoveCommandListener("open_buymenu", OnBuyMenuKeyCommand, HookMode.Pre); } catch { }
        try { RemoveCommandListener("buymenu", OnBuyMenuKeyCommand, HookMode.Pre); } catch { }
        try { RemoveCommandListener("buy", OnBlockNativeBuyCommand, HookMode.Pre); } catch { }
        try { RemoveCommandListener("autobuy", OnBlockNativeBuyCommand, HookMode.Pre); } catch { }
        try { RemoveCommandListener("rebuy", OnBlockNativeBuyCommand, HookMode.Pre); } catch { }
        try { RemoveCommandListener("buyrandom", OnBlockNativeBuyCommand, HookMode.Pre); } catch { }
        ShutdownRaidLoop();
        ResetWorldState();
        CloseAllInventoryUis(destroyHud: true);
        CloseAllArmoryUis(destroyHud: true);
        CloseAllContainerUis(destroyHud: true);
        ClearWorldContainers();
        DestroyInvLiteHud();
        lastSyncedHealthshotCount.Clear();
        lastBuyKeyAt.Clear();
        resourcesRegistered = false;
        registeredModels.Clear();
    }

    private HookResult OnBlockNativeBuyCommand(CCSPlayerController? player, CommandInfo info)
    {
        if (pluginUnloaded) return HookResult.Continue;
        if (player == null || !player.IsValid || player.IsBot) return HookResult.Continue;
        return HookResult.Handled;
    }

    private HookResult OnBuyMenuKeyCommand(CCSPlayerController? player, CommandInfo info)
    {
        if (pluginUnloaded)
            return HookResult.Continue;
        if (player == null || !player.IsValid || player.IsBot || player.IsHLTV)
            return HookResult.Continue;

        // Check if inventory is already open (even if dead or session was desynced)
        bool invOpen = invSessions.ContainsKey(player.Slot)
            || (invHud != null && invHud.IsValid && NativeAPI.IsInputCaptureEnabled(invHud.Handle, player.Handle));

        // Never allow [B] to open inventory during locked pre-game UIs or while dead (closing is always allowed)
        if (!invOpen && (IsPreGameUiLocked() || !player.PawnIsAlive))
            return HookResult.Handled;

        string cmdName = info.GetArg(0);
        if (player.PlayerPawn.Value is { IsValid: true } pawn)
        {
            try
            {
                pawn.IsBuyMenuOpen = false;
                Utilities.SetStateChanged(pawn, "CCSPlayerPawn", "m_bIsBuyMenuOpen");
            }
            catch { }
        }

        // Immediately close the client's native CS2 buy wheel so only our Obsidian Inventory shows
        if (string.Equals(cmdName, "open_buymenu", StringComparison.OrdinalIgnoreCase))
        {
            uint pRaw = player.EntityHandle.Raw;
            Server.NextFrame(() =>
            {
                if (player.IsValid && player.EntityHandle.Raw == pRaw)
                {
                    try { player.ExecuteClientCommand("buymenu"); } catch { }
                }
            });
        }

        float now = Server.CurrentTime;
        if (lastBuyKeyAt.TryGetValue(player.Slot, out float prev) && (now - prev) < 0.25f)
            return HookResult.Handled;
        lastBuyKeyAt[player.Slot] = now;

        // If Container Search UI is currently open, pressing [B] closes it cleanly!
        bool cntOpen = containerSessions.ContainsKey(player.Slot) ||
                       (containerHud != null && containerHud.IsValid && NativeAPI.IsInputCaptureEnabled(containerHud.Handle, player.Handle));
        if (cntOpen)
        {
            CloseContainerSearchUi(player);
            return HookResult.Handled;
        }

        if (invOpen)
            CloseInventoryUi(player);
        else
            OpenInventoryUi(player);

        return HookResult.Handled;
    }

    private static byte[] ReadBounded(string path)
    {
        using FileStream fs = File.OpenRead(path);
        if (fs.Length > 16777216) throw new InvalidDataException("Manifest exceeds size limit");
        byte[] buf = new byte[checked((int)fs.Length)];
        fs.ReadExactly(buf);
        return buf;
    }

    private void LoadCatalogInputs()
    {
        catalog = null;
        packingProof = null;
        catalogStatus = "catalog pending";
        string p1 = Path.Combine(CatalogDirectory, "manifest.json");
        string p2 = Path.Combine(CatalogDirectory, "item-vmdl-manifest.json");
        string p3 = Path.Combine(CatalogDirectory, "verified-pack-receipt.json");
        string p4 = Path.Combine(CatalogDirectory, "items-catalog.json");
        string p5 = Path.Combine(CatalogDirectory, "df_icon_map.json");
        if (!File.Exists(p1)) return;
        try
        {
            catalog = ItemCatalog.Parse(
                ReadBounded(p1),
                File.Exists(p2) ? ReadBounded(p2) : null,
                File.Exists(p4) ? ReadBounded(p4) : null,
                File.Exists(p5) ? ReadBounded(p5) : null);
            catalogStatus = "catalog valid";
            if (File.Exists(p3))
            {
                packingProof = ItemPackingProof.Parse(ReadBounded(p3), catalog);
                catalogStatus = "inputs valid (physics + worldtext prompts + blockbag ready)";
            }
        }
        catch (Exception ex)
        {
            catalogStatus = "catalog error: " + ex.Message;
            Log("CATALOG ERROR " + ex.Message);
        }
    }

    private void OnPrecacheResources(ResourceManifest manifest)
    {
        resourcesRegistered = false;
        registeredModels.Clear();
        // Precache Panorama HUD layouts (.vxml without _c — engine appends _c automatically!)
        try
        {
            manifest.AddResource("panorama/layout/custom_game/raid_inventory.vxml");
            manifest.AddResource("panorama/layout/custom_game/raid_shop.vxml");
            manifest.AddResource("panorama/layout/custom_game/raid_lobby.vxml");
            manifest.AddResource("panorama/layout/custom_game/raid_inv_lite.vxml");
            manifest.AddResource("panorama/layout/custom_game/extracthud.vxml");
            manifest.AddResource("lighting/postprocessing/basepostprocess_filmic.vpost");
            manifest.AddResource(ExtractLeverModel);
            PrecacheBridgeModels(manifest);
            PrecacheContainerAssets(manifest);
        }
        catch (Exception ex)
        {
            Log("PRECACHE HUD ERROR " + ex.Message);
        }

        if (catalog == null) return;

        try
        {
            string[] models = catalog.Assets.Values
                .Where(a => a.Status == "ready" && a.Model != null)
                .Select(a => a.Model!)
                .Distinct(StringComparer.Ordinal)
                .ToArray();

            foreach (string model in models)
            {
                if (packingProof == null || packingProof.Covers(Server.MapName, model))
                {
                    manifest.AddResource(model);
                    registeredModels.Add(model);
                }
            }
            resourcesRegistered = true;
            Log($"PRECACHE models={registeredModels.Count} map={Server.MapName}");
        }
        catch (Exception ex)
        {
            Log("PRECACHE ERROR " + ex.Message);
        }
    }

    private PlayerBlockInventory GetInventory(CCSPlayerController player)
    {
        if (!inventories.TryGetValue(player.SteamID, out PlayerBlockInventory? inv))
        {
            inv = inventories[player.SteamID] = new PlayerBlockInventory();
        }
        return inv;
    }

    // -------------------------------------------------------------------------
    // 1. REAL 1:1 RUBIKON VPHYSICS ITEM SPAWNING (ZERO WEAPON-SLOT INTERFERENCE)
    // -------------------------------------------------------------------------

    private bool TrySpawnWorldItem(ItemSelection item, Vector origin, QAngle angles, Vector velocity, out string error)
    {
        error = "";
        if (!resourcesRegistered || !registeredModels.Contains(item.Model))
        {
            error = $"Model {item.Model} is not precached on map {Server.MapName}.";
            return false;
        }
        if (worldItems.Count >= MaxWorldItems)
        {
            RemoveWorldItem(worldItems[0]);
        }

        CPhysicsPropMultiplayer? prop = null;
        try
        {
            prop = Utilities.CreateEntityByName<CPhysicsPropMultiplayer>("prop_physics_multiplayer");
            if (prop == null || !prop.IsValid)
            {
                error = "Failed to create prop_physics_multiplayer.";
                return false;
            }

            CEntityKeyValues kv = new();
            kv.SetString("model", item.Model);
            kv.SetVector("origin", origin);
            kv.SetAngle("angles", angles);
            kv.SetInt("physicsmode", 2);  // Non-Solid, Server-side (smooth push, never blocks players)
            kv.SetInt("spawnflags", 2);   // Don't take physics damage (won't break when shot)
            prop.DispatchSpawn(kv);

            prop.SetModel(item.Model);
            prop.Collision.CollisionGroup = (byte)CollisionGroup.COLLISION_GROUP_INTERACTIVE_DEBRIS;
            Utilities.SetStateChanged(prop, "CCollisionProperty", "m_CollisionGroup");
            prop.Teleport(origin, angles, velocity);
            prop.AcceptInput("EnableMotion");
            prop.AcceptInput("Wake");

            WorldLootItem loot = new()
            {
                Id = nextWorldLootId++,
                Spec = item,
                Anchor = prop,
                AnchorRaw = prop.EntityHandle.Raw,
            };
            worldItems.Add(loot);
            Log($"SPAWN_PROP id={item.Id} name={item.DisplayName} q={item.Quality} size={item.GridW}x{item.GridH} ent={loot.AnchorRaw} model={item.Model} solid={prop.Collision.SolidType} move={prop.MoveType} cg={prop.Collision.CollisionGroup} pos={origin}");
            return true;
        }
        catch (Exception ex)
        {
            if (prop != null && prop.IsValid) prop.Remove();
            error = ex.Message;
            Log("SPAWN_PROP ERROR " + ex);
            return false;
        }
    }

    private void RemoveWorldItem(WorldLootItem loot)
    {
        worldItems.Remove(loot);
        try
        {
            if (loot.Anchor.IsValid && loot.Anchor.EntityHandle.Raw == loot.AnchorRaw)
                loot.Anchor.Remove();
        }
        catch { }
    }

    private CCSCustomHudLayout EnsureInvLiteHud(out bool newlyCreated)
    {
        if (invLiteHud != null && invLiteHud.IsValid)
        {
            newlyCreated = false;
            return invLiteHud;
        }
        CCSCustomHudLayout hud = Utilities.CreateEntityByName<CCSCustomHudLayout>("custom_hud_layout")
            ?? throw new InvalidOperationException("Unable to create raid_inv_lite custom_hud_layout");
        hud.StrLayout = InvLiteHudResource;
        hud.Observable = false;
        hud.DispatchSpawn();
        invLiteHud = hud;
        invLiteOpenSlots.Clear();
        newlyCreated = true;
        Log($"INVLITE_HUD created idx={hud.Index} layout={InvLiteHudResource}");
        return hud;
    }

    private void DestroyInvLiteHud()
    {
        invLiteOpenSlots.Clear();
        if (invLiteHud != null && invLiteHud.IsValid)
        {
            try { invLiteHud.Remove(); } catch { }
        }
        invLiteHud = null;
    }

    private void CloseInvLiteUi(CCSPlayerController player)
    {
        bool had = invLiteOpenSlots.Remove(player.Slot);
        if (invLiteHud != null && invLiteHud.IsValid && player.IsValid)
        {
            try { NativeAPI.SetInputCaptureEnabled(invLiteHud.Handle, player.Handle, false); } catch { }
            try { NativeAPI.SetHasClassForPlayer(invLiteHud.Handle, player.Handle, InvLiteRootId, "show", false); } catch { }
            if (had) Log($"INVLITE_CLOSE steam={player.SteamID} slot={player.Slot}");
        }
    }

    private void CmdToggleInvLite(CCSPlayerController? player, CommandInfo cmd)
    {
        if (player == null || !player.IsValid || player.IsBot || player.IsHLTV)
        {
            cmd.ReplyToCommand("Human player required.");
            return;
        }
        if (invLiteOpenSlots.Contains(player.Slot))
        {
            CloseInvLiteUi(player);
            player.PrintToChat("[INVTEST] Closed minimal HUD.");
            return;
        }
        CloseInventoryUi(player);
        CCSCustomHudLayout hud = EnsureInvLiteHud(out bool fresh);
        invLiteOpenSlots.Add(player.Slot);
        uint pRaw = player.EntityHandle.Raw;
        uint hRaw = hud.EntityHandle.Raw;
        void ShowNow()
        {
            if (!player.IsValid || player.EntityHandle.Raw != pRaw || !invLiteOpenSlots.Contains(player.Slot)) return;
            if (invLiteHud == null || !invLiteHud.IsValid || invLiteHud.EntityHandle.Raw != hRaw) return;
            NativeAPI.SetHasClassForPlayer(invLiteHud.Handle, player.Handle, InvLiteRootId, "show", true);
            NativeAPI.SetInputCaptureEnabled(invLiteHud.Handle, player.Handle, true);
            bool cap = NativeAPI.IsInputCaptureEnabled(invLiteHud.Handle, player.Handle);
            Log($"INVLITE_OPEN steam={player.SteamID} slot={player.Slot} fresh={fresh} idx={invLiteHud.Index} cap={cap}");
        }
        if (fresh) AddTimer(0.15f, ShowNow);
        else ShowNow();
        player.PrintToChat("[INVTEST] Minimal HUD opened (click CLOSE or type !invtest to close).");
    }

    private void ResetWorldState()
    {
        foreach (WorldLootItem loot in worldItems.ToArray())
            RemoveWorldItem(loot);
        worldItems.Clear();
        useTracker.Clear();
    }

    private void CmdGiveAkAwp(CCSPlayerController? player, CommandInfo cmd)
    {
        CCSPlayerController? target = player;
        if (target == null || !target.IsValid || !target.PawnIsAlive)
        {
            target = Utilities.GetPlayers().FirstOrDefault(p => p != null && p.IsValid && !p.IsBot && p.PawnIsAlive);
        }
        if (target == null || !target.IsValid || !target.PawnIsAlive)
        {
            cmd.ReplyToCommand("No living human player found.");
            return;
        }
        target.GiveNamedItem("weapon_ak47");
        target.GiveNamedItem("weapon_awp");
        target.PrintToChat("Gave AK-47 + AWP. Use [1] (bind \"1\" \"css_raid_primary\") or !swap to switch primaries.");
        cmd.ReplyToCommand($"Gave AK-47 + AWP to {target.PlayerName}.");
    }

    private void CmdSpawnItem(CCSPlayerController? player, CommandInfo cmd, int defaultAmount)
    {
        if (player == null || !player.IsValid || !player.PawnIsAlive)
        {
            cmd.ReplyToCommand("Living player required (or use !itemat <id/name> <x> <y> <z>).");
            return;
        }
        if (catalog == null)
        {
            cmd.ReplyToCommand("Catalog not loaded: " + catalogStatus);
            return;
        }

        try
        {
            string[] args = Enumerable.Range(1, cmd.ArgCount - 1).Select(cmd.GetArg).ToArray();
            var (query, amount) = ItemCatalog.ParseCommand(args, defaultAmount);
            ItemSelection item = catalog.Select(query);

            CCSPlayerPawn? pawn = player.PlayerPawn.Value;
            Vector? origin = pawn?.AbsOrigin;
            if (pawn == null || origin == null)
            {
                cmd.ReplyToCommand("Player position unavailable.");
                return;
            }

            QAngle eye = pawn.EyeAngles;
            double pitch = eye.X * Math.PI / 180.0;
            double yaw = eye.Y * Math.PI / 180.0;
            float fx = (float)(Math.Cos(pitch) * Math.Cos(yaw));
            float fy = (float)(Math.Cos(pitch) * Math.Sin(yaw));
            float fz = (float)(-Math.Sin(pitch));
            float rx = (float)(-Math.Sin(yaw));
            float ry = (float)(Math.Cos(yaw));

            Vector eyePos = new(origin.X + pawn.ViewOffset.X, origin.Y + pawn.ViewOffset.Y, origin.Z + pawn.ViewOffset.Z);

            int spawned = 0;
            string lastErr = "";
            for (int i = 0; i < amount; i++)
            {
                float spread = amount == 1 ? 0f : (i - (amount - 1) * 0.5f) * 14f;
                Vector spawnPos = new(
                    eyePos.X + fx * 48f + rx * spread,
                    eyePos.Y + fy * 48f + ry * spread,
                    eyePos.Z + fz * 28f - 4f);
                Vector vel = new(fx * 125f + rx * spread * 1.4f, fy * 125f + ry * spread * 1.4f, Math.Max(25f, fz * 100f + 45f));
                QAngle rot = new(0f, (eye.Y + 180f) % 360f, 0f);

                if (TrySpawnWorldItem(item, spawnPos, rot, vel, out lastErr))
                    spawned++;
            }

            if (spawned > 0)
            {
                player.PrintToChat($"Spawned {RarityStyle.FormatChatName(item.DisplayName, item.Quality)} x{spawned} ({item.GridW}x{item.GridH}) with physics.");
            }
            else
            {
                cmd.ReplyToCommand("Spawn failed: " + lastErr);
            }
        }
        catch (Exception ex)
        {
            cmd.ReplyToCommand(ex.Message);
        }
    }

    private void CmdSpawnItemAt(CCSPlayerController? player, CommandInfo cmd)
    {
        if (catalog == null)
        {
            cmd.ReplyToCommand("Catalog not loaded: " + catalogStatus);
            return;
        }
        if (cmd.ArgCount < 5)
        {
            cmd.ReplyToCommand("Usage: !itemat <ID or name> <x> <y> <z>");
            return;
        }
        try
        {
            string query = string.Join(" ", Enumerable.Range(1, cmd.ArgCount - 4).Select(cmd.GetArg));
            float x = float.Parse(cmd.GetArg(cmd.ArgCount - 3), NumberStyles.Float, CultureInfo.InvariantCulture);
            float y = float.Parse(cmd.GetArg(cmd.ArgCount - 2), NumberStyles.Float, CultureInfo.InvariantCulture);
            float z = float.Parse(cmd.GetArg(cmd.ArgCount - 1), NumberStyles.Float, CultureInfo.InvariantCulture);
            ItemSelection item = catalog.Select(query);
            if (TrySpawnWorldItem(item, new Vector(x, y, z), new QAngle(0, 0, 0), new Vector(0, 0, 0), out string err))
            {
                cmd.ReplyToCommand($"Spawned {item.DisplayName} at ({x:0.#}, {y:0.#}, {z:0.#}) with physics.");
            }
            else
            {
                cmd.ReplyToCommand("Spawn failed: " + err);
            }
        }
        catch (Exception ex)
        {
            cmd.ReplyToCommand(ex.Message);
        }
    }

    private void CmdClearItems(CCSPlayerController? player, CommandInfo cmd)
    {
        int count = worldItems.Count;
        ResetWorldState();
        cmd.ReplyToCommand($"Cleared {count} spawned world items.");
    }

    private void CmdCheckItems(CCSPlayerController? player, CommandInfo cmd)
    {
        cmd.ReplyToCommand($"worldItems={worldItems.Count} invLiteHud={(invLiteHud != null && invLiteHud.IsValid)} invHud={(invHud != null && invHud.IsValid)}");
        foreach (WorldLootItem loot in worldItems)
        {
            if (!loot.Anchor.IsValid)
            {
                cmd.ReplyToCommand($"  id={loot.Id} INVALID");
                continue;
            }
            string mdl = loot.Anchor.CBodyComponent?.SceneNode?.GetSkeletonInstance()?.ModelState.ModelName ?? "";
            Vector? p = loot.Anchor.AbsOrigin;
            Vector? v = loot.Anchor.AbsVelocity;
            cmd.ReplyToCommand($"  id={loot.Id} name='{loot.Spec.DisplayName}' pos=({p?.X:0.0},{p?.Y:0.0},{p?.Z:0.0}) vel=({v?.X:0.0},{v?.Y:0.0},{v?.Z:0.0}) move={loot.Anchor.MoveType} solid={loot.Anchor.Collision.SolidType} cg={loot.Anchor.Collision.CollisionGroup} mdl={mdl}");
        }
    }

    private void CmdPrecacheStatus(CCSPlayerController? player, CommandInfo cmd)
    {
        cmd.ReplyToCommand($"manifestObserved={resourcesRegistered} models={registeredModels.Count} catalog={catalog?.Items.Count ?? 0} worldItems={worldItems.Count} invHud={(invHud != null && invHud.IsValid)} status={catalogStatus}");
    }

    private void CmdPrintInventory(CCSPlayerController? player, CommandInfo cmd)
    {
        if (player == null || !player.IsValid) return;
        PlayerBlockInventory inv = GetInventory(player);
        int count = inv.AllContainers.Sum(c => c.Items.Count);
        if (count == 0)
        {
            player.PrintToChat("Backpack is empty. Look at a spawned item and press [E], or type !inv to open the UI.");
            return;
        }
        player.PrintToChat($"Inventory: {inv.UsedCells}/{inv.TotalCells} cells | Value: ${inv.TotalValue:N0} | Type !inv for grid UI");
        foreach (GridContainer c in inv.AllContainers)
        {
            foreach (GridItemInstance item in c.Items)
            {
                player.PrintToChat($"  [{c.DisplayName} {item.X},{item.Y}] {RarityStyle.FormatChatName(item.Spec.DisplayName, item.Spec.Quality)} ({item.W}x{item.H}) {RarityStyle.FormatCompactValue(item.Spec.Value)}");
            }
        }
    }

    // -------------------------------------------------------------------------
    // 2. PHYSICS PUSH (BULLETS + PLAYER BUMP) + BOX-FREE 3D [E] PROMPT + PICKUP
    // -------------------------------------------------------------------------

    private HookResult OnBulletImpact(EventBulletImpact ev, GameEventInfo info)
    {
        if (worldItems.Count == 0) return HookResult.Continue;
        CCSPlayerController? shooter = ev.Userid;
        CCSPlayerPawn? pawn = shooter?.PlayerPawn.Value;
        if (shooter == null || !shooter.IsValid || pawn == null || !pawn.IsValid || pawn.AbsOrigin == null)
            return HookResult.Continue;

        float ix = ev.X;
        float iy = ev.Y;
        float iz = ev.Z;
        float ex = pawn.AbsOrigin.X + pawn.ViewOffset.X;
        float ey = pawn.AbsOrigin.Y + pawn.ViewOffset.Y;
        float ez = pawn.AbsOrigin.Z + pawn.ViewOffset.Z;

        float rdx = ix - ex;
        float rdy = iy - ey;
        float rdz = iz - ez;
        float rayLenSq = rdx * rdx + rdy * rdy + rdz * rdz;
        if (rayLenSq < 1f) return HookResult.Continue;

        float rayLen = MathF.Sqrt(rayLenSq);
        float ux = rdx / rayLen;
        float uy = rdy / rayLen;
        float uz = rdz / rayLen;

        foreach (WorldLootItem loot in worldItems)
        {
            if (loot.PickedUp || !loot.Anchor.IsValid || loot.Anchor.AbsOrigin == null) continue;
            Vector pos = loot.Anchor.AbsOrigin;
            float cx = pos.X;
            float cy = pos.Y;
            float cz = pos.Z + 5f;

            // Distance to bullet impact point
            float dImpSq = (cx - ix) * (cx - ix) + (cy - iy) * (cy - iy) + (cz - iz) * (cz - iz);

            // Closest distance from item center to bullet ray segment [eye, impact]
            float t = ((cx - ex) * ux + (cy - ey) * uy + (cz - ez) * uz);
            float tClamped = Math.Clamp(t, 0f, rayLen);
            float px = ex + ux * tClamped;
            float py = ey + uy * tClamped;
            float pz = ez + uz * tClamped;
            float dRaySq = (cx - px) * (cx - px) + (cy - py) * (cy - py) + (cz - pz) * (cz - pz);

            if (dImpSq <= 22f * 22f || dRaySq <= 12f * 12f)
            {
                Vector curVel = loot.Anchor.AbsVelocity ?? new Vector(0, 0, 0);
                float nvx = curVel.X * 0.35f + ux * 165f;
                float nvy = curVel.Y * 0.35f + uy * 165f;
                float nvz = Math.Clamp(curVel.Z * 0.35f + uz * 90f + 68f, 35f, 155f);

                float spdSq = nvx * nvx + nvy * nvy + nvz * nvz;
                const float maxShotSpd = 215f;
                if (spdSq > maxShotSpd * maxShotSpd)
                {
                    float sc = maxShotSpd / MathF.Sqrt(spdSq);
                    nvx *= sc; nvy *= sc; nvz *= sc;
                }

                QAngle curAng = loot.Anchor.AbsRotation ?? new QAngle(0, 0, 0);
                QAngle spunAng = new(curAng.X, (curAng.Y + 28f) % 360f, curAng.Z);

                loot.Anchor.AcceptInput("Wake");
                loot.Anchor.Teleport(null, spunAng, new Vector(nvx, nvy, nvz));
            }
        }

        return HookResult.Continue;
    }

    private void OnTick()
    {
        float now = Server.CurrentTime;

        // Maintain world loot entities and clamp runaway fling velocity
        for (int i = worldItems.Count - 1; i >= 0; i--)
        {
            WorldLootItem loot = worldItems[i];
            if (!loot.Anchor.IsValid || loot.Anchor.EntityHandle.Raw != loot.AnchorRaw)
            {
                RemoveWorldItem(loot);
                continue;
            }

            Vector? vel = loot.Anchor.AbsVelocity;
            if (vel != null)
            {
                float spdSq = vel.X * vel.X + vel.Y * vel.Y + vel.Z * vel.Z;
                const float maxSpd = 230f;
                if (spdSq > maxSpd * maxSpd)
                {
                    float scale = maxSpd / MathF.Sqrt(spdSq);
                    loot.Anchor.Teleport(null, null, new Vector(vel.X * scale, vel.Y * scale, vel.Z * scale));
                }
            }
        }

        // Drain Inventory HUD fast (20 calls / tick every tick -> <0.1s full sync, zero dropped slots!)
        if (invRenderQueues.Count > 0)
        {
            const int MaxInvFastPerTick = 20;
            foreach (int slot in invRenderQueues.Keys.ToArray())
            {
                if (!invRenderQueues.TryGetValue(slot, out Queue<Action>? q) || q.Count == 0)
                {
                    invRenderQueues.Remove(slot);
                    continue;
                }
                int sent = 0;
                while (sent < MaxInvFastPerTick && q.Count > 0)
                {
                    Action act = q.Dequeue();
                    try { act(); } catch { }
                    sent++;
                }
                if (q.Count == 0)
                {
                    invRenderQueues.Remove(slot);
                    Log($"INV_DRAIN_DONE slot={slot}");
                }
            }
        }
        // Drain Armory & Lobby HUD updates
        if ((shopRenderQueues.Count > 0 || lobbyRenderQueues.Count > 0) && (Server.TickCount % 3) == 0)
        {
            DrainArmoryRenderQueues();
            DrainLobbyRenderQueues();
        }

        // Tick container progressive search & HUD render queues
        TickContainerSearch();

        // Poll CS2 native [X] MediShot consumption every 16 ticks (~0.25s)
        if ((Server.TickCount % 16) == 0)
        {
            PollAllPlayerMediShotUsage();
        }

        foreach (CCSPlayerController player in Utilities.GetPlayers())
        {
            if (player == null || !player.IsValid || player.IsBot || player.IsHLTV) continue;
            CCSPlayerPawn? pawn = player.PlayerPawn.Value;
            if (!player.PawnIsAlive || pawn == null || !pawn.IsValid || pawn.AbsOrigin == null)
            {
                useTracker.Remove(player.Slot);
                continue;
            }

            // Smooth player-feet bump push for nearby world loot props
            if (worldItems.Count > 0 && pawn.AbsVelocity != null)
            {
                Vector pPos = pawn.AbsOrigin;
                Vector pVel = pawn.AbsVelocity;
                float pHorizSpd = MathF.Sqrt(pVel.X * pVel.X + pVel.Y * pVel.Y);
                if (pHorizSpd > 18f)
                {
                    float pDirX = pVel.X / pHorizSpd;
                    float pDirY = pVel.Y / pHorizSpd;
                    foreach (WorldLootItem loot in worldItems)
                    {
                        if (loot.PickedUp || (now - loot.LastBumpAt) < 0.12f) continue;
                        if (!loot.Anchor.IsValid || loot.Anchor.AbsOrigin == null) continue;
                        Vector iPos = loot.Anchor.AbsOrigin;
                        float dz = iPos.Z - pPos.Z;
                        if (dz < -8f || dz > 52f) continue;
                        float dx = iPos.X - pPos.X;
                        float dy = iPos.Y - pPos.Y;
                        float dSq = dx * dx + dy * dy;
                        if (dSq > 26f * 26f) continue;

                        float d = MathF.Sqrt(Math.Max(dSq, 0.01f));
                        float awayX = dx / d;
                        float awayY = dy / d;
                        float pushX = awayX * 0.60f + pDirX * 0.40f;
                        float pushY = awayY * 0.60f + pDirY * 0.40f;
                        float pushNorm = MathF.Sqrt(pushX * pushX + pushY * pushY);
                        if (pushNorm > 0.01f) { pushX /= pushNorm; pushY /= pushNorm; }

                        float strength = Math.Clamp(pHorizSpd * 0.58f, 60f, 145f);
                        loot.LastBumpAt = now;
                        loot.Anchor.AcceptInput("Wake");
                        loot.Anchor.Teleport(null, null, new Vector(pushX * strength, pushY * strength, 32f));
                    }
                }
            }

            // Auto-close Inventory UI if client lost input capture (e.g. ESC)
            if (invSessions.TryGetValue(player.Slot, out InventoryUiSession? openSession))
            {
                const PlayerButtons escapeMask = PlayerButtons.Forward | PlayerButtons.Back |
                    PlayerButtons.Moveleft | PlayerButtons.Moveright | PlayerButtons.Jump |
                    PlayerButtons.Attack | PlayerButtons.Attack2 | PlayerButtons.Use;
                if ((now - openSession.OpenedAt) > 1.0f && (player.Buttons & escapeMask) != 0)
                {
                    CloseInventoryUi(player);
                }
                continue;
            }

            // Show center-HTML prompt when looking at an interactive lootable container
            if (worldContainers.Count > 0 && (Server.TickCount % 8) == 0)
            {
                string? cPrompt = GetContainerPromptHtml(player);
                if (cPrompt != null)
                {
                    try { player.PrintToCenterHtml(cPrompt); } catch { }
                }
            }

            // [E] pickup of looked-at world loot items & interactive containers
            bool useDown = (player.Buttons & PlayerButtons.Use) != 0;
            useTracker.Observe(player.Slot, pawn.Handle, useDown, now);
            bool freshUse = useTracker.Fresh(player.Slot, pawn.Handle, useDown, now);
            if (!freshUse) continue;

            if (TryHandleLeverInteract(player, pawn))
            {
                useTracker.Consume(player.Slot);
                continue;
            }

            if (TryInteractContainerOnUse(player))
            {
                useTracker.Consume(player.Slot);
                continue;
            }

            WorldLootItem? target = FindLookedAtLoot(pawn);
            if (target == null || target.PickedUp) continue;

            useTracker.Consume(player.Slot);
            target.PickedUp = true;
            HandlePickup(player, target);
        }
    }

    private WorldLootItem? FindLookedAtLoot(CCSPlayerPawn pawn)
    {
        if (worldItems.Count == 0 || pawn.AbsOrigin == null) return null;

        Vector eyePos = new(
            pawn.AbsOrigin.X + pawn.ViewOffset.X,
            pawn.AbsOrigin.Y + pawn.ViewOffset.Y,
            pawn.AbsOrigin.Z + pawn.ViewOffset.Z);

        QAngle eye = pawn.EyeAngles;
        double pitch = eye.X * Math.PI / 180.0;
        double yaw = eye.Y * Math.PI / 180.0;
        double fx = Math.Cos(pitch) * Math.Cos(yaw);
        double fy = Math.Cos(pitch) * Math.Sin(yaw);
        double fz = -Math.Sin(pitch);

        WorldLootItem? best = null;
        double bestScore = -1.0;

        foreach (WorldLootItem loot in worldItems)
        {
            if (loot.PickedUp || !loot.Anchor.IsValid || loot.Anchor.AbsOrigin == null) continue;
            Vector pos = loot.Anchor.AbsOrigin;
            double tx = pos.X;
            double ty = pos.Y;
            double tz = pos.Z + 5.0;

            double dx = tx - eyePos.X;
            double dy = ty - eyePos.Y;
            double dz = tz - eyePos.Z;
            double dist = Math.Sqrt(dx * dx + dy * dy + dz * dz);
            if (dist > 135.0 || dist < 1.0) continue;

            double dot = (dx * fx + dy * fy + dz * fz) / dist;
            if (dot < 0.89) continue;

            // Line of sight check against solid geometry
            TraceResult tr = Trace.TraceEndShape(eyePos, new Vector((float)tx, (float)ty, (float)tz), pawn, new TraceOptions
            {
                InteractsWith = Contents.Solid | Contents.Window | Contents.PlayerClip,
            });
            CEntityInstance hit = tr.HitEntity();
            bool visible = !tr.IsAllSolid && (tr.Fraction >= 0.86f || (hit.IsValid && hit.Handle == loot.Anchor.Handle));
            if (!visible) continue;

            double score = dot - (dist / 1500.0);
            if (score > bestScore)
            {
                bestScore = score;
                best = loot;
            }
        }

        return best;
    }

    private void HandlePickup(CCSPlayerController player, WorldLootItem loot)
    {
        PlayerBlockInventory inv = GetInventory(player);
        GridItemInstance? placed = inv.TryAutoAdd(loot.Spec);
        if (placed == null)
        {
            loot.PickedUp = false;
            player.PrintToChat($"[Inventory Full] Needs {loot.Spec.GridW}x{loot.Spec.GridH} space for {RarityStyle.FormatChatName(loot.Spec.DisplayName, loot.Spec.Quality)} — type !inv to manage backpack.");
            return;
        }

        RemoveWorldItem(loot);
        if (PlayerBlockInventory.IsMediShot(placed))
            SyncPlayerMediShots(player);

        string contName = inv.GetContainer(placed.Container).DisplayName;
        player.PrintToChat(
            $"Picked up {RarityStyle.FormatChatName(loot.Spec.DisplayName, loot.Spec.Quality)} " +
            $"({placed.W}x{placed.H}) -> {contName} [{placed.X},{placed.Y}]  (!inv to open)");
        Log($"PICKUP steam={player.SteamID} id={loot.Spec.Id} name={loot.Spec.DisplayName} cont={contName} pos={placed.X},{placed.Y}");
    }

    // -------------------------------------------------------------------------
    // 3. IN-GAME DELTA FORCE BLOCK BACKPACK & LOADOUT PANORAMA UI (!inv)
    // -------------------------------------------------------------------------

    private void CmdToggleInventory(CCSPlayerController? player, CommandInfo cmd)
    {
        if (player == null || !player.IsValid || player.IsBot || player.IsHLTV)
        {
            cmd.ReplyToCommand("Human player required.");
            return;
        }
        if (shopSessions.ContainsKey(player.Slot))
        {
            CloseArmoryUi(player);
        }
        bool invCaptured = invHud != null && invHud.IsValid && NativeAPI.IsInputCaptureEnabled(invHud.Handle, player.Handle);
        if (invSessions.ContainsKey(player.Slot) || invCaptured)
        {
            CloseInventoryUi(player);
            return;
        }
        OpenInventoryUi(player);
    }

    private CCSCustomHudLayout EnsureInventoryHud(out bool newlyCreated)
    {
        if (invHud != null && invHud.IsValid)
        {
            newlyCreated = false;
            return invHud;
        }
        CCSCustomHudLayout hud = Utilities.CreateEntityByName<CCSCustomHudLayout>("custom_hud_layout")
            ?? throw new InvalidOperationException("Unable to create custom_hud_layout");
        hud.StrLayout = InventoryHudResource;
        hud.Observable = false;
        hud.DispatchSpawn();
        invHud = hud;
        hudCaches.Clear();
        newlyCreated = true;
        return hud;
    }

    private HudDiffCache GetHudCache(int slot)
    {
        if (!hudCaches.TryGetValue(slot, out HudDiffCache? cache))
        {
            cache = hudCaches[slot] = new HudDiffCache();
        }
        return cache;
    }

    private void OpenInventoryUi(CCSPlayerController player)
    {
        if (pluginUnloaded) return;
        try
        {
            CloseInvLiteUi(player);

            CCSCustomHudLayout hud = EnsureInventoryHud(out bool newlyCreated);
            InventoryUiSession session = new()
            {
                Player = player,
                SteamId = player.SteamID,
                PlayerRaw = player.EntityHandle.Raw,
                OpenedAt = Server.CurrentTime,
            };
            invSessions[player.Slot] = session;

            uint pRaw = player.EntityHandle.Raw;
            uint hRaw = hud.EntityHandle.Raw;

            void ActivateNow()
            {
                if (!player.IsValid || player.EntityHandle.Raw != pRaw) return;
                if (!invSessions.TryGetValue(player.Slot, out InventoryUiSession? cur) || cur != session) return;
                if (invHud == null || !invHud.IsValid || invHud.EntityHandle.Raw != hRaw) return;

                // Show panel + capture cursor cleanly, then drip-feed state at 4 calls per 2 ticks (zero overflow!)
                NativeAPI.SetHasClassForPlayer(invHud.Handle, player.Handle, InventoryRootId, "show", true);
                NativeAPI.SetInputCaptureEnabled(invHud.Handle, player.Handle, true);
                bool cap = NativeAPI.IsInputCaptureEnabled(invHud.Handle, player.Handle);
                RenderInventoryUi(invHud, player, session);
                Log($"INV_OPEN steam={player.SteamID} slot={player.Slot} freshHud={newlyCreated} hudIdx={invHud.Index} cap={cap} queued={(invRenderQueues.TryGetValue(player.Slot, out var rq) ? rq.Count : 0)}");
            }

            if (newlyCreated)
            {
                // Give CS2 client 150ms to instantiate the newly spawned custom_hud_layout entity before showing/capturing
                AddTimer(0.15f, ActivateNow);
            }
            else
            {
                ActivateNow();
            }
            player.PrintToChat("[INV] Tactical Inventory opened (click CLOSE, press ESC, or type !inv to close).");
        }
        catch (Exception ex)
        {
            CloseInventoryUi(player);
            player.PrintToChat("Inventory UI failed to open: " + ex.Message);
            Log("INV_OPEN ERROR " + ex);
        }
    }

    private void CloseInventoryUi(CCSPlayerController player)
    {
        bool had = invSessions.Remove(player.Slot);
        invRenderQueues.Remove(player.Slot);
        if (invHud != null && invHud.IsValid && player.IsValid)
        {
            try { NativeAPI.SetInputCaptureEnabled(invHud.Handle, player.Handle, false); } catch { }
            try { NativeAPI.SetHasClassForPlayer(invHud.Handle, player.Handle, InventoryRootId, "show", false); } catch { }
            if (had) Log($"INV_CLOSE steam={player.SteamID} slot={player.Slot}");
        }
    }

    private void CloseInventoryForSlot(int slot)
    {
        if (invSessions.TryGetValue(slot, out InventoryUiSession? s) && s.Player.IsValid)
        {
            CloseInventoryUi(s.Player);
        }
        else
        {
            invSessions.Remove(slot);
        }
    }

    private void CloseAllInventoryUis(bool destroyHud)
    {
        foreach (int slot in invSessions.Keys.ToArray())
            CloseInventoryForSlot(slot);
        invSessions.Clear();
        if (destroyHud && invHud != null && invHud.IsValid)
        {
            try { invHud.Remove(); } catch { }
            invHud = null;
            hudCaches.Clear();
        }
    }

    private void OnInventoryHudClicked(CCSPlayerController player, CCSCustomHudLayout layout, string id)
    {
        if (invLiteHud != null && invLiteHud.IsValid && layout.IsValid && layout.EntityHandle.Raw == invLiteHud.EntityHandle.Raw)
        {
            if (player.IsValid && id == "inv_close")
            {
                CloseInvLiteUi(player);
                player.PrintToChat("[INVTEST] Closed minimal HUD via button click!");
            }
            return;
        }
        if (TryHandleContainerHudClick(player, layout, id))
            return;
        if (TryHandleArmoryHudClick(player, layout, id))
            return;
        if (HandleLobbyHudClick(player, layout, id))
            return;

        if (invHud == null || !invHud.IsValid || !layout.IsValid || layout.EntityHandle.Raw != invHud.EntityHandle.Raw)
            return;
        if (!player.IsValid)
            return;

        if (id == "inv_close" || id == "inv_dim")
        {
            Log($"INV_CLICK steam={player.SteamID} id={id}");
            CloseInventoryUi(player);
            return;
        }

        if (!invSessions.TryGetValue(player.Slot, out InventoryUiSession? session))
            return;
        Log($"INV_CLICK steam={player.SteamID} id={id}");

        PlayerBlockInventory inv = GetInventory(player);

        // 1. Grid item clicks (pkt_i_0, rig_i_0, saf_i_0, bag_i_0)
        string[] parts = id.Split('_');
        if (parts.Length == 3 && parts[1] == "i" && int.TryParse(parts[2], out int idx))
        {
            GridContainer? cont = inv.GetByPrefix(parts[0]);
            if (cont != null && idx >= 0 && idx < cont.Items.Count)
            {
                GridItemInstance clicked = cont.Items[idx];
                session.SelectedItemInstanceId = clicked.InstanceId;
                session.StatusMessage = $"Selected {clicked.Spec.DisplayName} ({clicked.W}x{clicked.H}). Click any empty cell to move.";
                RenderInventoryUi(invHud, player, session);
                return;
            }
        }

        // 2. Grid cell clicks (pkt_c_x_y, rig_c_x_y, saf_c_x_y, bag_c_x_y) -> move selected item!
        if (parts.Length == 4 && parts[1] == "c" &&
            int.TryParse(parts[2], out int cx) && int.TryParse(parts[3], out int cy))
        {
            GridContainer? dst = inv.GetByPrefix(parts[0]);
            if (dst != null && session.SelectedItemInstanceId.HasValue)
            {
                GridItemInstance? sel = inv.FindByInstanceId(session.SelectedItemInstanceId.Value);
                if (sel != null)
                {
                    bool moved = inv.TryMove(sel, dst.Kind, cx, cy, out string msg);
                    session.StatusMessage = msg;
                    if (moved && PlayerBlockInventory.IsMediShot(sel))
                        SyncPlayerMediShots(player);
                    RenderInventoryUi(invHud, player, session);
                }
            }
            return;
        }

        // 3. Action buttons (AUTO-PACK, ROTATE [R], SAFE / BAG, DROP ITEM)
        if (id == "act_sort")
        {
            inv.AutoPack(GridContainerKind.Backpack);
            session.StatusMessage = "Auto-packed 6x9 Field Backpack.";
            RenderInventoryUi(invHud, player, session);
            return;
        }

        if (session.SelectedItemInstanceId.HasValue)
        {
            GridItemInstance? sel = inv.FindByInstanceId(session.SelectedItemInstanceId.Value);
            if (sel != null)
            {
                if (id == "act_rotate")
                {
                    inv.TryRotate(sel, out string msg);
                    session.StatusMessage = msg;
                }
                else if (id == "act_safe")
                {
                    bool moved = inv.TryToggleSafeBox(sel, out string msg);
                    session.StatusMessage = msg;
                    if (moved && PlayerBlockInventory.IsMediShot(sel))
                        SyncPlayerMediShots(player);
                }
                else if (id == "act_drop")
                {
                    bool wasMed = PlayerBlockInventory.IsMediShot(sel);
                    DropInventoryItemToWorld(player, inv, sel, session);
                    if (wasMed) SyncPlayerMediShots(player);
                }
                RenderInventoryUi(invHud, player, session);
                return;
            }
        }
    }

    private void DropInventoryItemToWorld(CCSPlayerController player, PlayerBlockInventory inv, GridItemInstance item, InventoryUiSession session)
    {
        CCSPlayerPawn? pawn = player.PlayerPawn.Value;
        if (pawn == null || !pawn.IsValid || pawn.AbsOrigin == null)
        {
            session.StatusMessage = "Cannot drop item while dead.";
            return;
        }
        QAngle eye = pawn.EyeAngles;
        double pitch = eye.X * Math.PI / 180.0;
        double yaw = eye.Y * Math.PI / 180.0;
        float fx = (float)(Math.Cos(pitch) * Math.Cos(yaw));
        float fy = (float)(Math.Cos(pitch) * Math.Sin(yaw));
        float fz = (float)(-Math.Sin(pitch));
        Vector spawnPos = new(
            pawn.AbsOrigin.X + pawn.ViewOffset.X + fx * 46f,
            pawn.AbsOrigin.Y + pawn.ViewOffset.Y + fy * 46f,
            pawn.AbsOrigin.Z + pawn.ViewOffset.Z + fz * 24f - 6f);
        Vector vel = new(fx * 135f, fy * 135f, Math.Max(30f, fz * 100f + 45f));

        if (TrySpawnWorldItem(item.Spec, spawnPos, new QAngle(0, (eye.Y + 180f) % 360f, 0), vel, out string err))
        {
            inv.Remove(item);
            session.SelectedItemInstanceId = null;
            session.StatusMessage = $"Dropped {item.Spec.DisplayName} into the world with physics.";
        }
        else
        {
            session.StatusMessage = "Drop failed: " + err;
        }
    }

    private void RenderInventoryUi(CCSCustomHudLayout hud, CCSPlayerController player, InventoryUiSession session)
    {
        PlayerBlockInventory inv = GetInventory(player);
        HudDiffCache cache = GetHudCache(player.Slot);
        // Replace any stale un-sent queue cleanly; cache is ONLY updated inside execution so it always matches client state!
        Queue<Action> queue = new();
        invRenderQueues[player.Slot] = queue;

        nint hudHandle = hud.Handle;
        nint playerHandle = player.Handle;
        uint hudRaw = hud.EntityHandle.Raw;
        uint playerRaw = player.EntityHandle.Raw;

        void SetText(string k, string v)
        {
            if (cache.LastTexts.TryGetValue(k, out string? prev) && string.Equals(prev, v, StringComparison.Ordinal))
                return;
            string ck = k, cv = v;
            queue.Enqueue(() =>
            {
                if (invHud != null && invHud.IsValid && invHud.EntityHandle.Raw == hudRaw &&
                    player.IsValid && player.EntityHandle.Raw == playerRaw)
                {
                    NativeAPI.SetDialogVariableStringForPlayer(hudHandle, playerHandle, InventoryRootId, ck, cv);
                    cache.LastTexts[ck] = cv;
                }
            });
        }
        void SetCls(string panel, string cls, bool val)
        {
            var key = (panel, cls);
            if (cache.LastClasses.TryGetValue(key, out bool prev))
            {
                if (prev == val) return;
            }
            else if (!val)
            {
                return;
            }
            string cp = panel, cc = cls;
            bool cv = val;
            queue.Enqueue(() =>
            {
                if (invHud != null && invHud.IsValid && invHud.EntityHandle.Raw == hudRaw &&
                    player.IsValid && player.EntityHandle.Raw == playerRaw)
                {
                    NativeAPI.SetHasClassForPlayer(hudHandle, playerHandle, cp, cc, cv);
                    cache.LastClasses[(cp, cc)] = cv;
                }
            });
        }

        // Header & storage capacity telemetry (70 total cells: 4 + 8 + 4 + 54)
        SetText("inv_value", inv.TotalValue.ToString("N0"));
        SetText("inv_weight", $"{inv.TotalWeight:0.0} / 55.0 kg");
        SetText("inv_slots", $"{inv.UsedCells} / {inv.TotalCells}");
        SetText("pkt_usage", $"{inv.Pockets.UsedCells} / {inv.Pockets.TotalCells}");
        SetText("rig_usage", $"{inv.ChestRig.UsedCells} / {inv.ChestRig.TotalCells}");
        SetText("saf_usage", $"{inv.SafeBox.UsedCells} / {inv.SafeBox.TotalCells}");
        SetText("saf_value", inv.SafeBox.TotalValue.ToString("N0"));
        SetText("bag_usage", $"{inv.Backpack.UsedCells} / {inv.Backpack.TotalCells} CELLS");
        SetText("pkt_short", $"{inv.Pockets.UsedCells} / {inv.Pockets.TotalCells}");
        SetText("rig_short", $"{inv.ChestRig.UsedCells} / {inv.ChestRig.TotalCells}");
        SetText("saf_short", $"{inv.SafeBox.UsedCells} / {inv.SafeBox.TotalCells}");
        SetText("bag_short", $"{inv.Backpack.UsedCells} / {inv.Backpack.TotalCells}");

        int quickMeds = inv.CountQuickUseMediShots();
        SetText("med_ready", quickMeds > 0 ? $"{quickMeds} READY (POCKETS + BELT)" : "NONE IN POCKETS / BELT");
        SetText("ssg_balance", GetSsgBalance(player.SteamID).ToString("N0"));

        void SetQualityExclusive(string panel, int activeQ)
        {
            for (int q = 1; q <= 6; q++)
                if (q != activeQ) SetCls(panel, "Q" + q, false);
            if (activeQ >= 1 && activeQ <= 6)
                SetCls(panel, "Q" + activeQ, true);
        }

        void SetIconCls(string panel, string? iconClass)
        {
            if (cache.AppliedIconClasses.TryGetValue(panel, out string? prev) && prev != iconClass)
            {
                string oldCls = prev;
                queue.Enqueue(() =>
                {
                    if (invHud != null && invHud.IsValid && invHud.EntityHandle.Raw == hudRaw &&
                        player.IsValid && player.EntityHandle.Raw == playerRaw)
                    {
                        NativeAPI.SetHasClassForPlayer(hudHandle, playerHandle, panel, oldCls, false);
                        if (cache.AppliedIconClasses.TryGetValue(panel, out string? cur) && cur == oldCls)
                            cache.AppliedIconClasses.Remove(panel);
                    }
                });
            }
            if (!string.IsNullOrEmpty(iconClass))
            {
                if (!cache.AppliedIconClasses.TryGetValue(panel, out string? cur) || cur != iconClass)
                {
                    string newCls = iconClass;
                    queue.Enqueue(() =>
                    {
                        if (invHud != null && invHud.IsValid && invHud.EntityHandle.Raw == hudRaw &&
                            player.IsValid && player.EntityHandle.Raw == playerRaw)
                        {
                            NativeAPI.SetHasClassForPlayer(hudHandle, playerHandle, panel, newCls, true);
                            cache.AppliedIconClasses[panel] = newCls;
                        }
                    });
                }
                SetCls(panel, "HasIcon", true);
            }
            else
            {
                SetCls(panel, "HasIcon", false);
            }
        }

        // Block containers (Pockets 4x 1x1, Belt 4x2, Safe 2x2, Backpack 6x9)
        foreach (GridContainer cont in inv.AllContainers)
        {
            for (int i = 0; i < cont.MaxUiSlots; i++)
            {
                string pid = $"{cont.Prefix}_i_{i}";
                if (i < cont.Items.Count)
                {
                    GridItemInstance it = cont.Items[i];
                    int qCls = RarityStyle.ClampQualityClass(it.Spec.Quality);
                    for (int x = 0; x < cont.Cols; x++) SetCls(pid, "X" + x, it.X == x);
                    for (int y = 0; y < cont.Rows; y++) SetCls(pid, "Y" + y, it.Y == y);
                    for (int w = 1; w <= 4; w++) SetCls(pid, "W" + w, it.W == w);
                    for (int h = 1; h <= 4; h++) SetCls(pid, "H" + h, it.H == h);
                    SetCls(pid, "Rot", it.W != it.Spec.GridW && it.H != it.Spec.GridH);
                    SetQualityExclusive(pid, qCls);
                    SetIconCls(pid, it.Spec.IconClass);

                    SetText(pid + "_name", it.Spec.DisplayName);
                    SetText(pid + "_dim", $"{it.W}x{it.H}");
                    SetText(pid + "_tag", it.Spec.CategoryTag);
                    SetText(pid + "_val", RarityStyle.FormatCompactValue(it.Spec.Value));
                    SetText(pid + "_qty", "x" + it.Quantity);
                    SetCls(pid, "Sel", session.SelectedItemInstanceId == it.InstanceId);
                    SetCls(pid, "show", true);
                }
                else
                {
                    SetCls(pid, "show", false);
                    SetCls(pid, "Sel", false);
                    SetCls(pid, "Rot", false);
                    SetQualityExclusive(pid, 0);
                    SetIconCls(pid, null);
                }
            }
        }

        // Showcase Item Inspector (3 actions: ROTATE [R], SAFE / BAG, DROP ITEM)
        GridItemInstance? selItem = session.SelectedItemInstanceId.HasValue
            ? inv.FindByInstanceId(session.SelectedItemInstanceId.Value)
            : null;

        if (selItem != null)
        {
            int qCls = RarityStyle.ClampQualityClass(selItem.Spec.Quality);
            for (int q = 1; q <= 6; q++) SetCls("InvInspector", "Q" + q, qCls == q);
            SetIconCls("InvInspector", selItem.Spec.IconClass);
            SetText("sel_rarity", RarityStyle.TierLabel(selItem.Spec.Quality));
            SetText("sel_loc", "IN " + inv.GetContainer(selItem.Container).DisplayName);
            SetText("sel_name", selItem.Spec.DisplayName);
            SetText("sel_val", "$" + selItem.Spec.Value.ToString("N0"));
            SetText("sel_weight", $"{selItem.Spec.WeightKg:0.0} kg");
            SetText("sel_size", $"{selItem.W} x {selItem.H}");
            SetCls("act_rotate", "Dis", selItem.W == selItem.H);
            SetCls("act_safe", "Dis", false);
            SetCls("act_drop", "Dis", false);
        }
        else
        {
            for (int q = 1; q <= 6; q++) SetCls("InvInspector", "Q" + q, false);
            SetIconCls("InvInspector", null);
            SetText("sel_rarity", "READY");
            SetText("sel_loc", "NO SELECTION");
            SetText("sel_name", "SELECT AN ITEM");
            SetText("sel_val", "—");
            SetText("sel_weight", "—");
            SetText("sel_size", "—");
            SetCls("act_rotate", "Dis", true);
            SetCls("act_safe", "Dis", true);
            SetCls("act_drop", "Dis", true);
        }
        SetText("inv_status", session.StatusMessage);
    }

    private static string PrettyWeaponName(string designerName) => designerName.ToLowerInvariant() switch
    {
        "weapon_ak47" => "AK-47",
        "weapon_m4a1" => "M4A4",
        "weapon_m4a1_silencer" => "M4A1-S",
        "weapon_awp" => "AWP",
        "weapon_ssg08" => "SSG 08",
        "weapon_galilar" => "Galil AR",
        "weapon_famas" => "FAMAS",
        "weapon_aug" => "AUG",
        "weapon_sg556" => "SG 553",
        "weapon_g3sg1" => "G3SG1",
        "weapon_scar20" => "SCAR-20",
        "weapon_mp9" => "MP9",
        "weapon_mac10" => "MAC-10",
        "weapon_mp7" => "MP7",
        "weapon_mp5sd" => "MP5-SD",
        "weapon_ump45" => "UMP-45",
        "weapon_p90" => "P90",
        "weapon_bizon" => "PP-Bizon",
        "weapon_nova" => "Nova",
        "weapon_xm1014" => "XM1014",
        "weapon_mag7" => "MAG-7",
        "weapon_sawedoff" => "Sawed-Off",
        "weapon_m249" => "M249",
        "weapon_negev" => "Negev",
        "weapon_glock" => "Glock-18",
        "weapon_hkp2000" => "P2000",
        "weapon_usp_silencer" => "USP-S",
        "weapon_p250" => "P250",
        "weapon_fiveseven" => "Five-SeveN",
        "weapon_tec9" => "Tec-9",
        "weapon_cz75a" => "CZ75-Auto",
        "weapon_elite" => "Dual Berettas",
        "weapon_deagle" => "Desert Eagle",
        "weapon_revolver" => "R8 Revolver",
        var s when s.StartsWith("weapon_knife", StringComparison.Ordinal) || s == "weapon_bayonet" => "Tactical Knife",
        var other => other.Replace("weapon_", "", StringComparison.OrdinalIgnoreCase).ToUpperInvariant(),
    };

    private readonly List<CBeam> debugBeams = new();

    private void CmdDebugLine(CCSPlayerController? player, CommandInfo info)
    {
        if (info.ArgCount < 7)
        {
            info.ReplyToCommand("Usage: css_dbgline x1 y1 z1 x2 y2 z2 [r g b width]");
            return;
        }
        if (!float.TryParse(info.GetArg(1), NumberStyles.Float, CultureInfo.InvariantCulture, out float x1) ||
            !float.TryParse(info.GetArg(2), NumberStyles.Float, CultureInfo.InvariantCulture, out float y1) ||
            !float.TryParse(info.GetArg(3), NumberStyles.Float, CultureInfo.InvariantCulture, out float z1) ||
            !float.TryParse(info.GetArg(4), NumberStyles.Float, CultureInfo.InvariantCulture, out float x2) ||
            !float.TryParse(info.GetArg(5), NumberStyles.Float, CultureInfo.InvariantCulture, out float y2) ||
            !float.TryParse(info.GetArg(6), NumberStyles.Float, CultureInfo.InvariantCulture, out float z2))
        {
            info.ReplyToCommand("Invalid coordinates.");
            return;
        }
        int r = info.ArgCount >= 8 && int.TryParse(info.GetArg(7), out var rv) ? rv : 0;
        int g = info.ArgCount >= 9 && int.TryParse(info.GetArg(8), out var gv) ? gv : 255;
        int b = info.ArgCount >= 10 && int.TryParse(info.GetArg(9), out var bv) ? bv : 80;
        float w = info.ArgCount >= 11 && float.TryParse(info.GetArg(10), NumberStyles.Float, CultureInfo.InvariantCulture, out var wv) ? wv : 3.0f;

        var beam = Utilities.CreateEntityByName<CBeam>("beam");
        if (beam == null || !beam.IsValid)
        {
            info.ReplyToCommand("Failed to create beam.");
            return;
        }
        beam.Render = Color.FromArgb(255, Math.Clamp(r, 0, 255), Math.Clamp(g, 0, 255), Math.Clamp(b, 0, 255));
        beam.Width = w;
        beam.Teleport(new Vector(x1, y1, z1), new QAngle(0, 0, 0), new Vector(0, 0, 0));
        beam.EndPos.X = x2;
        beam.EndPos.Y = y2;
        beam.EndPos.Z = z2;
        beam.DispatchSpawn();
        debugBeams.Add(beam);
        info.ReplyToCommand($"[DbgLine] Spawned beam ({x1:F1},{y1:F1},{z1:F1}) -> ({x2:F1},{y2:F1},{z2:F1}) total={debugBeams.Count}");
    }

    private void CmdDebugClear(CCSPlayerController? player, CommandInfo info)
    {
        int removed = 0;
        foreach (var b in debugBeams)
        {
            try { if (b != null && b.IsValid) { b.Remove(); removed++; } } catch { }
        }
        debugBeams.Clear();
        info.ReplyToCommand($"[DbgLine] Cleared {removed} beams.");
    }

    private static readonly ConcurrentQueue<string> logQueue = new();
    private static int logDrainRunning;

    private static void Log(string msg)
    {
        // Strictly non-blocking async log queue (ZERO fsync / disk stalls on CS2 main thread!)
        logQueue.Enqueue(DateTime.UtcNow.ToString("O") + " " + msg + "\n");
        if (Interlocked.CompareExchange(ref logDrainRunning, 1, 0) == 0)
        {
            _ = Task.Run(DrainLogQueueAsync);
        }
    }

    private static void DrainLogQueueAsync()
    {
        try
        {
            const string logPath = "/debugtest/reports/itemspawner.jsonl";
            while (true)
            {
                StringBuilder sb = new();
                while (sb.Length < 16384 && logQueue.TryDequeue(out string? line))
                {
                    sb.Append(line);
                }
                if (sb.Length > 0)
                {
                    try { File.AppendAllText(logPath, sb.ToString(), Encoding.UTF8); } catch { }
                }
                if (logQueue.IsEmpty)
                {
                    Interlocked.Exchange(ref logDrainRunning, 0);
                    if (logQueue.IsEmpty || Interlocked.CompareExchange(ref logDrainRunning, 1, 0) != 0)
                        break;
                }
            }
        }
        catch
        {
            Interlocked.Exchange(ref logDrainRunning, 0);
        }
    }
}
