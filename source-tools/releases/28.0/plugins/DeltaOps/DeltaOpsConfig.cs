using System.Text.Json.Serialization;
using CounterStrikeSharp.API.Core;

namespace DeltaOps;

public sealed class DeltaOpsConfig : BasePluginConfig
{
    // --- Official Delta Force Hazard Operations (SOL) Cooldowns & Refresh Times ---
    // Source: DeltaForce/Content/DataTables/Inventory/SlotCharing.uasset (GamePlayMode_SOL)

    // D-Wolf (CDID 4: 90s ult, CDID 1002: 70s HE x2, CDID 1003: 45s Smoke x2)
    [JsonPropertyName("DWolfCooldownSeconds")]
    public float DWolfCooldownSeconds { get; set; } = 90.0f;

    [JsonPropertyName("DWolfDurationSeconds")]
    public float DWolfDurationSeconds { get; set; } = 20.0f;

    [JsonPropertyName("DWolfKillExtendSeconds")]
    public float DWolfKillExtendSeconds { get; set; } = 5.0f;

    [JsonPropertyName("DWolfKillHeal")]
    public int DWolfKillHeal { get; set; } = 50;

    [JsonPropertyName("DWolfSpeedMultiplier")]
    public float DWolfSpeedMultiplier { get; set; } = 1.35f;

    [JsonPropertyName("DWolfHeMax")]
    public int DWolfHeMax { get; set; } = 2;

    [JsonPropertyName("DWolfHeRefreshSeconds")]
    public float DWolfHeRefreshSeconds { get; set; } = 70.0f;

    [JsonPropertyName("DWolfSmokeMax")]
    public int DWolfSmokeMax { get; set; } = 2;

    [JsonPropertyName("DWolfSmokeRefreshSeconds")]
    public float DWolfSmokeRefreshSeconds { get; set; } = 45.0f;

    // Stinger (CDID 2002: 60s line smoke, CDID 2: 30s per Hive-Tech charge, CDID 2001: 40s normal smoke x1)
    [JsonPropertyName("StingerSmokeLineCooldownSeconds")]
    public float StingerSmokeLineCooldownSeconds { get; set; } = 60.0f;

    [JsonPropertyName("StingerLongSmokeClouds")]
    public int StingerLongSmokeClouds { get; set; } = 5;

    [JsonPropertyName("StingerLongSmokeSpacing")]
    public float StingerLongSmokeSpacing { get; set; } = 160.0f;

    [JsonPropertyName("StingerLongSmokeStartDistance")]
    public float StingerLongSmokeStartDistance { get; set; } = 120.0f;

    [JsonPropertyName("StingerLongSmokeRange")]
    public float StingerLongSmokeRange { get; set; } = 860.0f;

    [JsonPropertyName("StingerHealAmount")]
    public int StingerHealAmount { get; set; } = 60;

    [JsonPropertyName("StingerEnemyDamagePercent")]
    public float StingerEnemyDamagePercent { get; set; } = 0.45f;

    [JsonPropertyName("StingerZeusCostPercent")]
    public int StingerZeusCostPercent { get; set; } = 20;

    [JsonPropertyName("StingerZeusRechargeSecondsPerUse")]
    public float StingerZeusRechargeSecondsPerUse { get; set; } = 30.0f;

    [JsonPropertyName("StingerZeusRange")]
    public float StingerZeusRange { get; set; } = 1000.0f;

    [JsonPropertyName("StingerSmokeMax")]
    public int StingerSmokeMax { get; set; } = 1;

    [JsonPropertyName("StingerSmokeRefreshSeconds")]
    public float StingerSmokeRefreshSeconds { get; set; } = 40.0f;

    // Luna (CDID 13: 50s detection arrow, CDID 92: 55s frag x2)
    [JsonPropertyName("LunaCooldownSeconds")]
    public float LunaCooldownSeconds { get; set; } = 50.0f;

    [JsonPropertyName("LunaCylinderRadiusMeters")]
    public float LunaCylinderRadiusMeters { get; set; } = 46.0f;

    [JsonPropertyName("LunaAbilityHighlightSeconds")]
    public float LunaAbilityHighlightSeconds { get; set; } = 5.0f;

    [JsonPropertyName("LunaPassiveHighlightSeconds")]
    public float LunaPassiveHighlightSeconds { get; set; } = 2.5f;

    [JsonPropertyName("LunaHeMax")]
    public int LunaHeMax { get; set; } = 2;

    [JsonPropertyName("LunaHeRefreshSeconds")]
    public float LunaHeRefreshSeconds { get; set; } = 55.0f;

    // Vyron (CDID 18: 20s jet dash, CDID 16: 55s grenade x2)
    [JsonPropertyName("VyronCooldownSeconds")]
    public float VyronCooldownSeconds { get; set; } = 20.0f;

    [JsonPropertyName("VyronDashHorizontal")]
    public float VyronDashHorizontal { get; set; } = 820.0f;

    [JsonPropertyName("VyronDashVertical")]
    public float VyronDashVertical { get; set; } = 280.0f;

    [JsonPropertyName("VyronBaseSpeed")]
    public float VyronBaseSpeed { get; set; } = 1.06f;

    [JsonPropertyName("VyronFallDamageMultiplier")]
    public float VyronFallDamageMultiplier { get; set; } = 0.20f;

    [JsonPropertyName("VyronHeMax")]
    public int VyronHeMax { get; set; } = 2;

    [JsonPropertyName("VyronHeRefreshSeconds")]
    public float VyronHeRefreshSeconds { get; set; } = 55.0f;
}
