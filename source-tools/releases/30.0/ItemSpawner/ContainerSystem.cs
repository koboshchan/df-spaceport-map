using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Text.Json;
using System.Text.Json.Serialization;
using CounterStrikeSharp.API;
using CounterStrikeSharp.API.Core;
using CounterStrikeSharp.API.Modules.Commands;
using CounterStrikeSharp.API.Modules.Utils;

public sealed partial class ItemSpawner
{
    private const string ContainerSearchHudResource = "panorama/layout/custom_game/raid_container_search.vxml_c";
    private const string ContainerSearchRootId = "RaidCntRoot";
    private const int MaxContainerUiSlots = 16;

    private sealed class ContainerTypeDef
    {
        [JsonPropertyName("id")] public string Id { get; set; } = "";
        [JsonPropertyName("name")] public string Name { get; set; } = "";
        [JsonPropertyName("tier")] public string Tier { get; set; } = "T3";
        [JsonPropertyName("gridW")] public int GridW { get; set; } = 4;
        [JsonPropertyName("gridH")] public int GridH { get; set; } = 4;
        [JsonPropertyName("searchTimePerItem")] public float SearchTimePerItem { get; set; } = 0.75f;
        [JsonPropertyName("categories")] public List<string> Categories { get; set; } = new();
        [JsonPropertyName("vmdl")] public string Vmdl { get; set; } = "";
        [JsonPropertyName("zOffset")] public float ZOffset { get; set; } = 0f;
    }

    private sealed class ContainerItemSlot
    {
        public required int SlotUid;
        public required ItemSelection Spec;
        public int X;
        public int Y;
        public int W;
        public int H;
        public bool Revealed;
    }

    private sealed class WorldContainerInstance
    {
        public required int Id;
        public required ContainerTypeDef Def;
        public required CDynamicProp Prop;
        public required uint PropRaw;
        public required Vector Pos;
        public required QAngle Ang;
        public bool IsOpen;
        public bool LootGenerated;
        public readonly List<ContainerItemSlot> Items = new();
        public int SearchingIndex = -1; // index into Items currently being searched
        public float NextRevealAt;
        public int NextSlotUid = 1;
    }

    private sealed class ContainerSearchSession
    {
        public required CCSPlayerController Player;
        public required ulong SteamId;
        public required uint PlayerRaw;
        public required int ContainerId;
        public int? SelectedSlotUid;            // selected item in RIGHT container
        public int? SelectedInvUid;             // selected item in LEFT operator inventory
        public string StatusMessage = "Searching container slots...";
    }

    private readonly Dictionary<string, ContainerTypeDef> containerDefs = new(StringComparer.OrdinalIgnoreCase);
    private readonly List<WorldContainerInstance> worldContainers = new();
    private readonly Dictionary<int, ContainerSearchSession> containerSessions = new(); // playerSlot -> session
    private readonly Dictionary<int, HudDiffCache> containerHudCaches = new();
    private readonly Dictionary<int, Queue<Action>> containerRenderQueues = new();
    private CCSCustomHudLayout? containerHud;
    private int nextWorldContainerId = 1;
    private bool containerAssetsPrecached;
    private bool containerSpawnInProgress;

    private static bool IsContainerTestMap()
    {
        string map = Server.MapName ?? "";
        return map.StartsWith("df_container_test", StringComparison.OrdinalIgnoreCase);
    }

    private static bool MapHasContainerAssets()
    {
        string map = Server.MapName ?? "";
        return IsContainerTestMap() || IsDynamicBridgeMap();
    }

    private void InitializeContainerSystem()
    {
        LoadContainerDefs();
        AddCommand("css_copen", "Open and search the container you are looking at", CmdContainerOpen);
        AddCommand("css_cclose", "Close the container you are looking at (or 'all')", CmdContainerClose);
        AddCommand("css_crefill", "Close and re-roll fresh loot in all containers", CmdContainerRefill);
        AddCommand("css_cstats", "Show container sizes, tiers, item counts, and values", CmdContainerStats);
        AddCommand("css_spawnalltiers", "Spawn one White, Green, Blue, Purple, Gold, and Red 3D item in front of you", CmdSpawnAllTiers);
    }

    private void LoadContainerDefs()
    {
        containerDefs.Clear();
        try
        {
            string diskPath = Path.Combine(CatalogDirectory, "containers_spec.json");
            string? jsonText = null;
            if (File.Exists(diskPath))
            {
                jsonText = File.ReadAllText(diskPath);
            }
            else
            {
                Assembly asm = typeof(ItemSpawner).Assembly;
                string? res = asm.GetManifestResourceNames().FirstOrDefault(n => n.EndsWith("containers_spec.json", StringComparison.OrdinalIgnoreCase));
                if (res != null)
                {
                    using Stream? s = asm.GetManifestResourceStream(res);
                    if (s != null) using (StreamReader sr = new(s)) jsonText = sr.ReadToEnd();
                }
            }
            if (!string.IsNullOrWhiteSpace(jsonText))
            {
                var list = JsonSerializer.Deserialize<List<ContainerTypeDef>>(jsonText);
                if (list != null)
                {
                    foreach (var d in list)
                    {
                        if (string.IsNullOrWhiteSpace(d.Id)) continue;
                        if (string.IsNullOrWhiteSpace(d.Vmdl))
                            d.Vmdl = $"models/df_containers/{d.Id}/{d.Id}.vmdl";
                        d.GridW = Math.Clamp(d.GridW, 3, 6);
                        d.GridH = Math.Clamp(d.GridH, 3, 7);
                        containerDefs[d.Id] = d;
                    }
                }
            }
            Log($"CONTAINERS_DEFS loaded count={containerDefs.Count}");
        }
        catch (Exception ex)
        {
            Log("CONTAINERS_DEFS ERR " + ex.Message);
        }
    }

    private void PrecacheContainerAssets(ResourceManifest manifest)
    {
        containerAssetsPrecached = false;
        if (!MapHasContainerAssets()) return;
        try { manifest.AddResource("panorama/layout/custom_game/raid_container_search.vxml"); } catch { }
        int cnt = 0;
        foreach (var def in containerDefs.Values)
        {
            if (string.IsNullOrWhiteSpace(def.Vmdl)) continue;
            try
            {
                manifest.AddResource(def.Vmdl);
                cnt++;
            }
            catch { }
        }
        containerAssetsPrecached = cnt > 0;
        Log($"CONTAINERS_PRECACHE models={cnt} hud=1 map={Server.MapName}");
    }

    private CCSCustomHudLayout EnsureContainerHud(out bool newlyCreated)
    {
        if (containerHud != null && containerHud.IsValid)
        {
            newlyCreated = false;
            return containerHud;
        }
        CCSCustomHudLayout hud = Utilities.CreateEntityByName<CCSCustomHudLayout>("custom_hud_layout")
            ?? throw new InvalidOperationException("Unable to create raid_container_search custom_hud_layout");
        hud.StrLayout = ContainerSearchHudResource;
        hud.Observable = false;
        hud.DispatchSpawn();
        containerHud = hud;
        containerHudCaches.Clear();
        newlyCreated = true;
        return hud;
    }

