using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Text;
using CounterStrikeSharp.API;
using CounterStrikeSharp.API.Core;
using CounterStrikeSharp.API.Modules.Commands;
using CounterStrikeSharp.API.Modules.Cvars;
using CounterStrikeSharp.API.Modules.Entities.Constants;
using CounterStrikeSharp.API.Modules.Timers;
using CounterStrikeSharp.API.Modules.Utils;

public sealed class ItemSpawner : BasePlugin
{
    public override string ModuleName => "ItemSpawner";
    public override string ModuleVersion => "0.9.3-dualprimary-nobind-blockbag";
    public override string ModuleAuthor => "koboshchan";

    private const string CatalogDirectory = "/debugtest/itemspawner";
    // Stock compact flat-box CS2 model with real Source 2 VPhysics (sits flat on floors/tables, falls with gravity, never rolls away)
    private const string PhysicsAnchorModel = "weapons/models/c4/weapon_c4.vmdl";
    private const string InventoryHudResource = "panorama/layout/custom_game/raid_inventory.vxml_c";
    private const string InventoryRootId = "RaidInvRoot";
    private const int MaxWorldItems = 64;

    private static readonly string[] PrimaryWeaponIds =
    {
        "ak47", "m4a1", "m4a1_silencer", "galilar", "famas", "aug", "sg556",
        "awp", "ssg08", "g3sg1", "scar20",
        "mp9", "mac10", "mp7", "mp5sd", "ump45", "p90", "bizon",
        "nova", "xm1014", "mag7", "sawedoff", "m249", "negev",
    };

    private static readonly string[] PistolWeaponIds =
    {
        "glock", "hkp2000", "usp_silencer", "p250", "fiveseven",
        "tec9", "cz75a", "elite", "deagle", "revolver",
    };

    private sealed class WorldLootItem
    {
        public required int Id;
        public required ItemSelection Spec;
        public required CPhysicsPropMultiplayer Anchor;
        public required uint AnchorRaw;
        public required CDynamicProp Visual;
        public required uint VisualRaw;
        public bool Parented;
    }

    private sealed class InventoryUiSession
    {
        public required CCSPlayerController Player;
        public required ulong SteamId;
        public required uint PlayerRaw;
        public int? SelectedItemInstanceId;
        public string? SelectedWeaponSlot; // "pri1", "pri2", "pistol", "melee"
        public string StatusMessage = "Click any item to select, then click any empty cell to move.";
        public Dictionary<string, string> AppliedIconClasses = new(StringComparer.Ordinal);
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

    // Active center-HTML pickup prompt tracking per player slot
    private readonly Dictionary<int, (int LootId, float NextRefresh)> activePrompts = new();
    private float nextPromptScan;

    // Per-SteamID block-grid inventory
    private readonly Dictionary<ulong, PlayerBlockInventory> inventories = new();

    private sealed class StowedPrimaryWeapon
    {
        public required string DesignerName;
        public int Clip1;
        public int Reserve0;
    }

    private sealed class DualPrimaryState
    {
        public nint LastPawn;
        public uint LastPrimaryRaw;
        public string? LastPrimaryName;
        public int LastPrimaryClip;
        public int LastPrimaryReserve;
        public float LastManualDropAt = float.NegativeInfinity;
        public float LastSwapAt = float.NegativeInfinity;
        public float LastInspectTapAt = float.NegativeInfinity;
        public StowedPrimaryWeapon? Stowed;
    }

    // Per-slot bind-free Dual Primary state (survives CS2 updates, zero binary hooks, zero client binds)
    private readonly Dictionary<int, DualPrimaryState> dualPrimaryStates = new();

    // In-game DF Inventory Panorama HUD
    private CCSCustomHudLayout? invHud;
    private readonly Dictionary<int, InventoryUiSession> invSessions = new();

