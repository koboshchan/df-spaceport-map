using System;
using System.Collections.Generic;
using System.Linq;
using CounterStrikeSharp.API;
using CounterStrikeSharp.API.Core;
using CounterStrikeSharp.API.Modules.Commands;
using CounterStrikeSharp.API.Modules.Entities.Constants;
using CounterStrikeSharp.API.Modules.Memory;
using CounterStrikeSharp.API.Modules.Utils;

public sealed partial class ItemSpawner
{
    private sealed record ArmoryItemDef(
        string Id,
        string Name,
        string DesignerName,
        string Category, // "primary", "pistol", "armor"
        int Price,
        int MagSize,
        int MagPrice);

    private static readonly ArmoryItemDef[] ArmoryCatalog =
    {
        // Rifles & Snipers — Official DF base gun price (100:1 × 5), Mag = mag_size × avg(Purple,Gold)/100 (Red Q6 for AWP/G3SG1/SCAR-20)
        new("galilar", "Galil AR", "weapon_galilar", "primary", 1530, 35, 318),
        new("famas", "FAMAS", "weapon_famas", "primary", 1555, 25, 228),
        new("ak47", "AK-47", "weapon_ak47", "primary", 3005, 30, 300),
        new("m4a1", "M4A4", "weapon_m4a1", "primary", 3095, 30, 273),
        new("m4a1_silencer", "M4A1-S", "weapon_m4a1_silencer", "primary", 3095, 20, 182),
        new("sg556", "SG 553", "weapon_sg556", "primary", 1560, 30, 273),
        new("aug", "AUG", "weapon_aug", "primary", 3055, 30, 273),
        new("ssg08", "SSG 08", "weapon_ssg08", "primary", 3000, 10, 137),
        new("awp", "AWP", "weapon_awp", "primary", 7420, 5, 1777),
        new("g3sg1", "G3SG1", "weapon_g3sg1", "primary", 2700, 20, 1395),
        new("scar20", "SCAR-20", "weapon_scar20", "primary", 5205, 20, 1395),
        // SMGs, Shotguns & Heavy
        new("mac10", "MAC-10", "weapon_mac10", "primary", 500, 30, 309),
        new("mp9", "MP9", "weapon_mp9", "primary", 1520, 30, 275),
        new("mp7", "MP7", "weapon_mp7", "primary", 5215, 30, 248),
        new("mp5sd", "MP5-SD", "weapon_mp5sd", "primary", 1535, 30, 275),
        new("ump45", "UMP-45", "weapon_ump45", "primary", 1525, 25, 257),
        new("p90", "P90", "weapon_p90", "primary", 3050, 50, 458),
        new("bizon", "PP-Bizon", "weapon_bizon", "primary", 505, 64, 586),
        new("nova", "Nova", "weapon_nova", "primary", 200, 8, 64),
        new("xm1014", "XM1014", "weapon_xm1014", "primary", 1065, 7, 56),
        new("mag7", "MAG-7", "weapon_mag7", "primary", 1275, 5, 40),
        new("sawedoff", "Sawed-Off", "weapon_sawedoff", "primary", 1275, 7, 56),
        new("negev", "Negev", "weapon_negev", "primary", 5340, 150, 1365),
        new("m249", "M249", "weapon_m249", "primary", 3045, 100, 910),
        // Pistols
        new("glock", "Glock-18", "weapon_glock", "pistol", 670, 20, 183),
        new("usp_silencer", "USP-S", "weapon_usp_silencer", "pistol", 200, 12, 110),
        new("hkp2000", "P2000", "weapon_hkp2000", "pistol", 200, 13, 119),
        new("p250", "P250", "weapon_p250", "pistol", 200, 13, 119),
        new("fiveseven", "Five-SeveN", "weapon_fiveseven", "pistol", 545, 20, 183),
        new("tec9", "Tec-9", "weapon_tec9", "pistol", 545, 18, 165),
        new("cz75a", "CZ75-Auto", "weapon_cz75a", "pistol", 545, 12, 110),
        new("deagle", "Desert Eagle", "weapon_deagle", "pistol", 610, 7, 83),
        new("elite", "Dual Berettas", "weapon_elite", "pistol", 610, 30, 275),
        new("revolver", "R8 Revolver", "weapon_revolver", "pistol", 485, 8, 69),
        // CS2 Armor (Official DF Q4 Vest + D6 Helmet at 100:1)
        new("kevlar", "Kevlar Vest", "item_kevlar", "armor", 545, 0, 0),
        new("armor_helmet", "Kevlar + Helmet", "item_assaultsuit", "armor", 920, 0, 0),
    };

    private static readonly Dictionary<string, ArmoryItemDef> ArmoryById =
        ArmoryCatalog.ToDictionary(x => x.Id, StringComparer.OrdinalIgnoreCase);

    private static readonly HashSet<string> QuickSidearmIds = new(StringComparer.OrdinalIgnoreCase)
    {
        "glock", "usp_silencer", "hkp2000", "p250", "fiveseven", "tec9",
    };

    private const int MediShotUnitPrice = 180;
    private const int DefaultSsgStartBalance = 16000;
    private const int ArmoryMaxBuyMags = 8;
    private const int PhysicalMaxReserveMags = 9;

    private sealed class ArmoryCart
    {
        public string ActiveTab = "TabRif"; // TabRif, TabMid, TabPis
        public string? Primary1;
        public string? Primary2;
        public string? Sidearm;
        public string? Armor; // "kevlar" or "armor_helmet"
        public int Pri1Mags = 2;
        public int Pri2Mags = 2;
        public int SidearmMags = 2;
        public int MediShots = 2;
        public string Message = "Select weapons, CS2 armor, spare mags & MediShots.";

        public ArmoryCart Clone() => new()
        {
            ActiveTab = ActiveTab,
            Primary1 = Primary1,
            Primary2 = Primary2,
            Sidearm = Sidearm,
            Armor = Armor,
            Pri1Mags = Pri1Mags,
            Pri2Mags = Pri2Mags,
            SidearmMags = SidearmMags,
            MediShots = MediShots,
            Message = "Loaded previous loadout.",
        };

