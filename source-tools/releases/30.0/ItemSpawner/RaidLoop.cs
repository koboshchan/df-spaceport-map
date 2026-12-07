using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Text.Json;
using CounterStrikeSharp.API;
using CounterStrikeSharp.API.Core;
using CounterStrikeSharp.API.Core.Capabilities;
using CounterStrikeSharp.API.Modules.Commands;
using CounterStrikeSharp.API.Modules.Entities.Constants;
using CounterStrikeSharp.API.Modules.Memory;
using CounterStrikeSharp.API.Modules.Memory.DynamicFunctions;
using CounterStrikeSharp.API.Modules.Timers;
using CounterStrikeSharp.API.Modules.Utils;

public sealed partial class ItemSpawner
{
    private const string LobbyHudResource = "panorama/layout/custom_game/raid_lobby.vxml_c";
    private const string LobbyRootId = "RaidLobbyRoot";
    private const string ExtractHudResource = "panorama/layout/custom_game/extracthud.vxml_c";
    private const string ExtractHudRootId = "ExtractRoot";
    private const int DefaultRaidMaxHealth = 200;
    private const string ExtractLeverModel = "models/props/df_extract_lever.vmdl";
    private const string LootPointsPath = "/debugtest/itemspawner/spaceport_loot_points.json";

    private const int OperatorSelectDurationSec = 25;
    private const int PrepArmoryDurationSec = 45;
    private const int DeployFreezeDurationSec = 5;
    private const int ActiveRaidDurationSec = 1800; // 30 minutes
    private const int ExtractionCountdownSec = 300; // 5 minutes
    private const int RaidEndSummarySec = 12;

    private enum RaidPhase
    {
        Lobby,
        OperatorSelect,
        Prep,
        Deploy,
        Active,
        RaidEnd,
    }

    private sealed record SpawnPointDef(float X, float Y, float Z, float Yaw);
    private sealed record LeverSpotDef(int Id, string Name, float X, float Y, float Z, float Yaw);
    private sealed record LootPointDef(float X, float Y, float Z, string Label);

    private sealed class LeverEntityState
    {
        public required LeverSpotDef Spot;
        public CDynamicProp? Prop;
        public uint PropRaw;
        public bool Pulled;
        public string PulledBy = "";
    }

    private sealed class RaidParticipant
    {
        public required ulong SteamId;
        public string Name = "";
        public int SquadId;
        public bool LobbyReady;
        public bool PrepReady;
        public bool Deployed;
        public bool Alive;
        public bool Extracted;
        public bool Dead;
        public int ExtractedValue;
        public int SafeBoxValue;
    }

    // 7 Verified Spaceport Player Spawns (from spaceport-default-20261105.json)
    private static readonly SpawnPointDef[] SpaceportSpawns =
    {
        new(7114.96f, 8056.47f, -153.35f, -90f),
        new(10003.61f, 2420.41f, -136.50f, 180f),
        new(6658.52f, -3788.97f, -153.13f, 135f),
        new(-9901.14f, -1260.53f, -25.81f, 0f),
        new(-10078.71f, 5226.15f, 119.10f, 0f),
        new(3431.54f, 3946.40f, 73.00f, 0f),
        new(-1797.99f, 7724.34f, 223.61f, 0f),
    };

    // All 4 Exact Delta Force Spaceport Extraction Lever Locations (SpaceCenter_Level1_GameplayConfig.umap)
    // df_extract_lever.vmdl faces +X -> cs2_yaw = (-ue4_yaw + 180) mod 360 so backs sit flush against walls
    private static readonly LeverSpotDef[] SpaceportLevers =
    {
        new(101, "Blue Room Lever", 2066.8f, -183.9f, 137.4f, 0f),
        new(102, "Centrifuge Lever", -2815.8f, -3177.1f, 229.8f, 0f),
        new(103, "Black Chamber Lever", 1349.8f, -1253.4f, 201.9f, 180f),
        new(104, "Buoyancy Lab Lever", -1237.8f, 192.4f, 183.0f, 90f),
    };

    // Verified Central Square / Helipad Extraction Zone & Warning Zone polygons (spaceport-default-20261105.json)
    private static readonly (double X, double Y)[] ExtractionPoly =
    {
        (715.278076, -6013.118164),
        (1039.138794, -6369.889648),
        (1484.720825, -5940.820312),
        (1095.046509, -5576.641113),
    };

    private static readonly (double X, double Y)[] WarningPoly =
    {
        (-406.461407, -6132.109927),
        (888.981465, -7559.195863),
        (2671.309589, -5842.918519),
        (1112.612325, -4386.201723),
    };

    private static readonly double[] ExtractBoundsFlat =
    {
        715.278076, -6013.118164, 1039.138794, -6369.889648, 1484.720825, -5940.820312, 1095.046509, -5576.641113,
        -406.461407, -6132.109927, 888.981465, -7559.195863, 2671.309589, -5842.918519, 1112.612325, -4386.201723,
    };

    // Capabilities shared with ExtractHud 0.3.2 & DeltaOps 2.2.0
    private static readonly PluginCapability<Func<int, (int state, int seconds)>> CapExtractState = new("raid:extract_state");
    private static readonly PluginCapability<Func<double[]>> CapExtractBounds = new("raid:extract_bounds");
    private static readonly PluginCapability<Func<ulong, ulong, bool>> CapIsTeammate = new("raid:is_teammate");

    private static readonly PluginCapability<Action<int, int>> CapDeltaOpsOpenUi = new("deltaops:open_ui");
    private static readonly PluginCapability<Action<int>> CapDeltaOpsCloseUi = new("deltaops:close_ui");
    private static readonly PluginCapability<Action<int, int>> CapDeltaOpsSetCountdown = new("deltaops:set_countdown");
    private static readonly PluginCapability<Func<ulong, bool>> CapDeltaOpsHasConfirmed = new("deltaops:has_confirmed");
    private static readonly PluginCapability<Action> CapDeltaOpsResetConfirmed = new("deltaops:reset_confirmed");
    private static readonly PluginCapability<Action<int>> CapDeltaOpsApplyOrDefault = new("deltaops:apply_or_default");

    // Raid state
    private RaidPhase raidPhase = RaidPhase.Lobby;
    private int raidMatchId = 1;
    private float raidPhaseEndsAt;
    private float raidDeployedAt;
    private float extractionEndsAt;
    private bool extractionOpen;
    private int leversPulledCount;
    private int nextSquadId = 1;
    private bool raidLoopEnabled = true;
    private bool lootSpawnInProgress;

    private readonly Dictionary<ulong, RaidParticipant> raidPlayers = new();
    private readonly Dictionary<ulong, ArmoryCart> activeRaidLoadouts = new();
    private readonly Dictionary<ulong, (Vector Pos, QAngle Ang)> assignedSquadSpawns = new();
    private readonly Dictionary<ulong, ulong> pendingDuoInvites = new(); // targetSteamId -> inviterSteamId
    private readonly Dictionary<int, ulong[]> lobbyRowTargets = new();   // viewerSlot -> 12 row steamIds
    private readonly List<LeverEntityState> activeLevers = new();
    private readonly List<LootPointDef> lootHoaPoints = new();
    private readonly List<LootPointDef> lootRedPoints = new();
    private readonly List<LootPointDef> lootSafePoints = new();
    private readonly List<LootPointDef> lootGeneralPoints = new();

    // CheckTransmit anti-overflow packet splitter & server-only entity stripper
    private readonly Dictionary<ulong, (CDynamicProp Relay, CDynamicProp Glow)> teammateGlows = new();
    private readonly List<int> serverOnlyTriggerIndices = new();
    private readonly List<int> splitWave1Indices = new();
    private readonly List<int> splitWave2Indices = new();
    private readonly Dictionary<int, int> clientJoinTick = new();
    private readonly Dictionary<int, int> clientLastTransmitTick = new();
    private readonly HashSet<int> transmitSplitLoggedSlots = new();

    // Spectator Lobby HUD
    private CCSCustomHudLayout? lobbyHud;
    private readonly HashSet<int> lobbyOpenSlots = new();
    private readonly Dictionary<int, HudDiffCache> lobbyCaches = new();
    private readonly Dictionary<int, Queue<Action>> lobbyRenderQueues = new();
    private int lastPhaseAnnouncedSec = -1;
    private bool pendingMapResetToLobby;

    // Native Extraction Countdown HUD (extracthud.vxml_c — driven directly so it never times out)
    private sealed class ExtractHudSlotState
    {
        public bool Visible;
        public int Mode = -1; // 0=neutral (go to extract), 1=inside (extracting green), 2=outside (warning red)
        public int D0 = -1, D1 = -1, D2 = -1, D3 = -1;
    }
    private CCSCustomHudLayout? extractHud;
    private readonly Dictionary<int, ExtractHudSlotState> extractHudSlots = new();

    private void InitializeRaidLoop()
    {
        LoadSpaceportLootPoints();
        RegisterSsgWalletCommands();

        Capabilities.RegisterPluginCapability(CapExtractState, () => QueryExtractHudState);
        Capabilities.RegisterPluginCapability(CapExtractBounds, () => () => ExtractBoundsFlat);
        Capabilities.RegisterPluginCapability(CapIsTeammate, () => AreDuoTeammates);
        AddCommand("css_redcheck", "List currently spawned Red / Heart of Africa loose loot on Spaceport", CmdRedCheck);
        AddCommand("css_respawnloot", "Clear and re-roll Spaceport loose raid loot (HoA, Reds, Safes, General)", CmdRespawnLoot);
        InitializeBridgeState();

        RegisterListener<Listeners.OnEntityTakeDamagePre>(OnRaidTakeDamagePre);
        Log("RAID_FF_HOOK Listeners.OnEntityTakeDamagePre registered cleanly (Duo friendly fire blocked)");

        RegisterEventHandler<EventPlayerConnectFull>(OnRaidPlayerConnectFull);
        RegisterEventHandler<EventPlayerTeam>(OnRaidPlayerTeam);
        RegisterEventHandler<EventPlayerSpawn>(OnRaidPlayerSpawn);
        RegisterEventHandler<EventPlayerDeath>(OnRaidPlayerDeath);
        RegisterEventHandler<EventRoundStart>(OnRaidRoundStart);

        // Lobby & Raid commands
        AddCommand("css_lobby", "Open or close the Spectator Squad Lobby UI", CmdToggleLobby);
        AddCommand("css_team", "Open or close the Spectator Squad Lobby UI", CmdToggleLobby);
        AddCommand("css_squad", "Open or close the Spectator Squad Lobby UI", CmdToggleLobby);
        AddCommand("css_ready", "Toggle ready in Lobby or finish Prep", CmdReady);
        AddCommand("css_solo", "Switch to a Solo squad in Lobby", CmdGoSolo);
        AddCommand("css_invite", "Invite a player to your Duo squad: !invite <name>", CmdInviteDuo);
        AddCommand("css_accept", "Accept a pending Duo squad invite", CmdAcceptDuo);
        AddCommand("css_raidstart", "Advance raid phase / start raid immediately", CmdRaidStart);
        AddCommand("css_raidstatus", "Show current raid phase, squads, levers & timer", CmdRaidStatus);
        AddCommand("css_raidlever", "Pull the next unpulled extraction lever (admin/testing)", CmdRaidPullLever);
        AddCommand("css_raidtimer", "Set active extraction countdown seconds: !raidtimer <sec>", CmdRaidTimer);
        AddCommand("css_extractnow", "Complete active extraction countdown immediately", CmdExtractNow);
        AddCommand("css_raidreset", "Reset raid cleanly back to Spectator Lobby", CmdRaidReset);
        AddCommand("css_raidloop", "Toggle auto raid loop: !raidloop on|off", CmdToggleRaidLoop);
        AddCommand("css_exposure", "Adjust Spaceport HDR exposure live: !exposure <min> <max> (default 0.52 0.80)", CmdSetExposure);

        AddTimer(1.0f, OnRaidLoopOneSecondTick, TimerFlags.REPEAT);
    }

    private void ShutdownRaidLoop()
    {
        DestroyAllTeammateGlows();
        DestroyBridgeEntities();
        DestroyActiveLevers();
        CloseAllLobbyUis(destroyHud: true);
        CloseAllExtractHuds(destroyHud: true);
        ssgHttp.Dispose();
    }

    private void OnRaidMapStart()
    {
        DestroyAllTeammateGlows();
        DestroyBridgeEntities();
        bridgeStateInitialized = false;
        DestroyActiveLevers();
        CloseAllLobbyUis(destroyHud: true);
        CloseAllExtractHuds(destroyHud: true);
        spaceportExposureVol = null;
        spaceportTonemapCtrl = null;
        pendingMapResetToLobby = false;
        raidPlayers.Clear();
        activeRaidLoadouts.Clear();
        assignedSquadSpawns.Clear();
        pendingDuoInvites.Clear();
        stagedDeployCarts.Clear();
        serverOnlyTriggerIndices.Clear();
        splitWave1Indices.Clear();
        splitWave2Indices.Clear();
        clientJoinTick.Clear();
        clientLastTransmitTick.Clear();
        transmitSplitLoggedSlots.Clear();
        raidPhase = RaidPhase.Lobby;
        raidLoopEnabled = !IsContainerTestMap();
        extractionOpen = false;
        leversPulledCount = 0;
        lootSpawnInProgress = false;
        nextSquadId = 1;
        raidMatchId++;

        if (IsContainerTestMap())
        {
            AddTimer(1.2f, () =>
            {
                if (!IsContainerTestMap()) return;
                ApplyContainerTestCvars();
                RefreshTransmitSplitCache();
                try { EnsureInventoryHud(out _); } catch { }
            });
            return;
        }

        AddTimer(1.5f, () =>
        {
            ApplySpaceportRaidCvars();
            ApplySpaceportExposure(spaceportMinExposure, spaceportMaxExposure);
            DisableIndoorWaterTriggers();
            RefreshTransmitSplitCache();
            try
            {
                CCSCustomHudLayout lh = EnsureLobbyHud(out bool fresh);
                Log($"LOBBY_PRESPAWN idx={lh.Index} fresh={fresh} map={Server.MapName}");
            }
            catch (Exception ex)
            {
                Log("LOBBY_PRESPAWN ERR " + ex.Message);
            }
            try
            {
                CCSCustomHudLayout eh = EnsureExtractHud(out bool freshExt);
                Log($"EXTRACT_HUD_PRESPAWN idx={eh.Index} fresh={freshExt} map={Server.MapName}");
            }
            catch (Exception ex)
            {
                Log("EXTRACT_HUD_PRESPAWN ERR " + ex.Message);
            }
            RollAndSpawnBridgeState("map_start");
        });
    }

    private void OnRaidMapEnd()
    {
        DestroyAllTeammateGlows();
        DestroyBridgeEntities();
        bridgeStateInitialized = false;
        DestroyActiveLevers();
        CloseAllLobbyUis(destroyHud: true);
        CloseAllExtractHuds(destroyHud: true);
        spaceportExposureVol = null;
        spaceportTonemapCtrl = null;
        pendingMapResetToLobby = false;
        raidPlayers.Clear();
        activeRaidLoadouts.Clear();
        assignedSquadSpawns.Clear();
        pendingDuoInvites.Clear();
        stagedDeployCarts.Clear();
        serverOnlyTriggerIndices.Clear();
        splitWave1Indices.Clear();
        splitWave2Indices.Clear();
        clientJoinTick.Clear();
        clientLastTransmitTick.Clear();
        transmitSplitLoggedSlots.Clear();
        raidPhase = RaidPhase.Lobby;
        extractionOpen = false;
        leversPulledCount = 0;
        lootSpawnInProgress = false;
    }

    private static void ApplyContainerTestCvars()
    {
        Server.ExecuteCommand(
            "mp_teammates_are_enemies 0; mp_respawn_on_death_t 1; mp_respawn_on_death_ct 1; " +
            "mp_ignore_round_win_conditions 1; mp_roundtime 60; mp_roundtime_defuse 60; " +
            "mp_autoteambalance 0; mp_limitteams 0; mp_warmup_end; " +
            "mp_free_armor 2; mp_buy_anywhere 1; mp_buytime 9999; mp_startmoney 16000; " +
            "sv_infinite_ammo 2;");
    }

    private float spaceportMinExposure = 0.62f;
    private float spaceportMaxExposure = 0.62f;
    private CPostProcessingVolume? spaceportExposureVol;
    private CTonemapController2? spaceportTonemapCtrl;

    private void BindSpaceportExposureToPlayer(CCSPlayerController player)
    {
        if (player == null || !player.IsValid || player.IsBot || player.IsHLTV) return;
        CCSPlayerPawn? pawn = player.PlayerPawn.Value;
        CPlayer_CameraServices? cam = pawn?.CameraServices;
        if (pawn == null || !pawn.IsValid || cam == null) return;

        try
        {
            if (spaceportTonemapCtrl != null && spaceportTonemapCtrl.IsValid)
            {
                cam.TonemapController.Raw = spaceportTonemapCtrl.EntityHandle.Raw;
                Utilities.SetStateChanged(pawn, "CBasePlayerPawn", "m_pCameraServices");
            }
        }
        catch { }
    }