    public override void Load(bool hotReload)
    {
        LoadCatalogInputs();

        RegisterListener<Listeners.OnServerPrecacheResources>(OnPrecacheResources);
        RegisterListener<Listeners.OnMapStart>(_ =>
        {
            ResetWorldState();
            dualPrimaryStates.Clear();
        });
        RegisterListener<Listeners.OnMapEnd>(() =>
        {
            ResetWorldState();
            dualPrimaryStates.Clear();
            CloseAllInventoryUis(destroyHud: true);
            resourcesRegistered = false;
            registeredModels.Clear();
        });
        RegisterListener<Listeners.OnClientDisconnect>(slot =>
        {
            useTracker.Remove(slot);
            activePrompts.Remove(slot);
            dualPrimaryStates.Remove(slot);
            CloseInventoryForSlot(slot);
        });
        RegisterListener<Listeners.OnTick>(OnTick);
        RegisterListener<Listeners.CheckTransmit>(FilterInventoryHudTransmit);
        RegisterListener<Listeners.OnCustomHudClicked>(OnInventoryHudClicked);

        RegisterEventHandler<EventPlayerDeath>((ev, _) =>
        {
            CCSPlayerController? victim = ev.Userid;
            if (victim != null && victim.IsValid && dualPrimaryStates.TryGetValue(victim.Slot, out DualPrimaryState? st))
            {
                st.Stowed = null;
                st.LastPrimaryRaw = 0;
                st.LastPrimaryName = null;
            }
            return HookResult.Continue;
        });

        AddCommandListener("cancelselect", (player, _) =>
        {
            if (player != null && player.IsValid && invSessions.ContainsKey(player.Slot))
            {
                CloseInventoryUi(player);
                return HookResult.Handled;
            }
            return HookResult.Continue;
        });

        // Track intentional manual weapon drops (G) so we don't auto-stow a gun the player meant to drop
        AddCommandListener("drop", (player, _) =>
        {
            if (player != null && player.IsValid && !player.IsBot)
            {
                GetDualPrimaryState(player.Slot).LastManualDropAt = Server.CurrentTime;
            }
            return HookResult.Continue;
        });

        // Bind-free Dual Primary trigger #1: Double-tap [F] (+lookatweapon / lookatweapon within 0.45s)
        // Single tap [F] still inspects your weapon normally!
        HookResult HandleInspectSwap(CCSPlayerController? player, CommandInfo _)
        {
            if (player == null || !player.IsValid || player.IsBot || !player.PawnIsAlive)
                return HookResult.Continue;
            if (invSessions.ContainsKey(player.Slot))
                return HookResult.Continue;
            DualPrimaryState st = GetDualPrimaryState(player.Slot);
            float now = Server.CurrentTime;
            if (st.Stowed != null && (now - st.LastInspectTapAt) <= 0.45f && (now - st.LastInspectTapAt) >= 0.04f)
            {
                st.LastInspectTapAt = float.NegativeInfinity;
                TrySwapPrimaryWeapons(player, st);
                return HookResult.Handled;
            }
            st.LastInspectTapAt = now;
            return HookResult.Continue;
        }
        AddCommandListener("+lookatweapon", HandleInspectSwap);
        AddCommandListener("lookatweapon", HandleInspectSwap);

        // Bind-free Dual Primary trigger #2: Press [X] / [Z] / [C] (vanilla radio keys) when carrying 2 primaries
        HookResult HandleRadioSwap(CCSPlayerController? player, CommandInfo _)
        {
            if (player == null || !player.IsValid || player.IsBot || !player.PawnIsAlive)
                return HookResult.Continue;
            if (invSessions.ContainsKey(player.Slot))
                return HookResult.Continue;
            DualPrimaryState st = GetDualPrimaryState(player.Slot);
            if (st.Stowed == null)
                return HookResult.Continue;
            TrySwapPrimaryWeapons(player, st);
            return HookResult.Handled;
        }
        // Bind-free Dual Primary trigger #2: Press [C] (radio3 / +radialradio2) when carrying 2 primaries (Z reserved for DeltaOps Skill 1, X for Healthshot)
        foreach (string radioCmd in new[] { "radio3", "+radialradio2" })
        {
            AddCommandListener(radioCmd, HandleRadioSwap);
        }

        AddCommand("css_swap", "Swap between Primary 1 and Primary 2 (also double-tap F or press X)", (p, c) =>
        {
            if (p == null || !p.IsValid || p.IsBot) { c.ReplyToCommand("Human player required."); return; }
            if (!TrySwapPrimaryWeapons(p, GetDualPrimaryState(p.Slot)))
                p.PrintToChat("[Dual Primary] No second primary stowed yet — pick up or buy a second rifle!");
        });
        AddCommand("css_p", "Swap between Primary 1 and Primary 2", (p, c) =>
        {
            if (p == null || !p.IsValid || p.IsBot) { c.ReplyToCommand("Human player required."); return; }
            if (!TrySwapPrimaryWeapons(p, GetDualPrimaryState(p.Slot)))
                p.PrintToChat("[Dual Primary] No second primary stowed yet — pick up or buy a second rifle!");
        });

        AddCommand("css_item", "Spawn a DF item with physics: !item <ID or name> [--amount 1..8]", (p, c) => CmdSpawnItem(p, c, 1));
        AddCommand("css_itemone", "Spawn one DF item with physics", (p, c) => CmdSpawnItem(p, c, 1));
        AddCommand("css_itemfull", "Spawn 8 DF items with physics", (p, c) => CmdSpawnItem(p, c, 8));
        AddCommand("css_itemat", "Spawn a DF item at exact XYZ: !itemat <ID or name> <x> <y> <z>", CmdSpawnItemAt);
        AddCommand("css_itemclear", "Clear all spawned world loot items", CmdClearItems);
        AddCommand("css_iteminventory", "Print your current block backpack inventory in chat", CmdPrintInventory);
        AddCommand("css_itemprecache_status", "Show catalog and precache status", CmdPrecacheStatus);

        AddCommand("css_inv", "Open or close the Delta Force block backpack & loadout inventory", CmdToggleInventory);
        AddCommand("css_bag", "Open or close the Delta Force block backpack & loadout inventory", CmdToggleInventory);
        AddCommand("css_inventory", "Open or close the Delta Force block backpack & loadout inventory", CmdToggleInventory);
    }

    public override void Unload(bool hotReload)
    {
        ResetWorldState();
        CloseAllInventoryUis(destroyHud: true);
        resourcesRegistered = false;
        registeredModels.Clear();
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
                catalogStatus = "inputs valid (physics + prompts + blockbag ready)";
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
        manifest.AddResource(PhysicsAnchorModel);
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
            Log($"PRECACHE models={registeredModels.Count} anchor={PhysicsAnchorModel} map={Server.MapName}");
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
    // 1. REAL VPHYSICS ITEM SPAWNING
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
            // Recycle oldest world item so spawns never get stuck
            RemoveWorldItem(worldItems[0]);
        }

        CPhysicsPropMultiplayer? anchor = null;
        CDynamicProp? visual = null;
        try
        {
            anchor = Utilities.CreateEntityByName<CPhysicsPropMultiplayer>("prop_physics_multiplayer");
            if (anchor == null || !anchor.IsValid)
            {
                error = "Failed to create prop_physics_multiplayer anchor.";
                return false;
            }

            using (CEntityKeyValues kvAnchor = new())
            {
                kvAnchor.SetString("model", PhysicsAnchorModel);
                kvAnchor.SetInt("physicsmode", 1);
                kvAnchor.SetInt("spawnflags", 0);
                anchor.DispatchSpawn(kvAnchor);
            }

            // Collide with world/tables/floors with real VPhysics, without blocking players walking over it
            anchor.Collision.CollisionGroup = (byte)CollisionGroup.COLLISION_GROUP_DEBRIS;
            Utilities.SetStateChanged(anchor, "CCollisionProperty", "m_CollisionGroup");

            // Hide stock physics anchor so only the real DF item model is visible
            anchor.RenderMode = RenderMode_t.kRenderNone;
            Utilities.SetStateChanged(anchor, "CBaseModelEntity", "m_nRenderMode");
            anchor.Render = Color.FromArgb(0, 255, 255, 255);
            Utilities.SetStateChanged(anchor, "CBaseModelEntity", "m_clrRender");

            anchor.Teleport(origin, angles, velocity);

            visual = Utilities.CreateEntityByName<CDynamicProp>("prop_dynamic_override");
            if (visual == null || !visual.IsValid)
            {
                anchor.Remove();
                error = "Failed to create prop_dynamic_override visual.";
                return false;
            }

            using (CEntityKeyValues kvVis = new())
            {
                kvVis.SetString("model", item.Model);
                kvVis.SetInt("solid", 0);
                visual.DispatchSpawn(kvVis);
            }

            visual.AcceptInput("DisableCollision");
            visual.Teleport(origin, angles, new Vector(0, 0, 0));

            bool parented = false;
            try
            {
                visual.AcceptInput("SetParent", anchor, visual, "!activator");
                parented = true;
            }
            catch
            {
                parented = false;
            }

            WorldLootItem loot = new()
            {
                Id = nextWorldLootId++,
                Spec = item,
                Anchor = anchor,
                AnchorRaw = anchor.EntityHandle.Raw,
                Visual = visual,
                VisualRaw = visual.EntityHandle.Raw,
                Parented = parented,
            };
            worldItems.Add(loot);
            Log($"SPAWN id={item.Id} name={item.DisplayName} q={item.Quality} size={item.GridW}x{item.GridH} anchor={loot.AnchorRaw} visual={loot.VisualRaw} parented={parented} pos={origin}");
            return true;
        }
        catch (Exception ex)
        {
            if (visual != null && visual.IsValid) visual.Remove();
            if (anchor != null && anchor.IsValid) anchor.Remove();
            error = ex.Message;
            Log("SPAWN ERROR " + ex);
            return false;
        }
    }