    private void ClearWorldContainers()
    {
        CloseAllContainerUis(destroyHud: false);
        foreach (var c in worldContainers)
        {
            try
            {
                if (c.Prop != null && c.Prop.IsValid && c.Prop.EntityHandle.Raw == c.PropRaw)
                    c.Prop.Remove();
            }
            catch { }
        }
        worldContainers.Clear();
    }

    private void OnContainersMapStart()
    {
        ClearWorldContainers();
        containerHud = null;
        containerHudCaches.Clear();
        containerRenderQueues.Clear();
        if (!MapHasContainerAssets()) return;

        AddTimer(1.4f, () =>
        {
            try
            {
                var ch = EnsureContainerHud(out bool fresh);
                Log($"CONTAINER_HUD_PRESPAWN idx={ch.Index} fresh={fresh} map={Server.MapName}");
            }
            catch (Exception ex) { Log("CONTAINER_HUD_PRESPAWN ERR " + ex.Message); }

            if (IsContainerTestMap())
            {
                SpawnContainerTestGallery();
            }
            else if (IsDynamicBridgeMap())
            {
                SpawnSpaceportRaidContainers();
            }
        });
    }

    private static string MapSpaceportLabelToContainerId(string label, Random rng)
    {
        return (label ?? "").Trim().ToLowerInvariant() switch
        {
            "c_safe" => rng.NextDouble() < 0.5 ? "safe_code" : "safe_box",
            "c_small_safe" => "small_safe",
            "c_flight_case" => "flight_case",
            "c_briefcase" => "briefcase",
            "c_server" => "server_rack",
            "c_computer_case" => "computer_case",
            "c_computer" or "item/notebook.prefab" => "hacker_laptop",
            "c_large_weapon_crate" => "large_weapon_crate",
            "c_weapon_crates" or "c_ammo_crate" => "ammo_crate",
            "c_bird_nest" => "bird_nest",
            "c_tool_cabinet" => rng.NextDouble() < 0.5 ? "tool_cabinet" : "tool_cabinet_b",
            "c_military_med_kit" => "military_med_bag",
            "c_pile_of_medical_supplies" => "med_supply_pile",
            "c_locker" => "personal_locker",
            "c_travel_bag" => "travel_bag",
            "c_climbing_bag" => "operational_bag",
            "c_hidden_stash" => "wilderness_crate",
            "item/diannaobao.prefab" => "laptop_bag",
            "c_premium_suitcase" => "luxury_suitcase",
            "c_garbage_bin" => rng.NextDouble() < 0.5 ? "trash_can" : "dumpster",
            "c_drawer" => "drawer_cabinet",
            "c_piece_of_clothing" => rng.NextDouble() < 0.35 ? "lab_coat" : "clothing",
            "c_courier_carton" => "express_box",
            "c_storage_box" => "office_box",
            "c_premium_storage_box" => rng.NextDouble() < 0.5 ? "aviation_crate" : "tactical_supply_box",
            _ => "office_box",
        };
    }

    private void SpawnSpaceportRaidContainers()
    {
        if (!IsDynamicBridgeMap() || !containerAssetsPrecached || containerDefs.Count == 0) return;
        if (containerSpawnInProgress) return;

        ClearWorldContainers();
        Random rng = new();
        var candidates = new List<(ContainerTypeDef Def, float X, float Y, float Z, int Priority)>();
        var placedCoords = new List<(float X, float Y, float Z)>();

        bool TooClose(float x, float y, float z)
        {
            foreach (var p in placedCoords)
            {
                float dx = p.X - x, dy = p.Y - y, dz = p.Z - z;
                if (dx * dx + dy * dy + dz * dz < 42f * 42f) return true;
            }
            return false;
        }

        void Consider(LootPointDef pt, string fallbackLabel)
        {
            if (pt.Z < -400f || pt.Z > 2000f) return;
            if (IsPointInsideBrokenBridgeGap(pt.X, pt.Y, pt.Z)) return;
            if (TooClose(pt.X, pt.Y, pt.Z)) return;
            string cid = MapSpaceportLabelToContainerId(string.IsNullOrWhiteSpace(pt.Label) ? fallbackLabel : pt.Label, rng);
            if (!containerDefs.TryGetValue(cid, out var def))
                def = containerDefs.Values.First();
            int prio = def.Tier switch { "T0" => 0, "T1" => 1, "T2" => 2, "T3" => 3, _ => 4 };
            candidates.Add((def, pt.X, pt.Y, pt.Z, prio));
            placedCoords.Add((pt.X, pt.Y, pt.Z));
        }

        // Priority 1: All Spaceport Safes (T0)
        foreach (var pt in lootSafePoints) Consider(pt, "c_safe");
        // Priority 2: All 295 authentic Spaceport container locations
        foreach (var pt in lootGeneralPoints) Consider(pt, pt.Label);

        // Keep 100% of T0 & T1 containers, then randomly sample T2-T4 up to 140 total animated containers
        const int maxSpaceportContainers = 140;
        var chosen = candidates
            .OrderBy(c => c.Priority <= 1 ? c.Priority : 2)
            .ThenBy(_ => rng.Next())
            .Take(maxSpaceportContainers)
            .ToList();

        Queue<(ContainerTypeDef Def, float X, float Y, float Z)> queue = new();
        foreach (var c in chosen) queue.Enqueue((c.Def, c.X, c.Y, c.Z));

        containerSpawnInProgress = true;
        int curMatch = raidMatchId;
        int spawned = 0;

        void SpawnNextBatch()
        {
            if (!IsDynamicBridgeMap() || (raidMatchId != curMatch && raidPhase == RaidPhase.Lobby))
            {
                containerSpawnInProgress = false;
                return;
            }
            int n = 0;
            while (n < 4 && queue.Count > 0)
            {
                var item = queue.Dequeue();
                float z = item.Z + 1f + Math.Max(0f, item.Def.ZOffset);
                float yaw = (float)(rng.Next(0, 4) * 90);
                if (SpawnWorldContainer(item.Def, new Vector(item.X, item.Y, z), new QAngle(0f, yaw, 0f)) != null)
                    spawned++;
                n++;
            }
            if (queue.Count > 0)
            {
                AddTimer(0.12f, SpawnNextBatch);
            }
            else
            {
                containerSpawnInProgress = false;
                RefreshTransmitSplitCache();
                Log($"SPACEPORT_CONTAINERS_SPAWNED count={spawned} totalCandidates={candidates.Count} map={Server.MapName}");
            }
        }

        SpawnNextBatch();
    }