        public int WeaponCost()
        {
            int c = 0;
            if (Primary1 != null && ArmoryById.TryGetValue(Primary1, out var p1)) c += p1.Price;
            if (Primary2 != null && ArmoryById.TryGetValue(Primary2, out var p2)) c += p2.Price;
            if (Sidearm != null && ArmoryById.TryGetValue(Sidearm, out var ps)) c += ps.Price;
            if (Armor != null && ArmoryById.TryGetValue(Armor, out var ar)) c += ar.Price;
            return c;
        }

        public int SupplyCost()
        {
            int c = MediShots * MediShotUnitPrice;
            if (Primary1 != null && ArmoryById.TryGetValue(Primary1, out var p1)) c += Pri1Mags * p1.MagPrice;
            if (Primary2 != null && ArmoryById.TryGetValue(Primary2, out var p2)) c += Pri2Mags * p2.MagPrice;
            if (Sidearm != null && ArmoryById.TryGetValue(Sidearm, out var ps)) c += SidearmMags * ps.MagPrice;
            return c;
        }

        public int TotalCost() => WeaponCost() + SupplyCost();

        public int StagedSlotCount() =>
            (Primary1 != null ? 1 : 0) +
            (Primary2 != null ? 1 : 0) +
            (Sidearm != null ? 1 : 0) +
            (Armor != null ? 1 : 0);
    }

    private sealed class ArmoryUiSession
    {
        public required CCSPlayerController Player;
        public required ulong SteamId;
        public required uint PlayerRaw;
        public required ArmoryCart Cart;
    }

    private readonly Dictionary<ulong, ArmoryCart> lastConfirmedCarts = new();
    private readonly Dictionary<ulong, ArmoryCart> stagedDeployCarts = new();

    private CCSCustomHudLayout? shopHud;
    private readonly Dictionary<int, ArmoryUiSession> shopSessions = new();
    private readonly Dictionary<int, HudDiffCache> shopCaches = new();
    private readonly Dictionary<int, Queue<Action>> shopRenderQueues = new();

    // MediShot Pocket/Belt <-> CS2 [X] weapon_healthshot sync tracker
    private readonly Dictionary<int, int> lastSyncedHealthshotCount = new();

    // -------------------------------------------------------------------------
    // MEDISHOT POCKETS / TACTICAL BELT <-> CS2 NATIVE [X] KEY SYNC
    // -------------------------------------------------------------------------

    private void CmdGiveMediShot(CCSPlayerController? player, CommandInfo cmd)
    {
        if (player == null || !player.IsValid || player.IsBot || player.IsHLTV)
        {
            cmd.ReplyToCommand("Human player required.");
            return;
        }
        PlayerBlockInventory inv = GetInventory(player);
        GridItemInstance? added = inv.TryAddMediShot(out GridContainerKind placedIn);
        if (added == null)
        {
            player.PrintToChat("[Inventory Full] No 1x1 space for MediShot.");
            return;
        }
        SyncPlayerMediShots(player);
        bool usable = placedIn is GridContainerKind.Pockets or GridContainerKind.ChestRig;
        player.PrintToChat(usable
            ? $"Added MediShot -> {inv.GetContainer(placedIn).DisplayName} (Ready on [X]: {inv.CountQuickUseMediShots()})."
            : "Added MediShot -> Field Backpack (move to Pockets or Tactical Belt to use with [X]).");
    }

    private static int ReadNativeHealthshotCount(CCSPlayerController player)
    {
        CCSPlayerPawn? pawn = player.PlayerPawn.Value;
        CPlayer_WeaponServices? ws = pawn?.WeaponServices;
        if (pawn == null || !pawn.IsValid || ws == null) return 0;

        CCSWeaponBase? hsWeapon = null;
        foreach (CHandle<CBasePlayerWeapon> h in ws.MyWeapons)
        {
            if (!h.IsValid || h.Value == null || !h.Value.IsValid) continue;
            if (string.Equals(h.Value.DesignerName, "weapon_healthshot", StringComparison.OrdinalIgnoreCase))
            {
                hsWeapon = h.Value.As<CCSWeaponBase>();
                break;
            }
        }
        if (hsWeapon == null) return 0;

        int ammoType = (int)(hsWeapon.VData?.PrimaryAmmoType ?? 20);
        int byAmmo = (ammoType >= 0 && ammoType < ws.Ammo.Length) ? ws.Ammo[ammoType] : 0;
        return Math.Max(1, byAmmo);
    }

    private void SyncPlayerMediShots(CCSPlayerController player)
    {
        if (!player.IsValid || !player.PawnIsAlive || player.IsBot || player.IsHLTV) return;
        CCSPlayerPawn? pawn = player.PlayerPawn.Value;
        CPlayer_WeaponServices? ws = pawn?.WeaponServices;
        if (pawn == null || !pawn.IsValid || ws == null) return;

        PlayerBlockInventory inv = GetInventory(player);
        int desired = Math.Clamp(inv.CountQuickUseMediShots(), 0, 12);
        int current = ReadNativeHealthshotCount(player);

        if (current != desired)
        {
            // Adjust or remove existing weapon_healthshot WITHOUT leaving stale handles in MyWeapons
            if (desired > 0 && current > desired)
            {
                foreach (CHandle<CBasePlayerWeapon> h in ws.MyWeapons)
                {
                    if (!h.IsValid || h.Value == null || !h.Value.IsValid) continue;
                    if (string.Equals(h.Value.DesignerName, "weapon_healthshot", StringComparison.OrdinalIgnoreCase))
                    {
                        CCSWeaponBase hs = h.Value.As<CCSWeaponBase>();
                        int ammoType = (int)(hs.VData?.PrimaryAmmoType ?? 20);
                        if (ammoType >= 0 && ammoType < ws.Ammo.Length)
                        {
                            ws.Ammo[ammoType] = (ushort)desired;
                            Utilities.SetStateChanged(pawn, "CBasePlayerPawn", "m_pWeaponServices");
                            current = desired;
                        }
                        break;
                    }
                }
            }
            else if (desired == 0 && current > 0)
            {
                CCSPlayer_ItemServices? itemSvc = pawn.ItemServices?.As<CCSPlayer_ItemServices>();
                foreach (CHandle<CBasePlayerWeapon> h in ws.MyWeapons.ToArray())
                {
                    if (!h.IsValid || h.Value == null || !h.Value.IsValid) continue;
                    if (string.Equals(h.Value.DesignerName, "weapon_healthshot", StringComparison.OrdinalIgnoreCase))
                    {
                        try
                        {
                            // Detach cleanly from MyWeapons first so no stale weapon handle remains!
                            itemSvc?.DropActivePlayerWeapon(h.Value);
                            if (h.Value.IsValid) h.Value.Remove();
                        }
                        catch { }
                    }
                }
                current = 0;
            }

            int toGive = desired - current;
            for (int i = 0; i < toGive; i++)
            {
                try { player.GiveNamedItem("weapon_healthshot"); } catch { }
            }
        }

        lastSyncedHealthshotCount[player.Slot] = desired;
    }