    private void ApplySpaceportExposure(float minExp, float maxExp)
    {
        spaceportMinExposure = Math.Clamp(minExp, 0.15f, 3.0f);
        spaceportMaxExposure = Math.Clamp(Math.Max(maxExp, spaceportMinExposure), 0.15f, 4.0f);
        float minLog = MathF.Log2(spaceportMinExposure);
        float maxLog = MathF.Log2(spaceportMaxExposure);
        try
        {
            // 1. Master CPostProcessingVolume with real filmic .vpost + linear AND log2 exposure limits
            CPostProcessingVolume? vol = spaceportExposureVol;
            if (vol == null || !vol.IsValid)
            {
                vol = Utilities.FindAllEntitiesByDesignerName<CPostProcessingVolume>("post_processing_volume")
                    .FirstOrDefault(v => v != null && v.IsValid && v.Master);
            }
            if (vol == null || !vol.IsValid)
            {
                vol = Utilities.CreateEntityByName<CPostProcessingVolume>("post_processing_volume");
                if (vol != null)
                {
                    CEntityKeyValues kv = new();
                    kv.SetString("targetname", "df_master_ppv");
                    kv.SetString("postprocessing", "lighting/postprocessing/basepostprocess_filmic.vpost");
                    kv.SetBool("master", true);
                    kv.SetBool("enableexposure", true);
                    kv.SetFloat("minexposure", spaceportMinExposure);
                    kv.SetFloat("maxexposure", spaceportMaxExposure);
                    kv.SetFloat("exposurespeedup", 1.0f);
                    kv.SetFloat("exposurespeeddown", 1.0f);
                    kv.SetFloat("fadetime", 0.5f);
                    kv.SetInt("spawnflags", 4097);
                    kv.SetBool("startdisabled", false);
                    vol.DispatchSpawn(kv);
                }
            }
            if (vol != null && vol.IsValid)
            {
                spaceportExposureVol = vol;
                vol.Master = true;
                vol.ExposureControl = true;
                vol.MinExposure = spaceportMinExposure;
                vol.MaxExposure = spaceportMaxExposure;
                vol.MinLogExposure = minLog;
                vol.MaxLogExposure = maxLog;
                vol.ExposureFadeSpeedUp = 1.0f;
                vol.ExposureFadeSpeedDown = 1.0f;
                vol.FadeDuration = 0.5f;
                Utilities.SetStateChanged(vol, "CPostProcessingVolume", "m_bMaster");
                Utilities.SetStateChanged(vol, "CPostProcessingVolume", "m_bExposureControl");
                Utilities.SetStateChanged(vol, "CPostProcessingVolume", "m_flMinExposure");
                Utilities.SetStateChanged(vol, "CPostProcessingVolume", "m_flMaxExposure");
                Utilities.SetStateChanged(vol, "CPostProcessingVolume", "m_flMinLogExposure");
                Utilities.SetStateChanged(vol, "CPostProcessingVolume", "m_flMaxLogExposure");
                Utilities.SetStateChanged(vol, "CPostProcessingVolume", "m_flExposureFadeSpeedUp");
                Utilities.SetStateChanged(vol, "CPostProcessingVolume", "m_flExposureFadeSpeedDown");
                Utilities.SetStateChanged(vol, "CPostProcessingVolume", "m_flFadeDuration");
            }

            // 2. CTonemapController2 (env_tonemap_controller) bound directly to every player's CameraServices
            CTonemapController2? tm = spaceportTonemapCtrl;
            if (tm == null || !tm.IsValid)
            {
                tm = Utilities.FindAllEntitiesByDesignerName<CTonemapController2>("env_tonemap_controller")
                    .FirstOrDefault(t => t != null && t.IsValid);
            }
            if (tm == null || !tm.IsValid)
            {
                tm = Utilities.CreateEntityByName<CTonemapController2>("env_tonemap_controller");
                if (tm != null)
                {
                    CEntityKeyValues tkv = new();
                    tkv.SetString("targetname", "df_master_tonemap");
                    tkv.SetBool("master", true);
                    tkv.SetFloat("MinExposure", spaceportMinExposure);
                    tkv.SetFloat("MaxExposure", spaceportMaxExposure);
                    tkv.SetFloat("rate", 1.0f);
                    tm.DispatchSpawn(tkv);
                }
            }
            if (tm != null && tm.IsValid)
            {
                spaceportTonemapCtrl = tm;
                tm.AutoExposureMin = spaceportMinExposure;
                tm.AutoExposureMax = spaceportMaxExposure;
                tm.ExposureAdaptationSpeedUp = 1.0f;
                tm.ExposureAdaptationSpeedDown = 1.0f;
                Utilities.SetStateChanged(tm, "CTonemapController2", "m_flAutoExposureMin");
                Utilities.SetStateChanged(tm, "CTonemapController2", "m_flAutoExposureMax");
                Utilities.SetStateChanged(tm, "CTonemapController2", "m_flExposureAdaptationSpeedUp");
                Utilities.SetStateChanged(tm, "CTonemapController2", "m_flExposureAdaptationSpeedDown");
                try
                {
                    tm.AcceptInput("SetMinExposure", value: spaceportMinExposure.ToString("0.###", System.Globalization.CultureInfo.InvariantCulture));
                    tm.AcceptInput("SetMaxExposure", value: spaceportMaxExposure.ToString("0.###", System.Globalization.CultureInfo.InvariantCulture));
                    tm.AcceptInput("Enable");
                }
                catch { }
            }

            foreach (CCSPlayerController p in GetHumanPlayers())
            {
                BindSpaceportExposureToPlayer(p);
            }
            Log($"EXPOSURE_SET ppv={vol?.Index} tm={tm?.Index} min={spaceportMinExposure:0.00} max={spaceportMaxExposure:0.00} log2={minLog:0.000}/{maxLog:0.000}");
        }
        catch (Exception ex)
        {
            Log("EXPOSURE_ERR " + ex.Message);
        }
    }

    private void CmdSetExposure(CCSPlayerController? caller, CommandInfo info)
    {
        if (info.ArgCount < 2)
        {
            info.ReplyToCommand($"[Exposure] Current: min={spaceportMinExposure:0.00} max={spaceportMaxExposure:0.00} (usage: css_exposure <min> [max])");
            return;
        }
        if (!float.TryParse(info.GetArg(1), System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out float minV))
        {
            info.ReplyToCommand("[Exposure] Invalid min value.");
            return;
        }
        float maxV = minV + 0.25f;
        if (info.ArgCount >= 3 && float.TryParse(info.GetArg(2), System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out float parsedMax))
            maxV = parsedMax;
        ApplySpaceportExposure(minV, maxV);
        info.ReplyToCommand($"[Exposure] Updated master post_processing_volume -> min={spaceportMinExposure:0.00}, max={spaceportMaxExposure:0.00}");
    }

    private static void ApplySpaceportRaidCvars()
    {
        Server.ExecuteCommand(
            "mp_teammates_are_enemies 1; mp_respawn_on_death_t 0; mp_respawn_on_death_ct 0; " +
            "mp_free_armor 0; mp_buy_anywhere 1; mp_buytime 9999; mp_buy_allow_guns 0; mp_buy_allow_grenades 0; " +
            "mp_startmoney 0; mp_maxmoney 0; ff_damage_reduction_grenade_self 1; mp_forcecamera 0; " +
            "mp_death_drop_gun 3; mp_death_drop_grenade 0; mp_death_drop_taser 0; " +
            "mp_death_drop_healthshot 0; mp_death_drop_defuser 0; mp_death_drop_c4 0; " +
            "mp_drop_grenade_enable 0; mp_drop_knife_enable 0; " +
            "mp_autoteambalance 0; mp_limitteams 0; mp_roundtime 35; mp_roundtime_defuse 35; " +
            "ammo_item_limit_healthshot 12; " +
            "ammo_338mag_max 45; ammo_357sig_max 117; ammo_357sig_min_max 108; ammo_357sig_p250_max 117; " +
            "ammo_357sig_small_max 108; ammo_45acp_max 270; ammo_50AE_max 72; ammo_556mm_box_max 1350; " +
            "ammo_556mm_max 315; ammo_556mm_small_max 180; ammo_57mm_max 450; ammo_762mm_max 270; " +
            "ammo_9mm_max 576; ammo_buckshot_max 72; " +
            "net_option SendBufferSize 4194304; net_option SendRateMin 1048576; net_option SendRateMax 4194304; " +
            "net_limit_sv_message_process_time_ms_drop_burst 30000; net_limit_sv_message_process_time_ms_drop_rate_per_sec 30000; " +
            "net_limit_sv_recv_chan_buffer_messages 4000; net_limit_sv_recv_chan_msgs_per_frame 2000; " +
            "net_limit_sv_recv_max_frame_size_kb 256; net_limit_sv_recvbuffer_kb 2048; net_limit_sv_recvbuffer_msg 1000; " +
            "net_message_size_enforce 0;");
    }

    private void RefreshTransmitSplitCache()
    {
        serverOnlyTriggerIndices.Clear();
        splitWave1Indices.Clear();
        splitWave2Indices.Clear();
        try
        {
            Dictionary<string, int> classCounts = new(StringComparer.OrdinalIgnoreCase);
            int splitIdx = 0;
            foreach (CEntityInstance ent in Utilities.GetAllEntities())
            {
                if (ent == null || !ent.IsValid) continue;
                string dn = ent.DesignerName ?? "";
                if (dn.Length == 0) continue;

                classCounts[dn] = classCounts.TryGetValue(dn, out int c) ? c + 1 : 1;
                int entIdx = (int)ent.Index;
                if (entIdx <= 0) continue;

                if (dn.Equals("trigger_hurt", StringComparison.OrdinalIgnoreCase))
                {
                    serverOnlyTriggerIndices.Add(entIdx);
                }
                else if (dn.Equals("func_breakable", StringComparison.OrdinalIgnoreCase)
                    || dn.Equals("prop_door_rotating", StringComparison.OrdinalIgnoreCase)
                    || dn.Equals("func_door", StringComparison.OrdinalIgnoreCase)
                    || dn.Equals("func_door_rotating", StringComparison.OrdinalIgnoreCase)
                    || dn.Equals("prop_dynamic", StringComparison.OrdinalIgnoreCase)
                    || dn.Equals("prop_dynamic_override", StringComparison.OrdinalIgnoreCase)
                    || dn.Equals("prop_physics_multiplayer", StringComparison.OrdinalIgnoreCase)
                    || dn.Equals("prop_physics", StringComparison.OrdinalIgnoreCase)
                    || dn.Equals("point_worldtext", StringComparison.OrdinalIgnoreCase))
                {
                    // Spread visual/interactive map props across 3 packets:
                    // mod 0 -> Packet 1 (immediate), mod 1 -> Packet 2 (+0.31s), mod 2 -> Packet 3 (+0.62s)
                    int bucket = splitIdx++ % 3;
                    if (bucket == 1) splitWave1Indices.Add(entIdx);
                    else if (bucket == 2) splitWave2Indices.Add(entIdx);
                }
            }

            string topClasses = string.Join(",", classCounts
                .OrderByDescending(kv => kv.Value)
                .Take(12)
                .Select(kv => $"{kv.Key}={kv.Value}"));
            Log($"TRANSMIT_CACHE triggers={serverOnlyTriggerIndices.Count} wave1={splitWave1Indices.Count} wave2={splitWave2Indices.Count} top=[{topClasses}]");
        }
        catch (Exception ex)
        {
            Log("TRANSMIT_CACHE ERR " + ex.Message);
        }
    }

    private void OnRaidCheckTransmit(CCheckTransmitInfoList infoList)
    {
        int nowTick = Server.TickCount;
        foreach ((CCheckTransmitInfo info, CCSPlayerController? player) in infoList)
        {
            if (player == null || !player.IsValid || player.IsBot || player.IsHLTV)
                continue;

            int slot = player.Slot;
            if (!clientJoinTick.TryGetValue(slot, out int joinedTick)
                || (clientLastTransmitTick.TryGetValue(slot, out int lastTick) && (nowTick - lastTick) > 64))
            {
                joinedTick = nowTick;
                clientJoinTick[slot] = joinedTick;
                transmitSplitLoggedSlots.Remove(slot);
            }
            clientLastTransmitTick[slot] = nowTick;
            int ageTicks = nowTick - joinedTick;

            // 1. Always strip invisible server-only trigger_hurt volumes from client snapshots
            int strippedTriggers = 0;
            for (int i = 0; i < serverOnlyTriggerIndices.Count; i++)
            {
                int entIdx = serverOnlyTriggerIndices[i];
                if (info.TransmitEntities.Contains(entIdx))
                {
                    info.TransmitEntities.Remove(entIdx);
                    strippedTriggers++;
                }
            }

            // 2. Split initial map entity transmission across 3+ packets so join/full-update stays well below 64 KB!
            //    Packet 1 (ticks 0..19): core world + players + Lobby HUD + wave 0 (1/3 of props/doors/glass)
            //    Packet 2 (tick >= 20):  reveals wave 1 (next 1/3) + Armory HUD
            int deferredWave1 = 0;
            if (ageTicks < 20)
            {
                for (int i = 0; i < splitWave1Indices.Count; i++)
                {
                    int entIdx = splitWave1Indices[i];
                    if (info.TransmitEntities.Contains(entIdx))
                    {
                        info.TransmitEntities.Remove(entIdx);
                        deferredWave1++;
                    }
                }
                if (shopHud != null && shopHud.IsValid)
                    info.TransmitEntities.Remove((int)shopHud.Index);
            }

            //    Packet 3 (tick >= 40): reveals wave 2 (final 1/3) + Inventory HUD
            int deferredWave2 = 0;
            if (ageTicks < 40)
            {
                for (int i = 0; i < splitWave2Indices.Count; i++)
                {
                    int entIdx = splitWave2Indices[i];
                    if (info.TransmitEntities.Contains(entIdx))
                    {
                        info.TransmitEntities.Remove(entIdx);
                        deferredWave2++;
                    }
                }
                if (invHud != null && invHud.IsValid)
                    info.TransmitEntities.Remove((int)invHud.Index);
                if (extractHud != null && extractHud.IsValid)
                    info.TransmitEntities.Remove((int)extractHud.Index);
            }

            //    Packet 4+ (tick >= 64): reveal world loot items 2 at a time every 10 ticks
            int deferredLoot = 0;
            if (worldItems.Count > 0 && ageTicks < 64 + worldItems.Count * 5)
            {
                int allowed = ageTicks < 64 ? 0 : ((ageTicks - 64) / 10 + 1) * 2;
                for (int i = allowed; i < worldItems.Count; i++)
                {
                    WorldLootItem loot = worldItems[i];
                    if (loot.Anchor.IsValid)
                    {
                        int entIdx = (int)loot.Anchor.Index;
                        if (info.TransmitEntities.Contains(entIdx))
                        {
                            info.TransmitEntities.Remove(entIdx);
                            deferredLoot++;
                        }
                    }
                }
            }

            // 3. Duo teammate cyan bonemerge highlight: transmit ONLY to your Duo squadmate (never self or enemies!)
            if (teammateGlows.Count > 0)
            {
                ulong viewerSid = player.SteamID;
                foreach (var kv in teammateGlows)
                {
                    (CDynamicProp relay, CDynamicProp glow) = kv.Value;
                    if (viewerSid != 0 && AreDuoTeammates(viewerSid, kv.Key))
                    {
                        if (relay.IsValid) info.TransmitEntities.Add((int)relay.Index);
                        if (glow.IsValid) info.TransmitEntities.Add((int)glow.Index);
                    }
                    else
                    {
                        if (glow.IsValid) info.TransmitEntities.Remove((int)glow.Index);
                        if (relay.IsValid) info.TransmitEntities.Remove((int)relay.Index);
                    }
                }
            }

            if (transmitSplitLoggedSlots.Add(slot))
            {
                Log($"TRANSMIT_SPLIT_ACTIVE slot={slot} tick={nowTick} strippedTriggers={strippedTriggers} deferredW1={deferredWave1} deferredW2={deferredWave2} deferredLoot={deferredLoot}");
            }
        }
    }

    private void DisableIndoorWaterTriggers()
    {
        try
        {
            int disabled = 0;
            foreach (CBaseEntity ent in Utilities.FindAllEntitiesByDesignerName<CBaseEntity>("trigger_hurt"))
            {
                if (!ent.IsValid) continue;
                string name = ent.Entity?.Name ?? "";
                if (name.EndsWith("v26_water_restored_181", StringComparison.OrdinalIgnoreCase))
                {
                    ent.AcceptInput("Disable");
                    disabled++;
                }
            }
            if (disabled > 0)
                Log($"WATER_INDOOR_DISABLED count={disabled}");
        }
        catch { }
    }

    private HookResult OnRaidPlayerSpawn(EventPlayerSpawn ev, GameEventInfo info)
    {
        CCSPlayerController? p = ev.Userid;
        if (p == null || !p.IsValid || p.IsBot || p.IsHLTV) return HookResult.Continue;
        uint raw = p.EntityHandle.Raw;
        Server.NextFrame(() =>
        {
            if (p.IsValid && p.EntityHandle.Raw == raw && p.PawnIsAlive)
            {
                ApplyDefaultRaidHealth(p);
                BindSpaceportExposureToPlayer(p);
            }
        });
        AddTimer(0.15f, () =>
        {
            if (p.IsValid && p.EntityHandle.Raw == raw && p.PawnIsAlive)
            {
                ApplyDefaultRaidHealth(p);
                BindSpaceportExposureToPlayer(p);
            }
        });
        return HookResult.Continue;
    }