    private void SpawnContainerTestGallery()
    {
        ClearWorldContainers();
        if (containerDefs.Count == 0) return;

        // Clean showroom gallery layout on df_container_test:
        // Two spacious rows facing the central aisle so every container lid opens toward the player!
        // Row A (North, Y = +220, facing South yaw = 270): High-Value T0 & T1 & T2 containers
        // Row B (South, Y = -220, facing North yaw = 90):  T2, T3 & T4 containers
        var ordered = containerDefs.Values
            .OrderBy(d => d.Tier, StringComparer.Ordinal)
            .ThenBy(d => d.Name, StringComparer.Ordinal)
            .ToList();

        int half = (ordered.Count + 1) / 2;
        const float spacing = 128f;
        float startX = -((half - 1) * spacing * 0.5f);

        for (int i = 0; i < ordered.Count; i++)
        {
            bool northRow = i < half;
            int col = northRow ? i : (i - half);
            float x = startX + col * spacing;
            float y = northRow ? 220f : -220f;
            float yaw = northRow ? 270f : 90f;
            float z = 2f + Math.Max(0f, ordered[i].ZOffset);
            SpawnWorldContainer(ordered[i], new Vector(x, y, z), new QAngle(0f, yaw, 0f));
        }

        // Also spawn a clean showcase line of 12 loose 3D items (2 per rarity tier: White, Green, Blue, Purple, Gold, Red) along the center table/aisle!
        AddTimer(0.6f, SpawnTestMapLooseRarityShowcase);
        Log($"CONTAINER_GALLERY_SPAWNED containers={worldContainers.Count} map={Server.MapName}");
    }

    private void SpawnTestMapLooseRarityShowcase()
    {
        if (!IsContainerTestMap() || catalog == null) return;
        List<ItemSelection> ready = catalog.GetReadySelections(registeredModels);
        if (ready.Count == 0) return;
        Random rng = new();
        int idx = 0;
        for (int q = 1; q <= 6; q++)
        {
            var pool = ready.Where(x => x.Quality == q && !x.Id.StartsWith("1505", StringComparison.Ordinal)).OrderBy(_ => rng.Next()).Take(2).ToList();
            if (pool.Count == 0) pool = ready.Where(x => x.Quality == q).Take(2).ToList();
            foreach (var it in pool)
            {
                float x = -330f + idx * 60f;
                float y = 0f;
                float z = 36f; // rests on center showcase table (Z=32) or floor
                TrySpawnWorldItem(it, new Vector(x, y, z), new QAngle(0f, (idx * 37f) % 360f, 0f), new Vector(0, 0, 0), out _);
                idx++;
            }
        }
        Log($"CONTAINER_GALLERY_LOOSE_SHOWCASE spawned={idx}");
    }

    private WorldContainerInstance? SpawnWorldContainer(ContainerTypeDef def, Vector pos, QAngle ang)
    {
        try
        {
            CDynamicProp? prop = Utilities.CreateEntityByName<CDynamicProp>("prop_dynamic_override");
            if (prop == null || !prop.IsValid) return null;

            CEntityKeyValues kv = new();
            kv.SetString("model", def.Vmdl);
            kv.SetVector("origin", pos);
            kv.SetAngle("angles", ang);
            kv.SetInt("solid", (int)SolidType_t.SOLID_VPHYSICS);
            kv.SetBool("use_animgraph", false);

            prop.UseAnimGraph = false;
            prop.Teleport(pos, ang, new Vector(0, 0, 0));
            prop.Collision.SolidType = SolidType_t.SOLID_VPHYSICS;
            prop.Collision.SolidFlags = 0;
            prop.DispatchSpawn(kv);

            prop.Teleport(pos, ang, new Vector(0, 0, 0));
            prop.Collision.SolidType = SolidType_t.SOLID_VPHYSICS;
            prop.Collision.SolidFlags = 0;
            Utilities.SetStateChanged(prop, "CBaseModelEntity", "m_Collision");
            try { prop.AcceptInput("EnableCollision"); } catch { }

            prop.AcceptInput("SetIdleAnimationNotLooping", value: "idle_closed");
            prop.AcceptInput("SetAnimationNotLooping", value: "idle_closed");

            var inst = new WorldContainerInstance
            {
                Id = nextWorldContainerId++,
                Def = def,
                Prop = prop,
                PropRaw = prop.EntityHandle.Raw,
                Pos = pos,
                Ang = ang,
                IsOpen = false,
                LootGenerated = false,
            };
            RollContainerLoot(inst);
            worldContainers.Add(inst);
            return inst;
        }
        catch (Exception ex)
        {
            Log($"CONTAINER_SPAWN_ERR id={def.Id} {ex.Message}");
            return null;
        }
    }

    private static string InferItemCategory(ItemSelection x)
    {
        if (x.Id.StartsWith("1505", StringComparison.Ordinal) || x.Section.Equals("keycards", StringComparison.OrdinalIgnoreCase)) return "keycard";
        if (x.Id.StartsWith("1406", StringComparison.Ordinal)) return "repair";
        if (x.Id.StartsWith("1402", StringComparison.Ordinal) || x.Id.StartsWith("1403", StringComparison.Ordinal) || x.Id.StartsWith("1404", StringComparison.Ordinal) || x.Id.StartsWith("1405", StringComparison.Ordinal)) return "meds";
        if (x.Id.StartsWith("1501", StringComparison.Ordinal)) return "household";
        if (x.Id.StartsWith("1502", StringComparison.Ordinal)) return "tools";
        if (x.Id.StartsWith("1503", StringComparison.Ordinal)) return "electronics";
        if (x.Id.StartsWith("1504", StringComparison.Ordinal)) return "medical";
        if (x.Id.StartsWith("1506", StringComparison.Ordinal)) return "energy";
        if (x.Id.StartsWith("1507", StringComparison.Ordinal)) return "intel";
        if (x.Id.StartsWith("1508", StringComparison.Ordinal)) return x.Quality >= 6 ? "treasure" : "craft";
        string tag = (x.CategoryTag ?? "").ToUpperInvariant();
        if (tag is "TECH") return "electronics";
        if (tag is "MED") return "medical";
        if (tag is "INTEL") return "intel";
        if (tag is "KEY") return "keycard";
        if (tag is "REPAIR") return "repair";
        if (tag is "FUEL") return "energy";
        if (tag is "RED" or "GOLD" or "LUXURY") return "treasure";
        return "household";
    }

