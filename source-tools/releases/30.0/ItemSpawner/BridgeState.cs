using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text.Json;
using System.Text.Json.Serialization;
using CounterStrikeSharp.API;
using CounterStrikeSharp.API.Core;
using CounterStrikeSharp.API.Core.Capabilities;
using CounterStrikeSharp.API.Modules.Commands;
using CounterStrikeSharp.API.Modules.Utils;

public sealed partial class ItemSpawner
{
    private static readonly PluginCapability<Func<bool>> CapBridgeBroken = new("raid:bridge_broken");

    private sealed class BridgePropSpec
    {
        [JsonPropertyName("model")] public string Model { get; set; } = "";
        [JsonPropertyName("pos")] public float[] Pos { get; set; } = Array.Empty<float>();
        [JsonPropertyName("ang")] public float[] Ang { get; set; } = Array.Empty<float>();
        [JsonPropertyName("scale")] public float Scale { get; set; } = 1.0f;
        [JsonPropertyName("solid")] public bool Solid { get; set; } = true;
    }

    private sealed class BridgeStatesPayload
    {
        [JsonPropertyName("models")] public List<string> Models { get; set; } = new();
        [JsonPropertyName("intact")] public List<BridgePropSpec> Intact { get; set; } = new();
        [JsonPropertyName("broken")] public List<BridgePropSpec> Broken { get; set; } = new();
    }

    private BridgeStatesPayload? bridgeData;
    private bool bridgeIsBroken;
    private bool bridgeStateInitialized;
    private int bridgeSpawnGeneration;
    private readonly List<(CDynamicProp Prop, uint Raw)> activeBridgeProps = new();

    private static bool IsDynamicBridgeMap()
    {
        string map = Server.MapName ?? "";
        if (map.StartsWith("kobosh_dfcs_spaceport", StringComparison.OrdinalIgnoreCase))
            return true;
        if (!map.StartsWith("df_spaceport_release", StringComparison.OrdinalIgnoreCase))
            return false;
        string rest = map.Substring("df_spaceport_release".Length);
        int us = rest.IndexOf('_');
        string majorStr = us > 0 ? rest.Substring(0, us) : rest;
        return int.TryParse(majorStr, out int major) && major >= 30;
    }

    private void InitializeBridgeState()
    {
        try
        {
            Assembly asm = typeof(ItemSpawner).Assembly;
            string? resName = asm.GetManifestResourceNames()
                .FirstOrDefault(n => n.EndsWith("bridge_states.json", StringComparison.OrdinalIgnoreCase));
            if (resName != null)
            {
                using Stream? s = asm.GetManifestResourceStream(resName);
                if (s != null)
                {
                    bridgeData = JsonSerializer.Deserialize<BridgeStatesPayload>(s);
                    Log($"BRIDGE_DATA loaded models={bridgeData?.Models.Count ?? 0} intact={bridgeData?.Intact.Count ?? 0} broken={bridgeData?.Broken.Count ?? 0}");
                }
            }
            else
            {
                Log("BRIDGE_DATA WARN embedded bridge_states.json not found");
            }
        }
        catch (Exception ex)
        {
            Log("BRIDGE_DATA ERR " + ex.Message);
        }

        Capabilities.RegisterPluginCapability(CapBridgeBroken, () => () => bridgeIsBroken);

        AddCommand("css_bridge", "Inspect or toggle Spaceport South Bridge state (status|broken|intact|random)", CmdBridgeState);
    }

    private void PrecacheBridgeModels(ResourceManifest manifest)
    {
        if (bridgeData == null || bridgeData.Models.Count == 0)
            return;
        if (!IsDynamicBridgeMap())
            return;

        int count = 0;
        foreach (string model in bridgeData.Models)
        {
            if (string.IsNullOrWhiteSpace(model)) continue;
            try
            {
                manifest.AddResource(model);
                count++;
            }
            catch (Exception ex)
            {
                Log($"BRIDGE_PRECACHE_ERR model={model} {ex.Message}");
            }
        }
        Log($"BRIDGE_PRECACHE models={count} map={Server.MapName}");
    }

    private void DestroyBridgeEntities()
    {
        bridgeSpawnGeneration++;
        foreach (var (prop, raw) in activeBridgeProps)
        {
            try
            {
                if (prop != null && prop.IsValid && prop.EntityHandle.Raw == raw)
                    prop.Remove();
            }
            catch { }
        }
        activeBridgeProps.Clear();
    }