    private HookResult OnRaidRoundStart(EventRoundStart ev, GameEventInfo info)
    {
        if (IsContainerTestMap())
        {
            raidLoopEnabled = false;
            ApplyContainerTestCvars();
            AddTimer(0.45f, () =>
            {
                if (!IsContainerTestMap()) return;
                try { EnsureInventoryHud(out _); } catch { }
                try { EnsureContainerHud(out _); } catch { }
                if (worldContainers.Count == 0 || !worldContainers.Any(c => c.Prop != null && c.Prop.IsValid))
                {
                    SpawnContainerTestGallery();
                }
            });
            return HookResult.Continue;
        }

        ApplySpaceportRaidCvars();
        spaceportExposureVol = null;
        spaceportTonemapCtrl = null;
        ApplySpaceportExposure(spaceportMinExposure, spaceportMaxExposure);
        DisableIndoorWaterTriggers();
        RefreshTransmitSplitCache();

        // If we just ran mp_restartgame 1 to reset the map after a raid, recreate fresh HUDs & re-open Lobby
        if (raidLoopEnabled && raidPhase == RaidPhase.Lobby)
        {
            pendingMapResetToLobby = false;
            AddTimer(0.45f, () =>
            {
                if (raidPhase != RaidPhase.Lobby) return;
                ApplySpaceportRaidCvars();
                DisableIndoorWaterTriggers();
                RefreshTransmitSplitCache();
                try { EnsureInventoryHud(out _); } catch { }
                try { EnsureArmoryHud(out _); } catch { }
                try { EnsureLobbyHud(out _); } catch { }
                try { EnsureExtractHud(out _); } catch { }
                try { EnsureContainerHud(out _); } catch { }
                RollAndSpawnBridgeState("round_reset");

                foreach (CCSPlayerController p in GetHumanPlayers())
                {
                    MoveToSpectatorSafe(p);
                    RefreshSsgBalanceForPlayer(p);
                    OpenLobbyUi(p);
                }
                RefreshAllOpenLobbyUis();
                Log($"RAID_MAP_RESET_COMPLETE match={raidMatchId} humans={GetHumanPlayers().Count}");
            });
            return HookResult.Continue;
        }

        // Recover players, weapons, levers & loot if CS2 triggered a "Game Commencing" round restart after Deploy!
        if (raidLoopEnabled && (raidPhase == RaidPhase.Deploy || raidPhase == RaidPhase.Active))
        {
            int curMatch = raidMatchId;
            AddTimer(0.30f, () =>
            {
                if (raidMatchId != curMatch) return;
                if (raidPhase != RaidPhase.Deploy && raidPhase != RaidPhase.Active) return;

                ApplySpaceportRaidCvars();
                DisableIndoorWaterTriggers();
                EnsureBridgeSpawned("round_recover");
                EnsureExtractionLeversAlive();
                try { EnsureExtractHud(out _); } catch { }

                if (worldItems.Count == 0 && !lootSpawnInProgress)
                    SpawnSpaceportRaidLoot();
                if (worldContainers.Count == 0 && !containerSpawnInProgress)
                    SpawnSpaceportRaidContainers();

                // Re-deliver gear & squad spawns if CS2 round-restarted within 18s of Deploy
                if ((Server.CurrentTime - raidDeployedAt) <= 18.0f)
                {
                    foreach (CCSPlayerController p in GetHumanPlayers())
                    {
                        if (!raidPlayers.TryGetValue(p.SteamID, out RaidParticipant? rp) || !rp.Deployed || !rp.Alive || rp.Extracted || rp.Dead)
                            continue;
                        if (!p.PawnIsAlive) continue;
                        CCSPlayerPawn? pawn = p.PlayerPawn.Value;
                        if (pawn == null || !pawn.IsValid) continue;

                        if (assignedSquadSpawns.TryGetValue(p.SteamID, out var sp))
                            pawn.Teleport(sp.Pos, sp.Ang, new Vector(0, 0, 0));

                        SetPawnFrozen(pawn, frozen: raidPhase == RaidPhase.Deploy);
                        ApplyDefaultRaidHealth(p);
                        StripNonKnifeWeapons(p);
                        GetInventory(p).Clear();
                        lastSyncedHealthshotCount[p.Slot] = 0;

                        if (activeRaidLoadouts.TryGetValue(p.SteamID, out ArmoryCart? loadout))
                            DeliverConfirmedCart(p, loadout, 0, GetSsgBalance(p.SteamID));

                        TryCallDeltaOpsApplyOrDefault(p.Slot);
                        SyncPlayerMediShots(p);
                        EnsureTeammateGlowForPlayer(p);
                    }
                    Log($"RAID_ROUND_RECOVER match={raidMatchId} phase={raidPhase} levers={activeLevers.Count(l => l.Prop != null && l.Prop.IsValid)}");
                }
            });
        }
        return HookResult.Continue;
    }

    private void OnRaidClientDisconnect(int slot)
    {
        CloseLobbyForSlot(slot);
        HideExtractHudForSlot(slot);
        lobbyCaches.Remove(slot);
        lobbyRenderQueues.Remove(slot);
        lobbyRowTargets.Remove(slot);
        extractHudSlots.Remove(slot);
        clientJoinTick.Remove(slot);
        clientLastTransmitTick.Remove(slot);
        transmitSplitLoggedSlots.Remove(slot);
        Log($"RAID_DISCONNECT slot={slot} phase={raidPhase}");

        CCSPlayerController? p = Utilities.GetPlayerFromSlot(slot);
        if (p != null && p.IsValid && !p.IsBot && p.SteamID != 0)
        {
            ulong sid = p.SteamID;
            DestroyTeammateGlow(sid);
            pendingDuoInvites.Remove(sid);
            if (raidPlayers.TryGetValue(sid, out RaidParticipant? rp))
            {
                if (raidPhase == RaidPhase.Active && rp.Alive && !rp.Extracted)
                {
                    rp.Alive = false;
                    rp.Dead = true;
                }
                else if (raidPhase == RaidPhase.Lobby)
                {
                    raidPlayers.Remove(sid);
                }
            }
            RefreshAllOpenLobbyUis();
        }
    }

    // -------------------------------------------------------------------------
    // SPACEPORT LOOT POINTS LOADER
    // -------------------------------------------------------------------------

    private void LoadSpaceportLootPoints()
    {
        lootHoaPoints.Clear();
        lootRedPoints.Clear();
        lootSafePoints.Clear();
        lootGeneralPoints.Clear();

        if (!File.Exists(LootPointsPath))
        {
            Log("LOOT_POINTS missing " + LootPointsPath);
            return;
        }
        try
        {
            byte[] bytes = ReadBounded(LootPointsPath);
            using JsonDocument doc = ItemCatalog.Document(bytes);
            void ReadArr(string prop, List<LootPointDef> dst)
            {
                if (!doc.RootElement.TryGetProperty(prop, out JsonElement arr) || arr.ValueKind != JsonValueKind.Array) return;
                foreach (JsonElement el in arr.EnumerateArray())
                {
                    float x = (float)el.GetProperty("x").GetDouble();
                    float y = (float)el.GetProperty("y").GetDouble();
                    float z = (float)el.GetProperty("z").GetDouble();
                    string lbl = el.TryGetProperty("label", out var l) ? (l.GetString() ?? "") : "";
                    dst.Add(new LootPointDef(x, y, z, lbl));
                }
            }
            ReadArr("hoa", lootHoaPoints);
            ReadArr("red", lootRedPoints);
            ReadArr("safe", lootSafePoints);
            ReadArr("general", lootGeneralPoints);
            Log($"LOOT_POINTS loaded hoa={lootHoaPoints.Count} red={lootRedPoints.Count} safe={lootSafePoints.Count} general={lootGeneralPoints.Count}");
        }
        catch (Exception ex)
        {
            Log("LOOT_POINTS ERR " + ex.Message);
        }
    }

    // -------------------------------------------------------------------------
    // DUO SQUAD HELPERS & ZERO FRIENDLY FIRE
    // -------------------------------------------------------------------------

    private void EnsureTeammateGlowForPlayer(CCSPlayerController player)
    {
        if (!player.IsValid || player.IsBot || player.SteamID == 0 || !player.PawnIsAlive) return;
        ulong sid = player.SteamID;
        DestroyTeammateGlow(sid);

        if (!raidPlayers.TryGetValue(sid, out RaidParticipant? rp)) return;
        if (GetSquadMembers(rp.SquadId).Count < 2) return;

        CCSPlayerPawn? pawn = player.PlayerPawn.Value;
        if (pawn == null || !pawn.IsValid) return;

        try
        {
            string modelName = pawn.CBodyComponent?.SceneNode?.GetSkeletonInstance()?.ModelState.ModelName ?? "";
            if (string.IsNullOrWhiteSpace(modelName))
                modelName = "characters/models/ctm_sas/ctm_sas.vmdl";

            CDynamicProp? relay = Utilities.CreateEntityByName<CDynamicProp>("prop_dynamic");
            CDynamicProp? glow = Utilities.CreateEntityByName<CDynamicProp>("prop_dynamic");
            if (relay == null || !relay.IsValid || glow == null || !glow.IsValid)
            {
                try { if (relay != null && relay.IsValid) relay.Remove(); } catch { }
                try { if (glow != null && glow.IsValid) glow.Remove(); } catch { }
                return;
            }

            relay.Spawnflags = 256u;
            relay.RenderMode = RenderMode_t.kRenderNone;
            relay.SetModel(modelName);
            relay.DispatchSpawn();
            relay.AcceptInput("FollowEntity", pawn, relay, "!activator");

            glow.Spawnflags = 256u;
            glow.Render = Color.FromArgb(1, 255, 255, 255);
            glow.SetModel(modelName);
            glow.DispatchSpawn();
            glow.AcceptInput("FollowEntity", relay, glow, "!activator");

            glow.Glow.GlowColorOverride = Color.FromArgb(255, 40, 215, 255);
            glow.Glow.GlowRange = 50000;
            glow.Glow.GlowRangeMin = 0;
            glow.Glow.GlowTeam = -1;
            glow.Glow.GlowType = 3;
            glow.Glow.Glowing = true;
            Utilities.SetStateChanged(glow, "CBaseModelEntity", "m_Glow");

            teammateGlows[sid] = (relay, glow);
            Log($"TEAMMATE_GLOW_SPAWN steam={sid} squad={rp.SquadId} relay={relay.Index} glow={glow.Index}");
        }
        catch (Exception ex)
        {
            Log($"TEAMMATE_GLOW_ERR steam={sid} {ex.Message}");
        }
    }

    private void DestroyTeammateGlow(ulong steamId)
    {
        if (teammateGlows.Remove(steamId, out var pair))
        {
            try { if (pair.Glow.IsValid) pair.Glow.Remove(); } catch { }
            try { if (pair.Relay.IsValid) pair.Relay.Remove(); } catch { }
        }
    }

    private void DestroyAllTeammateGlows()
    {
        foreach (ulong sid in teammateGlows.Keys.ToList())
            DestroyTeammateGlow(sid);
        teammateGlows.Clear();
    }

    private bool AreDuoTeammates(ulong a, ulong b)
    {
        if (a == 0 || b == 0 || a == b) return false;
        return raidPlayers.TryGetValue(a, out RaidParticipant? pa) &&
               raidPlayers.TryGetValue(b, out RaidParticipant? pb) &&
               pa.SquadId > 0 && pa.SquadId == pb.SquadId;
    }

    private HookResult OnRaidTakeDamagePre(CEntityInstance victimEnt, CTakeDamageInfo dmgInfo)
    {
        try
        {
            if (!victimEnt.IsValid || !string.Equals(victimEnt.DesignerName, "player", StringComparison.Ordinal))
                return HookResult.Continue;

            CCSPlayerPawn? victimPawn = victimEnt.As<CCSPlayerPawn>();
            CCSPlayerController? victim = victimPawn?.OriginalController.Value;
            if (victim == null || !victim.IsValid || victim.IsBot) return HookResult.Continue;

            // Block shallow indoor water trigger_hurt damage (ONLY Ocean & River at Z <= -180 should kill!)
            CBaseEntity? infEnt = dmgInfo.Inflictor.Value;
            CBaseEntity? atkEnt = dmgInfo.Attacker.Value;
            bool isTriggerHurt =
                (infEnt != null && infEnt.IsValid && string.Equals(infEnt.DesignerName, "trigger_hurt", StringComparison.OrdinalIgnoreCase)) ||
                (atkEnt != null && atkEnt.IsValid && string.Equals(atkEnt.DesignerName, "trigger_hurt", StringComparison.OrdinalIgnoreCase));
            if (isTriggerHurt && victimPawn?.AbsOrigin != null && victimPawn.AbsOrigin.Z > -180f)
            {
                dmgInfo.Damage = 0f;
                return HookResult.Handled;
            }

            if (raidPhase != RaidPhase.Active && raidPhase != RaidPhase.Deploy) return HookResult.Continue;

            // Block ALL damage during Deploy freeze
            if (raidPhase == RaidPhase.Deploy)
            {
                dmgInfo.Damage = 0f;
                return HookResult.Handled;
            }

            if (atkEnt == null || !atkEnt.IsValid) return HookResult.Continue;

            CCSPlayerController? attacker = null;
            if (string.Equals(atkEnt.DesignerName, "player", StringComparison.Ordinal))
                attacker = atkEnt.As<CCSPlayerPawn>()?.OriginalController.Value;
            else if (atkEnt is CCSPlayerController ctrl)
                attacker = ctrl;

            // Block Duo teammate friendly fire (self-grenade damage stays 100% enabled because AreDuoTeammates(a,a)==false!)
            if (attacker != null && attacker.IsValid && !attacker.IsBot && AreDuoTeammates(attacker.SteamID, victim.SteamID))
            {
                dmgInfo.Damage = 0f;
                return HookResult.Handled;
            }
        }
        catch { }
        return HookResult.Continue;
    }

    private RaidParticipant EnsureParticipant(CCSPlayerController player)
    {
        if (!raidPlayers.TryGetValue(player.SteamID, out RaidParticipant? rp))
        {
            rp = new RaidParticipant
            {
                SteamId = player.SteamID,
                Name = player.PlayerName,
                SquadId = nextSquadId++,
            };
            raidPlayers[player.SteamID] = rp;
        }
        else
        {
            rp.Name = player.PlayerName;
        }
        return rp;
    }

    private List<RaidParticipant> GetSquadMembers(int squadId) =>
        raidPlayers.Values.Where(r => r.SquadId == squadId).ToList();

    private void MoveToSpectatorSafe(CCSPlayerController player)
    {
        if (!player.IsValid || player.IsBot || player.IsHLTV) return;
        if (player.Team == CsTeam.Spectator) return;
        try
        {
            player.ChangeTeam(CsTeam.Spectator);
        }
        catch { }
    }

    // -------------------------------------------------------------------------
    // JOIN / TEAM / DEATH EVENTS
    // -------------------------------------------------------------------------

    private bool IsLobbyPreGameLocked() => raidLoopEnabled && raidPhase == RaidPhase.Lobby;
    private bool IsArmoryPreGameLocked() => raidLoopEnabled && raidPhase == RaidPhase.Prep;
    private bool IsPreGameUiLocked() => raidLoopEnabled && raidPhase is RaidPhase.Lobby or RaidPhase.OperatorSelect or RaidPhase.Prep;
    private bool IsPlayerPrepConfirmed(ulong steamId) => raidPlayers.TryGetValue(steamId, out var rp) && rp.PrepReady;

    private HookResult OnRaidPlayerConnectFull(EventPlayerConnectFull ev, GameEventInfo info)
    {
        CCSPlayerController? p = ev.Userid;
        if (p == null || !p.IsValid || p.IsBot || p.IsHLTV) return HookResult.Continue;

        InitSsgForConnectingPlayer(p);
        EnsureParticipant(p);
        clientJoinTick[p.Slot] = Server.TickCount;
        Log($"RAID_CONNECT steam={p.SteamID} slot={p.Slot} name={p.PlayerName} phase={raidPhase}");

        if (!raidLoopEnabled) return HookResult.Continue;

        uint pRaw = p.EntityHandle.Raw;
        AddTimer(1.6f, () =>
        {
            if (!p.IsValid || p.EntityHandle.Raw != pRaw) return;
            if (raidPhase is RaidPhase.Lobby or RaidPhase.OperatorSelect or RaidPhase.Prep)
            {
                MoveToSpectatorSafe(p);
                if (raidPhase == RaidPhase.Lobby)
                {
                    OpenLobbyUi(p);
                    foreach (int otherSlot in lobbyOpenSlots.ToArray())
                    {
                        if (otherSlot == p.Slot) continue;
                        CCSPlayerController? op = Utilities.GetPlayerFromSlot(otherSlot);
                        if (op != null && op.IsValid) RenderLobbyForPlayer(op);
                    }
                }
                else if (raidPhase == RaidPhase.OperatorSelect)
                {
                    int rem = Math.Max(1, (int)Math.Ceiling(raidPhaseEndsAt - Server.CurrentTime));
                    TryCallDeltaOpsOpenUi(p.Slot, rem);
                }
                else if (raidPhase == RaidPhase.Prep)
                {
                    OpenArmoryUi(p);
                }
            }
            else if (raidPhase == RaidPhase.Active)
            {
                MoveToSpectatorSafe(p);
                p.PrintToChat("\x04[Spaceport Raid]\x01 A raid is currently in progress. You are spectating until the next Lobby.");
            }
        });

        return HookResult.Continue;
    }