    private void RollContainerLoot(WorldContainerInstance inst)
    {
        inst.Items.Clear();
        inst.LootGenerated = true;
        inst.SearchingIndex = -1;
        inst.NextSlotUid = 1;

        if (catalog == null) return;
        List<ItemSelection> all = catalog.GetReadySelections(registeredModels);
        if (all.Count == 0) return;

        Random rng = new();
        int gw = inst.Def.GridW;
        int gh = inst.Def.GridH;
        bool[,] occ = new bool[gw, gh];

        int targetCount = inst.Def.Tier switch
        {
            "T0" => rng.Next(2, 5),
            "T1" => rng.Next(3, 6),
            "T2" => rng.Next(2, 6),
            "T3" => rng.Next(2, 5),
            _ => rng.Next(2, 4),
        };
        if (gw * gh <= 9) targetCount = Math.Min(targetCount, 3);
        if (gw * gh >= 24) targetCount = Math.Min(8, targetCount + 1);

        int RollQuality(string tier)
        {
            // Authentic Delta Force Space City Confidential per-item drop curve (no guaranteed Reds!)
            double r = rng.NextDouble();
            return tier switch
            {
                "T0" => r < 0.045 ? 6 : r < 0.365 ? 5 : r < 0.785 ? 4 : 3,
                "T1" => r < 0.025 ? 6 : r < 0.205 ? 5 : r < 0.565 ? 4 : r < 0.865 ? 3 : 2,
                "T2" => r < 0.009 ? 6 : r < 0.084 ? 5 : r < 0.324 ? 4 : r < 0.674 ? 3 : r < 0.920 ? 2 : 1,
                "T3" => r < 0.0035 ? 6 : r < 0.0385 ? 5 : r < 0.1785 ? 4 : r < 0.4785 ? 3 : r < 0.800 ? 2 : 1,
                _ => r < 0.0020 ? 6 : r < 0.0200 ? 5 : r < 0.1100 ? 4 : r < 0.3500 ? 3 : r < 0.700 ? 2 : 1,
            };
        }

        HashSet<string> cats = new(inst.Def.Categories, StringComparer.OrdinalIgnoreCase);
        bool TryPlace(ItemSelection spec, out int px, out int py, out int pw, out int ph)
        {
            foreach (var (cw, ch) in new[] { (spec.GridW, spec.GridH), (spec.GridH, spec.GridW) })
            {
                if (cw > gw || ch > gh) continue;
                for (int y = 0; y <= gh - ch; y++)
                {
                    for (int x = 0; x <= gw - cw; x++)
                    {
                        bool free = true;
                        for (int dy = 0; dy < ch && free; dy++)
                            for (int dx = 0; dx < cw && free; dx++)
                                if (occ[x + dx, y + dy]) free = false;
                        if (free)
                        {
                            for (int dy = 0; dy < ch; dy++)
                                for (int dx = 0; dx < cw; dx++)
                                    occ[x + dx, y + dy] = true;
                            px = x; py = y; pw = cw; ph = ch;
                            return true;
                        }
                    }
                }
            }
            px = py = pw = ph = 0;
            return false;
        }

        for (int attempt = 0; attempt < targetCount * 4 && inst.Items.Count < targetCount && inst.Items.Count < MaxContainerUiSlots; attempt++)
        {
            int q = RollQuality(inst.Def.Tier);
            var pool = all.Where(x => x.Quality == q && cats.Contains(InferItemCategory(x))).ToList();
            if (pool.Count == 0) pool = all.Where(x => x.Quality == q && !x.Id.StartsWith("1505", StringComparison.Ordinal)).ToList();
            if (pool.Count == 0) pool = all.Where(x => x.Quality == q).ToList();
            if (pool.Count == 0) pool = all;

            ItemSelection pick = pool[rng.Next(pool.Count)];
            if (TryPlace(pick, out int px, out int py, out int pw, out int ph))
            {
                inst.Items.Add(new ContainerItemSlot
                {
                    SlotUid = inst.NextSlotUid++,
                    Spec = pick,
                    X = px,
                    Y = py,
                    W = pw,
                    H = ph,
                    Revealed = false,
                });
            }
        }
    }

    private void SetContainerOpenState(WorldContainerInstance inst, bool open)
    {
        if (inst.Prop == null || !inst.Prop.IsValid || inst.Prop.EntityHandle.Raw != inst.PropRaw)
            return;
        if (inst.IsOpen == open) return;
        inst.IsOpen = open;
        try
        {
            if (open)
            {
                inst.Prop.AcceptInput("SetIdleAnimationNotLooping", value: "idle_open");
                inst.Prop.AcceptInput("SetAnimationNotLooping", value: "open");
            }
            else
            {
                inst.Prop.AcceptInput("SetIdleAnimationNotLooping", value: "idle_closed");
                inst.Prop.AcceptInput("SetAnimationNotLooping", value: "close");
            }
        }
        catch (Exception ex)
        {
            Log($"CONTAINER_ANIM_ERR id={inst.Def.Id} open={open} {ex.Message}");
        }
    }

    private WorldContainerInstance? FindLookedContainer(CCSPlayerController player, out float distOut)
    {
        distOut = float.MaxValue;
        if (worldContainers.Count == 0) return null;
        CCSPlayerPawn? pawn = player.PlayerPawn.Value;
        if (pawn == null || !pawn.IsValid || pawn.AbsOrigin == null) return null;

        Vector eyePos = new(pawn.AbsOrigin.X + pawn.ViewOffset.X, pawn.AbsOrigin.Y + pawn.ViewOffset.Y, pawn.AbsOrigin.Z + pawn.ViewOffset.Z);
        QAngle eye = pawn.EyeAngles;
        double pr = eye.X * Math.PI / 180.0;
        double yr = eye.Y * Math.PI / 180.0;
        float fx = (float)(Math.Cos(pr) * Math.Cos(yr));
        float fy = (float)(Math.Cos(pr) * Math.Sin(yr));
        float fz = (float)(-Math.Sin(pr));

        WorldContainerInstance? best = null;
        float bestScore = float.MaxValue;
        foreach (var c in worldContainers)
        {
            if (c.Prop == null || !c.Prop.IsValid || c.Prop.EntityHandle.Raw != c.PropRaw) continue;
            float cx = c.Pos.X;
            float cy = c.Pos.Y;
            float cz = c.Pos.Z + 26f;
            float dx = cx - eyePos.X;
            float dy = cy - eyePos.Y;
            float dz = cz - eyePos.Z;
            float dist = MathF.Sqrt(dx * dx + dy * dy + dz * dz);
            if (dist > 135f || dist < 1f) continue;
            float dot = (dx * fx + dy * fy + dz * fz) / dist;
            if (dot < 0.70f) continue;
            float score = dist * (1.25f - dot);
            if (score < bestScore)
            {
                bestScore = score;
                best = c;
                distOut = dist;
            }
        }
        return best;
    }

    private bool TryInteractContainerOnUse(CCSPlayerController player)
    {
        WorldContainerInstance? c = FindLookedContainer(player, out _);
        if (c == null) return false;
        OpenContainerSearchUi(player, c);
        return true;
    }

    private string? GetContainerPromptHtml(CCSPlayerController player)
    {
        // Center-screen HTML prompt suppressed per user preference; pressing [E] while looking at a container still opens it cleanly.
        return null;
    }

    private void OpenContainerSearchUi(CCSPlayerController player, WorldContainerInstance inst)
    {
        if (pluginUnloaded) return;
        try
        {
            CloseInventoryUi(player);
            CloseArmoryUi(player);

            if (!inst.IsOpen)
                SetContainerOpenState(inst, true);

            // Start progressive searching if any unsearched item remains
            if (inst.SearchingIndex < 0)
            {
                int firstUn = inst.Items.FindIndex(x => !x.Revealed);
                if (firstUn >= 0)
                {
                    inst.SearchingIndex = firstUn;
                    float stepTime = Math.Clamp(inst.Def.SearchTimePerItem, 0.55f, 1.35f);
                    inst.NextRevealAt = Server.CurrentTime + stepTime;
                }
            }

            CCSCustomHudLayout hud = EnsureContainerHud(out bool newlyCreated);
            var session = new ContainerSearchSession
            {
                Player = player,
                SteamId = player.SteamID,
                PlayerRaw = player.EntityHandle.Raw,
                ContainerId = inst.Id,
                StatusMessage = inst.Items.Any(x => !x.Revealed)
                    ? $"Searching {inst.Def.Name} ({inst.Def.GridW}x{inst.Def.GridH})..."
                    : (inst.Items.Count > 0 ? "Search complete. Click any item to inspect or take." : "Container is empty."),
            };
            containerSessions[player.Slot] = session;

            uint pRaw = player.EntityHandle.Raw;
            uint hRaw = hud.EntityHandle.Raw;
            void ActivateNow()
            {
                if (!player.IsValid || player.EntityHandle.Raw != pRaw) return;
                if (!containerSessions.TryGetValue(player.Slot, out var cur) || cur != session) return;
                if (containerHud == null || !containerHud.IsValid || containerHud.EntityHandle.Raw != hRaw) return;
                NativeAPI.SetHasClassForPlayer(containerHud.Handle, player.Handle, ContainerSearchRootId, "show", true);
                NativeAPI.SetInputCaptureEnabled(containerHud.Handle, player.Handle, true);
                RenderContainerSearchUi(containerHud, player, session, inst);
                Log($"CNT_OPEN steam={player.SteamID} cid={inst.Def.Id} grid={inst.Def.GridW}x{inst.Def.GridH} items={inst.Items.Count}");
            }

            if (newlyCreated) AddTimer(0.15f, ActivateNow);
            else ActivateNow();
        }
        catch (Exception ex)
        {
            CloseContainerSearchUi(player);
            Log("CNT_OPEN ERR " + ex.Message);
        }
    }