    private void PollAllPlayerMediShotUsage()
    {
        foreach (CCSPlayerController player in Utilities.GetPlayers())
        {
            if (player == null || !player.IsValid || player.IsBot || player.IsHLTV || !player.PawnIsAlive)
                continue;

            int liveCount = ReadNativeHealthshotCount(player);
            if (!lastSyncedHealthshotCount.TryGetValue(player.Slot, out int prev))
            {
                lastSyncedHealthshotCount[player.Slot] = liveCount;
                continue;
            }

            if (liveCount < prev)
            {
                int used = prev - liveCount;
                PlayerBlockInventory inv = GetInventory(player);
                int consumed = 0;
                for (int i = 0; i < used; i++)
                {
                    if (inv.TryConsumeQuickUseMediShot()) consumed++;
                }
                lastSyncedHealthshotCount[player.Slot] = inv.CountQuickUseMediShots();
                if (consumed > 0)
                {
                    Log($"MEDISHOT_USED steam={player.SteamID} consumed={consumed} remQuick={inv.CountQuickUseMediShots()}");
                    if (invHud != null && invHud.IsValid && invSessions.TryGetValue(player.Slot, out InventoryUiSession? s))
                    {
                        RenderInventoryUi(invHud, player, s);
                    }
                }
            }
            else if (liveCount > prev)
            {
                // Enforce Pocket/Belt authority if player picked up a world CS2 healthshot
                SyncPlayerMediShots(player);
            }
        }
    }

    // -------------------------------------------------------------------------
    // UNIFIED OBSIDIAN ARMORY & FIELD SUPPLY (!buy / !armory / !shop)
    // -------------------------------------------------------------------------

    private void CmdToggleArmory(CCSPlayerController? player, CommandInfo cmd)
    {
        if (player == null || !player.IsValid || player.IsBot || player.IsHLTV)
        {
            cmd.ReplyToCommand("Human player required.");
            return;
        }
        if (invSessions.ContainsKey(player.Slot))
        {
            CloseInventoryUi(player);
        }
        if (shopSessions.ContainsKey(player.Slot))
        {
            if (IsArmoryPreGameLocked())
            {
                if (shopHud != null && shopHud.IsValid)
                {
                    try
                    {
                        NativeAPI.SetHasClassForPlayer(shopHud.Handle, player.Handle, ShopRootId, "show", true);
                        NativeAPI.SetInputCaptureEnabled(shopHud.Handle, player.Handle, true);
                    }
                    catch { }
                }
                return;
            }
            CloseArmoryUi(player);
            return;
        }
        OpenArmoryUi(player);
    }

    private CCSCustomHudLayout EnsureArmoryHud(out bool newlyCreated)
    {
        if (shopHud != null && shopHud.IsValid)
        {
            newlyCreated = false;
            return shopHud;
        }
        CCSCustomHudLayout hud = Utilities.CreateEntityByName<CCSCustomHudLayout>("custom_hud_layout")
            ?? throw new InvalidOperationException("Unable to create raid_shop custom_hud_layout");
        hud.StrLayout = ShopHudResource;
        hud.Observable = false;
        hud.DispatchSpawn();
        shopHud = hud;
        shopCaches.Clear();
        newlyCreated = true;
        return hud;
    }

    private HudDiffCache GetShopCache(int slot)
    {
        if (!shopCaches.TryGetValue(slot, out HudDiffCache? cache))
        {
            cache = shopCaches[slot] = new HudDiffCache();
        }
        return cache;
    }

    private void OpenArmoryUi(CCSPlayerController player)
    {
        try
        {
            CCSCustomHudLayout hud = EnsureArmoryHud(out bool fresh);
            ArmoryCart cart = lastConfirmedCarts.TryGetValue(player.SteamID, out ArmoryCart? prev)
                ? prev.Clone()
                : new ArmoryCart
                {
                    Primary1 = "ak47",
                    Sidearm = "deagle",
                    Armor = "armor_helmet",
                    Pri1Mags = 2,
                    SidearmMags = 2,
                    MediShots = 2,
                };

            ArmoryUiSession session = new()
            {
                Player = player,
                SteamId = player.SteamID,
                PlayerRaw = player.EntityHandle.Raw,
                Cart = cart,
            };
            shopSessions[player.Slot] = session;

            NativeAPI.SetHasClassForPlayer(hud.Handle, player.Handle, ShopRootId, "show", true);
            NativeAPI.SetInputCaptureEnabled(hud.Handle, player.Handle, true);
            RenderArmoryUi(hud, player, session);
            Log($"SHOP_OPEN steam={player.SteamID} slot={player.Slot} fresh={fresh}");
        }
        catch (Exception ex)
        {
            Log("SHOP_OPEN ERR " + ex);
            player.PrintToChat("[Armory] Failed to open: " + ex.Message);
        }
    }