    private HookResult OnRaidPlayerTeam(EventPlayerTeam ev, GameEventInfo info)
    {
        if (!raidLoopEnabled) return HookResult.Continue;
        CCSPlayerController? p = ev.Userid;
        if (p == null || !p.IsValid || p.IsBot || p.IsHLTV) return HookResult.Continue;

        // Keep everyone in Spectator during pre-raid planning & post-raid summary
        if (raidPhase is RaidPhase.Lobby or RaidPhase.OperatorSelect or RaidPhase.Prep or RaidPhase.RaidEnd)
        {
            if (ev.Team != (int)CsTeam.Spectator)
            {
                uint pRaw = p.EntityHandle.Raw;
                Server.NextFrame(() =>
                {
                    if (!p.IsValid || p.EntityHandle.Raw != pRaw) return;
                    if (raidPhase is RaidPhase.Lobby or RaidPhase.OperatorSelect or RaidPhase.Prep or RaidPhase.RaidEnd)
                    {
                        MoveToSpectatorSafe(p);
                        if (raidPhase == RaidPhase.Lobby && !lobbyOpenSlots.Contains(p.Slot))
                            OpenLobbyUi(p);
                    }
                });
            }
        }
        return HookResult.Continue;
    }

    private HookResult OnBlockTacticalAndZeusDrop(CCSPlayerController? player, CommandInfo command)
    {
        if (pluginUnloaded || player == null || !player.IsValid || player.IsBot || player.IsHLTV || !player.PawnIsAlive)
            return HookResult.Continue;
        CBasePlayerWeapon? active = player.PlayerPawn.Value?.WeaponServices?.ActiveWeapon.Value;
        if (active != null && active.IsValid && IsBlockedDeathDropWeapon(active.DesignerName ?? ""))
        {
            return HookResult.Handled;
        }
        return HookResult.Continue;
    }

    private static bool IsBlockedDeathDropWeapon(string dn)
    {
        if (string.IsNullOrEmpty(dn)) return false;
        return dn.Equals("weapon_taser", StringComparison.OrdinalIgnoreCase)
            || dn.Equals("weapon_healthshot", StringComparison.OrdinalIgnoreCase)
            || dn.Equals("weapon_hegrenade", StringComparison.OrdinalIgnoreCase)
            || dn.Equals("weapon_smokegrenade", StringComparison.OrdinalIgnoreCase)
            || dn.Equals("weapon_flashbang", StringComparison.OrdinalIgnoreCase)
            || dn.Equals("weapon_molotov", StringComparison.OrdinalIgnoreCase)
            || dn.Equals("weapon_incgrenade", StringComparison.OrdinalIgnoreCase)
            || dn.Equals("weapon_decoy", StringComparison.OrdinalIgnoreCase)
            || dn.Equals("weapon_c4", StringComparison.OrdinalIgnoreCase)
            || dn.Equals("weapon_breachcharge", StringComparison.OrdinalIgnoreCase)
            || dn.Equals("weapon_bumpmine", StringComparison.OrdinalIgnoreCase)
            || dn.Equals("weapon_shield", StringComparison.OrdinalIgnoreCase)
            || dn.StartsWith("weapon_knife", StringComparison.OrdinalIgnoreCase);
    }

    private static bool IsDroppableFirearm(string dn)
    {
        if (string.IsNullOrEmpty(dn) || !dn.StartsWith("weapon_", StringComparison.OrdinalIgnoreCase)) return false;
        return !IsBlockedDeathDropWeapon(dn);
    }

    private void SweepBlockedDropsNear(Vector center)
    {
        try
        {
            foreach (CEntityInstance ent in Utilities.GetAllEntities())
            {
                if (ent == null || !ent.IsValid) continue;
                string dn = ent.DesignerName ?? "";
                if (!IsBlockedDeathDropWeapon(dn)) continue;
                CBasePlayerWeapon? w = ent.As<CBasePlayerWeapon>();
                if (w == null || !w.IsValid) continue;
                if (w.OwnerEntity.IsValid && w.OwnerEntity.Value != null && w.OwnerEntity.Value.IsValid) continue;
                Vector? pos = w.AbsOrigin;
                if (pos == null) continue;
                float dx = pos.X - center.X, dy = pos.Y - center.Y, dz = pos.Z - center.Z;
                if (dx * dx + dy * dy + dz * dz <= 180f * 180f)
                {
                    try { w.Remove(); } catch { }
                }
            }
        }
        catch { }
    }

    private HookResult OnRaidPlayerDeath(EventPlayerDeath ev, GameEventInfo info)
    {
        CCSPlayerController? victim = ev.Userid;
        if (victim == null || !victim.IsValid || victim.IsBot || victim.IsHLTV) return HookResult.Continue;

        CloseInventoryUi(victim);
        CloseArmoryUi(victim);
        CloseContainerSearchUi(victim);

        CCSPlayerPawn? vPawn = victim.PlayerPawn.Value;
        Vector groundPos = vPawn?.AbsOrigin is { } o
            ? new Vector(o.X, o.Y, o.Z)
            : new Vector(0, 0, 128f);
        QAngle deathAng = vPawn?.AbsRotation is { } a
            ? new QAngle(0, a.Y, 0)
            : new QAngle(0, 0, 0);

        // Guns ONLY drop on death — strip Zeus, tactical grenades, healthshots, and drop any extra carried firearms (e.g. dual primary)
        if (vPawn != null && vPawn.IsValid)
        {
            CPlayer_WeaponServices? ws = vPawn.WeaponServices;
            CCSPlayer_ItemServices? itemSvc = vPawn.ItemServices?.As<CCSPlayer_ItemServices>();
            if (ws != null)
            {
                foreach (CHandle<CBasePlayerWeapon> h in ws.MyWeapons.ToArray())
                {
                    if (!h.IsValid || h.Value == null || !h.Value.IsValid) continue;
                    string dn = h.Value.DesignerName ?? "";
                    if (IsBlockedDeathDropWeapon(dn))
                    {
                        try { h.Value.Remove(); } catch { }
                    }
                    else if (IsDroppableFirearm(dn))
                    {
                        try
                        {
                            EnsureWeaponPhysicalMagLimit(h.Value.As<CCSWeaponBase>());
                            itemSvc?.DropActivePlayerWeapon(h.Value);
                        }
                        catch { }
                    }
                }
            }
        }
        Server.NextFrame(() => SweepBlockedDropsNear(groundPos));
        AddTimer(0.15f, () => SweepBlockedDropsNear(groundPos));

        if (raidPhase != RaidPhase.Active) return HookResult.Continue;
        if (!raidPlayers.TryGetValue(victim.SteamID, out RaidParticipant? rp) || !rp.Alive || rp.Extracted)
            return HookResult.Continue;

        rp.Alive = false;
        rp.Dead = true;
        DestroyTeammateGlow(victim.SteamID);

        PlayerBlockInventory inv = GetInventory(victim);

        // 1. Spawn persistent searchable corpse container (Pockets + Chest Rig + Field Backpack) that stays until next round!
        int corpseItems = inv.Pockets.Items.Count + inv.ChestRig.Items.Count + inv.Backpack.Items.Count;
        int corpseVal = inv.Pockets.TotalValue + inv.ChestRig.TotalValue + inv.Backpack.TotalValue;
        SpawnCorpseContainer(victim.PlayerName, groundPos, deathAng, inv);

        // 2. SAFE BOX (2x2) STAYS PROTECTED -> credit value directly to SSG Balance!
        int safeVal = inv.SafeBox.TotalValue;
        rp.SafeBoxValue = safeVal;
        if (safeVal > 0)
        {
            CreditSsgDirect(victim.SteamID, safeVal, $"Spaceport KIA Safe Box Payout (${safeVal:N0})", $"safebox-{raidMatchId}-{victim.SteamID}");
        }

        // Clear dead player's inventory & zero [X] healthshots
        inv.Clear();
        lastSyncedHealthshotCount[victim.Slot] = 0;

        int newBal = GetSsgBalance(victim.SteamID);
        victim.PrintToChat($"\x02[KIA]\x01 Guns dropped; your body remains searchable ({corpseItems} items, \x07${corpseVal:N0}\x01 in Pockets/Rig/Bag) until next round.");
        if (safeVal > 0)
            victim.PrintToChat($"\x04[SAFE BOX PROTECTED]\x01 \x10+${safeVal:N0}\x01 credited straight to SSG Balance (\x04${newBal:N0}\x01)!");
        else
            victim.PrintToChat("\x08[SAFE BOX]\x01 Your 2x2 Safe Box was empty.");

        Log($"RAID_DEATH steam={victim.SteamID} name={victim.PlayerName} corpseItems={corpseItems} corpseVal={corpseVal} safeVal={safeVal}");

        // Keep dead player on team (do NOT ChangeTeam to Spectator) so CS2 preserves their ragdoll body on the map until next round!
        // With mp_forcecamera 0 & mp_respawn_on_death_ct 0, dead players automatically spectate teammates cleanly.

        CheckRaidCompletionCondition();
        return HookResult.Continue;
    }

    // -------------------------------------------------------------------------
    // 6-PHASE RAID LOOP TICK & TRANSITIONS
    // -------------------------------------------------------------------------

    private void OnRaidLoopOneSecondTick()
    {
        TickSsgAutoPoll();
        if (!raidLoopEnabled) return;
        float now = Server.CurrentTime;
        List<CCSPlayerController> humans = GetHumanPlayers();

        if (raidPhase == RaidPhase.Lobby)
        {
            if (pendingMapResetToLobby)
                return;
            // Keep everyone in Spectator with Lobby UI locked open
            foreach (CCSPlayerController p in humans)
            {
                EnsureParticipant(p);
                if (p.Team != CsTeam.Spectator)
                    MoveToSpectatorSafe(p);
                if (!lobbyOpenSlots.Contains(p.Slot))
                    OpenLobbyUi(p);
            }
            if (humans.Count > 0 && humans.All(h => !IsPlayerLinkGateOpen(h.SteamID) && raidPlayers.TryGetValue(h.SteamID, out var rp) && rp.LobbyReady))
            {
                BeginOperatorSelectPhase();
            }
            else if (lobbyOpenSlots.Count > 0)
            {
                RefreshAllOpenLobbyUis();
            }
            return;
        }

        if (raidPhase == RaidPhase.OperatorSelect)
        {
            foreach (CCSPlayerController p in humans)
            {
                if (p.Team != CsTeam.Spectator) MoveToSpectatorSafe(p);
            }

            int rem = Math.Max(0, (int)Math.Ceiling(raidPhaseEndsAt - now));
            foreach (CCSPlayerController p in humans)
                TryCallDeltaOpsSetCountdown(p.Slot, rem);

            bool allConfirmed = humans.Count > 0 && humans.All(h => TryCallDeltaOpsHasConfirmed(h.SteamID));
            if (allConfirmed || now >= raidPhaseEndsAt)
            {
                foreach (CCSPlayerController p in humans)
                    TryCallDeltaOpsApplyOrDefault(p.Slot);
                BeginPrepArmoryPhase();
            }
            return;
        }

        if (raidPhase == RaidPhase.Prep)
        {
            foreach (CCSPlayerController p in humans)
            {
                if (p.Team != CsTeam.Spectator) MoveToSpectatorSafe(p);
                if (!shopSessions.ContainsKey(p.Slot)) OpenArmoryUi(p);
            }

            int rem = Math.Max(0, (int)Math.Ceiling(raidPhaseEndsAt - now));
            if (rem != lastPhaseAnnouncedSec && (rem == 30 || rem == 15 || rem <= 5))
            {
                lastPhaseAnnouncedSec = rem;
                Server.PrintToChatAll($"\x04[Spaceport Raid]\x01 Armory Prep ends in \x10{rem}s\x01 — click \x04CONFIRM LOADOUT\x01!");
            }

            bool allReady = humans.Count > 0 && humans.All(h => raidPlayers.TryGetValue(h.SteamID, out var rp) && rp.PrepReady);
            if (allReady || now >= raidPhaseEndsAt)
            {
                BeginDeployPhase();
            }
            return;
        }

        if (raidPhase == RaidPhase.Deploy)
        {
            int rem = Math.Max(0, (int)Math.Ceiling(raidPhaseEndsAt - now));
            if (rem != lastPhaseAnnouncedSec && rem > 0)
            {
                lastPhaseAnnouncedSec = rem;
                foreach (CCSPlayerController p in humans)
                    p.PrintToCenter($"DEPLOYING TO SPACEPORT IN {rem}...");
            }
            if (now >= raidPhaseEndsAt)
            {
                BeginActiveRaidPhase();
            }
            return;
        }

        if (raidPhase == RaidPhase.Active)
        {
            EnsureExtractionLeversAlive();

            // Extraction countdown handling & native ExtractHud overlay update
            if (extractionOpen)
            {
                int extRem = Math.Max(0, (int)Math.Ceiling(extractionEndsAt - now));
                if (extRem == 0)
                {
                    CompleteExtractionWindow();
                }
                else
                {
                    UpdateExtractHudForAllPlayers(extRem);
                    if (extRem == 60 || extRem == 30 || extRem == 10)
                    {
                        Server.PrintToChatAll($"\x04[EXTRACTION]\x01 Central Square Helipad departs in \x10{extRem}s\x01!");
                    }
                }
            }
            else if (extractHudSlots.Count > 0)
            {
                HideExtractHudForAllPlayers();
            }

            // 30-minute raid clock
            int raidRem = Math.Max(0, (int)Math.Ceiling(raidPhaseEndsAt - now));
            if (raidRem == 300 || raidRem == 60)
            {
                Server.PrintToChatAll($"\x02[RAID TIMER]\x01 \x10{raidRem / 60} minute(s)\x01 remaining! Pull 2 levers and reach Central Square Helipad!");
            }
            if (now >= raidPhaseEndsAt)
            {
                EndRaid(timedOut: true);
                return;
            }

            CheckRaidCompletionCondition();
            return;
        }

        if (raidPhase == RaidPhase.RaidEnd)
        {
            if (now >= raidPhaseEndsAt)
            {
                ReturnToLobbyPhase();
            }
        }
    }

    private void BeginOperatorSelectPhase()
    {
        List<CCSPlayerController> humans = GetHumanPlayers();
        if (humans.Count == 0) return;

        CloseAllLobbyUis(destroyHud: false);
        raidPhase = RaidPhase.OperatorSelect;
        raidPhaseEndsAt = Server.CurrentTime + OperatorSelectDurationSec;
        lastPhaseAnnouncedSec = -1;

        TryCallDeltaOpsResetConfirmed();

        Server.PrintToChatAll($"\x04[Spaceport Raid]\x01 \x10PHASE 2/3 — OPERATOR SELECT\x01 ({OperatorSelectDurationSec}s, still in Spectator). Pick your Operator & click CONFIRM!");
        foreach (CCSPlayerController p in humans)
        {
            RaidParticipant rp = EnsureParticipant(p);
            rp.PrepReady = false;
            rp.Deployed = false;
            rp.Alive = false;
            rp.Extracted = false;
            rp.Dead = false;
            rp.ExtractedValue = 0;
            rp.SafeBoxValue = 0;
            MoveToSpectatorSafe(p);
            TryCallDeltaOpsOpenUi(p.Slot, OperatorSelectDurationSec);
        }
        Log($"RAID_PHASE OperatorSelect match={raidMatchId} players={humans.Count}");
    }

    private void BeginPrepArmoryPhase()
    {
        List<CCSPlayerController> humans = GetHumanPlayers();
        if (humans.Count == 0) { ReturnToLobbyPhase(); return; }

        raidPhase = RaidPhase.Prep;
        raidPhaseEndsAt = Server.CurrentTime + PrepArmoryDurationSec;
        lastPhaseAnnouncedSec = -1;

        Server.PrintToChatAll($"\x04[Spaceport Raid]\x01 \x10PHASE 3/3 — ARMORY LOADOUT PREP\x01 ({PrepArmoryDurationSec}s, Spectator). Buy gear & click CONFIRM LOADOUT (or type !ready)!");
        foreach (CCSPlayerController p in humans)
        {
            TryCallDeltaOpsCloseUi(p.Slot);
            MoveToSpectatorSafe(p);
            RefreshSsgBalanceForPlayer(p);
            OpenArmoryUi(p);
        }
        Log($"RAID_PHASE Prep match={raidMatchId} players={humans.Count}");
    }

    private void OnPlayerPrepConfirmed(CCSPlayerController player)
    {
        if (raidPhase != RaidPhase.Prep) return;
        RaidParticipant rp = EnsureParticipant(player);
        rp.PrepReady = true;
        List<CCSPlayerController> humans = GetHumanPlayers();
        int readyCnt = humans.Count(h => raidPlayers.TryGetValue(h.SteamID, out var r) && r.PrepReady);
        Server.PrintToChatAll($"\x04[Armory]\x01 {player.PlayerName} is ready to deploy (\x10{readyCnt}/{humans.Count}\x01).");
        if (humans.Count > 0 && readyCnt >= humans.Count)
        {
            BeginDeployPhase();
        }
    }