    private void CloseContainerSearchUi(CCSPlayerController player)
    {
        bool had = containerSessions.Remove(player.Slot);
        containerRenderQueues.Remove(player.Slot);
        if (containerHud != null && containerHud.IsValid && player.IsValid)
        {
            try { NativeAPI.SetInputCaptureEnabled(containerHud.Handle, player.Handle, false); } catch { }
            try { NativeAPI.SetHasClassForPlayer(containerHud.Handle, player.Handle, ContainerSearchRootId, "show", false); } catch { }
            if (had) Log($"CNT_CLOSE steam={player.SteamID} slot={player.Slot}");
        }
    }

    private void CloseContainerForSlot(int slot)
    {
        if (containerSessions.TryGetValue(slot, out var s) && s.Player.IsValid)
            CloseContainerSearchUi(s.Player);
        else
            containerSessions.Remove(slot);
        containerHudCaches.Remove(slot);
        containerRenderQueues.Remove(slot);
    }

    private void CloseAllContainerUis(bool destroyHud)
    {
        foreach (int slot in containerSessions.Keys.ToArray())
            CloseContainerForSlot(slot);
        containerSessions.Clear();
        containerRenderQueues.Clear();
        if (destroyHud && containerHud != null && containerHud.IsValid)
        {
            try { containerHud.Remove(); } catch { }
            containerHud = null;
            containerHudCaches.Clear();
        }
    }

    private void TickContainerSearch()
    {
        // 1. Progressive slot-by-slot searching
        float now = Server.CurrentTime;
        foreach (var inst in worldContainers)
        {
            if (inst.SearchingIndex < 0) continue;
            if (now < inst.NextRevealAt) continue;

            // Only advance search while at least one player has this container open
            var viewers = containerSessions.Values.Where(s => s.ContainerId == inst.Id && s.Player.IsValid).ToList();
            if (viewers.Count == 0) continue;

            if (inst.SearchingIndex < inst.Items.Count)
            {
                var revealed = inst.Items[inst.SearchingIndex];
                revealed.Revealed = true;
                int nextUn = inst.Items.FindIndex(x => !x.Revealed);
                inst.SearchingIndex = nextUn;
                if (nextUn >= 0)
                {
                    float stepTime = Math.Clamp(inst.Def.SearchTimePerItem, 0.55f, 1.35f);
                    // Extra suspense on big high-tier items
                    if (inst.Items[nextUn].Spec.Quality >= 5) stepTime += 0.25f;
                    inst.NextRevealAt = now + stepTime;
                }
                foreach (var v in viewers)
                {
                    v.StatusMessage = nextUn >= 0
                        ? $"Found {revealed.Spec.DisplayName} ({RarityStyle.FormatCompactValue(revealed.Spec.Value)}) — continuing search..."
                        : $"Search complete! Found {revealed.Spec.DisplayName}.";
                    if (containerHud != null && containerHud.IsValid)
                        RenderContainerSearchUi(containerHud, v.Player, v, inst);
                }
            }
            else
            {
                inst.SearchingIndex = -1;
            }
        }

        // 2. Drain container HUD queue fast (20 calls / tick every tick -> <0.10s full update, zero stale colors or half-sized tiles!)
        if (containerRenderQueues.Count > 0)
        {
            const int MaxContainerCallsPerTick = 20;
            foreach (int slot in containerRenderQueues.Keys.ToArray())
            {
                if (!containerRenderQueues.TryGetValue(slot, out var q) || q.Count == 0)
                {
                    containerRenderQueues.Remove(slot);
                    continue;
                }
                int sent = 0;
                while (sent < MaxContainerCallsPerTick && q.Count > 0)
                {
                    try { q.Dequeue()(); } catch { }
                    sent++;
                }
                if (q.Count == 0) containerRenderQueues.Remove(slot);
            }
        }
    }

    private static bool CanPlaceInContainer(WorldContainerInstance inst, int x, int y, int w, int h, int ignoreUid = -1)
    {
        if (x < 0 || y < 0 || w <= 0 || h <= 0 || x + w > inst.Def.GridW || y + h > inst.Def.GridH) return false;
        if (ignoreUid < 0 && inst.Items.Count >= MaxContainerUiSlots) return false;
        foreach (var o in inst.Items)
        {
            if (o.SlotUid == ignoreUid) continue;
            bool overlap = x < o.X + o.W && x + w > o.X && y < o.Y + o.H && y + h > o.Y;
            if (overlap) return false;
        }
        return true;
    }

    private static bool TryPlaceIntoInvAt(PlayerBlockInventory inv, ItemSelection spec, GridContainerKind kind, int cx, int cy, out GridItemInstance? placed)
    {
        placed = null;
        GridContainer dst = inv.GetContainer(kind);
        (int cw, int ch)[] orientations = spec.GridW == spec.GridH
            ? new[] { (spec.GridW, spec.GridH) }
            : new[] { (spec.GridW, spec.GridH), (spec.GridH, spec.GridW) };

        // 1. Try exact clicked cell (cx, cy) — clamped inward if near right/bottom edge
        foreach (var (tw, th) in orientations)
        {
            int px = Math.Clamp(cx, 0, Math.Max(0, dst.Cols - tw));
            int py = Math.Clamp(cy, 0, Math.Max(0, dst.Rows - th));
            if (dst.CanPlace(px, py, tw, th))
            {
                placed = inv.TryAddAt(spec, kind, px, py, tw, th);
                if (placed != null) return true;
            }
        }
        // 2. Fallback: any open spot in that clicked container
        placed = inv.TryAddTo(spec, kind);
        return placed != null;
    }