    private void RollAndSpawnBridgeState(string reason)
    {
        if (!IsDynamicBridgeMap() || bridgeData == null)
            return;

        bool broken = Random.Shared.Next(2) == 0;
        ApplyBridgeState(broken, reason, announce: false);
    }

    private void EnsureBridgeSpawned(string reason)
    {
        if (!IsDynamicBridgeMap() || bridgeData == null)
            return;

        if (!bridgeStateInitialized)
        {
            RollAndSpawnBridgeState(reason);
            return;
        }

        // Check if existing bridge entities were wiped by a round restart
        int alive = 0;
        foreach (var (prop, raw) in activeBridgeProps)
        {
            if (prop != null && prop.IsValid && prop.EntityHandle.Raw == raw)
                alive++;
        }
        List<BridgePropSpec> expected = bridgeIsBroken ? bridgeData.Broken : bridgeData.Intact;
        if (alive < expected.Count / 2)
        {
            ApplyBridgeState(bridgeIsBroken, reason, announce: false);
        }
    }

    private void ApplyBridgeState(bool broken, string reason, bool announce)
    {
        if (!IsDynamicBridgeMap() || bridgeData == null)
            return;

        DestroyBridgeEntities();
        bridgeIsBroken = broken;
        bridgeStateInitialized = true;

        List<BridgePropSpec> specs = broken ? bridgeData.Broken : bridgeData.Intact;
        int gen = ++bridgeSpawnGeneration;
        int idx = 0;
        int spawnedSolid = 0;
        int spawnedDecor = 0;
        const int WaveSize = 32;

        Log($"BRIDGE_STATE_SET state={(broken ? "BROKEN" : "INTACT")} props={specs.Count} reason={reason} map={Server.MapName}");

        if (announce)
        {
            Server.PrintToChatAll(broken
                ? "\u0002[BRIDGE EVENT]\u0001 South Bridge switched to \u0010COLLAPSED (Broken)\u0001 — broken bridge rubble & west zipline active!"
                : "\u0004[BRIDGE EVENT]\u0001 South Bridge switched to \u0010INTACT\u0001 — road crossing & bridge zipline active!");
        }

        void SpawnWave()
        {
            if (gen != bridgeSpawnGeneration || !IsDynamicBridgeMap())
                return;

            int end = Math.Min(idx + WaveSize, specs.Count);
            for (int i = idx; i < end; i++)
            {
                BridgePropSpec spec = specs[i];
                if (spec.Pos.Length < 3 || spec.Ang.Length < 3) continue;
                try
                {
                    CDynamicProp? prop = Utilities.CreateEntityByName<CDynamicProp>("prop_dynamic_override");
                    if (prop == null || !prop.IsValid) continue;

                    Vector pos = new(spec.Pos[0], spec.Pos[1], spec.Pos[2]);
                    QAngle ang = new(spec.Ang[0], spec.Ang[1], spec.Ang[2]);
                    float scl = MathF.Abs(spec.Scale - 1.0f) > 0.005f ? spec.Scale : 1.0f;

                    CEntityKeyValues kv = new();
                    kv.SetString("model", spec.Model);
                    kv.SetVector("origin", pos);
                    kv.SetAngle("angles", ang);
                    kv.SetInt("solid", spec.Solid ? (int)SolidType_t.SOLID_VPHYSICS : (int)SolidType_t.SOLID_NONE);
                    kv.SetBool("use_animgraph", false);
                    if (scl != 1.0f)
                        kv.SetVector("scales", new Vector(scl, scl, scl));

                    prop.UseAnimGraph = false;
                    prop.Teleport(pos, ang, new Vector(0f, 0f, 0f));
                    if (spec.Solid)
                    {
                        prop.Collision.SolidType = SolidType_t.SOLID_VPHYSICS;
                        prop.Collision.SolidFlags = 0;
                    }
                    else
                    {
                        prop.Collision.SolidType = SolidType_t.SOLID_NONE;
                        prop.Collision.SolidFlags = 4; // FSOLID_NOT_SOLID
                    }

                    prop.DispatchSpawn(kv);

                    // Ensure world transform, scale, and collision are replicated cleanly to clients
                    prop.Teleport(pos, ang, new Vector(0f, 0f, 0f));
                    if (scl != 1.0f && prop.CBodyComponent?.SceneNode is { } sn)
                    {
                        sn.Scale = scl;
                        Utilities.SetStateChanged(prop, "CBaseEntity", "m_CBodyComponent");
                    }
                    if (spec.Solid)
                    {
                        prop.Collision.SolidType = SolidType_t.SOLID_VPHYSICS;
                        prop.Collision.SolidFlags = 0;
                        Utilities.SetStateChanged(prop, "CBaseModelEntity", "m_Collision");
                        try { prop.AcceptInput("EnableCollision"); } catch { }
                    }
                    else
                    {
                        prop.Collision.SolidType = SolidType_t.SOLID_NONE;
                        prop.Collision.SolidFlags = 4; // FSOLID_NOT_SOLID
                        Utilities.SetStateChanged(prop, "CBaseModelEntity", "m_Collision");
                        try { prop.AcceptInput("DisableCollision"); } catch { }
                    }

                    if (i == 0)
                    {
                        Log($"BRIDGE_PROP_SAMPLE idx=0 model={prop.CBodyComponent?.SceneNode?.GetSkeletonInstance().ModelState.ModelName} solid={prop.Collision.SolidType} flags={prop.Collision.SolidFlags} cg={prop.Collision.CollisionGroup} move={prop.MoveType} mins={prop.Collision.Mins} maxs={prop.Collision.Maxs}");
                    }

                    activeBridgeProps.Add((prop, prop.EntityHandle.Raw));
                    if (spec.Solid) spawnedSolid++;
                    else spawnedDecor++;
                }
                catch (Exception ex)
                {
                    Log($"BRIDGE_PROP_ERR i={i} model={spec.Model} {ex.Message}");
                }
            }

            idx = end;
            if (idx < specs.Count)
            {
                AddTimer(0.08f, SpawnWave);
            }
            else
            {
                RefreshTransmitSplitCache();
                Log($"BRIDGE_STATE_READY state={(broken ? "BROKEN" : "INTACT")} spawned={activeBridgeProps.Count} solid={spawnedSolid} decor={spawnedDecor} zipline={(broken ? "br_broken" : "br_intact")}");
            }
        }

        SpawnWave();
    }