    private void BeginDeployPhase()
    {
        List<CCSPlayerController> humans = GetHumanPlayers();
        if (humans.Count == 0) { ReturnToLobbyPhase(); return; }

        CloseAllLobbyUis(destroyHud: false);
        CloseAllArmoryUis(destroyHud: false);
        CloseAllInventoryUis(destroyHud: false);
        foreach (CCSPlayerController p in humans) TryCallDeltaOpsCloseUi(p.Slot);

        ResetWorldState();
        DestroyActiveLevers();

        raidPhase = RaidPhase.Deploy;
        raidDeployedAt = Server.CurrentTime;
        raidPhaseEndsAt = Server.CurrentTime + DeployFreezeDurationSec;
        lastPhaseAnnouncedSec = -1;
        extractionOpen = false;
        leversPulledCount = 0;
        lootSpawnInProgress = false;
        activeRaidLoadouts.Clear();
        assignedSquadSpawns.Clear();

        // Configure Spaceport Extraction FFA + Duo rules ([B] opens Inventory; self-HE enabled; native CS2 buying blocked)
        ApplySpaceportRaidCvars();
        spaceportExposureVol = null;
        spaceportTonemapCtrl = null;
        ApplySpaceportExposure(spaceportMinExposure, spaceportMaxExposure);
        DisableIndoorWaterTriggers();
        RefreshTransmitSplitCache();

        // Assign distinct verified Spaceport spawns per Squad (duos share spawn!)
        Random rng = new();
        SpawnPointDef[] shuffledSpawns = SpaceportSpawns.OrderBy(_ => rng.Next()).ToArray();
        Dictionary<int, SpawnPointDef> squadSpawns = new();
        int spawnIdx = 0;

        foreach (CCSPlayerController p in humans)
        {
            RaidParticipant rp = EnsureParticipant(p);
            if (!squadSpawns.TryGetValue(rp.SquadId, out SpawnPointDef? sp))
            {
                sp = shuffledSpawns[spawnIdx % shuffledSpawns.Length];
                squadSpawns[rp.SquadId] = sp;
                spawnIdx++;
            }
        }

        Dictionary<int, int> squadSlotOffset = new();
        foreach (CCSPlayerController p in humans)
        {
            RaidParticipant rp = EnsureParticipant(p);
            rp.Deployed = true;
            rp.Alive = true;
            rp.Extracted = false;
            rp.Dead = false;
            rp.ExtractedValue = 0;
            rp.SafeBoxValue = 0;

            PlayerBlockInventory inv = GetInventory(p);
            inv.Clear();
            lastSyncedHealthshotCount[p.Slot] = 0;

            SpawnPointDef baseSp = squadSpawns[rp.SquadId];
            int memberIdx = squadSlotOffset.TryGetValue(rp.SquadId, out int c) ? c : 0;
            squadSlotOffset[rp.SquadId] = memberIdx + 1;

            float offsetRad = (baseSp.Yaw + 90f) * MathF.PI / 180f;
            float dx = memberIdx == 0 ? 0f : MathF.Cos(offsetRad) * 52f;
            float dy = memberIdx == 0 ? 0f : MathF.Sin(offsetRad) * 52f;
            Vector targetPos = new(baseSp.X + dx, baseSp.Y + dy, baseSp.Z + 8f);
            QAngle targetAng = new(0f, baseSp.Yaw, 0f);
            ulong sid = p.SteamID;
            assignedSquadSpawns[sid] = (targetPos, targetAng);
            if (stagedDeployCarts.Remove(sid, out ArmoryCart? staged))
            {
                int stagedTotal = staged.TotalCost();
                if (stagedTotal > 0)
                {
                    string deployKey = $"deploy-{raidMatchId}-{sid}";
                    if (TryDebitSsgDirect(sid, stagedTotal, $"Spaceport Raid #{raidMatchId} Loadout (${stagedTotal:N0})", deployKey))
                    {
                        activeRaidLoadouts[sid] = staged.Clone();
                        int newBal = GetSsgBalance(sid);
                        p.PrintToChat($"\x04[SSG Wallet]\x01 Raid started — deducted \x10${stagedTotal:N0}\x01 for loadout (Balance: \x04${newBal:N0}\x01).");
                    }
                    else
                    {
                        activeRaidLoadouts.Remove(sid);
                        p.PrintToChat($"\x02[SSG Wallet]\x01 Could not deduct \x10${stagedTotal:N0}\x01 at raid start (balance ${GetSsgBalance(sid):N0}) — deploying light.");
                    }
                }
                else
                {
                    activeRaidLoadouts.Remove(sid);
                }
            }

            p.ChangeTeam(CsTeam.CounterTerrorist);
            uint pRaw = p.EntityHandle.Raw;
            int curMatch = raidMatchId;

            AddTimer(0.15f, () =>
            {
                if (raidMatchId != curMatch || !p.IsValid || p.EntityHandle.Raw != pRaw) return;
                p.Respawn();
                AddTimer(0.20f, () =>
                {
                    if (raidMatchId != curMatch || !p.IsValid || p.EntityHandle.Raw != pRaw || !p.PawnIsAlive) return;
                    CCSPlayerPawn? pawn = p.PlayerPawn.Value;
                    if (pawn == null || !pawn.IsValid) return;

                    // Apply default 200 HP & strip default starting pistol so only confirmed Armory loadout + knife are carried
                    ApplyDefaultRaidHealth(p);
                    StripNonKnifeWeapons(p);

                    pawn.Teleport(targetPos, targetAng, new Vector(0, 0, 0));
                    SetPawnFrozen(pawn, frozen: raidPhase == RaidPhase.Deploy);

                    if (activeRaidLoadouts.TryGetValue(sid, out ArmoryCart? loadout))
                    {
                        DeliverConfirmedCart(p, loadout, 0, GetSsgBalance(sid));
                    }
                    TryCallDeltaOpsApplyOrDefault(p.Slot);
                    SyncPlayerMediShots(p);
                    EnsureTeammateGlowForPlayer(p);
                });
            });
        }

        // Stagger extraction levers (+0.6s) and world loot (+2.5s) after Deploy so no single tick ever spikes netchan!
        int deployMatch = raidMatchId;
        AddTimer(0.6f, () =>
        {
            if (raidMatchId == deployMatch && (raidPhase == RaidPhase.Deploy || raidPhase == RaidPhase.Active))
                SpawnAllExtractionLevers();
        });
        AddTimer(2.5f, () =>
        {
            if (raidMatchId == deployMatch && (raidPhase == RaidPhase.Deploy || raidPhase == RaidPhase.Active))
                SpawnSpaceportRaidLoot();
        });
        AddTimer(4.0f, () =>
        {
            if (raidMatchId == deployMatch && (raidPhase == RaidPhase.Deploy || raidPhase == RaidPhase.Active))
                SpawnSpaceportRaidContainers();
        });

        Server.PrintToChatAll($"\x04[Spaceport Raid]\x01 Deploying squads to Spaceport! \x10{DeployFreezeDurationSec}s\x01 tactical freeze...");
        Log($"RAID_PHASE Deploy match={raidMatchId} squads={squadSpawns.Count} players={humans.Count}");
    }

    private void BeginActiveRaidPhase()
    {
        raidPhase = RaidPhase.Active;
        raidPhaseEndsAt = Server.CurrentTime + ActiveRaidDurationSec;
        lastPhaseAnnouncedSec = -1;

        foreach (CCSPlayerController p in GetHumanPlayers())
        {
            if (p.PawnIsAlive && p.PlayerPawn.Value is { IsValid: true } pawn)
                SetPawnFrozen(pawn, frozen: false);
            p.PrintToCenter("RAID LIVE — LOOT SPACEPORT & PULL 2 LEVERS TO EXTRACT!");
        }

        Server.PrintToChatAll("\x04==========================================");
        Server.PrintToChatAll("\x04[SPACEPORT RAID LIVE]\x01 30:00 on the clock!");
        if (IsDynamicBridgeMap())
            Server.PrintToChatAll(GetBridgeStatusChatLine());
        Server.PrintToChatAll("\x10• Objective:\x01 Loot Spaceport, pull any \x042 of 4 Extraction Levers [E]\x01 (Blue Room, Centrifuge, Black Chamber, Buoyancy Lab) -> Extract at Central Square Helipad!");
        Server.PrintToChatAll("\x10• Controls:\x01 \x04[B]\x01 Bag (6x9 + 2x2 Safe Box) | \x04[X]\x01 MediShot | \x04[Middle Mouse]\x01 Operator Ability | \x04[E]\x01 Pick up / Pull Lever");
        Server.PrintToChatAll("\x04==========================================");
        Log($"RAID_PHASE Active match={raidMatchId} levers={activeLevers.Count} worldLoot={worldItems.Count}");
    }

    private void CheckRaidCompletionCondition()
    {
        if (raidPhase != RaidPhase.Active) return;
        int aliveCount = raidPlayers.Values.Count(r => r.Deployed && r.Alive && !r.Extracted && !r.Dead);
        if (aliveCount <= 0 && raidPlayers.Values.Any(r => r.Deployed))
        {
            EndRaid(timedOut: false);
        }
    }

    private void EndRaid(bool timedOut)
    {
        if (raidPhase == RaidPhase.RaidEnd) return;
        raidPhase = RaidPhase.RaidEnd;
        raidPhaseEndsAt = Server.CurrentTime + RaidEndSummarySec;
        extractionOpen = false;
        HideExtractHudForAllPlayers();

        // Handle any MIA players on timeout: Safe Box stays protected, unextracted bag lost
        if (timedOut)
        {
            foreach (CCSPlayerController p in GetHumanPlayers())
            {
                if (!raidPlayers.TryGetValue(p.SteamID, out RaidParticipant? rp) || !rp.Alive || rp.Extracted) continue;
                rp.Alive = false;
                PlayerBlockInventory inv = GetInventory(p);
                int safeVal = inv.SafeBox.TotalValue;
                rp.SafeBoxValue = safeVal;
                if (safeVal > 0)
                    CreditSsgDirect(p.SteamID, safeVal, $"Spaceport MIA Safe Box Payout (${safeVal:N0})", $"mia-{raidMatchId}-{p.SteamID}");
                inv.Clear();
                MoveToSpectatorSafe(p);
                p.PrintToChat($"\x02[MIA — RAID EXPIRED]\x01 Safe Box protected: \x10+${safeVal:N0}\x01 credited to SSG Balance.");
            }
        }

        List<RaidParticipant> deployed = raidPlayers.Values.Where(r => r.Deployed).ToList();
        RaidParticipant? mvp = deployed.OrderByDescending(r => r.ExtractedValue).FirstOrDefault(r => r.ExtractedValue > 0);

        Server.PrintToChatAll("\x04==========================================");
        Server.PrintToChatAll(timedOut ? "\x02[RAID ENDED — TIME EXPIRED]" : "\x04[SPACEPORT RAID COMPLETE]");
        if (mvp != null)
            Server.PrintToChatAll($"\x10★ GLOBAL MVP:\x01 \x04{mvp.Name}\x01 — Extracted \x10${mvp.ExtractedValue:N0}\x01!");
        foreach (RaidParticipant rp in deployed.OrderByDescending(r => r.ExtractedValue))
        {
            string tag = rp.Extracted ? $"\x04EXTRACTED ${rp.ExtractedValue:N0}\x01"
                : rp.Dead ? $"\x02KIA\x01 (Safe Box: \x10${rp.SafeBoxValue:N0}\x01)"
                : $"\x08MIA\x01 (Safe Box: \x10${rp.SafeBoxValue:N0}\x01)";
            Server.PrintToChatAll($"  • {rp.Name} [Squad #{rp.SquadId}]: {tag}");
        }
        Server.PrintToChatAll($"\x08Returning to Spectator Squad Lobby in {RaidEndSummarySec}s...");
        Server.PrintToChatAll("\x04==========================================");
        Log($"RAID_PHASE RaidEnd match={raidMatchId} timedOut={timedOut} mvp={mvp?.Name ?? "none"} mvpVal={mvp?.ExtractedValue ?? 0}");
    }

    private void ReturnToLobbyPhase()
    {
        DestroyAllTeammateGlows();
        ResetWorldState();
        DestroyActiveLevers();
        ClearWorldContainers();
        containerSpawnInProgress = false;
        CloseAllContainerUis(destroyHud: true);
        CloseAllInventoryUis(destroyHud: true);
        CloseAllArmoryUis(destroyHud: true);
        CloseAllLobbyUis(destroyHud: true);
        CloseAllExtractHuds(destroyHud: true);
        stagedDeployCarts.Clear();
        activeRaidLoadouts.Clear();
        assignedSquadSpawns.Clear();
        pendingDuoInvites.Clear();
        lootSpawnInProgress = false;

        raidMatchId++;
        raidPhase = RaidPhase.Lobby;
        extractionOpen = false;
        leversPulledCount = 0;
        pendingMapResetToLobby = true;

        foreach (RaidParticipant rp in raidPlayers.Values)
        {
            rp.LobbyReady = false;
            rp.PrepReady = false;
            rp.Deployed = false;
            rp.Alive = false;
            rp.Extracted = false;
            rp.Dead = false;
            rp.ExtractedValue = 0;
            rp.SafeBoxValue = 0;
        }

        foreach (CCSPlayerController p in GetHumanPlayers())
        {
            TryCallDeltaOpsCloseUi(p.Slot);
            GetInventory(p).Clear();
            MoveToSpectatorSafe(p);
        }

        // Full CS2 map entity reset (closes all doors, restores broken glass, clears dropped weapons & physics props)
        // without disconnecting any clients; OnRaidRoundStart recreates HUDs & re-opens Spectator Lobby.
        Server.ExecuteCommand("mp_restartgame 1");
        Log($"RAID_PHASE Lobby match={raidMatchId} mapReset=mp_restartgame");

        int resetMatch = raidMatchId;
        AddTimer(2.2f, () =>
        {
            if (raidMatchId != resetMatch || raidPhase != RaidPhase.Lobby || !pendingMapResetToLobby)
                return;
            pendingMapResetToLobby = false;
            ApplySpaceportRaidCvars();
            DisableIndoorWaterTriggers();
            RefreshTransmitSplitCache();
            try { EnsureInventoryHud(out _); } catch { }
            try { EnsureArmoryHud(out _); } catch { }
            try { EnsureLobbyHud(out _); } catch { }
            try { EnsureExtractHud(out _); } catch { }
            try { EnsureContainerHud(out _); } catch { }
            RollAndSpawnBridgeState("reset_fallback");
            foreach (CCSPlayerController p in GetHumanPlayers())
            {
                MoveToSpectatorSafe(p);
                RefreshSsgBalanceForPlayer(p);
                OpenLobbyUi(p);
            }
            RefreshAllOpenLobbyUis();
            Log($"RAID_MAP_RESET_FALLBACK match={raidMatchId}");
        });
    }

    // -------------------------------------------------------------------------
    // 4 ANIMATED DELTA FORCE EXTRACTION LEVERS & CENTRAL SQUARE EXTRACTION
    // -------------------------------------------------------------------------

    private void SpawnLeverEntity(LeverEntityState st)
    {
        try
        {
            // prop_dynamic_override + DispatchSpawn() BEFORE SetModel() guarantees rendering in CS2!
            CDynamicProp? prop = Utilities.CreateEntityByName<CDynamicProp>("prop_dynamic_override");
            if (prop != null && prop.IsValid)
            {
                prop.UseAnimGraph = false;
                prop.DispatchSpawn();
                prop.SetModel(ExtractLeverModel);
                prop.Teleport(new Vector(st.Spot.X, st.Spot.Y, st.Spot.Z), new QAngle(0f, st.Spot.Yaw, 0f), new Vector(0f, 0f, 0f));
                string idleSeq = st.Pulled ? "idle_down" : "idle_up";
                prop.AcceptInput("SetIdleAnimationNotLooping", value: idleSeq);
                prop.AcceptInput("SetAnimationNotLooping", value: idleSeq);
                st.Prop = prop;
                st.PropRaw = prop.EntityHandle.Raw;
                Log($"LEVER_ENT id={st.Spot.Id} name={st.Spot.Name} idx={prop.Index} pulled={st.Pulled} pos=({st.Spot.X:0.#},{st.Spot.Y:0.#},{st.Spot.Z:0.#})");
            }
        }
        catch (Exception ex)
        {
            Log($"LEVER_SPAWN_ERR id={st.Spot.Id} {ex.Message}");
        }
    }

    private void SpawnAllExtractionLevers()
    {
        DestroyActiveLevers();
        foreach (LeverSpotDef spot in SpaceportLevers)
        {
            LeverEntityState st = new() { Spot = spot };
            SpawnLeverEntity(st);
            activeLevers.Add(st);
        }
        Log($"LEVERS_SPAWNED count={activeLevers.Count(l => l.Prop != null && l.Prop.IsValid)}");
    }

    private void EnsureExtractionLeversAlive()
    {
        if (activeLevers.Count == 0)
        {
            SpawnAllExtractionLevers();
            return;
        }
        foreach (LeverEntityState l in activeLevers)
        {
            if (l.Prop == null || !l.Prop.IsValid || l.Prop.EntityHandle.Raw != l.PropRaw)
            {
                SpawnLeverEntity(l);
            }
        }
    }

    private void DestroyActiveLevers()
    {
        foreach (LeverEntityState l in activeLevers)
        {
            try
            {
                if (l.Prop != null && l.Prop.IsValid && l.Prop.EntityHandle.Raw == l.PropRaw)
                    l.Prop.Remove();
            }
            catch { }
        }
        activeLevers.Clear();
    }

    /// <summary>
    /// Called on fresh [E] press in OnTick BEFORE world loot pickup.
    /// Returns true if player pulled an extraction lever.
    /// </summary>
    private bool TryHandleLeverInteract(CCSPlayerController player, CCSPlayerPawn pawn)
    {
        if (raidPhase != RaidPhase.Active || activeLevers.Count == 0 || pawn.AbsOrigin == null)
            return false;

        Vector pPos = pawn.AbsOrigin;
        LeverEntityState? nearest = null;
        float bestDistSq = 118f * 118f;

        foreach (LeverEntityState l in activeLevers)
        {
            if (l.Pulled) continue;
            float dx = l.Spot.X - pPos.X;
            float dy = l.Spot.Y - pPos.Y;
            float dz = (l.Spot.Z + 18f) - (pPos.Z + 36f);
            float dSq = dx * dx + dy * dy + dz * dz;
            if (dSq < bestDistSq)
            {
                bestDistSq = dSq;
                nearest = l;
            }
        }

        if (nearest == null) return false;
        PullLever(nearest, player.PlayerName);
        return true;
    }