    private void CloseArmoryUi(CCSPlayerController player)
    {
        if (!player.IsValid) return;
        shopSessions.Remove(player.Slot);
        shopRenderQueues.Remove(player.Slot);
        if (shopHud != null && shopHud.IsValid)
        {
            try { NativeAPI.SetInputCaptureEnabled(shopHud.Handle, player.Handle, false); } catch { }
            try { NativeAPI.SetHasClassForPlayer(shopHud.Handle, player.Handle, ShopRootId, "show", false); } catch { }
        }
    }

    private void CloseArmoryForSlot(int slot)
    {
        if (shopSessions.TryGetValue(slot, out ArmoryUiSession? s))
        {
            shopSessions.Remove(slot);
            if (s.Player.IsValid && shopHud != null && shopHud.IsValid)
            {
                try { NativeAPI.SetInputCaptureEnabled(shopHud.Handle, s.Player.Handle, false); } catch { }
                try { NativeAPI.SetHasClassForPlayer(shopHud.Handle, s.Player.Handle, ShopRootId, "show", false); } catch { }
            }
        }
    }

    private void CloseAllArmoryUis(bool destroyHud)
    {
        foreach (int slot in shopSessions.Keys.ToArray()) CloseArmoryForSlot(slot);
        shopSessions.Clear();
        shopRenderQueues.Clear();
        if (destroyHud && shopHud != null)
        {
            try { shopHud.Remove(); } catch { }
            shopHud = null;
            shopCaches.Clear();
        }
    }

    private void DrainArmoryRenderQueues()
    {
        foreach (int slot in shopRenderQueues.Keys.ToArray())
        {
            if (!shopRenderQueues.TryGetValue(slot, out Queue<Action>? q) || q.Count == 0)
            {
                shopRenderQueues.Remove(slot);
                continue;
            }
            int sent = 0;
            while (sent < MaxInvCallsPerTick && q.Count > 0)
            {
                Action act = q.Dequeue();
                try { act(); } catch { }
                sent++;
            }
            if (q.Count == 0) shopRenderQueues.Remove(slot);
        }
    }

    private bool TryHandleArmoryHudClick(CCSPlayerController player, CCSCustomHudLayout layout, string id)
    {
        if (shopHud == null || !shopHud.IsValid || !layout.IsValid || layout.EntityHandle.Raw != shopHud.EntityHandle.Raw)
            return false;
        if (!player.IsValid)
            return true;

        if (id == "shop_close" || id == "shop_dim")
        {
            Log($"SHOP_CLICK steam={player.SteamID} id={id}");
            if (IsArmoryPreGameLocked())
                return true;
            CloseArmoryUi(player);
            return true;
        }

        if (!shopSessions.TryGetValue(player.Slot, out ArmoryUiSession? session))
            return true;

        Log($"SHOP_CLICK steam={player.SteamID} id={id}");
        ArmoryCart cart = session.Cart;

        if (IsArmoryPreGameLocked() && IsPlayerPrepConfirmed(player.SteamID))
        {
            cart.Message = "LOADOUT LOCKED IN — WAITING FOR OTHER PLAYERS TO DEPLOY...";
            RenderArmoryUi(shopHud, player, session);
            return true;
        }

        if (id is "tab_rif" or "tab_mid" or "tab_pis")
        {
            cart.ActiveTab = id switch
            {
                "tab_mid" => "TabMid",
                "tab_pis" => "TabPis",
                _ => "TabRif",
            };
            RenderArmoryUi(shopHud, player, session);
            return true;
        }

        if (id.StartsWith("buy_", StringComparison.Ordinal) || id.StartsWith("qbuy_", StringComparison.Ordinal))
        {
            string wid = id.StartsWith("qbuy_", StringComparison.Ordinal) ? id.Substring(5) : id.Substring(4);
            if (ArmoryById.TryGetValue(wid, out ArmoryItemDef? item))
            {
                ToggleArmoryItem(cart, item);
                RenderArmoryUi(shopHud, player, session);
            }
            return true;
        }

        switch (id)
        {
            case "sup_p1_m": cart.Pri1Mags = Math.Max(0, cart.Pri1Mags - 1); break;
            case "sup_p1_p": cart.Pri1Mags = Math.Min(ArmoryMaxBuyMags, cart.Pri1Mags + 1); break;
            case "sup_p2_m": cart.Pri2Mags = Math.Max(0, cart.Pri2Mags - 1); break;
            case "sup_p2_p": cart.Pri2Mags = Math.Min(ArmoryMaxBuyMags, cart.Pri2Mags + 1); break;
            case "sup_ps_m": cart.SidearmMags = Math.Max(0, cart.SidearmMags - 1); break;
            case "sup_ps_p": cart.SidearmMags = Math.Min(ArmoryMaxBuyMags, cart.SidearmMags + 1); break;
            case "sup_med_m": cart.MediShots = Math.Max(0, cart.MediShots - 1); break;
            case "sup_med_p": cart.MediShots = Math.Min(6, cart.MediShots + 1); break;
            case "act_clear":
                cart.Primary1 = null;
                cart.Primary2 = null;
                cart.Sidearm = null;
                cart.Armor = null;
                cart.Pri1Mags = 0;
                cart.Pri2Mags = 0;
                cart.SidearmMags = 0;
                cart.MediShots = 0;
                cart.Message = "Cart cleared.";
                break;
            case "act_maxammo":
                if (cart.Primary1 != null) cart.Pri1Mags = ArmoryMaxBuyMags;
                if (cart.Primary2 != null) cart.Pri2Mags = ArmoryMaxBuyMags;
                if (cart.Sidearm != null) cart.SidearmMags = ArmoryMaxBuyMags;
                cart.MediShots = 4;
                cart.Message = $"Maxed spare magazines ({ArmoryMaxBuyMags}) & 4 MediShots.";
                break;
            case "act_rebuy":
                if (lastConfirmedCarts.TryGetValue(player.SteamID, out ArmoryCart? prev))
                {
                    session.Cart = prev.Clone();
                }
                else
                {
                    cart.Message = "No previous loadout saved yet.";
                }
                break;
            case "act_confirm":
                ConfirmArmoryPurchase(player, session);
                return true;
        }

        RenderArmoryUi(shopHud, player, session);
        return true;
    }

