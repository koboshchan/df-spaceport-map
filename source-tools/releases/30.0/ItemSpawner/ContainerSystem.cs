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
        });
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
        if (containerSessions.ContainsKey(player.Slot) || invSessions.ContainsKey(player.Slot))
            return null;
        WorldContainerInstance? c = FindLookedContainer(player, out _);
        if (c == null) return null;

        string tierColor = c.Def.Tier switch
        {
            "T0" => "#FF5450",
            "T1" => "#F5B82E",
            "T2" => "#C06BFF",
            "T3" => "#45A6FF",
            _ => "#9FB4BA",
        };
        string nameEnc = WebUtility.HtmlEncode(c.Def.Name);
        int rev = c.Items.Count(x => x.Revealed);
        int total = c.Items.Count;
        int revVal = c.Items.Where(x => x.Revealed).Sum(x => x.Spec.Value);
        string stateInfo = !c.IsOpen
            ? $"CLOSED  •  {c.Def.GridW}x{c.Def.GridH}  •  {c.Def.Tier}"
            : (rev < total ? $"OPEN ({rev}/{total} searched)  •  {c.Def.GridW}x{c.Def.GridH}" : $"OPEN ({total} items • {RarityStyle.FormatCompactValue(revVal)})");
        string action = !c.IsOpen ? "Search" : "Loot";
        return $"<font color='#EAEBEB'>Press </font><font color='#0FF796'><b>[E]</b></font>" +
               $"<font color='#EAEBEB'> to {action} </font><font color='{tierColor}'><b>{nameEnc}</b></font>" +
               $"<br><font color='{tierColor}' class='fontSize-s'>{stateInfo}</font>";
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

        // 2. Drain throttled container HUD queue (2 calls / 3 ticks -> zero netchan overflow)
        if (containerRenderQueues.Count > 0 && (Server.TickCount % 3) == 0)
        {
            foreach (int slot in containerRenderQueues.Keys.ToArray())
            {
                if (!containerRenderQueues.TryGetValue(slot, out var q) || q.Count == 0)
                {
                    containerRenderQueues.Remove(slot);
                    continue;
                }
                int sent = 0;
                while (sent < MaxInvCallsPerTick && q.Count > 0)
                {
                    try { q.Dequeue()(); } catch { }
                    sent++;
                }
                if (q.Count == 0) containerRenderQueues.Remove(slot);
            }
        }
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
        if (id == "cnt_open_bag")
        {
            CloseContainerSearchUi(player);
            OpenInventoryUi(player);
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

        if (id == "cnt_toggle_lid")
        {
            SetContainerOpenState(inst, !inst.IsOpen);
            session.StatusMessage = inst.IsOpen ? "Played OPEN lid animation." : "Played CLOSE lid animation.";
            RenderContainerSearchUi(containerHud, player, session, inst);
            return true;
        }

        if (id == "cnt_take_all")
        {
            int taken = 0;
            int failed = 0;
            foreach (var item in inst.Items.Where(x => x.Revealed).ToList())
            {
                GridItemInstance? added = inv.TryAutoAdd(item.Spec);
                if (added != null)
                {
                    inst.Items.Remove(item);
                    if (PlayerBlockInventory.IsMediShot(added)) SyncPlayerMediShots(player);
                    taken++;
                }
                else failed++;
            }
            if (inst.SearchingIndex >= inst.Items.Count)
                inst.SearchingIndex = inst.Items.FindIndex(x => !x.Revealed);
            session.SelectedSlotUid = null;
            session.StatusMessage = taken > 0
                ? $"Looted {taken} item(s) to inventory" + (failed > 0 ? $" ({failed} didn't fit)." : ".")
                : (failed > 0 ? "Inventory full! Free up space or drop an item." : "Wait for items to finish searching first.");
            RenderContainerSearchUi(containerHud, player, session, inst);
            return true;
        }

        // Click on LEFT Operator Inventory slots (cpkt_i_*, crig_i_*, csaf_i_*, cbag_i_*)
        static bool TryParseInvClick(string clickId, out GridContainerKind kind, out int slotIdx)
        {
            kind = GridContainerKind.Backpack;
            slotIdx = -1;
            if (clickId.StartsWith("cpkt_i_", StringComparison.Ordinal) && int.TryParse(clickId.Substring(7), out slotIdx)) { kind = GridContainerKind.Pockets; return true; }
            if (clickId.StartsWith("crig_i_", StringComparison.Ordinal) && int.TryParse(clickId.Substring(7), out slotIdx)) { kind = GridContainerKind.ChestRig; return true; }
            if (clickId.StartsWith("csaf_i_", StringComparison.Ordinal) && int.TryParse(clickId.Substring(7), out slotIdx)) { kind = GridContainerKind.SafeBox; return true; }
            if (clickId.StartsWith("cbag_i_", StringComparison.Ordinal) && int.TryParse(clickId.Substring(7), out slotIdx)) { kind = GridContainerKind.Backpack; return true; }
            return false;
        }
        if (TryParseInvClick(id, out GridContainerKind invKind, out int invIdx))
        {
            var grid = inv.GetContainer(invKind);
            if (invIdx >= 0 && invIdx < grid.Items.Count)
            {
                var gi = grid.Items[invIdx];
                session.SelectedSlotUid = null;
                session.SelectedInvUid = gi.InstanceId;
                session.StatusMessage = $"Selected {gi.Spec.DisplayName} in {grid.DisplayName} — press TO SAFE or DROP 3D to free space.";
                RenderContainerSearchUi(containerHud, player, session, inst);
            }
            return true;
        }

        // Click on RIGHT container item slot cnt_i_0 .. cnt_i_15
        if (id.StartsWith("cnt_i_", StringComparison.Ordinal) && int.TryParse(id.Substring(6), out int idx))
        {
            if (idx >= 0 && idx < inst.Items.Count)
            {
                var slot = inst.Items[idx];
                if (!slot.Revealed)
                {
                    session.StatusMessage = "Still searching that slot...";
                }
                else if (session.SelectedSlotUid == slot.SlotUid)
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
                        session.StatusMessage = $"Quick-looted {slot.Spec.DisplayName} -> {inv.GetContainer(added.Container).DisplayName}.";
                    }
                    else
                    {
                        session.StatusMessage = "Inventory full! Click an item on the left and press DROP 3D.";
                    }
                }
                else
                {
                    session.SelectedInvUid = null;
                    session.SelectedSlotUid = slot.SlotUid;
                    session.StatusMessage = $"Selected {slot.Spec.DisplayName} — click again to quick-loot or press << TO BAG / << TO SAFE.";
                }
                RenderContainerSearchUi(containerHud, player, session, inst);
            }
            return true;
        }

        // Action buttons for selected LEFT inventory item (move to Safe or Drop 3D to free space!)
        if (session.SelectedInvUid.HasValue)
        {
            GridItemInstance? invItem = inv.FindByInstanceId(session.SelectedInvUid.Value);
            if (invItem != null)
            {
                if (id == "cnt_take_safe" && invItem.Container != GridContainerKind.SafeBox)
                {
                    if (inv.TryAddTo(invItem.Spec, GridContainerKind.SafeBox) != null)
                    {
                        inv.GetContainer(invItem.Container).Items.Remove(invItem);
                        session.SelectedInvUid = null;
                        session.StatusMessage = $"Moved {invItem.Spec.DisplayName} into 2x2 Safe Box!";
                    }
                    else session.StatusMessage = "Does not fit in 2x2 Safe Box.";
                    RenderContainerSearchUi(containerHud, player, session, inst);
                    return true;
                }
                if (id == "cnt_drop_world")
                {
                    CCSPlayerPawn? pawn = player.PlayerPawn.Value;
                    if (pawn != null && pawn.IsValid && pawn.AbsOrigin != null)
                    {
                        QAngle eye = pawn.EyeAngles;
                        double pr = eye.X * Math.PI / 180.0;
                        double yr = eye.Y * Math.PI / 180.0;
                        float fx = (float)(Math.Cos(pr) * Math.Cos(yr));
                        float fy = (float)(Math.Cos(pr) * Math.Sin(yr));
                        float fz = (float)(-Math.Sin(pr));
                        Vector sp = new(pawn.AbsOrigin.X + pawn.ViewOffset.X + fx * 48f, pawn.AbsOrigin.Y + pawn.ViewOffset.Y + fy * 48f, pawn.AbsOrigin.Z + pawn.ViewOffset.Z + fz * 20f - 4f);
                        Vector vel = new(fx * 115f, fy * 115f, Math.Max(30f, fz * 85f + 40f));
                        if (TrySpawnWorldItem(invItem.Spec, sp, new QAngle(0, (eye.Y + 180f) % 360f, 0), vel, out string err))
                        {
                            inv.GetContainer(invItem.Container).Items.Remove(invItem);
                            if (PlayerBlockInventory.IsMediShot(invItem)) SyncPlayerMediShots(player);
                            session.SelectedInvUid = null;
                            session.StatusMessage = $"Dropped {invItem.Spec.DisplayName} from inventory as 3D prop!";
                        }
                        else session.StatusMessage = "Drop failed: " + err;
                    }
                    RenderContainerSearchUi(containerHud, player, session, inst);
                    return true;
                }
            }
        }

        // Action buttons for selected revealed item
        if (session.SelectedSlotUid.HasValue)
        {
            int sidx = inst.Items.FindIndex(x => x.SlotUid == session.SelectedSlotUid.Value && x.Revealed);
            if (sidx >= 0)
            {
                var slot = inst.Items[sidx];
                if (id == "cnt_take_bag")
                {
                    GridItemInstance? added = inv.TryAutoAdd(slot.Spec);
                    if (added != null)
                    {
                        inst.Items.RemoveAt(sidx);
                        if (inst.SearchingIndex > sidx) inst.SearchingIndex--;
                        else if (inst.SearchingIndex >= inst.Items.Count) inst.SearchingIndex = inst.Items.FindIndex(x => !x.Revealed);
                        if (PlayerBlockInventory.IsMediShot(added)) SyncPlayerMediShots(player);
                        session.SelectedSlotUid = null;
                        session.StatusMessage = $"Moved {slot.Spec.DisplayName} -> {inv.GetContainer(added.Container).DisplayName}.";
                    }
                    else session.StatusMessage = "Inventory full! Free up space or drop an item.";
                }
                else if (id == "cnt_take_safe")
                {
                    if (inv.TryAddTo(slot.Spec, GridContainerKind.SafeBox) != null)
                    {
                        inst.Items.RemoveAt(sidx);
                        if (inst.SearchingIndex > sidx) inst.SearchingIndex--;
                        else if (inst.SearchingIndex >= inst.Items.Count) inst.SearchingIndex = inst.Items.FindIndex(x => !x.Revealed);
                        session.SelectedSlotUid = null;
                        session.StatusMessage = $"Secured {slot.Spec.DisplayName} in 2x2 Safe Box!";
                    }
                    else session.StatusMessage = "Does not fit in 2x2 Safe Box.";
                }
                else if (id == "cnt_drop_world")
                {
                    CCSPlayerPawn? pawn = player.PlayerPawn.Value;
                    if (pawn != null && pawn.IsValid && pawn.AbsOrigin != null)
                    {
                        QAngle eye = pawn.EyeAngles;
                        double pr = eye.X * Math.PI / 180.0;
                        double yr = eye.Y * Math.PI / 180.0;
                        float fx = (float)(Math.Cos(pr) * Math.Cos(yr));
                        float fy = (float)(Math.Cos(pr) * Math.Sin(yr));
                        float fz = (float)(-Math.Sin(pr));
                        Vector sp = new(pawn.AbsOrigin.X + pawn.ViewOffset.X + fx * 48f, pawn.AbsOrigin.Y + pawn.ViewOffset.Y + fy * 48f, pawn.AbsOrigin.Z + pawn.ViewOffset.Z + fz * 20f - 4f);
                        Vector vel = new(fx * 115f, fy * 115f, Math.Max(30f, fz * 85f + 40f));
                        if (TrySpawnWorldItem(slot.Spec, sp, new QAngle(0, (eye.Y + 180f) % 360f, 0), vel, out string err))
                        {
                            inst.Items.RemoveAt(sidx);
                            if (inst.SearchingIndex > sidx) inst.SearchingIndex--;
                            else if (inst.SearchingIndex >= inst.Items.Count) inst.SearchingIndex = inst.Items.FindIndex(x => !x.Revealed);
                            session.SelectedSlotUid = null;
                            session.StatusMessage = $"Dropped {slot.Spec.DisplayName} as 3D physics prop!";
                        }
                        else session.StatusMessage = "Drop failed: " + err;
                    }
                }
                RenderContainerSearchUi(containerHud, player, session, inst);
            }
        }
        return true;
    }

    private void RenderContainerSearchUi(CCSCustomHudLayout hud, CCSPlayerController player, ContainerSearchSession session, WorldContainerInstance inst)
    {
        PlayerBlockInventory inv = GetInventory(player);
        if (!containerHudCaches.TryGetValue(player.Slot, out var cache))
            cache = containerHudCaches[player.Slot] = new HudDiffCache();
        if (!containerRenderQueues.TryGetValue(player.Slot, out var queue))
            queue = containerRenderQueues[player.Slot] = new Queue<Action>();

        nint hudH = hud.Handle;
        nint plH = player.Handle;
        uint hudRaw = hud.EntityHandle.Raw;
        uint plRaw = player.EntityHandle.Raw;

        void SetText(string k, string v)
        {
            if (cache.LastTexts.TryGetValue(k, out string? prev) && string.Equals(prev, v, StringComparison.Ordinal)) return;
            cache.LastTexts[k] = v;
            string ck = k, cv = v;
            queue.Enqueue(() =>
            {
                if (containerHud != null && containerHud.IsValid && containerHud.EntityHandle.Raw == hudRaw && player.IsValid && player.EntityHandle.Raw == plRaw)
                    NativeAPI.SetDialogVariableStringForPlayer(hudH, plH, ContainerSearchRootId, ck, cv);
            });
        }
        void SetCls(string panel, string cls, bool val)
        {
            var key = (panel, cls);
            if (cache.LastClasses.TryGetValue(key, out bool prev)) { if (prev == val) return; }
            else if (!val) { cache.LastClasses[key] = false; return; }
            cache.LastClasses[key] = val;
            string cp = panel, cc = cls; bool cv = val;
            queue.Enqueue(() =>
            {
                if (containerHud != null && containerHud.IsValid && containerHud.EntityHandle.Raw == hudRaw && player.IsValid && player.EntityHandle.Raw == plRaw)
                    NativeAPI.SetHasClassForPlayer(hudH, plH, cp, cc, cv);
            });
        }
        void SetIconCls(string panel, string? iconClass)
        {
            if (cache.AppliedIconClasses.TryGetValue(panel, out string? prev) && prev != iconClass)
            {
                SetCls(panel, prev, false);
                cache.AppliedIconClasses.Remove(panel);
            }
            if (!string.IsNullOrEmpty(iconClass))
            {
                SetCls(panel, iconClass, true);
                SetCls(panel, "HasIcon", true);
                cache.AppliedIconClasses[panel] = iconClass;
            }
            else SetCls(panel, "HasIcon", false);
        }

        int revCount = inst.Items.Count(x => x.Revealed);
        int totCount = inst.Items.Count;
        int revValue = inst.Items.Where(x => x.Revealed).Sum(x => x.Spec.Value);
        int bagValue = inv.TotalValue;

        SetText("cnt_title", inst.Def.Name.ToUpperInvariant());
        SetText("cnt_sub", $"TIER {inst.Def.Tier}  //  {inst.Def.GridW}x{inst.Def.GridH}  •  {inst.Def.SearchTimePerItem:0.00}s / SLOT");
        SetText("inv_bag_val", bagValue.ToString("N0"));
        SetText("cnt_value", revValue.ToString("N0"));
        SetText("cnt_prog", revCount < totCount ? $"SEARCH {revCount}/{totCount}" : (totCount == 0 ? "EMPTY" : $"{totCount}/{totCount}"));
        SetText("cnt_tier_badge", $"{inst.Def.Tier}  •  {inst.Def.GridW}x{inst.Def.GridH}  •  {(inst.IsOpen ? "LID OPEN" : "LID CLOSED")}");
        SetText("inv_summary", $"{inv.TotalWeight:0.0} / 45 KG  •  CLICK ITEM TO DROP OR MOVE TO SAFE");

        // Render LEFT Operator Inventory grids (Pockets 4x1, Rig 4x2, Safe 2x2, Backpack 6x9)
        void RenderInvGrid(GridContainer grid, string prefix, int maxSlots, int maxCols, int maxRows)
        {
            for (int i = 0; i < maxSlots; i++)
            {
                string pid = $"{prefix}_{i}";
                if (i < grid.Items.Count)
                {
                    var gi = grid.Items[i];
                    SetCls(pid, "show", true);
                    SetCls(pid, "Sel", session.SelectedInvUid == gi.InstanceId);
                    for (int x = 0; x < maxCols; x++) SetCls(pid, "X" + x, gi.X == x);
                    for (int y = 0; y < maxRows; y++) SetCls(pid, "Y" + y, gi.Y == y);
                    for (int w = 1; w <= 4; w++) SetCls(pid, "W" + w, gi.W == w);
                    for (int h = 1; h <= 4; h++) SetCls(pid, "H" + h, gi.H == h);
                    int qCls = RarityStyle.ClampQualityClass(gi.Spec.Quality);
                    for (int q = 1; q <= 6; q++) SetCls(pid, "Q" + q, qCls == q);
                    SetIconCls(pid, gi.Spec.IconClass);
                    SetText(pid + "_name", gi.Spec.DisplayName);
                    SetText(pid + "_tag", gi.Spec.CategoryTag);
                    SetText(pid + "_val", RarityStyle.FormatCompactValue(gi.Spec.Value));
                }
                else
                {
                    SetCls(pid, "show", false);
                    SetCls(pid, "Sel", false);
                    SetIconCls(pid, null);
                }
            }
        }
        RenderInvGrid(inv.Pockets, "cpkt_i", 4, 4, 1);
        RenderInvGrid(inv.ChestRig, "crig_i", 8, 4, 2);
        RenderInvGrid(inv.SafeBox, "csaf_i", 4, 2, 2);
        RenderInvGrid(inv.Backpack, "cbag_i", 24, 6, 9);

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
                SetCls(pid, "show", true);
                SetCls(pid, "Unsearched", !it.Revealed && !isSearching);
                SetCls(pid, "Searching", isSearching);
                SetCls(pid, "Sel", it.Revealed && session.SelectedSlotUid == it.SlotUid);
                for (int x = 0; x < 6; x++) SetCls(pid, "X" + x, it.X == x);
                for (int y = 0; y < 7; y++) SetCls(pid, "Y" + y, it.Y == y);
                for (int w = 1; w <= 4; w++) SetCls(pid, "W" + w, it.W == w);
                for (int h = 1; h <= 4; h++) SetCls(pid, "H" + h, it.H == h);

                if (it.Revealed)
                {
                    int qCls = RarityStyle.ClampQualityClass(it.Spec.Quality);
                    for (int q = 1; q <= 6; q++) SetCls(pid, "Q" + q, qCls == q);
                    SetIconCls(pid, it.Spec.IconClass);
                    SetText(pid + "_name", it.Spec.DisplayName);
                    SetText(pid + "_tag", it.Spec.CategoryTag);
                    SetText(pid + "_val", RarityStyle.FormatCompactValue(it.Spec.Value));
                }
                else
                {
                    // Zero rarity color leak while searching or unsearched!
                    for (int q = 1; q <= 6; q++) SetCls(pid, "Q" + q, false);
                    SetIconCls(pid, null);
                    SetText(pid + "_name", isSearching ? "SCANNING..." : "");
                    SetText(pid + "_tag", isSearching ? "..." : "?");
                    SetText(pid + "_val", "");
                }
            }
            else
            {
                SetCls(pid, "show", false);
                SetCls(pid, "Sel", false);
                SetCls(pid, "Unsearched", false);
                SetCls(pid, "Searching", false);
                for (int q = 1; q <= 6; q++) SetCls(pid, "Q" + q, false);
                SetIconCls(pid, null);
            }
        }

        // Inline selected item strip (supports either RIGHT container item OR LEFT inventory item!)
        var selCnt = session.SelectedSlotUid.HasValue
            ? inst.Items.FirstOrDefault(x => x.SlotUid == session.SelectedSlotUid.Value && x.Revealed)
            : null;
        var selInv = (selCnt == null && session.SelectedInvUid.HasValue)
            ? inv.FindByInstanceId(session.SelectedInvUid.Value)
            : null;

        if (selCnt != null)
        {
            int qCls = RarityStyle.ClampQualityClass(selCnt.Spec.Quality);
            for (int q = 1; q <= 6; q++) SetCls("CntInspector", "Q" + q, qCls == q);
            SetIconCls("CntInspector", selCnt.Spec.IconClass);
            SetText("csel_rarity", RarityStyle.TierLabel(selCnt.Spec.Quality));
            SetText("csel_cat", $"CONTAINER  •  {InferItemCategory(selCnt.Spec).ToUpperInvariant()}");
            SetText("csel_name", selCnt.Spec.DisplayName);
            SetText("csel_meta", $"{selCnt.W}x{selCnt.H}  •  {selCnt.Spec.WeightKg:0.0} kg  •  ${selCnt.Spec.Value:N0}  •  Double-click to quick-loot");
            SetCls("cnt_take_bag", "Dis", false);
            SetCls("cnt_take_safe", "Dis", selCnt.W > 2 || selCnt.H > 2);
            SetCls("cnt_drop_world", "Dis", false);
        }
        else if (selInv != null)
        {
            int qCls = RarityStyle.ClampQualityClass(selInv.Spec.Quality);
            for (int q = 1; q <= 6; q++) SetCls("CntInspector", "Q" + q, qCls == q);
            SetIconCls("CntInspector", selInv.Spec.IconClass);
            SetText("csel_rarity", RarityStyle.TierLabel(selInv.Spec.Quality));
            SetText("csel_cat", $"YOUR {inv.GetContainer(selInv.Container).DisplayName.ToUpperInvariant()}");
            SetText("csel_name", selInv.Spec.DisplayName);
            SetText("csel_meta", $"{selInv.W}x{selInv.H}  •  {selInv.Spec.WeightKg:0.0} kg  •  ${selInv.Spec.Value:N0}  •  Press DROP 3D to make room");
            SetCls("cnt_take_bag", "Dis", true);
            SetCls("cnt_take_safe", "Dis", selInv.Container == GridContainerKind.SafeBox || selInv.W > 2 || selInv.H > 2);
            SetCls("cnt_drop_world", "Dis", false);
        }
        else
        {
            for (int q = 1; q <= 6; q++) SetCls("CntInspector", "Q" + q, false);
            SetIconCls("CntInspector", null);
            SetText("csel_rarity", inst.Items.Any(x => !x.Revealed) ? "SCANNING" : "READY");
            SetText("csel_cat", inst.Def.Name.ToUpperInvariant());
            SetText("csel_name", inst.Items.Any(x => x.Revealed) ? "SELECT ANY ITEM (LEFT OR RIGHT)" : "SEARCHING CONTAINER SLOTS...");
            SetText("csel_meta", "Click a revealed item on the right to loot, or an item on the left to drop 3D");
            SetCls("cnt_take_bag", "Dis", true);
            SetCls("cnt_take_safe", "Dis", true);
            SetCls("cnt_drop_world", "Dis", true);
        }

        SetText("cnt_status", session.StatusMessage);
        SetText("inv_pkt", $"{inv.Pockets.UsedCells}/{inv.Pockets.TotalCells}");
        SetText("inv_rig", $"{inv.ChestRig.UsedCells}/{inv.ChestRig.TotalCells}");
        SetText("inv_saf", $"{inv.SafeBox.UsedCells}/{inv.SafeBox.TotalCells}");
        SetText("inv_bag", $"{inv.Backpack.UsedCells}/{inv.Backpack.TotalCells}");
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