    private void PullLever(LeverEntityState lever, string actorName)
    {
        if (lever.Pulled) return;
        lever.Pulled = true;
        lever.PulledBy = actorName;
        leversPulledCount++;

        if (lever.Prop != null && lever.Prop.IsValid && lever.Prop.EntityHandle.Raw == lever.PropRaw)
        {
            CDynamicProp p = lever.Prop;
            uint raw = lever.PropRaw;
            try
            {
                p.AcceptInput("SetIdleAnimationNotLooping", value: "idle_down");
                p.AcceptInput("SetAnimationNotLooping", value: "pull_down");
                AddTimer(3.18f, () =>
                {
                    if (p.IsValid && p.EntityHandle.Raw == raw)
                        p.AcceptInput("SetAnimationNotLooping", value: "idle_down");
                });
            }
            catch { }
        }

        Log($"LEVER_PULLED id={lever.Spot.Id} name={lever.Spot.Name} by={actorName} count={leversPulledCount}");

        if (!extractionOpen && leversPulledCount < 2)
        {
            Server.PrintToChatAll($"\x10⚡ [EXTRACTION LEVER 1/2]\x01 \x04{actorName}\x01 pulled \x10{lever.Spot.Name}\x01! Pull 1 more lever to unlock Central Square Extraction!");
        }
        else if (!extractionOpen && leversPulledCount >= 2)
        {
            extractionOpen = true;
            extractionEndsAt = Server.CurrentTime + ExtractionCountdownSec;
            UpdateExtractHudForAllPlayers(ExtractionCountdownSec);
            Server.PrintToChatAll($"\x04🚨 [EXTRACTION OPEN — 5:00]\x01 \x04{actorName}\x01 pulled \x10{lever.Spot.Name}\x01 (2/2)!");
            Server.PrintToChatAll("\x04[EXTRACTION]\x01 Head to \u0010Central Square Helipad\x01! Stay inside the green extraction zone when the countdown hits 0:00 to extract!");
        }
        else
        {
            Server.PrintToChatAll($"\x10⚡ [LEVER]\x01 {actorName} pulled {lever.Spot.Name} ({leversPulledCount}/4 pulled).");
        }
    }

    private (int state, int seconds) QueryExtractHudState(int slot)
    {
        if (raidPhase != RaidPhase.Active || !extractionOpen) return (-1, 0);
        int rem = Math.Max(0, (int)Math.Ceiling(extractionEndsAt - Server.CurrentTime));
        if (rem <= 0) return (-1, 0);

        CCSPlayerController? p = Utilities.GetPlayerFromSlot(slot);
        if (p == null || !p.IsValid || !p.PawnIsAlive || p.PlayerPawn.Value?.AbsOrigin is not { } pos)
            return (-1, 0);

        bool insideExtract = PointInPolygon(pos.X, pos.Y, ExtractionPoly);
        return (insideExtract ? 1 : 0, rem);
    }

    private void CompleteExtractionWindow()
    {
        if (!extractionOpen) return;
        extractionOpen = false;
        HideExtractHudForAllPlayers();

        int extractedNow = 0;
        foreach (CCSPlayerController p in GetHumanPlayers())
        {
            if (!p.PawnIsAlive || p.PlayerPawn.Value?.AbsOrigin is not { } pos) continue;
            if (!raidPlayers.TryGetValue(p.SteamID, out RaidParticipant? rp) || !rp.Alive || rp.Extracted) continue;

            if (PointInPolygon(pos.X, pos.Y, ExtractionPoly))
            {
                ExtractPlayerNow(p, rp);
                extractedNow++;
            }
            else
            {
                p.PrintToChat("\x02[EXTRACTION MISSED]\x01 Central Square Helipad departed without you! Pull 2 levers again to call another extraction.");
            }
        }

        if (extractedNow == 0)
            Server.PrintToChatAll("\x08[EXTRACTION]\x01 Helipad departed with 0 operators.");

        CheckRaidCompletionCondition();

        // If raid is still active with players left, reset levers after 15s (bCanReset=true in DF Spaceport!)
        if (raidPhase == RaidPhase.Active)
        {
            AddTimer(15.0f, () =>
            {
                if (raidPhase != RaidPhase.Active || extractionOpen) return;
                leversPulledCount = 0;
                foreach (LeverEntityState l in activeLevers)
                {
                    l.Pulled = false;
                    l.PulledBy = "";
                    if (l.Prop != null && l.Prop.IsValid && l.Prop.EntityHandle.Raw == l.PropRaw)
                        try
                        {
                            l.Prop.AcceptInput("SetIdleAnimationNotLooping", value: "idle_up");
                            l.Prop.AcceptInput("SetAnimationNotLooping", value: "idle_up");
                        }
                        catch { }
                }
                Server.PrintToChatAll("\x10⚡ [EXTRACTION RESET]\x01 All 4 Spaceport Extraction Levers have reset and can be pulled again!");
            });
        }
    }

    private void ExtractPlayerNow(CCSPlayerController player, RaidParticipant rp)
    {
        CloseInventoryUi(player);
        CloseArmoryUi(player);
        DestroyTeammateGlow(player.SteamID);

        PlayerBlockInventory inv = GetInventory(player);
        int lootValue = inv.TotalValue;
        int itemCount = inv.AllContainers.Sum(c => c.Items.Count);

        // Credit carried guns + remaining paid mags AND remove all weapons BEFORE MoveToSpectatorSafe so zero guns drop!
        (int gunValue, int ammoValue, int gunCount) = EvaluateAndStripExtractedWeapons(player);
        int totalPayout = lootValue + gunValue + ammoValue;

        rp.Alive = false;
        rp.Extracted = true;
        rp.ExtractedValue = totalPayout;

        if (totalPayout > 0)
        {
            CreditSsgDirect(player.SteamID, totalPayout, $"Spaceport Extraction Payout (Loot ${lootValue:N0}, Gear ${gunValue + ammoValue:N0})", $"extract-{raidMatchId}-{player.SteamID}");
        }

        inv.Clear();
        lastSyncedHealthshotCount[player.Slot] = 0;

        int newBal = GetSsgBalance(player.SteamID);
        player.PrintToCenter($"EXTRACTED! +${totalPayout:N0} CREDITED TO SSG BALANCE");
        string gearNote = gunCount > 0 ? $" + {gunCount} gun(s) (\x10${gunValue:N0}\x01 + \x10${ammoValue:N0}\x01 mags)" : "";
        player.PrintToChat($"\x04★ [EXTRACTION SUCCESSFUL]\x01 Extracted {itemCount} loot (\x10${lootValue:N0}\x01){gearNote} = \x10+${totalPayout:N0}\x01 straight to SSG Balance (\x04${newBal:N0}\x01)!");
        Server.PrintToChatAll($"\x04[EXTRACTED]\x01 \x10{player.PlayerName}\x01 successfully extracted with \x04${totalPayout:N0}\x01!");
        Log($"RAID_EXTRACT steam={player.SteamID} name={player.PlayerName} items={itemCount} lootVal={lootValue} gunCount={gunCount} gunVal={gunValue} ammoVal={ammoValue} total={totalPayout} newBal={newBal}");

        MoveToSpectatorSafe(player);
    }

    private static bool PointInPolygon(double px, double py, (double X, double Y)[] poly)
    {
        bool inside = false;
        for (int i = 0, j = poly.Length - 1; i < poly.Length; j = i++)
        {
            double xi = poly[i].X, yi = poly[i].Y;
            double xj = poly[j].X, yj = poly[j].Y;
            bool intersect = ((yi > py) != (yj > py)) &&
                             (px < (xj - xi) * (py - yi) / ((yj - yi) + 1e-12) + xi);
            if (intersect) inside = !inside;
        }
        return inside;
    }

    // -------------------------------------------------------------------------
    // AUTO-SPAWNED SPACEPORT RAID LOOT
    // -------------------------------------------------------------------------

    private void SpawnSpaceportRaidLoot()
    {
        if (catalog == null || !resourcesRegistered)
        {
            Log("RAID_LOOT_SKIP catalog or precache unavailable");
            return;
        }

        List<ItemSelection> allReady = catalog.GetReadySelections(registeredModels);
        if (allReady.Count == 0)
        {
            Log("RAID_LOOT_SKIP 0 ready precached items");
            return;
        }

        // Filter out keycards/copies/repair kits from Red Valuable loose spawns so Red spots spawn true Delta Force Red Collectibles!
        static bool IsKeycardOrCopy(ItemSelection x) =>
            x.Id.StartsWith("1505", StringComparison.Ordinal) ||
            x.Section.Equals("keycards", StringComparison.OrdinalIgnoreCase) ||
            x.DisplayName.Contains("(Copy)", StringComparison.OrdinalIgnoreCase) ||
            x.DisplayName.Contains("Keycard", StringComparison.OrdinalIgnoreCase);

        static bool IsTrueRedValuable(ItemSelection x) =>
            x.Quality >= 6 &&
            !IsKeycardOrCopy(x) &&
            !x.Id.StartsWith("1406", StringComparison.Ordinal) &&
            !x.Id.StartsWith("1499", StringComparison.Ordinal);

        List<ItemSelection> reds = allReady.Where(IsTrueRedValuable).ToList();
        if (reds.Count == 0) reds = allReady.Where(x => x.Quality >= 6 && !IsKeycardOrCopy(x)).ToList();
        if (reds.Count == 0) reds = allReady.Where(x => x.Quality >= 6).ToList();

        List<ItemSelection> golds = allReady.Where(x => x.Quality == 5 && !IsKeycardOrCopy(x)).ToList();
        List<ItemSelection> purples = allReady.Where(x => x.Quality == 4 && !IsKeycardOrCopy(x)).ToList();
        List<ItemSelection> blues = allReady.Where(x => x.Quality == 3 && !IsKeycardOrCopy(x)).ToList();
        List<ItemSelection> greens = allReady.Where(x => x.Quality == 2 && !IsKeycardOrCopy(x)).ToList();
        List<ItemSelection> whites = allReady.Where(x => x.Quality <= 1 && !IsKeycardOrCopy(x)).ToList();
        if (reds.Count == 0) reds = allReady;
        if (golds.Count == 0) golds = allReady;
        if (purples.Count == 0) purples = golds;
        if (blues.Count == 0) blues = purples;
        if (greens.Count == 0) greens = blues;
        if (whites.Count == 0) whites = greens;

        Random rng = new();
        Queue<(ItemSelection Spec, Vector Pos, QAngle Ang, string Label)> pending = new();
        HashSet<string> usedCoords = new(StringComparer.Ordinal);
        const int maxRaidLoose = 96;

        bool TryQueueSpot(LootPointDef pt, ItemSelection spec)
        {
            if (pending.Count >= maxRaidLoose) return false;
            if (IsPointInsideBrokenBridgeGap(pt.X, pt.Y, pt.Z)) return false;
            string ck = $"{Math.Round(pt.X)}:{Math.Round(pt.Y)}:{Math.Round(pt.Z)}";
            if (!usedCoords.Add(ck)) return false;
            pending.Enqueue((spec, new Vector(pt.X, pt.Y, pt.Z + 10f), new QAngle(0f, (float)(rng.NextDouble() * 360.0), 0f), pt.Label ?? ""));
            return true;
        }

        // Authentic Delta Force Space City (Confidential/Hard) independent per-spot RNG rolls!
        // Reference: HighValueLootBoxProp.json gives HighValueProportion = 0.30 (Normal) / 0.40 (Confidential) for Space City (2201/2202).
        // Nothing is 100% guaranteed — every spot rolls independently and most spots stay empty in any given raid.
        ItemSelection? hoaSpec = null;
        try { hoaSpec = catalog.Select("Heart of Africa"); } catch { }
        ItemSelection? seaTearSpec = null;
        try { seaTearSpec = catalog.Select("15080050142"); } catch { }

        // 1. Heart of Africa designated spots (8 spots):
        //    1.0% Heart of Africa (~7.7% per raid across all 8 spots), 1.5% Sea Tear / Mythic Red, 10% Gold, 15% Purple, 72.5% empty.
        foreach (LootPointDef pt in lootHoaPoints.OrderBy(_ => rng.Next()))
        {
            double r = rng.NextDouble();
            if (r < 0.010) TryQueueSpot(pt, hoaSpec ?? reds[rng.Next(reds.Count)]);
            else if (r < 0.025) TryQueueSpot(pt, seaTearSpec ?? reds[rng.Next(reds.Count)]);
            else if (r < 0.125) TryQueueSpot(pt, golds[rng.Next(golds.Count)]);
            else if (r < 0.275) TryQueueSpot(pt, purples[rng.Next(purples.Count)]);
        }

        // 2. Spaceport High-Value / Red loose spots (136 spots):
        //    ~30% spot activation rate (matches HighValueProportion=0.30):
        //    1.8% Q6 Red (~2.4 expected loose Reds/raid), 7.0% Q5 Gold, 11.2% Q4 Purple, 10.0% Q3 Blue, 70.0% empty.
        foreach (LootPointDef pt in lootRedPoints.OrderBy(_ => rng.Next()))
        {
            double r = rng.NextDouble();
            if (r < 0.018) TryQueueSpot(pt, reds[rng.Next(reds.Count)]);
            else if (r < 0.088) TryQueueSpot(pt, golds[rng.Next(golds.Count)]);
            else if (r < 0.200) TryQueueSpot(pt, purples[rng.Next(purples.Count)]);
            else if (r < 0.300) TryQueueSpot(pt, blues[rng.Next(blues.Count)]);
        }

        // 3. Big Safe spots (9 spots):
        //    35% high-value activation (12% Q6 Red / 50% Q5 Gold / 38% Q4 Purple), 45% standard (25% Gold / 50% Purple / 25% Blue), 20% empty.
        foreach (LootPointDef pt in lootSafePoints.OrderBy(_ => rng.Next()))
        {
            double r = rng.NextDouble();
            if (r < 0.35)
            {
                double hr = rng.NextDouble();
                if (hr < 0.12) TryQueueSpot(pt, reds[rng.Next(reds.Count)]);
                else if (hr < 0.62) TryQueueSpot(pt, golds[rng.Next(golds.Count)]);
                else TryQueueSpot(pt, purples[rng.Next(purples.Count)]);
            }
            else if (r < 0.80)
            {
                double sr = rng.NextDouble();
                if (sr < 0.25) TryQueueSpot(pt, golds[rng.Next(golds.Count)]);
                else if (sr < 0.75) TryQueueSpot(pt, purples[rng.Next(purples.Count)]);
                else TryQueueSpot(pt, blues[rng.Next(blues.Count)]);
            }
        }

        // 4. General Spaceport loose-loot spots (295 spots):
        //    15% per-spot activation (~44 spots), weighted White 30% / Green 30% / Blue 22% / Purple 12% / Gold 5% / Red 1%.
        foreach (LootPointDef pt in lootGeneralPoints.OrderBy(_ => rng.Next()))
        {
            if (pending.Count >= maxRaidLoose) break;
            if (rng.NextDouble() >= 0.15) continue;
            double r = rng.NextDouble();
            if (r < 0.01) TryQueueSpot(pt, reds[rng.Next(reds.Count)]);
            else if (r < 0.06) TryQueueSpot(pt, golds[rng.Next(golds.Count)]);
            else if (r < 0.18) TryQueueSpot(pt, purples[rng.Next(purples.Count)]);
            else if (r < 0.40) TryQueueSpot(pt, blues[rng.Next(blues.Count)]);
            else if (r < 0.70) TryQueueSpot(pt, greens[rng.Next(greens.Count)]);
            else TryQueueSpot(pt, whites[rng.Next(whites.Count)]);
        }

        // Stagger spawns (2 props every 0.16s) to keep every netframe tiny (<4 KB) and prevent overflow!
        lootSpawnInProgress = true;
        int curMatch = raidMatchId;
        int spawnedTotal = 0;
        int spawnedReds = 0;

        void SpawnNextSlice()
        {
            if (raidMatchId != curMatch && raidPhase == RaidPhase.Lobby)
            {
                lootSpawnInProgress = false;
                return;
            }
            int batch = 0;
            while (batch < 2 && pending.Count > 0 && worldItems.Count < MaxWorldItems - 12)
            {
                var next = pending.Dequeue();
                if (TrySpawnWorldItem(next.Spec, next.Pos, next.Ang, new Vector(0, 0, 0), out _))
                {
                    spawnedTotal++;
                    if (next.Spec.Quality >= 6) spawnedReds++;
                }
                batch++;
            }
            if (pending.Count > 0 && worldItems.Count < MaxWorldItems - 12)
            {
                AddTimer(0.16f, SpawnNextSlice);
            }
            else
            {
                lootSpawnInProgress = false;
                Log($"RAID_LOOT_SPAWNED total={spawnedTotal} reds={spawnedReds} hoaPts={lootHoaPoints.Count} redPts={lootRedPoints.Count} safePts={lootSafePoints.Count} genPts={lootGeneralPoints.Count}");
            }
        }

        SpawnNextSlice();
    }