    private static void ToggleArmoryItem(ArmoryCart cart, ArmoryItemDef item)
    {
        if (item.Category == "armor")
        {
            cart.Armor = string.Equals(cart.Armor, item.Id, StringComparison.OrdinalIgnoreCase) ? null : item.Id;
            cart.Message = cart.Armor != null ? $"Staged {item.Name} (${item.Price:N0})." : "Removed CS2 armor.";
            return;
        }

        if (item.Category == "pistol")
        {
            if (string.Equals(cart.Sidearm, item.Id, StringComparison.OrdinalIgnoreCase))
            {
                cart.Sidearm = null;
                cart.SidearmMags = 0;
                cart.Message = $"Removed {item.Name}.";
            }
            else
            {
                cart.Sidearm = item.Id;
                if (cart.SidearmMags <= 0) cart.SidearmMags = 2;
                cart.Message = $"Staged sidearm: {item.Name}.";
            }
            return;
        }

        // Primary weapon (up to 2 slots)
        if (string.Equals(cart.Primary1, item.Id, StringComparison.OrdinalIgnoreCase))
        {
            cart.Primary1 = cart.Primary2;
            cart.Pri1Mags = cart.Pri2Mags;
            cart.Primary2 = null;
            cart.Pri2Mags = 0;
            cart.Message = $"Removed {item.Name}.";
        }
        else if (string.Equals(cart.Primary2, item.Id, StringComparison.OrdinalIgnoreCase))
        {
            cart.Primary2 = null;
            cart.Pri2Mags = 0;
            cart.Message = $"Removed {item.Name}.";
        }
        else if (cart.Primary1 == null)
        {
            cart.Primary1 = item.Id;
            cart.Pri1Mags = 2;
            cart.Message = $"Staged Primary 01: {item.Name}.";
        }
        else if (cart.Primary2 == null)
        {
            cart.Primary2 = item.Id;
            cart.Pri2Mags = 2;
            cart.Message = $"Staged Primary 02: {item.Name}.";
        }
        else
        {
            // Replace Primary 02 cleanly
            cart.Primary2 = item.Id;
            cart.Pri2Mags = 2;
            cart.Message = $"Replaced Primary 02 with {item.Name}.";
        }
    }

    private void ConfirmArmoryPurchase(CCSPlayerController player, ArmoryUiSession session)
    {
        ArmoryCart cart = session.Cart;
        int total = cart.TotalCost();

        // During Spectator Prep phase, allow empty cart ("Deploy Light / Knife Only") or paid cart staged for Deploy
        bool inSpectatorPrep = !player.PawnIsAlive || raidPhase is RaidPhase.Lobby or RaidPhase.OperatorSelect or RaidPhase.Prep;
        if (inSpectatorPrep && raidPhase == RaidPhase.Prep && IsPlayerPrepConfirmed(player.SteamID))
        {
            cart.Message = "LOADOUT LOCKED IN — WAITING FOR OTHER PLAYERS TO DEPLOY...";
            if (shopHud != null && shopHud.IsValid) RenderArmoryUi(shopHud, player, session);
            return;
        }

        if (total <= 0)
        {
            if (inSpectatorPrep && raidPhase == RaidPhase.Prep)
            {
                stagedDeployCarts.Remove(player.SteamID);
                cart.Message = "LIGHT DEPLOY LOCKED IN — WAITING FOR OTHER PLAYERS...";
                player.PrintToChat("\x04[Armory]\x01 Confirmed light deploy (no purchases). Waiting for squadmates...");
                OnPlayerPrepConfirmed(player);
                if (raidPhase == RaidPhase.Prep && shopHud != null && shopHud.IsValid && shopSessions.ContainsKey(player.Slot))
                    RenderArmoryUi(shopHud, player, session);
                return;
            }
            cart.Message = "Cart is empty — pick gear or MediShots first.";
            if (shopHud != null && shopHud.IsValid) RenderArmoryUi(shopHud, player, session);
            return;
        }

        int balance = GetSsgBalance(player.SteamID);
        if (balance < total)
        {
            cart.Message = $"Insufficient SSG balance (need ${total:N0}, have ${balance:N0}).";
            if (shopHud != null && shopHud.IsValid) RenderArmoryUi(shopHud, player, session);
            return;
        }

        lastConfirmedCarts[player.SteamID] = cart.Clone();

        if (inSpectatorPrep)
        {
            // Deduct SSG right when the game starts (BeginDeployPhase), NOT early in Prep!
            stagedDeployCarts[player.SteamID] = cart.Clone();
            cart.Message = $"LOADOUT LOCKED IN — ${total:N0} WILL DEDUCT WHEN RAID STARTS...";
            player.PrintToChat($"\x04[Armory]\x01 Loadout staged (\x10${total:N0}\x01 will be deducted when raid starts).");
            Log($"SHOP_STAGE_SPECTATOR steam={player.SteamID} total={total} bal={balance} p1={cart.Primary1} p2={cart.Primary2} ps={cart.Sidearm} ar={cart.Armor} meds={cart.MediShots}");
            OnPlayerPrepConfirmed(player);
            if (raidPhase == RaidPhase.Prep && shopHud != null && shopHud.IsValid && shopSessions.ContainsKey(player.Slot))
                RenderArmoryUi(shopHud, player, session);
            return;
        }

        string idempKey = $"armory-{raidMatchId}-{player.SteamID}-{Environment.TickCount64}";
        if (!TryDebitSsgDirect(player.SteamID, total, $"Spaceport Armory Loadout (${total:N0})", idempKey))
        {
            cart.Message = "SSG debit failed.";
            if (shopHud != null && shopHud.IsValid) RenderArmoryUi(shopHud, player, session);
            return;
        }

        int newBal = GetSsgBalance(player.SteamID);
        DeliverConfirmedCart(player, cart, total, newBal);
        CloseArmoryUi(player);
    }