    private void RemoveWorldItem(WorldLootItem loot)
    {
        worldItems.Remove(loot);
        try
        {
            if (loot.Visual.IsValid && loot.Visual.EntityHandle.Raw == loot.VisualRaw)
                loot.Visual.Remove();
        }
        catch { }
        try
        {
            if (loot.Anchor.IsValid && loot.Anchor.EntityHandle.Raw == loot.AnchorRaw)
                loot.Anchor.Remove();
        }
        catch { }
    }

    private void ResetWorldState()
    {
        foreach (WorldLootItem loot in worldItems.ToArray())
            RemoveWorldItem(loot);
        worldItems.Clear();
        useTracker.Clear();
        activePrompts.Clear();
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
                Vector vel = new(fx * 140f + rx * spread * 1.5f, fy * 140f + ry * spread * 1.5f, Math.Max(30f, fz * 110f + 55f));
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

    private void CmdPrecacheStatus(CCSPlayerController? player, CommandInfo cmd)
    {
        cmd.ReplyToCommand($"manifestObserved={resourcesRegistered} models={registeredModels.Count} catalog={catalog?.Items.Count ?? 0} worldItems={worldItems.Count} status={catalogStatus}");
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
    // 2. TICK: PHYSICS SYNC + COLORED "[E] TO PICK UP {ITEM}" PROMPT + PICKUP
    // -------------------------------------------------------------------------

    private void OnTick()
    {
        // Maintain visual proxies & prune destroyed anchors
        for (int i = worldItems.Count - 1; i >= 0; i--)
        {
            WorldLootItem loot = worldItems[i];
            if (!loot.Anchor.IsValid || loot.Anchor.EntityHandle.Raw != loot.AnchorRaw ||
                !loot.Visual.IsValid || loot.Visual.EntityHandle.Raw != loot.VisualRaw)
            {
                RemoveWorldItem(loot);
                continue;
            }
            if (!loot.Parented && loot.Anchor.AbsOrigin != null)
            {
                loot.Visual.Teleport(loot.Anchor.AbsOrigin, loot.Anchor.AbsRotation);
            }
        }

        float now = Server.CurrentTime;
        bool promptTick = now >= nextPromptScan;
        if (promptTick) nextPromptScan = now + 0.10f;

        foreach (CCSPlayerController player in Utilities.GetPlayers())
        {
            if (player == null || !player.IsValid || player.IsBot || player.IsHLTV) continue;
            CCSPlayerPawn? pawn = player.PlayerPawn.Value;
            if (!player.PawnIsAlive || pawn == null || !pawn.IsValid)
            {
                useTracker.Remove(player.Slot);
                ClearPrompt(player);
                continue;
            }

            // Observe dual primary rifle transitions (auto-stows replaced primary into Primary 2!)
            ObserveDualPrimaryTick(player, pawn, now);

            // Do not show world pickup prompts while Inventory UI is open
            if (invSessions.ContainsKey(player.Slot))
            {
                ClearPrompt(player);
                continue;
            }

            bool useDown = (player.Buttons & PlayerButtons.Use) != 0;
            useTracker.Observe(player.Slot, pawn.Handle, useDown, now);
            bool freshUse = useTracker.Fresh(player.Slot, pawn.Handle, useDown, now);

            if (!freshUse && !promptTick) continue;

            WorldLootItem? target = FindLookedAtLoot(pawn);
            if (target == null)
            {
                ClearPrompt(player);
                continue;
            }

            if (freshUse)
            {
                useTracker.Consume(player.Slot);
                HandlePickup(player, target);
            }
            else
            {
                if (!activePrompts.TryGetValue(player.Slot, out var cur) || cur.LootId != target.Id || now >= cur.NextRefresh)
                {
                    player.PrintToCenterHtml(RarityStyle.FormatPickupHtml(target.Spec), 2);
                    activePrompts[player.Slot] = (target.Id, now + 0.35f);
                }
            }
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
            if (!loot.Anchor.IsValid || loot.Anchor.AbsOrigin == null) continue;
            Vector pos = loot.Anchor.AbsOrigin;
            // Aim target slightly above anchor origin so floor-settled items are easy to aim at and not floor-occluded
            double tx = pos.X;
            double ty = pos.Y;
            double tz = pos.Z + 6.0;

            double dx = tx - eyePos.X;
            double dy = ty - eyePos.Y;
            double dz = tz - eyePos.Z;
            double dist = Math.Sqrt(dx * dx + dy * dy + dz * dz);
            if (dist > 130.0 || dist < 1.0) continue;

            double dot = (dx * fx + dy * fy + dz * fz) / dist;
            if (dot < 0.90) continue;

            // Line of sight check against solid geometry
            TraceResult tr = Trace.TraceEndShape(eyePos, new Vector((float)tx, (float)ty, (float)tz), pawn, new TraceOptions
            {
                InteractsWith = Contents.Solid | Contents.Window | Contents.PlayerClip,
            });
            CEntityInstance hit = tr.HitEntity();
            bool visible = !tr.IsAllSolid && (tr.Fraction >= 0.88f ||
                (hit.IsValid && (hit.Handle == loot.Anchor.Handle || hit.Handle == loot.Visual.Handle)));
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

    private void ClearPrompt(CCSPlayerController player)
    {
        if (activePrompts.Remove(player.Slot) && player.IsValid)
        {
            player.PrintToCenterHtml(" ", 1);
        }
    }

    private void HandlePickup(CCSPlayerController player, WorldLootItem loot)
    {
        PlayerBlockInventory inv = GetInventory(player);
        GridItemInstance? placed = inv.TryAutoAdd(loot.Spec);
        if (placed == null)
        {
            player.PrintToCenterHtml(
                $"<font color='#FF5450'><b>INVENTORY FULL</b></font><br><font color='#EAEBEB'>Needs {loot.Spec.GridW}x{loot.Spec.GridH} space — type !inv to manage backpack</font>",
                2);
            activePrompts[player.Slot] = (-1, Server.CurrentTime + 1.2f);
            return;
        }

        RemoveWorldItem(loot);
        ClearPrompt(player);

        string contName = inv.GetContainer(placed.Container).DisplayName;
        player.PrintToChat(
            $"Picked up {RarityStyle.FormatChatName(loot.Spec.DisplayName, loot.Spec.Quality)} " +
            $"({placed.W}x{placed.H}) -> {contName} [{placed.X},{placed.Y}]  (!inv to open)");
        Log($"PICKUP steam={player.SteamID} id={loot.Spec.Id} name={loot.Spec.DisplayName} cont={contName} pos={placed.X},{placed.Y}");
    }

    // -------------------------------------------------------------------------
    // 3. IN-GAME DELTA FORCE BLOCK BACKPACK & LOADOUT PANORAMA UI
    // -------------------------------------------------------------------------

    private void CmdToggleInventory(CCSPlayerController? player, CommandInfo cmd)
    {
        if (player == null || !player.IsValid || player.IsBot || player.IsHLTV)
        {
            cmd.ReplyToCommand("Human player required.");
            return;
        }
        if (invSessions.ContainsKey(player.Slot))
        {
            CloseInventoryUi(player);
            return;
        }
        OpenInventoryUi(player);
    }

    private CCSCustomHudLayout EnsureInventoryHud()
    {
        if (invHud != null && invHud.IsValid) return invHud;
        CCSCustomHudLayout hud = Utilities.CreateEntityByName<CCSCustomHudLayout>("custom_hud_layout")
            ?? throw new InvalidOperationException("Unable to create custom_hud_layout");
        hud.StrLayout = InventoryHudResource;
        hud.Observable = false;
        hud.DispatchSpawn();
        invHud = hud;
        return hud;
    }

    private void OpenInventoryUi(CCSPlayerController player)
    {
        try
        {
            ClearPrompt(player);
            CCSCustomHudLayout hud = EnsureInventoryHud();
            InventoryUiSession session = new()
            {
                Player = player,
                SteamId = player.SteamID,
                PlayerRaw = player.EntityHandle.Raw,
            };
            invSessions[player.Slot] = session;
            RenderInventoryUi(hud, player, session);
            NativeAPI.SetHasClassForPlayer(hud.Handle, player.Handle, InventoryRootId, "show", true);
            NativeAPI.SetInputCaptureEnabled(hud.Handle, player.Handle, true);
        }
        catch (Exception ex)
        {
            CloseInventoryUi(player);
            player.PrintToChat("Inventory UI failed to open (ensure build11 raid_inventory.vxml_c is packed): " + ex.Message);
            Log("INV OPEN ERROR " + ex);
        }
    }

    private void CloseInventoryUi(CCSPlayerController player)
    {
        invSessions.Remove(player.Slot);
        if (invHud != null && invHud.IsValid && player.IsValid)
        {
            try { NativeAPI.SetInputCaptureEnabled(invHud.Handle, player.Handle, false); } catch { }
            try { NativeAPI.SetHasClassForPlayer(invHud.Handle, player.Handle, InventoryRootId, "show", false); } catch { }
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
        }
    }

    private void FilterInventoryHudTransmit(CCheckTransmitInfoList viewers)
    {
        if (invHud == null || !invHud.IsValid) return;
        foreach (var (info, viewer) in viewers)
        {
            bool allowed = viewer != null && viewer.IsValid && !viewer.IsBot && !viewer.IsHLTV &&
                           invSessions.TryGetValue(viewer.Slot, out InventoryUiSession? s) &&
                           s.SteamId == viewer.SteamID && s.PlayerRaw == viewer.EntityHandle.Raw;
            if (!allowed)
            {
                info.TransmitEntities.Remove(invHud);
            }
        }
    }

    private void OnInventoryHudClicked(CCSPlayerController player, CCSCustomHudLayout layout, string id)
    {
        if (invHud == null || !invHud.IsValid || !layout.IsValid || layout.EntityHandle.Raw != invHud.EntityHandle.Raw)
            return;
        if (!player.IsValid || !invSessions.TryGetValue(player.Slot, out InventoryUiSession? session))
            return;

        if (id == "inv_close")
        {
            CloseInventoryUi(player);
            return;
        }

        PlayerBlockInventory inv = GetInventory(player);

        // 1. Weapon slot clicks
        if (id is "slot_pri1" or "slot_pri2" or "slot_pistol" or "slot_melee")
        {
            string slotKey = id.Substring(5);
            session.SelectedItemInstanceId = null;
            session.SelectedWeaponSlot = slotKey;
            session.StatusMessage = "Weapon slot selected. Click EQUIP / USE to draw or DROP to drop.";
            RenderInventoryUi(invHud, player, session);
            return;
        }

        // 2. Grid item clicks (pkt_i_0, rig_i_0, saf_i_0, bag_i_0)
        string[] parts = id.Split('_');
        if (parts.Length == 3 && parts[1] == "i" && int.TryParse(parts[2], out int idx))
        {
            GridContainer? cont = inv.GetByPrefix(parts[0]);
            if (cont != null && idx >= 0 && idx < cont.Items.Count)
            {
                GridItemInstance clicked = cont.Items[idx];
                session.SelectedWeaponSlot = null;
                session.SelectedItemInstanceId = clicked.InstanceId;
                session.StatusMessage = $"Selected {clicked.Spec.DisplayName} ({clicked.W}x{clicked.H}). Click any empty cell to move, or use an action.";
                RenderInventoryUi(invHud, player, session);
                return;
            }
        }

        // 3. Grid cell clicks (pkt_c_x_y, rig_c_x_y, saf_c_x_y, bag_c_x_y) -> move selected item!
        if (parts.Length == 4 && parts[1] == "c" &&
            int.TryParse(parts[2], out int cx) && int.TryParse(parts[3], out int cy))
        {
            GridContainer? dst = inv.GetByPrefix(parts[0]);
            if (dst != null && session.SelectedItemInstanceId.HasValue)
            {
                GridItemInstance? sel = inv.FindByInstanceId(session.SelectedItemInstanceId.Value);
                if (sel != null)
                {
                    inv.TryMove(sel, dst.Kind, cx, cy, out string msg);
                    session.StatusMessage = msg;
                    RenderInventoryUi(invHud, player, session);
                }
            }
            return;
        }

        // 4. Action buttons
        if (id == "act_sort")
        {
            inv.AutoPack(GridContainerKind.Backpack);
            session.StatusMessage = "Auto-packed Field Backpack.";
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
                    inv.TryToggleSafeBox(sel, out string msg);
                    session.StatusMessage = msg;
                }
                else if (id == "act_drop")
                {
                    DropInventoryItemToWorld(player, inv, sel, session);
                }
                else if (id == "act_equip")
                {
                    session.StatusMessage = $"{sel.Spec.DisplayName} is a raid loot item — extract with it to cash out {RarityStyle.FormatCompactValue(sel.Spec.Value)}.";
                }
                RenderInventoryUi(invHud, player, session);
                return;
            }
        }

        if (session.SelectedWeaponSlot != null)
        {
            HandleWeaponSlotAction(player, session.SelectedWeaponSlot, id, session);
            RenderInventoryUi(invHud, player, session);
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
        Vector vel = new(fx * 150f, fy * 150f, Math.Max(35f, fz * 110f + 50f));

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

    private DualPrimaryState GetDualPrimaryState(int slot)
    {
        if (!dualPrimaryStates.TryGetValue(slot, out DualPrimaryState? st))
        {
            st = dualPrimaryStates[slot] = new DualPrimaryState();
        }
        return st;
    }

    private static CCSWeaponBase? FindPrimaryWeapon(CCSPlayerPawn pawn)
    {
        if (pawn.WeaponServices == null) return null;
        foreach (CHandle<CBasePlayerWeapon> h in pawn.WeaponServices.MyWeapons)
        {
            if (!h.IsValid || h.Value == null || !h.Value.IsValid) continue;
            CCSWeaponBase w = h.Value.As<CCSWeaponBase>();
            if (w.VData?.GearSlot == gear_slot_t.GEAR_SLOT_RIFLE)
                return w;
        }
        return null;
    }

    private void ObserveDualPrimaryTick(CCSPlayerController player, CCSPlayerPawn pawn, float now)
    {
        DualPrimaryState st = GetDualPrimaryState(player.Slot);
        if (st.LastPawn != pawn.Handle)
        {
            st.LastPawn = pawn.Handle;
            st.LastPrimaryRaw = 0;
            st.LastPrimaryName = null;
            st.Stowed = null;
        }

        CCSWeaponBase? cur = FindPrimaryWeapon(pawn);
        uint curRaw = cur != null && cur.IsValid ? cur.EntityHandle.Raw : 0;

        // Detect CS2 auto-dropping old primary when picking up / buying a second primary!
        if (curRaw != 0 && st.LastPrimaryRaw != 0 && curRaw != st.LastPrimaryRaw &&
            st.Stowed == null &&
            (now - st.LastManualDropAt) > 0.35f &&
            (now - st.LastSwapAt) > 0.50f &&
            !string.IsNullOrEmpty(st.LastPrimaryName))
        {
            int oldIdx = (int)(st.LastPrimaryRaw & 0x3FFF);
            CCSWeaponBase? oldW = Utilities.GetEntityFromIndex<CCSWeaponBase>(oldIdx);
            bool oldUnowned = oldW != null && oldW.IsValid &&
                              oldW.EntityHandle.Raw == st.LastPrimaryRaw &&
                              (!oldW.OwnerEntity.IsValid || oldW.OwnerEntity.Raw != pawn.EntityHandle.Raw);
            if (oldUnowned && oldW != null)
            {
                int clip = oldW.Clip1;
                int res0 = oldW.ReserveAmmo[0];
                string oldName = oldW.DesignerName;
                oldW.Remove();
                st.Stowed = new StowedPrimaryWeapon
                {
                    DesignerName = oldName,
                    Clip1 = clip,
                    Reserve0 = res0,
                };
                string pNew = PrettyWeaponName(cur!.DesignerName);
                string pOld = PrettyWeaponName(oldName);
                player.PrintToCenterHtml(
                    $"<font color='#36E0A0'><b>DUAL PRIMARY READY</b></font><br>" +
                    $"<font color='#EAEBEB'>Active: <b>{pNew}</b>  •  Stowed: <b>{pOld}</b><br>" +
                    $"Double-tap <b>[F]</b> or press <b>[X]</b> to swap</font>", 3);
                player.PrintToChat($"[Dual Primary] Stowed {pOld} in Primary 2 — double-tap [F] or press [X] to swap (no bind needed!).");
                Log($"DUAL_STOW steam={player.SteamID} active={cur.DesignerName} stowed={oldName} clip={clip} res={res0}");
            }
        }

        if (cur != null && cur.IsValid)
        {
            st.LastPrimaryRaw = curRaw;
            st.LastPrimaryName = cur.DesignerName;
            st.LastPrimaryClip = cur.Clip1;
            st.LastPrimaryReserve = cur.ReserveAmmo[0];
        }
        else
        {
            st.LastPrimaryRaw = 0;
            st.LastPrimaryName = null;
        }
    }

    private bool TrySwapPrimaryWeapons(CCSPlayerController player, DualPrimaryState st)
    {
        CCSPlayerPawn? pawn = player.PlayerPawn.Value;
        if (!player.PawnIsAlive || pawn == null || !pawn.IsValid || st.Stowed == null)
            return false;

        float now = Server.CurrentTime;
        if ((now - st.LastSwapAt) < 0.20f)
            return true;

        StowedPrimaryWeapon incoming = st.Stowed;
        CCSWeaponBase? activePri = FindPrimaryWeapon(pawn);

        StowedPrimaryWeapon? outgoing = null;
        if (activePri != null && activePri.IsValid)
        {
            outgoing = new StowedPrimaryWeapon
            {
                DesignerName = activePri.DesignerName,
                Clip1 = activePri.Clip1,
                Reserve0 = activePri.ReserveAmmo[0],
            };
        }

        st.LastSwapAt = now;
        st.Stowed = outgoing;

        if (activePri != null && activePri.IsValid)
        {
            activePri.Remove();
        }

        nint givenPtr = player.GiveNamedItem(incoming.DesignerName);
        if (givenPtr != nint.Zero)
        {
            CCSWeaponBase newW = new(givenPtr);
            if (newW.IsValid)
            {
                if (incoming.Clip1 >= 0)
                {
                    newW.Clip1 = incoming.Clip1;
                    Utilities.SetStateChanged(newW, "CBasePlayerWeapon", "m_iClip1");
                }
                if (incoming.Reserve0 >= 0)
                {
                    newW.ReserveAmmo[0] = incoming.Reserve0;
                    Utilities.SetStateChanged(newW, "CBasePlayerWeapon", "m_pReserveAmmo");
                }
                st.LastPrimaryRaw = newW.EntityHandle.Raw;
                st.LastPrimaryName = newW.DesignerName;
            }
        }

        player.ExecuteClientCommand("use " + incoming.DesignerName);
        string inLabel = PrettyWeaponName(incoming.DesignerName);
        string outLabel = outgoing != null ? PrettyWeaponName(outgoing.DesignerName) : "Empty";
        player.PrintToCenterHtml(
            $"<font color='#36E0A0'><b>{inLabel}</b></font> <font color='#9FA8B3'>({incoming.Clip1}/{incoming.Reserve0})</font><br>" +
            $"<font color='#9FA8B3'>Stowed: {outLabel}  •  [F][F] or [X] to swap</font>", 2);
        Log($"DUAL_SWAP steam={player.SteamID} in={incoming.DesignerName} out={outgoing?.DesignerName ?? "none"}");
        return true;
    }

    private (CCSWeaponBase? Pri1, CCSWeaponBase? Pri2, CCSWeaponBase? Pistol, CCSWeaponBase? Melee, uint ActiveRaw) ReadPlayerWeapons(CCSPlayerController player)
    {
        CCSPlayerPawn? pawn = player.PlayerPawn.Value;
        if (pawn == null || !pawn.IsValid || pawn.WeaponServices == null)
            return (null, null, null, null, 0);

        uint activeRaw = pawn.WeaponServices.ActiveWeapon.Raw;
        List<CCSWeaponBase> primaries = new();
        CCSWeaponBase? pistol = null;
        CCSWeaponBase? melee = null;

        foreach (CHandle<CBasePlayerWeapon> h in pawn.WeaponServices.MyWeapons)
        {
            if (!h.IsValid || h.Value == null || !h.Value.IsValid) continue;
            CCSWeaponBase w = h.Value.As<CCSWeaponBase>();
            gear_slot_t? gs = w.VData?.GearSlot;
            if (gs == gear_slot_t.GEAR_SLOT_RIFLE) primaries.Add(w);
            else if (gs == gear_slot_t.GEAR_SLOT_PISTOL && pistol == null) pistol = w;
            else if (gs == gear_slot_t.GEAR_SLOT_KNIFE && melee == null) melee = w;
        }

        return (
            primaries.Count > 0 ? primaries[0] : null,
            primaries.Count > 1 ? primaries[1] : null,
            pistol,
            melee,
            activeRaw);
    }

    private void HandleWeaponSlotAction(CCSPlayerController player, string slotKey, string actionId, InventoryUiSession session)
    {
        var (pri1, pri2, pistol, melee, _) = ReadPlayerWeapons(player);
        DualPrimaryState dpState = GetDualPrimaryState(player.Slot);
        if (slotKey == "pri2" && pri2 == null && dpState.Stowed != null)
        {
            if (actionId == "act_equip")
            {
                string nm = PrettyWeaponName(dpState.Stowed.DesignerName);
                TrySwapPrimaryWeapons(player, dpState);
                session.StatusMessage = $"Swapped to {nm} (Primary 2 -> Active).";
            }
            else if (actionId == "act_drop")
            {
                string nm = PrettyWeaponName(dpState.Stowed.DesignerName);
                dpState.Stowed = null;
                session.StatusMessage = $"Dropped stowed {nm}.";
            }
            return;
        }
        CCSWeaponBase? w = slotKey switch
        {
            "pri1" => pri1,
            "pri2" => pri2,
            "pistol" => pistol,
            "melee" => melee,
            _ => null,
        };
        if (w == null || !w.IsValid)
        {
            session.StatusMessage = "Selected weapon slot is empty.";
            return;
        }

        if (actionId == "act_equip")
        {
            player.ExecuteClientCommand("use " + w.DesignerName);
            session.StatusMessage = $"Switched to {PrettyWeaponName(w.DesignerName)}.";
        }
        else if (actionId == "act_drop")
        {
            if (slotKey == "melee")
            {
                session.StatusMessage = "Melee weapon cannot be dropped.";
                return;
            }
            CCSPlayer_ItemServices? itemSvc = player.PlayerPawn.Value?.ItemServices?.As<CCSPlayer_ItemServices>();
            if (itemSvc != null)
            {
                dpState.LastManualDropAt = Server.CurrentTime;
                itemSvc.DropActivePlayerWeapon(w);
                session.StatusMessage = $"Dropped {PrettyWeaponName(w.DesignerName)}.";
            }
        }
    }

    private void RenderInventoryUi(CCSCustomHudLayout hud, CCSPlayerController player, InventoryUiSession session)
    {
        PlayerBlockInventory inv = GetInventory(player);
        CCSPlayerPawn? pawn = player.PlayerPawn.Value;

        void SetText(string k, string v) =>
            NativeAPI.SetDialogVariableStringForPlayer(hud.Handle, player.Handle, InventoryRootId, k, v);
        void SetCls(string panel, string cls, bool val) =>
            NativeAPI.SetHasClassForPlayer(hud.Handle, player.Handle, panel, cls, val);

        // Header telemetry
        SetText("inv_value", inv.TotalValue.ToString("N0"));
        SetText("inv_weight", $"{inv.TotalWeight:0.0} / 45.0 kg");
        SetText("inv_slots", $"{inv.UsedCells} / {inv.TotalCells}");
        SetText("pkt_usage", $"{inv.Pockets.UsedCells} / {inv.Pockets.TotalCells} CELLS");
        SetText("rig_usage", $"{inv.ChestRig.UsedCells} / {inv.ChestRig.TotalCells} CELLS");
        SetText("saf_usage", $"{inv.SafeBox.UsedCells} / {inv.SafeBox.TotalCells} CELLS");
        SetText("saf_value", inv.SafeBox.TotalValue.ToString("N0"));
        SetText("bag_usage", $"{inv.Backpack.UsedCells} / {inv.Backpack.TotalCells} CELLS");

        // Armor / Helmet strip
        int armor = pawn != null && pawn.IsValid ? pawn.ArmorValue : 0;
        bool hasHelmet = pawn?.ItemServices?.As<CCSPlayer_ItemServices>()?.HasHelmet ?? false;
        SetText("eq_helmet_val", hasHelmet ? "HELMET  •  ACTIVE" : "NONE");
        SetText("eq_armor_val", armor > 0 ? $"KEVLAR  •  {armor}%" : "NONE");
        SetCls("eq_helmet", "Active", hasHelmet);
        SetCls("eq_armor", "Active", armor > 0);
        SetCls("eq_rig", "Active", true);
        SetCls("eq_bag", "Active", true);

        // Weapons (2 Primaries, 1 Pistol, 1 Melee — includes bind-free stowed Primary 2!)
        var (pri1, pri2, pistol, melee, activeRaw) = ReadPlayerWeapons(player);
        StowedPrimaryWeapon? stowedPri2 = pri2 == null ? GetDualPrimaryState(player.Slot).Stowed : null;
        RenderWeaponCard("slot_pri1", "pri1", pri1, PrimaryWeaponIds, activeRaw, session.SelectedWeaponSlot == "pri1", SetText, SetCls);
        if (stowedPri2 != null)
            RenderStowedWeaponCard("slot_pri2", "pri2", stowedPri2, PrimaryWeaponIds, session.SelectedWeaponSlot == "pri2", SetText, SetCls);
        else
            RenderWeaponCard("slot_pri2", "pri2", pri2, PrimaryWeaponIds, activeRaw, session.SelectedWeaponSlot == "pri2", SetText, SetCls);
        RenderWeaponCard("slot_pistol", "pistol", pistol, PistolWeaponIds, activeRaw, session.SelectedWeaponSlot == "pistol", SetText, SetCls);

        bool meleeActive = melee != null && melee.EntityHandle.Raw == activeRaw;
        SetText("melee_name", melee != null ? PrettyWeaponName(melee.DesignerName) : "Combat Knife");
        SetText("melee_state", meleeActive ? "EQUIPPED" : "READY");
        SetCls("slot_melee", "Active", meleeActive);
        SetCls("slot_melee", "Sel", session.SelectedWeaponSlot == "melee");
        SetCls("slot_melee", "W_knife", true);

        void SetIconCls(string panel, string? iconClass)
        {
            if (session.AppliedIconClasses.TryGetValue(panel, out string? prev) && prev != iconClass)
            {
                SetCls(panel, prev, false);
                session.AppliedIconClasses.Remove(panel);
            }
            if (!string.IsNullOrEmpty(iconClass))
            {
                SetCls(panel, iconClass, true);
                SetCls(panel, "HasIcon", true);
                session.AppliedIconClasses[panel] = iconClass;
            }
            else
            {
                SetCls(panel, "HasIcon", false);
            }
        }

        // Block containers
        foreach (GridContainer cont in inv.AllContainers)
        {
            for (int i = 0; i < cont.MaxUiSlots; i++)
            {
                string pid = $"{cont.Prefix}_i_{i}";
                if (i < cont.Items.Count)
                {
                    GridItemInstance it = cont.Items[i];
                    int qCls = RarityStyle.ClampQualityClass(it.Spec.Quality);
                    SetCls(pid, "show", true);
                    SetCls(pid, "Sel", session.SelectedItemInstanceId == it.InstanceId);
                    SetCls(pid, "Rot", it.W != it.Spec.GridW && it.H != it.Spec.GridH);
                    SetIconCls(pid, it.Spec.IconClass);
                    for (int x = 0; x < 5; x++) SetCls(pid, "X" + x, it.X == x);
                    for (int y = 0; y < 6; y++) SetCls(pid, "Y" + y, it.Y == y);
                    for (int w = 1; w <= 4; w++) SetCls(pid, "W" + w, it.W == w);
                    for (int h = 1; h <= 4; h++) SetCls(pid, "H" + h, it.H == h);
                    for (int q = 1; q <= 6; q++) SetCls(pid, "Q" + q, qCls == q);

                    SetText(pid + "_name", it.Spec.DisplayName);
                    SetText(pid + "_dim", $"{it.W}x{it.H}");
                    SetText(pid + "_tag", it.Spec.CategoryTag);
                    SetText(pid + "_val", RarityStyle.FormatCompactValue(it.Spec.Value));
                    SetText(pid + "_qty", "x" + it.Quantity);
                }
                else
                {
                    SetCls(pid, "show", false);
                    SetCls(pid, "Sel", false);
                    SetCls(pid, "Rot", false);
                    SetIconCls(pid, null);
                }
            }
        }

        // Inspector
        GridItemInstance? selItem = session.SelectedItemInstanceId.HasValue
            ? inv.FindByInstanceId(session.SelectedItemInstanceId.Value)
            : null;

        if (selItem != null)
        {
            int qCls = RarityStyle.ClampQualityClass(selItem.Spec.Quality);
            for (int q = 1; q <= 6; q++) SetCls("InvInspector", "Q" + q, qCls == q);
            SetIconCls("InvInspector", selItem.Spec.IconClass);
            SetText("sel_rarity", $"{RarityStyle.TierLabel(selItem.Spec.Quality)}  (TIER {selItem.Spec.Quality})");
            SetText("sel_name", selItem.Spec.DisplayName);
            SetText("sel_meta", $"{selItem.W}x{selItem.H} BLOCK  •  {inv.GetContainer(selItem.Container).DisplayName}  •  ${selItem.Spec.Value:N0}  •  {selItem.Spec.WeightKg:0.0} kg");
            SetCls("act_rotate", "Dis", selItem.W == selItem.H);
            SetCls("act_safe", "Dis", false);
            SetCls("act_equip", "Dis", true);
            SetCls("act_drop", "Dis", false);
        }
        else if (session.SelectedWeaponSlot != null)
        {
            for (int q = 1; q <= 6; q++) SetCls("InvInspector", "Q" + q, q == 2);
            SetIconCls("InvInspector", null);
            if (session.SelectedWeaponSlot == "pri2" && pri2 == null && stowedPri2 != null)
            {
                SetText("sel_rarity", "PRIMARY 2 (STOWED)");
                SetText("sel_name", PrettyWeaponName(stowedPri2.DesignerName));
                SetText("sel_meta", $"AMMO {stowedPri2.Clip1} / {stowedPri2.Reserve0}  •  Double-tap [F] or press [X] to swap");
                SetCls("act_rotate", "Dis", true);
                SetCls("act_safe", "Dis", true);
                SetCls("act_equip", "Dis", false);
                SetCls("act_drop", "Dis", false);
            }
            else
            {
                CCSWeaponBase? w = session.SelectedWeaponSlot switch
                {
                    "pri1" => pri1,
                    "pri2" => pri2,
                    "pistol" => pistol,
                    "melee" => melee,
                    _ => null,
                };
                SetText("sel_rarity", "WEAPON SLOT");
                SetText("sel_name", w != null ? PrettyWeaponName(w.DesignerName) : "EMPTY SLOT");
                SetText("sel_meta", w != null ? $"AMMO {w.Clip1} / {w.ReserveAmmo[0]}  •  {w.DesignerName}" : "No weapon equipped in this slot");
                SetCls("act_rotate", "Dis", true);
                SetCls("act_safe", "Dis", true);
                SetCls("act_equip", "Dis", w == null);
                SetCls("act_drop", "Dis", w == null || session.SelectedWeaponSlot == "melee");
            }
        }
        else
        {
            for (int q = 1; q <= 6; q++) SetCls("InvInspector", "Q" + q, false);
            SetIconCls("InvInspector", null);
            SetText("sel_rarity", "READY");
            SetText("sel_name", "SELECT AN ITEM OR WEAPON");
            SetText("sel_meta", $"{inv.UsedCells}/{inv.TotalCells} CELLS USED  •  ${inv.TotalValue:N0} TOTAL LOOT VALUE");
            SetCls("act_rotate", "Dis", true);
            SetCls("act_safe", "Dis", true);
            SetCls("act_equip", "Dis", true);
            SetCls("act_drop", "Dis", true);
        }
        SetText("inv_status", session.StatusMessage);
    }

    private static void RenderWeaponCard(
        string panelId,
        string varPrefix,
        CCSWeaponBase? weapon,
        string[] candidateIds,
        uint activeRaw,
        bool selected,
        Action<string, string> setText,
        Action<string, string, bool> setCls)
    {
        bool empty = weapon == null || !weapon.IsValid;
        bool active = !empty && weapon!.EntityHandle.Raw == activeRaw;
        string shortId = empty ? "" : weapon!.DesignerName.Replace("weapon_", "", StringComparison.OrdinalIgnoreCase);

        setCls(panelId, "Empty", empty);
        setCls(panelId, "Active", active);
        setCls(panelId, "Sel", selected);

        foreach (string cid in candidateIds)
            setCls(panelId, "W_" + cid, !empty && string.Equals(cid, shortId, StringComparison.OrdinalIgnoreCase));

        setText(varPrefix + "_name", empty ? "—" : PrettyWeaponName(weapon!.DesignerName));
        setText(varPrefix + "_ammo", empty ? "—" : $"{weapon!.Clip1} / {weapon.ReserveAmmo[0]}");
        setText(varPrefix + "_state", empty ? "EMPTY" : (active ? "EQUIPPED" : "STOWED"));
    }

    private static void RenderStowedWeaponCard(
        string panelId,
        string varPrefix,
        StowedPrimaryWeapon stowed,
        string[] candidateIds,
        bool selected,
        Action<string, string> setText,
        Action<string, string, bool> setCls)
    {
        string shortId = stowed.DesignerName.Replace("weapon_", "", StringComparison.OrdinalIgnoreCase);
        setCls(panelId, "Empty", false);
        setCls(panelId, "Active", false);
        setCls(panelId, "Sel", selected);
        foreach (string cid in candidateIds)
            setCls(panelId, "W_" + cid, string.Equals(cid, shortId, StringComparison.OrdinalIgnoreCase));
        setText(varPrefix + "_name", PrettyWeaponName(stowed.DesignerName));
        setText(varPrefix + "_ammo", $"{stowed.Clip1} / {stowed.Reserve0}");
        setText(varPrefix + "_state", "STOWED ([F][F] / [X])");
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

    private static void Log(string msg)
    {
        try
        {
            string logDir = "/debugtest/reports";
            if (!Directory.Exists(logDir)) return;
            using FileStream fs = new(Path.Combine(logDir, "itemspawner.jsonl"), FileMode.Append, FileAccess.Write, FileShare.ReadWrite, 4096, FileOptions.WriteThrough);
            fs.Write(Encoding.UTF8.GetBytes(DateTime.UtcNow.ToString("O") + " " + msg + "\n"));
            fs.Flush(true);
        }
        catch { }
    }
}