    private bool IsPointInsideBrokenBridgeGap(float x, float y, float z)
    {
        if (!bridgeIsBroken) return false;
        // Collapsed road deck gap over the south water channel
        return x >= -1150f && x <= 250f && y >= -9750f && y <= -8150f && z >= 150f;
    }

    private string GetBridgeStatusChatLine()
    {
        return bridgeIsBroken
            ? "\u0010• South Bridge:\u0001 \u0002COLLAPSED (Broken)\u0001 — Rocket ruins & west zipline active!"
            : "\u0010• South Bridge:\u0001 \u0004INTACT\u0001 — Full road crossing & bridge zipline active!";
    }

    private void CmdBridgeState(CCSPlayerController? player, CommandInfo cmd)
    {
        string arg = cmd.ArgCount >= 2 ? cmd.GetArg(1).Trim().ToLowerInvariant() : "status";
        if (!IsDynamicBridgeMap())
        {
            cmd.ReplyToCommand($"[Bridge] Dynamic bridge requires df_spaceport_release30_0+ (current map: {Server.MapName}).");
            return;
        }
        if (arg == "broken" || arg == "ruin" || arg == "event")
        {
            ApplyBridgeState(true, $"cmd:{player?.PlayerName ?? "console"}", announce: true);
            cmd.ReplyToCommand("[Bridge] Switched South Bridge to BROKEN (collapsed + west zipline).");
        }
        else if (arg == "intact" || arg == "normal" || arg == "fixed")
        {
            ApplyBridgeState(false, $"cmd:{player?.PlayerName ?? "console"}", announce: true);
            cmd.ReplyToCommand("[Bridge] Switched South Bridge to INTACT (road crossing + bridge zipline).");
        }
        else if (arg == "random" || arg == "roll")
        {
            bool rolled = Random.Shared.Next(2) == 0;
            ApplyBridgeState(rolled, $"cmd_roll:{player?.PlayerName ?? "console"}", announce: true);
            cmd.ReplyToCommand($"[Bridge] Rolled 50/50 -> {(rolled ? "BROKEN" : "INTACT")}.");
        }
        else
        {
            int alive = activeBridgeProps.Count(x => x.Prop != null && x.Prop.IsValid && x.Prop.EntityHandle.Raw == x.Raw);
            cmd.ReplyToCommand($"[Bridge] state={(bridgeIsBroken ? "BROKEN" : "INTACT")} props={alive}/{activeBridgeProps.Count} zipline={(bridgeIsBroken ? "br_broken" : "br_intact")} (usage: !bridge broken|intact|random|status)");
        }
    }
}