    private void CmdRedCheck(CCSPlayerController? player, CommandInfo cmd)
    {
        var active = worldItems.Where(w => !w.PickedUp && w.Anchor.IsValid).ToList();
        var reds = active.Where(w => w.Spec.Quality >= 6).ToList();
        int q5 = active.Count(w => w.Spec.Quality == 5);
        int q4 = active.Count(w => w.Spec.Quality == 4);
        int q3 = active.Count(w => w.Spec.Quality == 3);
        int q2 = active.Count(w => w.Spec.Quality == 2);
        int q1 = active.Count(w => w.Spec.Quality <= 1);
        cmd.ReplyToCommand($"[RedLoot] Active={active.Count} | Q6 Red={reds.Count}, Q5 Gold={q5}, Q4 Purple={q4}, Q3 Blue={q3}, Q2 Green={q2}, Q1 White={q1}:");
        foreach (var w in reds.Take(20))
        {
            Vector? p = w.Anchor.AbsOrigin;
            cmd.ReplyToCommand($"  • {w.Spec.DisplayName} ({RarityStyle.FormatCompactValue(w.Spec.Value)}, {w.Spec.GridW}x{w.Spec.GridH}) @ ({p?.X:F0}, {p?.Y:F0}, {p?.Z:F0})");
        }
    }

    private void CmdRespawnLoot(CCSPlayerController? player, CommandInfo cmd)
    {
        ResetWorldState();
        SpawnSpaceportRaidLoot();
        if (IsDynamicBridgeMap()) SpawnSpaceportRaidContainers();
        cmd.ReplyToCommand("[RedLoot] Re-rolling Spaceport loose loot + animated containers with authentic RNG.");
    }

    // -------------------------------------------------------------------------
    // SPECTATOR SQUAD / DUO LOBBY HUD (raid_lobby.vxml_c)
    // -------------------------------------------------------------------------

    private CCSCustomHudLayout EnsureLobbyHud(out bool newlyCreated)
    {
        if (lobbyHud != null && lobbyHud.IsValid)
        {
            newlyCreated = false;
            return lobbyHud;
        }
        CCSCustomHudLayout hud = Utilities.CreateEntityByName<CCSCustomHudLayout>("custom_hud_layout")
            ?? throw new InvalidOperationException("Unable to create raid_lobby custom_hud_layout");
        hud.StrLayout = LobbyHudResource;
        hud.Observable = false;
        hud.DispatchSpawn();
        lobbyHud = hud;
        lobbyOpenSlots.Clear();
        lobbyCaches.Clear();
        lobbyRenderQueues.Clear();
        newlyCreated = true;
        return hud;
    }

    private HudDiffCache GetLobbyCache(int slot)
    {
        if (!lobbyCaches.TryGetValue(slot, out HudDiffCache? c))
        {
            c = lobbyCaches[slot] = new HudDiffCache();
        }
        return c;
    }

    private void OpenLobbyUi(CCSPlayerController player)
    {
        if (!player.IsValid || player.IsBot || player.IsHLTV) return;
        CloseInventoryUi(player);
        CloseArmoryUi(player);
        EnsureParticipant(player);
        try
        {
            CCSCustomHudLayout hud = EnsureLobbyHud(out bool fresh);
            lobbyOpenSlots.Add(player.Slot);
            lobbyCaches.Remove(player.Slot);
            lobbyRenderQueues.Remove(player.Slot);

            uint pRaw = player.EntityHandle.Raw;
            uint hRaw = hud.EntityHandle.Raw;
            void ShowNow()
            {
                if (!player.IsValid || player.EntityHandle.Raw != pRaw || !lobbyOpenSlots.Contains(player.Slot)) return;
                if (lobbyHud == null || !lobbyHud.IsValid || lobbyHud.EntityHandle.Raw != hRaw) return;
                NativeAPI.SetHasClassForPlayer(lobbyHud.Handle, player.Handle, LobbyRootId, "Open", true);
                NativeAPI.SetInputCaptureEnabled(lobbyHud.Handle, player.Handle, true);
                RenderLobbyForPlayer(player);
            }
            if (fresh) AddTimer(0.15f, ShowNow);
            else ShowNow();
        }
        catch (Exception ex)
        {
            Log("LOBBY_OPEN_ERR " + ex.Message);
        }
    }

    private void CloseLobbyUi(CCSPlayerController player)
    {
        if (!player.IsValid) return;
        lobbyOpenSlots.Remove(player.Slot);
        lobbyRenderQueues.Remove(player.Slot);
        if (lobbyHud != null && lobbyHud.IsValid)
        {
            try { NativeAPI.SetInputCaptureEnabled(lobbyHud.Handle, player.Handle, false); } catch { }
            try { NativeAPI.SetHasClassForPlayer(lobbyHud.Handle, player.Handle, LobbyRootId, "Open", false); } catch { }
        }
    }

    private void CloseLobbyForSlot(int slot)
    {
        lobbyOpenSlots.Remove(slot);
        lobbyRenderQueues.Remove(slot);
        CCSPlayerController? p = Utilities.GetPlayerFromSlot(slot);
        if (p != null && p.IsValid && lobbyHud != null && lobbyHud.IsValid)
        {
            try { NativeAPI.SetInputCaptureEnabled(lobbyHud.Handle, p.Handle, false); } catch { }
            try { NativeAPI.SetHasClassForPlayer(lobbyHud.Handle, p.Handle, LobbyRootId, "Open", false); } catch { }
        }
    }

    private void CloseAllLobbyUis(bool destroyHud)
    {
        foreach (int s in lobbyOpenSlots.ToArray()) CloseLobbyForSlot(s);
        lobbyOpenSlots.Clear();
        lobbyRenderQueues.Clear();
        lobbyCaches.Clear();
        if (destroyHud && lobbyHud != null)
        {
            try { if (lobbyHud.IsValid) lobbyHud.Remove(); } catch { }
            lobbyHud = null;
        }
    }

    private void RefreshAllOpenLobbyUis()
    {
        if (lobbyHud == null || !lobbyHud.IsValid) return;
        foreach (int slot in lobbyOpenSlots.ToArray())
        {
            CCSPlayerController? p = Utilities.GetPlayerFromSlot(slot);
            if (p != null && p.IsValid) RenderLobbyForPlayer(p);
        }
    }

    private void DrainLobbyRenderQueues()
    {
        foreach (int slot in lobbyRenderQueues.Keys.ToArray())
        {
            if (!lobbyRenderQueues.TryGetValue(slot, out Queue<Action>? q) || q.Count == 0)
            {
                lobbyRenderQueues.Remove(slot);
                continue;
            }
            int sent = 0;
            while (sent < MaxInvCallsPerTick && q.Count > 0)
            {
                Action act = q.Dequeue();
                try { act(); } catch { }
                sent++;
            }
            if (q.Count == 0) lobbyRenderQueues.Remove(slot);
        }
    }

    private void RenderLobbyForPlayer(CCSPlayerController viewer)
    {
        if (lobbyHud == null || !lobbyHud.IsValid || !viewer.IsValid) return;
        HudDiffCache cache = GetLobbyCache(viewer.Slot);
        if (!lobbyRenderQueues.TryGetValue(viewer.Slot, out Queue<Action>? queue))
            queue = lobbyRenderQueues[viewer.Slot] = new Queue<Action>();

        nint hudH = lobbyHud.Handle;
        nint plH = viewer.Handle;
        uint hudRaw = lobbyHud.EntityHandle.Raw;
        uint plRaw = viewer.EntityHandle.Raw;

        void SetText(string k, string v)
        {
            if (cache.LastTexts.TryGetValue(k, out string? prev) && string.Equals(prev, v, StringComparison.Ordinal)) return;
            cache.LastTexts[k] = v;
            string ck = k, cv = v;
            queue.Enqueue(() =>
            {
                if (lobbyHud != null && lobbyHud.IsValid && lobbyHud.EntityHandle.Raw == hudRaw &&
                    viewer.IsValid && viewer.EntityHandle.Raw == plRaw)
                    NativeAPI.SetDialogVariableStringForPlayer(hudH, plH, LobbyRootId, ck, cv);
            });
        }
        void SetCls(string panel, string cls, bool val)
        {
            var key = (panel, cls);
            if (cache.LastClasses.TryGetValue(key, out bool prev)) { if (prev == val) return; }
            else if (!val) { cache.LastClasses[key] = false; return; }
            cache.LastClasses[key] = val;
            string cp = panel, cc = cls;
            bool cv = val;
            queue.Enqueue(() =>
            {
                if (lobbyHud != null && lobbyHud.IsValid && lobbyHud.EntityHandle.Raw == hudRaw &&
                    viewer.IsValid && viewer.EntityHandle.Raw == plRaw)
                    NativeAPI.SetHasClassForPlayer(hudH, plH, cp, cc, cv);
            });
        }

        List<CCSPlayerController> humans = GetHumanPlayers();
        RaidParticipant me = EnsureParticipant(viewer);
        List<RaidParticipant> mySquad = GetSquadMembers(me.SquadId);
        RaidParticipant? partner = mySquad.FirstOrDefault(m => m.SteamId != me.SteamId);
        int readyCnt = humans.Count(h => raidPlayers.TryGetValue(h.SteamID, out var r) && r.LobbyReady);

        // Priority 1: SSG Link Gate overlay + wallet status (strict live SSG auth — local wallet disabled!)
        SsgLinkUiState lnk = GetSsgLinkState(viewer.SteamID);
        bool ssgLinked = IsPlayerSsgLinked(viewer.SteamID);
        SetCls(LobbyRootId, "NeedLink", !ssgLinked || lnk.ModalOpen);
        SetCls(LobbyRootId, "LinkLive", true);
        SetCls(LobbyRootId, "LinkLocal", false);
        SetCls(LobbyRootId, "SsgLinked", ssgLinked);
        SetText("lnk_status", lnk.StatusText);
        SetText("lnk_sub", lnk.Subtitle);
        SetText("lnk_url", lnk.VerificationUri);
        SetText("lnk_code", lnk.UserCode);
        SetText("lnk_foot", lnk.FootNote);
        SetText("lob_ssg_tag", ssgLinked ? "LINKED" : (IsSsgLiveConfigured ? "UNLINKED" : "OFFLINE"));
        SetText("lob_ssg", $"${GetSsgBalance(viewer.SteamID):N0}");

        // Priority 2: Header & Ready button
        SetText("lob_phase", "SPECTATOR LOBBY — PLAN YOUR SQUAD");
        SetText("lob_timer", $"RAID #{raidMatchId}");
        SetText("lob_ready_cnt", $"{readyCnt} / {humans.Count} READY");
        SetCls(LobbyRootId, "IsReady", me.LobbyReady);
        SetText("lob_ready_btn", me.LobbyReady ? "READY — CLICK TO UNREADY" : "LOCK SQUAD & READY UP");
        SetText("lob_hint", "All ready -> Operator Select (Spectator) -> Armory Loadout -> Deploy");

        // Incoming invite banner
        RaidParticipant? inviter = null;
        bool hasInv = pendingDuoInvites.TryGetValue(viewer.SteamID, out ulong inviterSteam) &&
                      raidPlayers.TryGetValue(inviterSteam, out inviter);
        SetCls(LobbyRootId, "HasInv", hasInv);
        if (hasInv && inviter != null)
            SetText("lob_inv_msg", $"DUO INVITE FROM {inviter.Name} — JOIN SQUAD #{inviter.SquadId}?");
        else
            SetText("lob_inv_msg", "");

        // 12 player rows
        ulong[] rowSteamIds = new ulong[12];
        for (int i = 0; i < 12; i++)
        {
            string rowId = $"lob_r_{i}";
            if (i < humans.Count)
            {
                CCSPlayerController hp = humans[i];
                RaidParticipant rp = EnsureParticipant(hp);
                rowSteamIds[i] = hp.SteamID;
                int sqSize = GetSquadMembers(rp.SquadId).Count;
                bool isMe = hp.SteamID == viewer.SteamID;
                bool isMate = !isMe && rp.SquadId == me.SquadId;
                bool canInvite = !isMe && !isMate && mySquad.Count < 2 && sqSize < 2;
                bool alreadySent = pendingDuoInvites.TryGetValue(hp.SteamID, out ulong pendFrom) && pendFrom == viewer.SteamID;

                SetCls(rowId, "Show", true);
                SetCls(rowId, "Me", isMe);
                SetCls(rowId, "Mate", isMate);
                SetCls(rowId, "Ready", rp.LobbyReady);
                SetCls(rowId, "CanInv", canInvite);

                SetText($"lob_p{i}_name", isMe ? $"{hp.PlayerName} (YOU)" : hp.PlayerName);
                SetText($"lob_p{i}_sq", sqSize >= 2 ? $"DUO #{rp.SquadId}" : $"SOLO #{rp.SquadId}");
                SetText($"lob_p{i}_st", rp.LobbyReady ? "READY" : "PLANNING");
                SetText($"lob_p{i}_act", alreadySent ? "INVITE SENT" : "INVITE TO DUO");
            }
            else
            {
                SetCls(rowId, "Show", false);
                SetCls(rowId, "Me", false);
                SetCls(rowId, "Mate", false);
                SetCls(rowId, "Ready", false);
                SetCls(rowId, "CanInv", false);
            }
        }
        lobbyRowTargets[viewer.Slot] = rowSteamIds;

        // Right panel: Your squad
        SetText("lob_my_sq", $"SQUAD #{me.SquadId}");
        SetText("lob_my_mode", partner != null ? "DUO (2/2)" : "SOLO (1/2)");
        SetText("lob_m1_name", viewer.PlayerName);
        SetText("lob_m1_st", me.LobbyReady ? "READY" : "PLANNING");
        SetText("lob_m2_name", partner != null ? partner.Name : "OPEN — INVITE A PLAYER");
        SetText("lob_m2_st", partner != null ? (partner.LobbyReady ? "READY" : "PLANNING") : "OPTIONAL");

        // Roster summary
        var groups = humans
            .Select(h => EnsureParticipant(h))
            .GroupBy(r => r.SquadId)
            .OrderBy(g => g.Key)
            .Select(g =>
            {
                var names = g.Select(x => x.Name).ToArray();
                string kind = names.Length >= 2 ? "DUO" : "SOLO";
                return $"SQUAD #{g.Key} ({kind}): {string.Join(" + ", names)}";
            });
        SetText("lob_teams", string.Join("\n", groups));
    }

    private bool HandleLobbyHudClick(CCSPlayerController player, CCSCustomHudLayout layout, string id)
    {
        if (lobbyHud == null || !lobbyHud.IsValid || layout.EntityHandle.Raw != lobbyHud.EntityHandle.Raw)
            return false;

        RaidParticipant me = EnsureParticipant(player);
        Log($"LOBBY_CLICK steam={player.SteamID} id={id}");

        if (id is "lob_close" or "lob_dim")
        {
            if (IsLobbyPreGameLocked())
                return true;
            CloseLobbyUi(player);
            return true;
        }

        if (id == "lob_link_open")
        {
            OpenSsgLinkGuiForPlayer(player, forceNewCode: false);
            return true;
        }

        if (id == "lnk_poll")
        {
            BeginSsgLink(player, poll: true, silentChat: false);
            return true;
        }

        if (id == "lnk_new")
        {
            OpenSsgLinkGuiForPlayer(player, forceNewCode: true);
            return true;
        }

        if (id == "lnk_local_ok")
        {
            CompleteLocalSsgOnboarding(player);
            return true;
        }

        // While the SSG Link Gate is open for this player, require completing it before Lobby actions
        if (IsPlayerLinkGateOpen(player.SteamID))
            return true;

        if (id == "lob_ready")
        {
            me.LobbyReady = !me.LobbyReady;
            player.PrintToChat(me.LobbyReady
                ? "\x04[Lobby]\x01 You are \x04READY\x01!"
                : "\x08[Lobby]\x01 Ready cancelled.");
            RefreshAllOpenLobbyUis();
            return true;
        }

        if (id == "lob_start_now")
        {
            if (raidPhase == RaidPhase.Lobby)
            {
                if (GetHumanPlayers().Any(h => IsPlayerLinkGateOpen(h.SteamID)))
                {
                    player.PrintToChat("\x04[Lobby]\x01 Waiting for new players to finish SSG Wallet setup first.");
                    return true;
                }
                BeginOperatorSelectPhase();
            }
            return true;
        }

        if (id is "lob_solo" or "lob_leave")
        {
            if (GetSquadMembers(me.SquadId).Count > 1)
            {
                me.SquadId = nextSquadId++;
                me.LobbyReady = false;
                player.PrintToChat($"\x04[Lobby]\x01 Left duo — now Solo in Squad #{me.SquadId}.");
            }
            else
            {
                player.PrintToChat($"\x04[Lobby]\x01 Already Solo in Squad #{me.SquadId}.");
            }
            RefreshAllOpenLobbyUis();
            return true;
        }

        if (id == "lob_inv_accept")
        {
            AcceptPendingDuoInvite(player);
            return true;
        }

        if (id == "lob_inv_decline")
        {
            if (pendingDuoInvites.Remove(player.SteamID))
                player.PrintToChat("\x08[Lobby]\x01 Declined duo invite.");
            RefreshAllOpenLobbyUis();
            return true;
        }

        if (id.StartsWith("lob_inv_", StringComparison.Ordinal) &&
            int.TryParse(id.AsSpan("lob_inv_".Length), out int rowIdx) &&
            rowIdx >= 0 && rowIdx < 12 &&
            lobbyRowTargets.TryGetValue(player.Slot, out ulong[]? targets))
        {
            ulong targetSteam = targets[rowIdx];
            if (targetSteam != 0 && targetSteam != player.SteamID)
            {
                SendDuoInvite(player, targetSteam);
            }
            return true;
        }

        return true;
    }