    private bool TryHandleContainerHudClick(CCSPlayerController player, CCSCustomHudLayout layout, string id)
    {
        if (containerHud == null || !containerHud.IsValid || !layout.IsValid || layout.EntityHandle.Raw != containerHud.EntityHandle.Raw)
            return false;
        if (!player.IsValid) return true;

        if (id == "cnt_close" || id == "cnt_dim")
        {
            CloseContainerSearchUi(player);
            return true;
        }
        if (!containerSessions.TryGetValue(player.Slot, out var session))
            return true;

        var inst = worldContainers.FirstOrDefault(c => c.Id == session.ContainerId);
        if (inst == null)
        {
            CloseContainerSearchUi(player);
            return true;
        }

        PlayerBlockInventory inv = GetInventory(player);

        // 1. Click on LEFT Operator Inventory item (cpkt_i_*, crig_i_*, csaf_i_*, cbag_i_*) -> select item
        static bool TryParseInvItemClick(string clickId, out GridContainerKind kind, out int slotIdx)
        {
            kind = GridContainerKind.Backpack; slotIdx = -1;
            if (clickId.StartsWith("cpkt_i_", StringComparison.Ordinal) && int.TryParse(clickId.Substring(7), out slotIdx)) { kind = GridContainerKind.Pockets; return true; }
            if (clickId.StartsWith("crig_i_", StringComparison.Ordinal) && int.TryParse(clickId.Substring(7), out slotIdx)) { kind = GridContainerKind.ChestRig; return true; }
            if (clickId.StartsWith("csaf_i_", StringComparison.Ordinal) && int.TryParse(clickId.Substring(7), out slotIdx)) { kind = GridContainerKind.SafeBox; return true; }
            if (clickId.StartsWith("cbag_i_", StringComparison.Ordinal) && int.TryParse(clickId.Substring(7), out slotIdx)) { kind = GridContainerKind.Backpack; return true; }
            return false;
        }
        if (TryParseInvItemClick(id, out GridContainerKind invKind, out int invIdx))
        {
            var grid = inv.GetContainer(invKind);
            if (invIdx >= 0 && invIdx < grid.Items.Count)
            {
                var gi = grid.Items[invIdx];
                session.SelectedSlotUid = null;
                session.SelectedInvUid = session.SelectedInvUid == gi.InstanceId ? null : gi.InstanceId;
                RenderContainerSearchUi(containerHud, player, session, inst);
            }
            return true;
        }

        // 2. Click on LEFT Operator Inventory cell (cpkt_c_x_y, crig_c_x_y, csaf_c_x_y, cbag_c_x_y) -> MOVE selected item there!
        static bool TryParseInvCellClick(string clickId, out GridContainerKind kind, out int cx, out int cy)
        {
            kind = GridContainerKind.Backpack; cx = 0; cy = 0;
            string[] parts = clickId.Split('_');
            if (parts.Length != 4 || parts[1] != "c") return false;
            if (!int.TryParse(parts[2], out cx) || !int.TryParse(parts[3], out cy)) return false;
            if (parts[0] == "cpkt") { kind = GridContainerKind.Pockets; return true; }
            if (parts[0] == "crig") { kind = GridContainerKind.ChestRig; return true; }
            if (parts[0] == "csaf") { kind = GridContainerKind.SafeBox; return true; }
            if (parts[0] == "cbag") { kind = GridContainerKind.Backpack; return true; }
            return false;
        }
        if (TryParseInvCellClick(id, out GridContainerKind dstKind, out int dstX, out int dstY))
        {
            // A) Moving from RIGHT Container -> LEFT Inventory cell!
            if (session.SelectedSlotUid.HasValue)
            {
                int sidx = inst.Items.FindIndex(x => x.SlotUid == session.SelectedSlotUid.Value && x.Revealed);
                if (sidx >= 0)
                {
                    var slot = inst.Items[sidx];
                    if (TryPlaceIntoInvAt(inv, slot.Spec, dstKind, dstX, dstY, out GridItemInstance? added) && added != null)
                    {
                        inst.Items.RemoveAt(sidx);
                        if (inst.SearchingIndex > sidx) inst.SearchingIndex--;
                        else if (inst.SearchingIndex >= inst.Items.Count) inst.SearchingIndex = inst.Items.FindIndex(x => !x.Revealed);
                        if (PlayerBlockInventory.IsMediShot(added)) SyncPlayerMediShots(player);
                        session.SelectedSlotUid = null;
                        RenderContainerSearchUi(containerHud, player, session, inst);
                    }
                }
                return true;
            }
            // B) Moving from LEFT Inventory -> LEFT Inventory cell (rearrange between Pockets / Rig / Safe / Backpack)!
            if (session.SelectedInvUid.HasValue)
            {
                GridItemInstance? selInv = inv.FindByInstanceId(session.SelectedInvUid.Value);
                if (selInv != null)
                {
                    GridContainer dstGrid = inv.GetContainer(dstKind);
                    int clampedX = Math.Clamp(dstX, 0, Math.Max(0, dstGrid.Cols - selInv.W));
                    int clampedY = Math.Clamp(dstY, 0, Math.Max(0, dstGrid.Rows - selInv.H));
                    bool moved = inv.TryMove(selInv, dstKind, clampedX, clampedY, out _);
                    if (!moved && (clampedX != dstX || clampedY != dstY))
                        moved = inv.TryMove(selInv, dstKind, dstX, dstY, out _);
                    if (moved)
                    {
                        if (PlayerBlockInventory.IsMediShot(selInv)) SyncPlayerMediShots(player);
                        session.SelectedInvUid = null;
                        RenderContainerSearchUi(containerHud, player, session, inst);
                    }
                }
                return true;
            }
            return true;
        }

        // 3. Click on RIGHT Container cell (cnt_c_x_y) -> move selected item (from Inventory or Container) into Container!
        if (id.StartsWith("cnt_c_", StringComparison.Ordinal))
        {
            string[] parts = id.Split('_');
            if (parts.Length == 4 && int.TryParse(parts[2], out int cx) && int.TryParse(parts[3], out int cy))
            {
                if (session.SelectedInvUid.HasValue)
                {
                    GridItemInstance? selInv = inv.FindByInstanceId(session.SelectedInvUid.Value);
                    if (selInv != null)
                    {
                        foreach (var (tw, th) in new[] { (selInv.W, selInv.H), (selInv.H, selInv.W) })
                        {
                            int px = Math.Clamp(cx, 0, Math.Max(0, inst.Def.GridW - tw));
                            int py = Math.Clamp(cy, 0, Math.Max(0, inst.Def.GridH - th));
                            if (CanPlaceInContainer(inst, px, py, tw, th))
                            {
                                inv.GetContainer(selInv.Container).Items.Remove(selInv);
                                if (PlayerBlockInventory.IsMediShot(selInv)) SyncPlayerMediShots(player);
                                inst.Items.Add(new ContainerItemSlot
                                {
                                    SlotUid = inst.NextSlotUid++,
                                    Spec = selInv.Spec,
                                    X = px, Y = py, W = tw, H = th,
                                    Revealed = true,
                                });
                                session.SelectedInvUid = null;
                                RenderContainerSearchUi(containerHud, player, session, inst);
                                return true;
                            }
                        }
                    }
                }
                else if (session.SelectedSlotUid.HasValue)
                {
                    int sidx = inst.Items.FindIndex(x => x.SlotUid == session.SelectedSlotUid.Value && x.Revealed);
                    if (sidx >= 0)
                    {
                        var slot = inst.Items[sidx];
                        int px = Math.Clamp(cx, 0, Math.Max(0, inst.Def.GridW - slot.W));
                        int py = Math.Clamp(cy, 0, Math.Max(0, inst.Def.GridH - slot.H));
                        if (CanPlaceInContainer(inst, px, py, slot.W, slot.H, slot.SlotUid))
                        {
                            slot.X = px; slot.Y = py;
                            session.SelectedSlotUid = null;
                            RenderContainerSearchUi(containerHud, player, session, inst);
                        }
                    }
                }
            }
            return true;
        }

        // 4. Click on RIGHT container item slot cnt_i_0 .. cnt_i_15
        if (id.StartsWith("cnt_i_", StringComparison.Ordinal) && int.TryParse(id.Substring(6), out int idx))
        {
            if (idx >= 0 && idx < inst.Items.Count)
            {
                var slot = inst.Items[idx];
                if (!slot.Revealed) return true;

                if (session.SelectedSlotUid == slot.SlotUid)
                {
                    // Second click quick-loots directly into inventory!
                    GridItemInstance? added = inv.TryAutoAdd(slot.Spec);
                    if (added != null)
                    {
                        inst.Items.RemoveAt(idx);
                        if (inst.SearchingIndex > idx) inst.SearchingIndex--;
                        else if (inst.SearchingIndex >= inst.Items.Count) inst.SearchingIndex = inst.Items.FindIndex(x => !x.Revealed);
                        if (PlayerBlockInventory.IsMediShot(added)) SyncPlayerMediShots(player);
                        session.SelectedSlotUid = null;
                        session.SelectedInvUid = null;
                    }
                }
                else
                {
                    session.SelectedInvUid = null;
                    session.SelectedSlotUid = slot.SlotUid;
                }
                RenderContainerSearchUi(containerHud, player, session, inst);
            }
            return true;
        }

        return true;
    }