    private static ArmoryItemDef? ResolveArmoryWeaponDef(CBasePlayerWeapon weapon)
    {
        try
        {
            int defIndex = weapon.AttributeManager?.Item?.ItemDefinitionIndex ?? 0;
            string? overrideId = defIndex switch
            {
                60 => "m4a1_silencer",
                61 => "usp_silencer",
                63 => "cz75a",
                64 => "revolver",
                23 => "mp5sd",
                _ => null,
            };
            if (overrideId != null && ArmoryById.TryGetValue(overrideId, out ArmoryItemDef? byDef))
                return byDef;

            string dn = weapon.DesignerName ?? "";
            foreach (ArmoryItemDef item in ArmoryCatalog)
            {
                if ((item.Category == "primary" || item.Category == "pistol") &&
                    string.Equals(item.DesignerName, dn, StringComparison.OrdinalIgnoreCase))
                {
                    return item;
                }
            }
        }
        catch { }
        return null;
    }

    /// <summary>
    /// Computes exact credit for carried guns + remaining paid mags and immediately strips
    /// all weapons BEFORE MoveToSpectatorSafe so no guns fall onto the extraction helipad.
    /// </summary>
    private (int GunValue, int AmmoValue, int GunCount) EvaluateAndStripExtractedWeapons(CCSPlayerController player)
    {
        int gunValue = 0;
        int ammoValue = 0;
        int gunCount = 0;
        if (!player.IsValid || !player.PawnIsAlive) return (0, 0, 0);

        CCSPlayerPawn? pawn = player.PlayerPawn.Value;
        CPlayer_WeaponServices? ws = pawn?.WeaponServices;
        if (ws == null) return (0, 0, 0);

        List<CBasePlayerWeapon> toRemove = new();
        foreach (CHandle<CBasePlayerWeapon> h in ws.MyWeapons)
        {
            if (!h.IsValid || h.Value == null || !h.Value.IsValid) continue;
            CBasePlayerWeapon w = h.Value;
            toRemove.Add(w);

            ArmoryItemDef? def = ResolveArmoryWeaponDef(w);
            if (def == null) continue;

            gunCount++;
            gunValue += def.Price;

            CCSWeaponBase? wb = w.As<CCSWeaponBase>();
            CCSWeaponBaseVData? vdata = wb?.VData;
            bool asClips = vdata?.ReserveAmmoAsClips ?? true;
            int maxClip = Math.Max(1, (vdata != null && vdata.MaxClip1 > 0) ? vdata.MaxClip1 : Math.Max(1, def.MagSize));
            int clip1 = Math.Clamp(w.Clip1, 0, maxClip);
            int reserveRaw = Math.Max(0, w.ReserveAmmo[0]);

            // Base gun price includes 1 loaded mag; credit exact remaining paid mags (including partial clip!)
            double reserveMags = asClips ? reserveRaw : (double)reserveRaw / maxClip;
            double totalMagsLeft = ((double)clip1 / maxClip) + reserveMags;
            double paidMagsLeft = Math.Max(0.0, totalMagsLeft - 1.0);
            int magCredit = (int)Math.Round(paidMagsLeft * def.MagPrice);
            ammoValue += Math.Max(0, magCredit);

            Log($"EXTRACT_WEAPON steam={player.SteamID} gun={def.Id} price={def.Price} clip={clip1}/{maxClip} reserve={reserveRaw} asClips={asClips} paidMags={paidMagsLeft:0.00} ammoVal={magCredit}");
        }

        // Remove all carried weapons before moving player to Spectator so zero guns drop to the ground!
        try { player.RemoveWeapons(); } catch { }
        foreach (CBasePlayerWeapon w in toRemove)
        {
            try { if (w.IsValid) w.Remove(); } catch { }
        }

        return (gunValue, ammoValue, gunCount);
    }