    private void SendDuoInvite(CCSPlayerController inviter, ulong targetSteamId)
    {
        RaidParticipant invRp = EnsureParticipant(inviter);
        if (GetSquadMembers(invRp.SquadId).Count >= 2)
        {
            inviter.PrintToChat("\x02[Lobby]\x01 Your Duo squad is already full (2/2). Click LEAVE DUO first.");
            return;
        }
        CCSPlayerController? target = GetHumanPlayers().FirstOrDefault(p => p.SteamID == targetSteamId);
        if (target == null) return;

        RaidParticipant tarRp = EnsureParticipant(target);
        if (GetSquadMembers(tarRp.SquadId).Count >= 2)
        {
            inviter.PrintToChat($"\x02[Lobby]\x01 {target.PlayerName} is already in a full Duo squad.");
            return;
        }

        pendingDuoInvites[targetSteamId] = inviter.SteamID;
        inviter.PrintToChat($"\x04[Lobby]\x01 Sent Duo invite to \x10{target.PlayerName}\x01.");
        target.PrintToChat($"\x04[Lobby]\x01 \x10{inviter.PlayerName}\x01 invited you to Duo Squad #{invRp.SquadId}! Click \x04ACCEPT DUO\x01 in !lobby or type \x04!accept\x01.");
        RefreshAllOpenLobbyUis();
    }

    private void AcceptPendingDuoInvite(CCSPlayerController accepter)
    {
        if (!pendingDuoInvites.Remove(accepter.SteamID, out ulong inviterSteam))
        {
            accepter.PrintToChat("\x08[Lobby]\x01 No pending duo invite.");
            return;
        }
        if (!raidPlayers.TryGetValue(inviterSteam, out RaidParticipant? invRp))
        {
            accepter.PrintToChat("\x08[Lobby]\x01 Inviter is no longer in lobby.");
            RefreshAllOpenLobbyUis();
            return;
        }
        if (GetSquadMembers(invRp.SquadId).Count >= 2)
        {
            accepter.PrintToChat("\x02[Lobby]\x01 That duo squad is already full.");
            RefreshAllOpenLobbyUis();
            return;
        }

        RaidParticipant accRp = EnsureParticipant(accepter);
        accRp.SquadId = invRp.SquadId;
        accRp.LobbyReady = false;
        Server.PrintToChatAll($"\x04[Lobby]\x01 \x10{invRp.Name}\x01 + \x10{accepter.PlayerName}\x01 formed \x04DUO SQUAD #{invRp.SquadId}\x01!");
        RefreshAllOpenLobbyUis();
    }

    // -------------------------------------------------------------------------
    // CHAT / RCON COMMANDS
    // -------------------------------------------------------------------------

    private void CmdToggleLobby(CCSPlayerController? player, CommandInfo cmd)
    {
        if (player == null || !player.IsValid || player.IsBot) { cmd.ReplyToCommand("Human player required."); return; }
        if (raidPhase != RaidPhase.Lobby)
        {
            player.PrintToChat($"\x04[Raid]\x01 Current phase is \x10{raidPhase}\x01 (Lobby UI is for pre-raid squad planning).");
            return;
        }
        if (lobbyOpenSlots.Contains(player.Slot))
        {
            if (IsLobbyPreGameLocked())
            {
                OpenLobbyUi(player);
                return;
            }
            CloseLobbyUi(player);
        }
        else OpenLobbyUi(player);
    }

    private void CmdReady(CCSPlayerController? player, CommandInfo cmd)
    {
        if (player == null || !player.IsValid || player.IsBot) { cmd.ReplyToCommand("Human player required."); return; }
        if (raidPhase == RaidPhase.Lobby)
        {
            if (IsPlayerLinkGateOpen(player.SteamID))
            {
                player.PrintToChat("\x04[SSG Wallet]\x01 Complete the SSG Link GUI first.");
                return;
            }
            RaidParticipant rp = EnsureParticipant(player);
            rp.LobbyReady = !rp.LobbyReady;
            player.PrintToChat(rp.LobbyReady ? "\x04[Lobby]\x01 Marked READY!" : "\x08[Lobby]\x01 Unreadied.");
            RefreshAllOpenLobbyUis();
        }
        else if (raidPhase == RaidPhase.Prep)
        {
            OnPlayerPrepConfirmed(player);
            if (raidPhase == RaidPhase.Prep && shopHud != null && shopHud.IsValid && shopSessions.TryGetValue(player.Slot, out var ss))
                RenderArmoryUi(shopHud, player, ss);
        }
    }

    private void CmdGoSolo(CCSPlayerController? player, CommandInfo cmd)
    {
        if (player == null || !player.IsValid || player.IsBot) return;
        RaidParticipant rp = EnsureParticipant(player);
        rp.SquadId = nextSquadId++;
        player.PrintToChat($"\x04[Lobby]\x01 Switched to Solo Squad #{rp.SquadId}.");
        RefreshAllOpenLobbyUis();
    }

    private void CmdInviteDuo(CCSPlayerController? player, CommandInfo cmd)
    {
        if (player == null || !player.IsValid || player.IsBot) return;
        if (cmd.ArgCount < 2) { player.PrintToChat("Usage: !invite <player name>"); return; }
        string q = cmd.GetArg(1).Trim();
        CCSPlayerController? target = GetHumanPlayers()
            .FirstOrDefault(p => p.SteamID != player.SteamID && p.PlayerName.Contains(q, StringComparison.OrdinalIgnoreCase));
        if (target == null) { player.PrintToChat($"No player matching '{q}'."); return; }
        SendDuoInvite(player, target.SteamID);
    }

    private void CmdAcceptDuo(CCSPlayerController? player, CommandInfo cmd)
    {
        if (player == null || !player.IsValid || player.IsBot) return;
        AcceptPendingDuoInvite(player);
    }

    private void CmdRaidStart(CCSPlayerController? player, CommandInfo cmd)
    {
        if (raidPhase == RaidPhase.Lobby) BeginOperatorSelectPhase();
        else if (raidPhase == RaidPhase.OperatorSelect) BeginPrepArmoryPhase();
        else if (raidPhase == RaidPhase.Prep) BeginDeployPhase();
        else if (raidPhase == RaidPhase.Deploy) BeginActiveRaidPhase();
        else cmd.ReplyToCommand($"Raid already in phase {raidPhase}. Use !raidreset to restart.");
    }

    private void CmdRaidStatus(CCSPlayerController? player, CommandInfo cmd)
    {
        int rem = Math.Max(0, (int)Math.Ceiling(raidPhaseEndsAt - Server.CurrentTime));
        int extRem = extractionOpen ? Math.Max(0, (int)Math.Ceiling(extractionEndsAt - Server.CurrentTime)) : 0;
        string summary = $"Raid #{raidMatchId} | Phase={raidPhase} | PhaseRem={rem}s | Levers={leversPulledCount}/4 | ExtractOpen={extractionOpen} ({extRem}s) | WorldLoot={worldItems.Count} | Players={raidPlayers.Count}";
        cmd.ReplyToCommand(summary);
    }

    private void CmdRaidPullLever(CCSPlayerController? player, CommandInfo cmd)
    {
        if (raidPhase != RaidPhase.Active)
        {
            cmd.ReplyToCommand($"Levers can only be pulled during Active phase (current={raidPhase}).");
            return;
        }
        LeverEntityState? next = activeLevers.FirstOrDefault(l => !l.Pulled);
        if (next == null) { cmd.ReplyToCommand("All 4 levers are already pulled."); return; }
        PullLever(next, player?.PlayerName ?? "Console");
        cmd.ReplyToCommand($"Pulled {next.Spot.Name} ({leversPulledCount}/4).");
    }

    private void CmdRaidTimer(CCSPlayerController? player, CommandInfo cmd)
    {
        if (!extractionOpen) { cmd.ReplyToCommand("Extraction is not open yet (pull 2 levers first)."); return; }
        if (cmd.ArgCount < 2 || !int.TryParse(cmd.GetArg(1), out int sec) || sec < 1 || sec > 600)
        {
            cmd.ReplyToCommand("Usage: !raidtimer <1..600>");
            return;
        }
        extractionEndsAt = Server.CurrentTime + sec;
        Server.PrintToChatAll($"\x10[EXTRACTION]\x01 Countdown adjusted to \x04{sec}s\x01.");
    }

    private void CmdExtractNow(CCSPlayerController? player, CommandInfo cmd)
    {
        if (raidPhase != RaidPhase.Active || !extractionOpen)
        {
            cmd.ReplyToCommand("Extraction is not open yet.");
            return;
        }
        CompleteExtractionWindow();
    }

    private void CmdRaidReset(CCSPlayerController? player, CommandInfo cmd)
    {
        ReturnToLobbyPhase();
        cmd.ReplyToCommand("Raid reset to Spectator Lobby.");
    }

    private void CmdToggleRaidLoop(CCSPlayerController? player, CommandInfo cmd)
    {
        string arg = cmd.ArgCount > 1 ? cmd.GetArg(1).Trim().ToLowerInvariant() : "";
        if (arg == "off") { raidLoopEnabled = false; CloseAllLobbyUis(false); cmd.ReplyToCommand("Auto raid loop paused (sandbox mode)."); }
        else if (arg == "on") { raidLoopEnabled = true; ReturnToLobbyPhase(); cmd.ReplyToCommand("Auto raid loop enabled (returned to Spectator Lobby)."); }
        else cmd.ReplyToCommand($"Raid loop enabled={raidLoopEnabled} phase={raidPhase}. Use !raidloop on|off");
    }

    // -------------------------------------------------------------------------
    // HELPERS & DELTAOPS CAPABILITY WRAPPERS
    // -------------------------------------------------------------------------

    private static List<CCSPlayerController> GetHumanPlayers() =>
        Utilities.GetPlayers().Where(p => p != null && p.IsValid && !p.IsBot && !p.IsHLTV && p.SteamID != 0).ToList();

    private static void ApplyDefaultRaidHealth(CCSPlayerController player)
    {
        if (!player.IsValid || !player.PawnIsAlive) return;
        CCSPlayerPawn? pawn = player.PlayerPawn.Value;
        if (pawn == null || !pawn.IsValid) return;
        try
        {
            pawn.MaxHealth = DefaultRaidMaxHealth;
            pawn.Health = DefaultRaidMaxHealth;
            Utilities.SetStateChanged(pawn, "CBaseEntity", "m_iMaxHealth");
            Utilities.SetStateChanged(pawn, "CBaseEntity", "m_iHealth");
        }
        catch { }
    }

    // -------------------------------------------------------------------------
    // NATIVE EXTRACTION COUNTDOWN HUD (extracthud.vxml_c — direct, zero timeout)
    // -------------------------------------------------------------------------

    private CCSCustomHudLayout EnsureExtractHud(out bool newlyCreated)
    {
        if (extractHud != null && extractHud.IsValid)
        {
            newlyCreated = false;
            return extractHud;
        }
        CCSCustomHudLayout hud = Utilities.CreateEntityByName<CCSCustomHudLayout>("custom_hud_layout")
            ?? throw new InvalidOperationException("Unable to create extracthud custom_hud_layout");
        hud.StrLayout = ExtractHudResource;
        hud.Observable = false;
        hud.DispatchSpawn();
        extractHud = hud;
        extractHudSlots.Clear();
        newlyCreated = true;
        return hud;
    }

    private void UpdateExtractHudForAllPlayers(int secondsRemaining)
    {
        CCSCustomHudLayout hud;
        try { hud = EnsureExtractHud(out _); }
        catch (Exception ex) { Log("EXTRACT_HUD_ERR " + ex.Message); return; }

        int clamped = Math.Clamp(secondsRemaining, 0, 5999);
        int mins = clamped / 60;
        int secs = clamped % 60;
        int d0 = Math.Clamp(mins / 10, 0, 9);
        int d1 = mins % 10;
        int d2 = secs / 10;
        int d3 = secs % 10;

        foreach (CCSPlayerController p in GetHumanPlayers())
        {
            if (!p.IsValid) continue;
            if (!p.PawnIsAlive || p.PlayerPawn.Value?.AbsOrigin is not { } pos)
            {
                HideExtractHudForSlot(p.Slot);
                continue;
            }

            if (!extractHudSlots.TryGetValue(p.Slot, out ExtractHudSlotState? st))
                st = extractHudSlots[p.Slot] = new ExtractHudSlotState();

            bool insideExtract = PointInPolygon(pos.X, pos.Y, ExtractionPoly);
            bool insideWarning = !insideExtract && PointInPolygon(pos.X, pos.Y, WarningPoly);
            int mode = insideExtract ? 1 : (insideWarning ? 2 : 0);

            try
            {
                nint hh = hud.Handle;
                nint ph = p.Handle;
                if (!st.Visible)
                {
                    NativeAPI.SetHasClassForPlayer(hh, ph, ExtractHudRootId, "show", true);
                    st.Visible = true;
                }
                if (st.Mode != mode)
                {
                    NativeAPI.SetHasClassForPlayer(hh, ph, ExtractHudRootId, "outside", mode == 2);
                    NativeAPI.SetHasClassForPlayer(hh, ph, ExtractHudRootId, "neutral", mode == 0);
                    st.Mode = mode;
                }
                if (st.D0 != d0)
                {
                    if (st.D0 >= 0) NativeAPI.SetHasClassForPlayer(hh, ph, $"d0_{st.D0}", "show", false);
                    NativeAPI.SetHasClassForPlayer(hh, ph, $"d0_{d0}", "show", true);
                    st.D0 = d0;
                }
                if (st.D1 != d1)
                {
                    if (st.D1 >= 0) NativeAPI.SetHasClassForPlayer(hh, ph, $"d1_{st.D1}", "show", false);
                    NativeAPI.SetHasClassForPlayer(hh, ph, $"d1_{d1}", "show", true);
                    st.D1 = d1;
                }
                if (st.D2 != d2)
                {
                    if (st.D2 >= 0) NativeAPI.SetHasClassForPlayer(hh, ph, $"d2_{st.D2}", "show", false);
                    NativeAPI.SetHasClassForPlayer(hh, ph, $"d2_{d2}", "show", true);
                    st.D2 = d2;
                }
                if (st.D3 != d3)
                {
                    if (st.D3 >= 0) NativeAPI.SetHasClassForPlayer(hh, ph, $"d3_{st.D3}", "show", false);
                    NativeAPI.SetHasClassForPlayer(hh, ph, $"d3_{d3}", "show", true);
                    st.D3 = d3;
                }
            }
            catch { }
        }
    }

    private void HideExtractHudForSlot(int slot)
    {
        if (!extractHudSlots.TryGetValue(slot, out ExtractHudSlotState? st) || !st.Visible)
            return;
        st.Visible = false;
        if (extractHud != null && extractHud.IsValid)
        {
            CCSPlayerController? p = Utilities.GetPlayerFromSlot(slot);
            if (p != null && p.IsValid)
            {
                try { NativeAPI.SetHasClassForPlayer(extractHud.Handle, p.Handle, ExtractHudRootId, "show", false); } catch { }
            }
        }
    }

    private void HideExtractHudForAllPlayers()
    {
        foreach (int slot in extractHudSlots.Keys.ToArray())
            HideExtractHudForSlot(slot);
    }

    private void CloseAllExtractHuds(bool destroyHud)
    {
        HideExtractHudForAllPlayers();
        extractHudSlots.Clear();
        if (destroyHud && extractHud != null)
        {
            try { if (extractHud.IsValid) extractHud.Remove(); } catch { }
            extractHud = null;
        }
    }

    private static void SetPawnFrozen(CCSPlayerPawn pawn, bool frozen)
    {
        try
        {
            pawn.MoveType = frozen ? MoveType_t.MOVETYPE_NONE : MoveType_t.MOVETYPE_WALK;
            pawn.ActualMoveType = pawn.MoveType;
            Utilities.SetStateChanged(pawn, "CBaseEntity", "m_MoveType");
        }
        catch { }
    }

    private static void StripNonKnifeWeapons(CCSPlayerController player)
    {
        // Native RemoveWeapons() clears CPlayer_WeaponServices::m_hMyWeapons cleanly with ZERO stale handles!
        // (Calling CBasePlayerWeapon.Remove() directly leaves dead CHandles in MyWeapons, breaking css_raid_primary.)
        try
        {
            player.RemoveWeapons();
            player.GiveNamedItem("weapon_knife");
        }
        catch { }
    }

    private static void TryCallDeltaOpsOpenUi(int slot, int sec) { try { CapDeltaOpsOpenUi.Get()?.Invoke(slot, sec); } catch { } }
    private static void TryCallDeltaOpsCloseUi(int slot) { try { CapDeltaOpsCloseUi.Get()?.Invoke(slot); } catch { } }
    private static void TryCallDeltaOpsSetCountdown(int slot, int sec) { try { CapDeltaOpsSetCountdown.Get()?.Invoke(slot, sec); } catch { } }
    private static bool TryCallDeltaOpsHasConfirmed(ulong sid) { try { return CapDeltaOpsHasConfirmed.Get()?.Invoke(sid) ?? false; } catch { return false; } }
    private static void TryCallDeltaOpsResetConfirmed() { try { CapDeltaOpsResetConfirmed.Get()?.Invoke(); } catch { } }
    private static void TryCallDeltaOpsApplyOrDefault(int slot) { try { CapDeltaOpsApplyOrDefault.Get()?.Invoke(slot); } catch { } }
}