    private void RenderContainerSearchUi(CCSCustomHudLayout hud, CCSPlayerController player, ContainerSearchSession session, WorldContainerInstance inst)
    {
        PlayerBlockInventory inv = GetInventory(player);
        if (!containerHudCaches.TryGetValue(player.Slot, out var cache))
            cache = containerHudCaches[player.Slot] = new HudDiffCache();
        // Clear any stale un-sent queue from a previous frame BEFORE queuing fresh diffs;
        // because cache is ONLY updated inside execution, the cache always matches what the client ACTUALLY received!
        var queue = new Queue<Action>();
        containerRenderQueues[player.Slot] = queue;

        nint hudH = hud.Handle;
        nint plH = player.Handle;
        uint hudRaw = hud.EntityHandle.Raw;
        uint plRaw = player.EntityHandle.Raw;

        void SetText(string k, string v)
        {
            if (cache.LastTexts.TryGetValue(k, out string? prev) && string.Equals(prev, v, StringComparison.Ordinal)) return;
            string ck = k, cv = v;
            queue.Enqueue(() =>
            {
                if (containerHud != null && containerHud.IsValid && containerHud.EntityHandle.Raw == hudRaw && player.IsValid && player.EntityHandle.Raw == plRaw)
                {
                    NativeAPI.SetDialogVariableStringForPlayer(hudH, plH, ContainerSearchRootId, ck, cv);
                    cache.LastTexts[ck] = cv;
                }
            });
        }
        void SetCls(string panel, string cls, bool val)
        {
            var key = (panel, cls);
            if (cache.LastClasses.TryGetValue(key, out bool prev)) { if (prev == val) return; }
            else if (!val) return;
            string cp = panel, cc = cls; bool cv = val;
            queue.Enqueue(() =>
            {
                if (containerHud != null && containerHud.IsValid && containerHud.EntityHandle.Raw == hudRaw && player.IsValid && player.EntityHandle.Raw == plRaw)
                {
                    NativeAPI.SetHasClassForPlayer(hudH, plH, cp, cc, cv);
                    cache.LastClasses[(cp, cc)] = cv;
                }
            });
        }
        void SetQualityExclusive(string panel, int activeQ)
        {
            // ALWAYS clear old Q classes BEFORE enabling activeQ so CSS cascade never leaves a stale higher Q!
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
                    if (containerHud != null && containerHud.IsValid && containerHud.EntityHandle.Raw == hudRaw && player.IsValid && player.EntityHandle.Raw == plRaw)
                    {
                        NativeAPI.SetHasClassForPlayer(hudH, plH, panel, oldCls, false);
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
                        if (containerHud != null && containerHud.IsValid && containerHud.EntityHandle.Raw == hudRaw && player.IsValid && player.EntityHandle.Raw == plRaw)
                        {
                            NativeAPI.SetHasClassForPlayer(hudH, plH, panel, newCls, true);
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

        int revValue = inst.Items.Where(x => x.Revealed).Sum(x => x.Spec.Value);
        SetText("cnt_title", inst.Def.Name.ToUpperInvariant());
        SetText("cnt_value", revValue.ToString("N0"));
        SetText("inv_pkt", $"{inv.Pockets.UsedCells}/{inv.Pockets.TotalCells}");
        SetText("inv_rig", $"{inv.ChestRig.UsedCells}/{inv.ChestRig.TotalCells}");
        SetText("inv_saf", $"{inv.SafeBox.UsedCells}/{inv.SafeBox.TotalCells}");
        SetText("inv_bag", $"{inv.Backpack.UsedCells}/{inv.Backpack.TotalCells}");

        // Render LEFT Operator Inventory grids (Pockets 4x1, Rig 4x2, Safe 2x2, Backpack 6x9)
        void RenderInvGrid(GridContainer grid, string prefix, int maxSlots, int maxCols, int maxRows)
        {
            for (int i = 0; i < maxSlots; i++)
            {
                string pid = $"{prefix}_{i}";
                if (i < grid.Items.Count)
                {
                    var gi = grid.Items[i];
                    for (int x = 0; x < maxCols; x++) SetCls(pid, "X" + x, gi.X == x);
                    for (int y = 0; y < maxRows; y++) SetCls(pid, "Y" + y, gi.Y == y);
                    for (int w = 1; w <= 4; w++) SetCls(pid, "W" + w, gi.W == w);
                    for (int h = 1; h <= 4; h++) SetCls(pid, "H" + h, gi.H == h);
                    SetCls(pid, "Rot", gi.W != gi.Spec.GridW);
                    SetQualityExclusive(pid, RarityStyle.ClampQualityClass(gi.Spec.Quality));
                    SetIconCls(pid, gi.Spec.IconClass);
                    SetText(pid + "_name", gi.Spec.DisplayName);
                    SetText(pid + "_tag", gi.Spec.CategoryTag);
                    SetText(pid + "_val", RarityStyle.FormatCompactValue(gi.Spec.Value));
                    SetCls(pid, "Sel", session.SelectedInvUid == gi.InstanceId);
                    SetCls(pid, "show", true);
                }
                else
                {
                    SetCls(pid, "show", false);
                    SetCls(pid, "Sel", false);
                    SetQualityExclusive(pid, 0);
                    SetIconCls(pid, null);
                }
            }
        }
        RenderInvGrid(inv.Pockets, "cpkt_i", 4, 4, 1);
        RenderInvGrid(inv.ChestRig, "crig_i", 8, 4, 2);
        RenderInvGrid(inv.SafeBox, "csaf_i", 4, 2, 2);
        RenderInvGrid(inv.Backpack, "cbag_i", 36, 6, 9);

        // Set dynamic RIGHT container grid dimensions CW3..CW6 / CH3..CH7
        for (int cw = 3; cw <= 6; cw++) SetCls("CntGrid", "CW" + cw, inst.Def.GridW == cw);
        for (int ch = 3; ch <= 7; ch++) SetCls("CntGrid", "CH" + ch, inst.Def.GridH == ch);

        for (int i = 0; i < MaxContainerUiSlots; i++)
        {
            string pid = $"cnt_i_{i}";
            if (i < inst.Items.Count)
            {
                var it = inst.Items[i];
                bool isSearching = !it.Revealed && i == inst.SearchingIndex;
                for (int x = 0; x < 6; x++) SetCls(pid, "X" + x, it.X == x);
                for (int y = 0; y < 7; y++) SetCls(pid, "Y" + y, it.Y == y);
                for (int w = 1; w <= 4; w++) SetCls(pid, "W" + w, it.W == w);
                for (int h = 1; h <= 4; h++) SetCls(pid, "H" + h, it.H == h);
                SetCls(pid, "Rot", it.Revealed && it.W != it.Spec.GridW);

                if (it.Revealed)
                {
                    SetCls(pid, "Unsearched", false);
                    SetCls(pid, "Searching", false);
                    SetQualityExclusive(pid, RarityStyle.ClampQualityClass(it.Spec.Quality));
                    SetIconCls(pid, it.Spec.IconClass);
                    SetText(pid + "_name", it.Spec.DisplayName);
                    SetText(pid + "_tag", it.Spec.CategoryTag);
                    SetText(pid + "_val", RarityStyle.FormatCompactValue(it.Spec.Value));
                    SetCls(pid, "Sel", session.SelectedSlotUid == it.SlotUid);
                }
                else
                {
                    // Zero rarity color leak while searching or unsearched!
                    SetQualityExclusive(pid, 0);
                    SetIconCls(pid, null);
                    SetCls(pid, "Sel", false);
                    SetCls(pid, "Unsearched", !isSearching);
                    SetCls(pid, "Searching", isSearching);
                    SetText(pid + "_name", isSearching ? "SCANNING..." : "");
                    SetText(pid + "_tag", isSearching ? "..." : "?");
                    SetText(pid + "_val", "");
                }
                SetCls(pid, "show", true);
            }
            else
            {
                SetCls(pid, "show", false);
                SetCls(pid, "Sel", false);
                SetCls(pid, "Unsearched", false);
                SetCls(pid, "Searching", false);
                SetQualityExclusive(pid, 0);
                SetIconCls(pid, null);
            }
        }
    }

    private void CmdContainerOpen(CCSPlayerController? player, CommandInfo cmd)
    {
        if (player == null || !player.IsValid) { cmd.ReplyToCommand("Human player required."); return; }
        var c = FindLookedContainer(player, out _);
        if (c == null) { cmd.ReplyToCommand("[Containers] Look at a container within 135 units."); return; }
        OpenContainerSearchUi(player, c);
    }

    private void CmdContainerClose(CCSPlayerController? player, CommandInfo cmd)
    {
        string arg = cmd.ArgCount >= 2 ? cmd.GetArg(1).Trim().ToLowerInvariant() : "";
        if (arg == "all" || player == null || !player.IsValid)
        {
            foreach (var c in worldContainers) SetContainerOpenState(c, false);
            cmd.ReplyToCommand($"[Containers] Played CLOSE animation on all {worldContainers.Count} containers.");
            return;
        }
        var target = FindLookedContainer(player, out _);
        if (target == null) { cmd.ReplyToCommand("[Containers] Look at a container (or use !cclose all)."); return; }
        SetContainerOpenState(target, false);
        cmd.ReplyToCommand($"[Containers] Closed {target.Def.Name}.");
    }

    private void CmdContainerRefill(CCSPlayerController? player, CommandInfo cmd)
    {
        CloseAllContainerUis(destroyHud: false);
        foreach (var c in worldContainers)
        {
            SetContainerOpenState(c, false);
            RollContainerLoot(c);
        }
        int totalItems = worldContainers.Sum(c => c.Items.Count);
        long totalVal = worldContainers.Sum(c => c.Items.Sum(x => (long)x.Spec.Value));
        cmd.ReplyToCommand($"[Containers] Refilled & closed {worldContainers.Count} containers ({totalItems} items, total value ${totalVal:N0}).");
    }

    private void CmdContainerStats(CCSPlayerController? player, CommandInfo cmd)
    {
        cmd.ReplyToCommand($"[Containers] Active={worldContainers.Count} defs={containerDefs.Count} map={Server.MapName}:");
        foreach (var c in worldContainers)
        {
            long val = c.Items.Sum(x => (long)x.Spec.Value);
            string tiers = string.Join(",", c.Items.Select(x => "Q" + x.Spec.Quality));
            cmd.ReplyToCommand($"  #{c.Id:D2} {c.Def.Name,-22} {c.Def.GridW}x{c.Def.GridH} {c.Def.Tier} {(c.IsOpen ? "OPEN  " : "CLOSED")} items={c.Items.Count} val=${val:N0} [{tiers}]");
        }
    }

    private void CmdSpawnAllTiers(CCSPlayerController? player, CommandInfo cmd)
    {
        if (player == null || !player.IsValid || player.PlayerPawn.Value is not { IsValid: true, AbsOrigin: not null } pawn)
        {
            cmd.ReplyToCommand("Alive human player required.");
            return;
        }
        if (catalog == null) { cmd.ReplyToCommand("Catalog not loaded."); return; }
        List<ItemSelection> ready = catalog.GetReadySelections(registeredModels);
        Random rng = new();
        QAngle eye = pawn.EyeAngles;
        double yr = eye.Y * Math.PI / 180.0;
        float fx = (float)Math.Cos(yr), fy = (float)Math.Sin(yr);
        float rx = -fy, ry = fx;

        int spawned = 0;
        for (int q = 1; q <= 6; q++)
        {
            var pool = ready.Where(x => x.Quality == q && !x.Id.StartsWith("1505", StringComparison.Ordinal)).ToList();
            if (pool.Count == 0) pool = ready.Where(x => x.Quality == q).ToList();
            if (pool.Count == 0) continue;
            var pick = pool[rng.Next(pool.Count)];
            float side = (q - 3.5f) * 28f;
            Vector sp = new(pawn.AbsOrigin.X + fx * 72f + rx * side, pawn.AbsOrigin.Y + fy * 72f + ry * side, pawn.AbsOrigin.Z + 38f);
            if (TrySpawnWorldItem(pick, sp, new QAngle(0, (eye.Y + 180f) % 360f, 0), new Vector(0, 0, 15f), out _))
                spawned++;
        }
        cmd.ReplyToCommand($"[AllTiers] Spawned {spawned} loose 3D items (White Q1 -> Red Q6) in front of you!");
    }
}