    private void DeliverConfirmedCart(CCSPlayerController player, ArmoryCart cart, int chargedTotal, int newBal)
    {
        if (!player.IsValid || !player.PawnIsAlive || player.PlayerPawn.Value == null || !player.PlayerPawn.Value.IsValid)
            return;

        CCSPlayerPawn pawn = player.PlayerPawn.Value;
        // Deliver CS2 Armor directly
        if (cart.Armor != null)
        {
            pawn.ArmorValue = 100;
            Utilities.SetStateChanged(pawn, "CCSPlayerPawn", "m_ArmorValue");
            CCSPlayer_ItemServices? itemSvc = pawn.ItemServices?.As<CCSPlayer_ItemServices>();
            if (itemSvc != null)
            {
                itemSvc.HasHelmet = string.Equals(cart.Armor, "armor_helmet", StringComparison.OrdinalIgnoreCase);
            }
        }

        // Deliver Weapons + Reserve Magazines (physical cap = 9 mags, Armory buy cap = 8 mags)
        void DeliverWeapon(string? wid, int spareMags)
        {
            if (wid == null || !ArmoryById.TryGetValue(wid, out var def)) return;
            try
            {
                player.GiveNamedItem(def.DesignerName);
                int boughtMags = Math.Clamp(spareMags, 0, ArmoryMaxBuyMags);
                void ApplyWeaponReserve()
                {
                    if (!player.IsValid || !player.PawnIsAlive) return;
                    CPlayer_WeaponServices? ws = player.PlayerPawn.Value?.WeaponServices;
                    if (ws == null) return;
                    CCSWeaponBase? best = null;
                    foreach (CHandle<CBasePlayerWeapon> h in ws.MyWeapons)
                    {
                        if (!h.IsValid || h.Value == null || !h.Value.IsValid) continue;
                        if (string.Equals(h.Value.DesignerName, def.DesignerName, StringComparison.OrdinalIgnoreCase))
                        {
                            CCSWeaponBase candidate = h.Value.As<CCSWeaponBase>();
                            if (best == null || candidate.Index > best.Index) best = candidate;
                        }
                    }
                    if (best != null)
                    {
                        EnsureWeaponPhysicalMagLimit(best);
                        CCSWeaponBaseVData? vdata = best.VData;
                        bool asClips = vdata?.ReserveAmmoAsClips ?? true;
                        int maxClip = Math.Max(1, vdata?.MaxClip1 > 0 ? vdata.MaxClip1 : def.MagSize);
                        int physicalCap = asClips ? PhysicalMaxReserveMags : PhysicalMaxReserveMags * maxClip;
                        int targetReserve = Math.Clamp(asClips ? boughtMags : boughtMags * maxClip, 0, physicalCap);
                        best.ReserveAmmo[0] = targetReserve;
                        Utilities.SetStateChanged(best, "CBasePlayerWeapon", "m_pReserveAmmo");
                        Log($"SHOP_WEAPON_AMMO steam={player.SteamID} weapon={def.DesignerName} boughtMags={boughtMags} asClips={asClips} maxClip={maxClip} vdataMax={vdata?.PrimaryReserveAmmoMax} setReserve={best.ReserveAmmo[0]}");
                    }
                }
                Server.NextFrame(ApplyWeaponReserve);
                AddTimer(0.15f, ApplyWeaponReserve);
            }
            catch (Exception ex)
            {
                Log("SHOP_DELIVER_ERR " + def.DesignerName + " " + ex.Message);
            }
        }

        DeliverWeapon(cart.Primary1, cart.Pri1Mags);
        DeliverWeapon(cart.Primary2, cart.Pri2Mags);
        DeliverWeapon(cart.Sidearm, cart.SidearmMags);

        // Deliver MediShots into Pockets / Tactical Belt -> sync to CS2 [X]
        int placedQuick = 0;
        int placedBag = 0;
        if (cart.MediShots > 0)
        {
            PlayerBlockInventory inv = GetInventory(player);
            for (int i = 0; i < cart.MediShots; i++)
            {
                if (inv.TryAddMediShot(out GridContainerKind dest) != null)
                {
                    if (dest is GridContainerKind.Pockets or GridContainerKind.ChestRig) placedQuick++;
                    else placedBag++;
                }
            }
            SyncPlayerMediShots(player);
        }

        string medNote = cart.MediShots > 0 ? $" | +{placedQuick} MediShot [X]" + (placedBag > 0 ? $" (+{placedBag} in Bag)" : "") : "";
        if (chargedTotal > 0)
            player.PrintToChat($"\x04[Armory]\x01 Deployed loadout for \x10${chargedTotal:N0}\x01 (SSG Balance: \x04${newBal:N0}\x01){medNote}");
        else
            player.PrintToChat($"\x04[Armory]\x01 Staged loadout delivered{medNote}");
        Log($"SHOP_DELIVER steam={player.SteamID} total={chargedTotal} newBal={newBal} p1={cart.Primary1} p2={cart.Primary2} ps={cart.Sidearm} ar={cart.Armor} meds={cart.MediShots}");
    }

    private void RenderArmoryUi(CCSCustomHudLayout hud, CCSPlayerController player, ArmoryUiSession session)
    {
        ArmoryCart cart = session.Cart;
        HudDiffCache cache = GetShopCache(player.Slot);
        if (!shopRenderQueues.TryGetValue(player.Slot, out Queue<Action>? queue))
        {
            queue = shopRenderQueues[player.Slot] = new Queue<Action>();
        }

        nint hudHandle = hud.Handle;
        nint playerHandle = player.Handle;
        uint hudRaw = hud.EntityHandle.Raw;
        uint playerRaw = player.EntityHandle.Raw;

        void SetText(string k, string v)
        {
            if (cache.LastTexts.TryGetValue(k, out string? prev) && string.Equals(prev, v, StringComparison.Ordinal))
                return;
            cache.LastTexts[k] = v;
            string ck = k, cv = v;
            queue.Enqueue(() =>
            {
                if (shopHud != null && shopHud.IsValid && shopHud.EntityHandle.Raw == hudRaw &&
                    player.IsValid && player.EntityHandle.Raw == playerRaw)
                {
                    NativeAPI.SetDialogVariableStringForPlayer(hudHandle, playerHandle, ShopRootId, ck, cv);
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
                cache.LastClasses[key] = false;
                return;
            }
            cache.LastClasses[key] = val;
            string cp = panel, cc = cls;
            bool cv = val;
            queue.Enqueue(() =>
            {
                if (shopHud != null && shopHud.IsValid && shopHud.EntityHandle.Raw == hudRaw &&
                    player.IsValid && player.EntityHandle.Raw == playerRaw)
                {
                    NativeAPI.SetHasClassForPlayer(hudHandle, playerHandle, cp, cc, cv);
                }
            });
        }

        int bal = GetSsgBalance(player.SteamID);
        int wCost = cart.WeaponCost();
        int sCost = cart.SupplyCost();
        int tot = wCost + sCost;
        int rem = Math.Max(0, bal - tot);

        SetText("shop_bal", bal.ToString("N0"));
        SetText("shop_cart", tot.ToString("N0"));
        SetText("shop_rem", rem.ToString("N0"));
        SetText("shop_w_cost", wCost.ToString("N0"));
        SetText("shop_s_cost", sCost.ToString("N0"));
        SetText("shop_slots", $"{cart.StagedSlotCount()} / 4 SLOTS");
        SetText("shop_msg", cart.Message);

        // Active Tab & Pre-Game lock state
        bool preGameLocked = IsArmoryPreGameLocked();
        SetCls(ShopRootId, "PreGame", preGameLocked);
        SetCls(ShopRootId, "LockedIn", preGameLocked && IsPlayerPrepConfirmed(player.SteamID));
        SetCls(ShopRootId, "TabRif", cart.ActiveTab == "TabRif");
        SetCls(ShopRootId, "TabMid", cart.ActiveTab == "TabMid");
        SetCls(ShopRootId, "TabPis", cart.ActiveTab == "TabPis");

        // Tile selection highlights
        foreach (ArmoryItemDef item in ArmoryCatalog)
        {
            bool isSel = string.Equals(cart.Primary1, item.Id, StringComparison.OrdinalIgnoreCase) ||
                         string.Equals(cart.Primary2, item.Id, StringComparison.OrdinalIgnoreCase) ||
                         string.Equals(cart.Sidearm, item.Id, StringComparison.OrdinalIgnoreCase) ||
                         string.Equals(cart.Armor, item.Id, StringComparison.OrdinalIgnoreCase);
            SetCls("buy_" + item.Id, "Sel", isSel);
            if (QuickSidearmIds.Contains(item.Id))
                SetCls("qbuy_" + item.Id, "Sel", isSel);
        }

        // Staged Loadout 2x2 boxes
        static string SlotLabel(string? wid) =>
            wid != null && ArmoryById.TryGetValue(wid, out var d) ? $"{d.Name}  ${d.Price:N0}" : "EMPTY";
        SetText("st_p1", SlotLabel(cart.Primary1));
        SetText("st_p2", SlotLabel(cart.Primary2));
        SetText("st_ps", SlotLabel(cart.Sidearm));
        SetText("st_ar", SlotLabel(cart.Armor));

        // Live Ammo Supply rows
        void RenderSupplyRow(string prefix, string? wid, int mags)
        {
            string rowId = "sup_row_" + prefix;
            bool visible = wid != null && ArmoryById.TryGetValue(wid, out _);
            SetCls(rowId, "show", visible);
            foreach (ArmoryItemDef d in ArmoryCatalog)
            {
                if (d.Category == "armor") continue;
                SetCls(rowId, "W_" + d.Id, visible && string.Equals(d.Id, wid, StringComparison.OrdinalIgnoreCase));
            }
            if (visible && ArmoryById.TryGetValue(wid!, out var def))
            {
                SetText($"sup_{prefix}_nm", def.Name);
                SetText($"sup_{prefix}_sub", $"{def.MagSize} RDS  •  ${def.MagPrice}/mag");
                SetText($"sup_{prefix}_qty", $"{mags} MAGS");
                SetText($"sup_{prefix}_tot", $"${mags * def.MagPrice:N0}");
            }
        }

        RenderSupplyRow("p1", cart.Primary1, cart.Pri1Mags);
        RenderSupplyRow("p2", cart.Primary2, cart.Pri2Mags);
        RenderSupplyRow("ps", cart.Sidearm, cart.SidearmMags);

        // MediShot row (always visible)
        SetText("sup_med_nm", "MediShot");
        SetText("sup_med_sub", $"POCKETS/BELT [X]  •  ${MediShotUnitPrice}/each");
        SetText("sup_med_qty", $"{cart.MediShots} QTY");
        SetText("sup_med_tot", $"${cart.MediShots * MediShotUnitPrice:N0}");
    }

    private void OnWeaponEntitySpawned(CEntityInstance entity)
    {
        if (entity == null || !entity.IsValid) return;
        string dn = entity.DesignerName ?? "";
        if (!dn.StartsWith("weapon_", StringComparison.OrdinalIgnoreCase)) return;

        Server.NextFrame(() =>
        {
            if (entity == null || !entity.IsValid) return;
            try
            {
                CCSWeaponBase w = entity.As<CCSWeaponBase>();
                EnsureWeaponPhysicalMagLimit(w);
            }
            catch { }
        });
    }

    private static void EnsureWeaponPhysicalMagLimit(CCSWeaponBase w)
    {
        if (w == null || !w.IsValid) return;
        CCSWeaponBaseVData? vdata = w.VData;
        if (vdata == null || vdata.MaxClip1 <= 0 || vdata.PrimaryReserveAmmoMax <= 0) return;

        // Clip-based guns (m_bReserveAmmoAsClips == true): PrimaryReserveAmmoMax is in magazines -> 9.
        // Tube-fed shotguns (Nova/XM1014/Sawed-Off, m_bReserveAmmoAsClips == false): shells -> 9 * MaxClip1.
        int physicalCap = vdata.ReserveAmmoAsClips
            ? PhysicalMaxReserveMags
            : PhysicalMaxReserveMags * vdata.MaxClip1;

        if (vdata.PrimaryReserveAmmoMax != physicalCap)
        {
            vdata.PrimaryReserveAmmoMax = physicalCap;
        }
        if (w.ReserveAmmo[0] > physicalCap)
        {
            w.ReserveAmmo[0] = physicalCap;
            Utilities.SetStateChanged(w, "CBasePlayerWeapon", "m_pReserveAmmo");
        }
    }

    private void CmdCheckAmmo(CCSPlayerController? caller, CommandInfo info)
    {
        int found = 0;
        foreach (CCSPlayerController p in Utilities.GetPlayers())
        {
            if (p == null || !p.IsValid || p.IsHLTV || !p.PawnIsAlive) continue;
            CPlayer_WeaponServices? ws = p.PlayerPawn.Value?.WeaponServices;
            if (ws == null) continue;
            foreach (CHandle<CBasePlayerWeapon> h in ws.MyWeapons)
            {
                if (!h.IsValid || h.Value == null || !h.Value.IsValid) continue;
                CCSWeaponBase w = h.Value.As<CCSWeaponBase>();
                CCSWeaponBaseVData? vd = w.VData;
                if (vd == null || vd.MaxClip1 <= 0) continue;
                info.ReplyToCommand($"[Ammo] {p.PlayerName}: {w.DesignerName} clip={w.Clip1}/{vd.MaxClip1} reserve={w.ReserveAmmo[0]}/{vd.PrimaryReserveAmmoMax} asClips={vd.ReserveAmmoAsClips}");
                found++;
            }
        }
        if (found == 0) info.ReplyToCommand("[Ammo] No alive players with guns.");
    }
}
