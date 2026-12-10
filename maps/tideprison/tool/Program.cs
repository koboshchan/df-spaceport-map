using System.Collections.Concurrent;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using CUE4Parse.Compression;
using CUE4Parse.Encryption.Aes;
using CUE4Parse.FileProvider;
using CUE4Parse.GameTypes.DFHO.Assets.Exports;
using CUE4Parse.UE4.Assets;
using CUE4Parse.UE4.Assets.Exports;
using CUE4Parse.UE4.Assets.Exports.Component;
using CUE4Parse.UE4.Assets.Exports.Component.StaticMesh;
using CUE4Parse.UE4.Assets.Exports.Material;
using CUE4Parse.UE4.Assets.Exports.StaticMesh;
using CUE4Parse.UE4.Assets.Exports.Texture;
using CUE4Parse.UE4.Objects.Core.Math;
using CUE4Parse.UE4.Objects.PhysicsEngine;
using CUE4Parse.UE4.Objects.UObject;
using CUE4Parse.UE4.Versions;
using CUE4Parse_Conversion.Dto;
using CUE4Parse_Conversion.Formats.Meshes;
using CUE4Parse_Conversion.Options;
using CUE4Parse_Conversion.Textures;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Serilog;
using SixLabors.ImageSharp;
using SixLabors.ImageSharp.PixelFormats;

Log.Logger = new LoggerConfiguration().MinimumLevel.Error().WriteTo.Console().CreateLogger();

string extractRoot = @"F:\dfcs\df-extract-20261105";
string dfPaksDir = @"F:\SteamLibrary\steamapps\common\Delta Force\Game\DeltaForce";
string outRoot = @"F:\dfcs\df-tideprison-20261208";
string mode = args.Length > 0 ? args[0] : "extract-all";
Directory.CreateDirectory(outRoot);

OodleHelper.Initialize(Path.Combine(extractRoot, "tools", "oodle-data-shared.dll"));

var keys = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
void LoadKeyJson(string path)
{
    if (!File.Exists(path)) return;
    using var doc = JsonDocument.Parse(File.ReadAllText(path));
    if (doc.RootElement.ValueKind == JsonValueKind.Object)
    {
        if (doc.RootElement.TryGetProperty("MainKey", out var mk) && mk.ValueKind == JsonValueKind.String)
            keys["00000000000000000000000000000000"] = mk.GetString()!;
        if (doc.RootElement.TryGetProperty("Keys", out var arr) && arr.ValueKind == JsonValueKind.Array)
            foreach (var x in arr.EnumerateArray())
            {
                var g = x.GetProperty("guid").GetString()?.Replace("-", "").ToUpperInvariant();
                var k = x.GetProperty("key").GetString();
                if (!string.IsNullOrEmpty(g) && !string.IsNullOrEmpty(k)) keys[g] = k;
            }
    }
    else if (doc.RootElement.ValueKind == JsonValueKind.Array)
    {
        foreach (var x in doc.RootElement.EnumerateArray())
            if (x.TryGetProperty("guid", out var gp) && x.TryGetProperty("key", out var kp))
            {
                var g = gp.GetString()?.Replace("-", "").ToUpperInvariant();
                var k = kp.GetString();
                if (!string.IsNullOrEmpty(g) && !string.IsNullOrEmpty(k)) keys[g] = k;
            }
    }
}
LoadKeyJson(Path.Combine(extractRoot, "community-aes-keys.json"));
LoadKeyJson(Path.Combine(extractRoot, "verified-keys.json"));

using var provider = new StreamedFileProvider("DeltaForce", new VersionContainer(EGame.GAME_DeltaForce), StringComparer.OrdinalIgnoreCase);
provider.Initialize();
int pakCount = 0;
foreach (var pak in Directory.EnumerateFiles(dfPaksDir, "*.pak", SearchOption.AllDirectories))
{
    provider.RegisterVfs(pak);
    pakCount++;
}
int mounted = 0;
foreach (var r in provider.UnloadedVfs.ToArray())
{
    var guid = r.EncryptionKeyGuid.ToString().Replace("-", "").ToUpperInvariant();
    if (keys.TryGetValue(guid, out var key))
        try { provider.SubmitKey(r.EncryptionKeyGuid, new FAesKey(key)); mounted++; } catch { }
}
ObjectTypeRegistry.RegisterClass("VirtualMaterialInstanceConstant", typeof(UVirtualMaterialInstanceConstant));
ObjectTypeRegistry.RegisterClass("OpenWorldFoliageAsset", typeof(TideFoliageProbe));
ObjectTypeRegistry.RegisterClass("Texture2DSpriteAtlas", typeof(UTexture2D));
Console.WriteLine($"Mounted {mounted}/{pakCount} paks | Total files: {provider.Files.Count}");

static string Hash16(string s)
{
    var b = SHA256.HashData(Encoding.UTF8.GetBytes(s.ToLowerInvariant()));
    return Convert.ToHexString(b)[..16].ToLowerInvariant();
}

static string ObjPathToPkg(string objPath)
{
    string p = objPath.Trim();
    int dot = p.LastIndexOf('.');
    if (dot > 0) p = p[..dot];
    if (p.StartsWith("/Game/", StringComparison.OrdinalIgnoreCase))
        p = "DeltaForce/Content/" + p[6..];
    else if (p.StartsWith("Game/", StringComparison.OrdinalIgnoreCase))
        p = "DeltaForce/Content/" + p[5..];
    if (!p.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase))
        p += ".uasset";
    return p;
}

static FTransform ComposeChain(UObject comp)
{
    var chain = new List<FTransform>();
    var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    UObject? cur = comp;
    int guard = 0;
    while (cur != null && guard++ < 16)
    {
        var path = cur.GetPathName();
        if (!seen.Add(path)) break;
        FVector loc = FVector.ZeroVector;
        FRotator rot = FRotator.ZeroRotator;
        FVector scl = FVector.OneVector;
        if (cur is USceneComponent sc)
        {
            loc = sc.RelativeLocation;
            rot = sc.RelativeRotation;
            scl = sc.RelativeScale3D;
        }
        else
        {
            if (cur.TryGetValue(out FVector lv, "RelativeLocation")) loc = lv;
            if (cur.TryGetValue(out FRotator rv, "RelativeRotation")) rot = rv;
            if (cur.TryGetValue(out FVector sv, "RelativeScale3D")) scl = sv;
        }
        if (scl.X == 0 && scl.Y == 0 && scl.Z == 0) scl = FVector.OneVector;
        chain.Add(new FTransform(rot.Quaternion(), loc, scl));
        if (cur.TryGetValue(out FPackageIndex ap, "AttachParent") && ap != null && !ap.IsNull)
        {
            try
            {
                var p = ap.Load();
                if (p != null) { cur = p; continue; }
            }
            catch { }
        }
        try
        {
            var outerObj = cur.Outer?.Load();
            if (outerObj != null && outerObj.TryGetValue(out FPackageIndex rootIdx, "RootComponent") && rootIdx != null && !rootIdx.IsNull)
            {
                var rootComp = rootIdx.Load();
                if (rootComp != null && !string.Equals(rootComp.GetPathName(), path, StringComparison.OrdinalIgnoreCase))
                {
                    cur = rootComp;
                    continue;
                }
            }
        }
        catch { }
        break;
    }
    FTransform world = FTransform.Identity;
    for (int i = chain.Count - 1; i >= 0; i--)
        world = chain[i] * world;
    return world;
}

static bool TryGetPropChain<T>(UObject? obj, string prop, out T val)
{
    val = default!;
    var cur = obj;
    var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    int guard = 0;
    while (cur != null && guard++ < 8)
    {
        if (!seen.Add(cur.GetPathName())) break;
        if (cur.TryGetValue(out T v, prop))
        {
            val = v;
            return true;
        }
        try { cur = cur.Template?.Load(); } catch { break; }
    }
    return false;
}

static Dictionary<string, object?>? ExtractLightRecord(UObject exp, string umap, FTransform? overrideWorldTransform = null, string? forceSourceKind = null)
{
    string cls = exp.ExportType ?? "";
    if (!cls.Contains("LightComponent", StringComparison.OrdinalIgnoreCase)) return null;
    if (cls.Contains("Lightmass", StringComparison.OrdinalIgnoreCase) ||
        cls.Contains("Directional", StringComparison.OrdinalIgnoreCase) ||
        cls.Contains("SkyLight", StringComparison.OrdinalIgnoreCase) ||
        cls.Contains("Character", StringComparison.OrdinalIgnoreCase) ||
        cls.Contains("Foliage", StringComparison.OrdinalIgnoreCase))
        return null;

    var wt = overrideWorldTransform ?? ComposeChain(exp);
    var wPos = wt.Translation;
    var wRot = wt.Rotator();

    // Never emit unlocated [0,0,0] lights
    if (Math.Abs(wPos.X) < 1.0 && Math.Abs(wPos.Y) < 1.0 && Math.Abs(wPos.Z) < 1.0)
        return null;

    bool isInteractor = cls.Contains("InteractorLightComponent", StringComparison.OrdinalIgnoreCase);
    string outerType = "";
    try { outerType = exp.Outer?.Load()?.ExportType ?? ""; } catch { }
    bool isBpScs = !isInteractor && (
        forceSourceKind == "bp_scs_light" ||
        exp.Name.Contains("NODE_Add", StringComparison.OrdinalIgnoreCase) ||
        exp.Name.Contains("GEN_VARIABLE", StringComparison.OrdinalIgnoreCase) ||
        outerType.StartsWith("LF_", StringComparison.OrdinalIgnoreCase) ||
        outerType.StartsWith("BP_", StringComparison.OrdinalIgnoreCase));
    string sourceKind = forceSourceKind ?? (isInteractor ? "interactor_light" : (isBpScs ? "bp_scs_light" : "standard_light"));

    bool hasInt = TryGetPropChain(exp, "Intensity", out float fInt);
    float intensity = hasInt ? fInt : ((isInteractor || isBpScs) ? 3200f : 5000f);
    if (intensity <= 0f)
    {
        if (isInteractor || (isBpScs && intensity < 0f))
            intensity = 3200f;
        else
            return null;
    }

    string intensityUnits = "Default";
    if (TryGetPropChain(exp, "IntensityUnits", out object? iuObj) && iuObj != null)
        intensityUnits = iuObj.ToString() ?? "Default";

    bool useInvSq = !TryGetPropChain(exp, "bUseInverseSquaredFalloff", out bool bisq) || bisq;

    int r = 255, g = 255, b = 255;
    if (TryGetPropChain(exp, "LightColor", out FColor fc)) { r = fc.R; g = fc.G; b = fc.B; }
    else if (TryGetPropChain(exp, "LightColor", out FLinearColor flc))
    {
        r = Math.Clamp((int)(flc.R * 255f), 0, 255);
        g = Math.Clamp((int)(flc.G * 255f), 0, 255);
        b = Math.Clamp((int)(flc.B * 255f), 0, 255);
    }

    bool useTemp = TryGetPropChain(exp, "bUseTemperature", out bool bt) && bt;
    float temp = TryGetPropChain(exp, "Temperature", out float ft) ? ft : 6500f;
    float atten = TryGetPropChain(exp, "AttenuationRadius", out float fa) ? fa : 1000f;
    float srcRad = TryGetPropChain(exp, "SourceRadius", out float fsr) ? fsr : 0f;
    float innerCone = TryGetPropChain(exp, "InnerConeAngle", out float fic) ? fic : 0f;
    bool hasOuterCone = TryGetPropChain(exp, "OuterConeAngle", out float foc);
    float outerCone = hasOuterCone ? foc : 44f;
    float srcW = TryGetPropChain(exp, "SourceWidth", out float fsw) ? fsw : 64f;
    float srcH = TryGetPropChain(exp, "SourceHeight", out float fsh) ? fsh : 64f;
    bool visible = !TryGetPropChain(exp, "bVisible", out bool bv) || bv;
    bool hidden = TryGetPropChain(exp, "bHiddenInGame", out bool bh) && bh;
    bool affectsWorld = !TryGetPropChain(exp, "bAffectsWorld", out bool baw) || baw;
    bool castShadows = !TryGetPropChain(exp, "CastShadows", out bool bcs) || bcs;
    float indirect = TryGetPropChain(exp, "IndirectLightingIntensity", out float fin) ? fin : 1.0f;
    string mobility = TryGetPropChain(exp, "Mobility", out object? mob) && mob != null ? mob.ToString()! : "Static";

    if (!visible || !affectsWorld) return null;

    string mappedCls = cls;
    if (isInteractor)
    {
        mappedCls = (hasOuterCone && outerCone < 85f) ? "SpotLightComponent" : "PointLightComponent";
    }

    const double TP_SCALE = 0.36;
    const double TP_OX = -18144.0, TP_OY = -18144.0, TP_OZ = 3240.0;
    double cx = Math.Round(TP_SCALE * wPos.X + TP_OX, 3);
    double cy = Math.Round(-TP_SCALE * wPos.Y + TP_OY, 3);
    double cz = Math.Round(TP_SCALE * wPos.Z + TP_OZ, 3);
    double cp = Math.Round(((-wRot.Pitch % 360.0) + 360.0) % 360.0, 3);
    double cyaw = Math.Round(((-wRot.Yaw % 360.0) + 360.0) % 360.0, 3);
    double croll = Math.Round(((wRot.Roll % 360.0) + 360.0) % 360.0, 3);

    return new Dictionary<string, object?>
    {
        ["umap"] = umap,
        ["outer"] = exp.Outer?.Name.ToString() ?? "",
        ["name"] = exp.Name.ToString(),
        ["type"] = mappedCls,
        ["class"] = mappedCls,
        ["orig_class"] = cls,
        ["source_kind"] = sourceKind,
        ["pos"] = new[] { Math.Round(wPos.X, 3), Math.Round(wPos.Y, 3), Math.Round(wPos.Z, 3) },
        ["ue_pos"] = new[] { Math.Round(wPos.X, 3), Math.Round(wPos.Y, 3), Math.Round(wPos.Z, 3) },
        ["ue_rot"] = new[] { Math.Round(wRot.Pitch, 3), Math.Round(wRot.Yaw, 3), Math.Round(wRot.Roll, 3) },
        ["cs2_pos"] = new[] { cx, cy, cz },
        ["cs2_ang"] = new[] { cp, cyaw, croll },
        ["color"] = new[] { r, g, b },
        ["use_temp"] = useTemp,
        ["temp"] = Math.Round(temp, 1),
        ["intensity"] = Math.Round(intensity, 3),
        ["has_intensity_prop"] = hasInt,
        ["units"] = intensityUnits,
        ["bUseInverseSquaredFalloff"] = useInvSq,
        ["atten"] = Math.Round(atten, 1),
        ["atten_ue"] = Math.Round(atten, 1),
        ["atten_cs2"] = Math.Round(atten * TP_SCALE, 1),
        ["src_rad_cs2"] = Math.Round(srcRad * TP_SCALE, 1),
        ["inner_cone"] = Math.Round(innerCone, 1),
        ["outer_cone"] = Math.Round(outerCone, 1),
        ["rect_w_cs2"] = Math.Round(srcW * TP_SCALE, 1),
        ["rect_h_cs2"] = Math.Round(srcH * TP_SCALE, 1),
        ["visible"] = visible,
        ["hidden"] = hidden,
        ["affects_world"] = affectsWorld,
        ["cast_shadows"] = castShadows,
        ["indirect"] = Math.Round(indirect, 3),
        ["mobility"] = mobility,
    };
}

static bool DecodeTextureToPng(UTexture2D tex, string outPngPath)
{
    var bm = tex.Decode(new ExportOptions());
    if (bm == null) return false;
    Image<Rgba32> img;
    if (bm.PixelFormat.ToString().Contains("Bgra", StringComparison.OrdinalIgnoreCase) ||
        bm.PixelFormat.ToString().Contains("B8G8R8A8", StringComparison.OrdinalIgnoreCase))
    {
        using var bgra = Image.LoadPixelData<Bgra32>(bm.Data, bm.Width, bm.Height);
        img = bgra.CloneAs<Rgba32>();
    }
    else
    {
        img = Image.LoadPixelData<Rgba32>(bm.Data, bm.Width, bm.Height);
    }
    using (img)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(outPngPath)!);
        img.SaveAsPng(outPngPath);
    }
    return true;
}

static double[] EulerRpyToUeQuat(double rDeg, double pDeg, double yDeg)
{
    double r = rDeg * Math.PI / 360.0;
    double p = pDeg * Math.PI / 360.0;
    double y = yDeg * Math.PI / 360.0;
    double sr = Math.Sin(r), cr = Math.Cos(r);
    double sp = Math.Sin(p), cp = Math.Cos(p);
    double sy = Math.Sin(y), cy = Math.Cos(y);
    return new[]
    {
        cr * sp * sy - sr * cp * cy,
        -cr * sp * cy - sr * cp * sy,
        cr * cp * sy - sr * sp * cy,
        cr * cp * cy + sr * sp * sy
    };
}

if (mode == "extract-all")
{
    var sw = Stopwatch.StartNew();
    string exDir = Path.Combine(outRoot, "extracted");
    string assetsDir = Path.Combine(outRoot, "assets");
    string meshDir = Path.Combine(assetsDir, "meshes");
    string texDir = Path.Combine(assetsDir, "textures");
    Directory.CreateDirectory(exDir);
    Directory.CreateDirectory(meshDir);
    Directory.CreateDirectory(texDir);

    // 1. Select all Tide Prison static geometry, water, terrain, and gameplay sublevels
    var allowedRuntimeLayers = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
    {
        "BigMeshGroup", "MidMeshGroup", "SmallMeshGroup",
        "Decorations", "Decorations_HQ", "Decorations_SQ", "Decorations_SSQ",
        "Default", "POIResident", "Landmark",
        "WaterData", "LandscapeCDLOD", "LandscapePhysics",
    };

    var targets = new List<(string Umap, string Scope, string Layer)>();
    foreach (var u in provider.Files.Keys.Where(k => k.EndsWith(".umap", StringComparison.OrdinalIgnoreCase)).OrderBy(k => k))
    {
        var lo = u.ToLowerInvariant();
        if (lo.Contains("/maps/buildmaps_hd/tide/runtime/"))
        {
            var rest = u.Split("/Runtime/", StringSplitOptions.None)[1];
            var layer = rest.Split('/')[0];
            if (allowedRuntimeLayers.Contains(layer))
                targets.Add((u, "shared", layer));
        }
        else if (lo.EndsWith("/maps/tide/genericconfig/tide_watermesh_hd.umap") ||
                 lo.EndsWith("/maps/tide/genericconfig/tide_waterconfig_hd.umap") ||
                 lo.EndsWith("/maps/tide/clientconfig/tide_water_hd.umap"))
        {
            targets.Add((u, "water", "WaterMesh"));
        }
        else if (lo.Contains("/maps/tide/interactors/") ||
                 lo.Contains("/maps/tide/interactors_hd/") ||
                 lo.Contains("/maps/tide_level1/interactors/") ||
                 lo.Contains("/maps/tide_level2/interactors/") ||
                 lo.Contains("/maps/tide_level3/interactors/") ||
                 lo.Contains("/maps/tide_level21/interactors/"))
        {
            if (!lo.Contains("/qa/"))
                targets.Add((u, "gameplay", "InterActors"));
        }
        else if (lo.Contains("/maps/tide_level1/gameplayconfig/") ||
                 lo.Contains("/maps/tide_level2/gameplayconfig/") ||
                 lo.Contains("/maps/tide_level3/gameplayconfig/") ||
                 lo.Contains("/maps/tide_level21/gameplayconfig/") ||
                 lo.Contains("/maps/tide_level51/gameplayconfig/"))
        {
            targets.Add((u, "gameplay_cfg", "GameplayConfig"));
        }
    }

    Console.WriteLine($"=== 1. EXTRACTING {targets.Count} TIDE PRISON SUBLEVELS ===");
    foreach (var g in targets.GroupBy(t => $"{t.Scope}/{t.Layer}").OrderBy(g => g.Key))
        Console.WriteLine($"  {g.Count(),4}  {g.Key}");

    var placements = new ConcurrentBag<object>();
    var gameplayActors = new ConcurrentBag<object>();
    var interiorLights = new ConcurrentBag<object>();
    var ziplineDetails = new ConcurrentBag<object>();
    var terrainMeta = new ConcurrentBag<object>();
    var waterMeta = new ConcurrentBag<object>();
    var uniqueMeshes = new ConcurrentDictionary<string, int>(StringComparer.OrdinalIgnoreCase);
    var uniqueMats = new ConcurrentDictionary<string, int>(StringComparer.OrdinalIgnoreCase);
    int doneCount = 0;

    Parallel.ForEach(targets, new ParallelOptions { MaxDegreeOfParallelism = Math.Max(4, Environment.ProcessorCount / 2) }, t =>
    {
        try
        {
            var pkg = provider.LoadPackage(t.Umap) as Package;
            if (pkg == null) return;
            foreach (var lazy in pkg.ExportsLazy)
            {
                UObject obj;
                try { obj = lazy.Value; } catch { continue; }
                string etype = obj.ExportType;

                if (t.Layer is "LandscapeCDLOD" or "LandscapePhysics")
                {
                    if (etype != "World" && etype != "Level" && etype != "Model")
                        terrainMeta.Add(new { umap = t.Umap, layer = t.Layer, name = obj.Name, type = etype, data = JObject.Parse(JsonConvert.SerializeObject(obj)) });
                    continue;
                }

                // Interior lights (full UE4 light fields)
                var lightRec = ExtractLightRecord(obj, t.Umap);
                if (lightRec != null)
                    interiorLights.Add(lightRec);

                // Zipline endpoints (RedStartPoint1 / GreenStartPoint1)
                if ((obj.Name.Equals("RedStartPoint1", StringComparison.OrdinalIgnoreCase) ||
                     obj.Name.Equals("GreenStartPoint1", StringComparison.OrdinalIgnoreCase)) && obj is USceneComponent zsc)
                {
                    var wt = ComposeChain(zsc);
                    ziplineDetails.Add(new { umap = t.Umap, actor = obj.Outer?.Name.Text ?? obj.Name, comp = obj.Name, pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z } });
                }

                if (t.Scope is "gameplay" or "gameplay_cfg")
                {
                    if (obj is USceneComponent gsc && obj.Name.Equals("DefaultSceneRoot", StringComparison.OrdinalIgnoreCase) ||
                        (obj is USceneComponent gsc2 && (etype.Contains("Capsule", StringComparison.OrdinalIgnoreCase) || etype.Contains("StaticMesh", StringComparison.OrdinalIgnoreCase) || etype.Contains("BoxComponent", StringComparison.OrdinalIgnoreCase))))
                    {
                        var sc = (USceneComponent)obj;
                        var outer = obj.Outer?.Load();
                        string aType = outer?.ExportType ?? etype;
                        string aName = outer?.Name ?? obj.Name;
                        bool interesting =
                            aType.Contains("PlayerStart", StringComparison.OrdinalIgnoreCase) ||
                            aType.Contains("Exit", StringComparison.OrdinalIgnoreCase) ||
                            aType.Contains("Evac", StringComparison.OrdinalIgnoreCase) ||
                            aType.Contains("Container", StringComparison.OrdinalIgnoreCase) ||
                            aType.Contains("Interact", StringComparison.OrdinalIgnoreCase) ||
                            aType.Contains("Door", StringComparison.OrdinalIgnoreCase) ||
                            aType.Contains("Zipline", StringComparison.OrdinalIgnoreCase) ||
                            aType.Contains("Loot", StringComparison.OrdinalIgnoreCase);
                        if (interesting)
                        {
                            var wt = ComposeChain(sc);
                            var rot = wt.Rotator();
                            string? mpath = (obj is UStaticMeshComponent gsmc) ? gsmc.GetStaticMesh()?.ResolvedObject?.GetPathName() : null;
                            gameplayActors.Add(new
                            {
                                umap = t.Umap,
                                scope = t.Scope,
                                name = aName,
                                type = aType,
                                comp = obj.Name,
                                mesh = mpath,
                                pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z },
                                rot = new[] { rot.Pitch, rot.Yaw, rot.Roll },
                                scale = new[] { wt.Scale3D.X, wt.Scale3D.Y, wt.Scale3D.Z }
                            });
                        }
                    }
                    continue;
                }

                if (t.Layer == "WaterData" || t.Scope == "water")
                {
                    if (obj is USceneComponent wsc && etype != "SceneComponent")
                    {
                        var wt = ComposeChain(wsc);
                        waterMeta.Add(new { umap = t.Umap, name = obj.Name, type = etype, pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z }, scale = new[] { wt.Scale3D.X, wt.Scale3D.Y, wt.Scale3D.Z } });
                    }
                }

                if (obj is UStaticMeshComponent smc)
                {
                    var meshPath = smc.GetStaticMesh()?.ResolvedObject?.GetPathName();
                    if (string.IsNullOrEmpty(meshPath)) continue;
                    uniqueMeshes.AddOrUpdate(meshPath, 1, (_, c) => c + 1);

                    List<string?>? overrideMats = null;
                    string? colEnabled = null, colProfile = null;
                    try
                    {
                        var j = JObject.Parse(JsonConvert.SerializeObject(smc));
                        var props = j["Properties"] as JObject;
                        if (props?["OverrideMaterials"] is JArray oma && oma.Count > 0)
                        {
                            overrideMats = new();
                            foreach (var m in oma)
                            {
                                var mp = m?["ObjectPath"]?.ToString();
                                overrideMats.Add(mp);
                                if (!string.IsNullOrEmpty(mp)) uniqueMats.AddOrUpdate(mp, 1, (_, c) => c + 1);
                            }
                        }
                        var bi = props?["BodyInstance"] as JObject;
                        if (bi != null)
                        {
                            colEnabled = bi["CollisionEnabled"]?.ToString();
                            colProfile = bi["CollisionProfileName"]?.ToString();
                        }
                    }
                    catch { }

                    var compWorld = ComposeChain(smc);
                    if (obj is UInstancedStaticMeshComponent ismc && ismc.PerInstanceSMData != null && ismc.PerInstanceSMData.Length > 0)
                    {
                        int idx = 0;
                        foreach (var inst in ismc.PerInstanceSMData)
                        {
                            var wt = inst.TransformData * compWorld;
                            var r = wt.Rotator();
                            placements.Add(new { scope = t.Scope, layer = t.Layer, umap = t.Umap, actor = obj.Outer?.Name.Text ?? obj.Name, comp = obj.Name, instIdx = idx++, mesh = meshPath, overrideMats, colEnabled, colProfile, pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z }, rot = new[] { r.Pitch, r.Yaw, r.Roll }, scale = new[] { wt.Scale3D.X, wt.Scale3D.Y, wt.Scale3D.Z } });
                        }
                    }
                    else
                    {
                        var r = compWorld.Rotator();
                        placements.Add(new { scope = t.Scope, layer = t.Layer, umap = t.Umap, actor = obj.Outer?.Name.Text ?? obj.Name, comp = obj.Name, instIdx = -1, mesh = meshPath, overrideMats, colEnabled, colProfile, pos = new[] { compWorld.Translation.X, compWorld.Translation.Y, compWorld.Translation.Z }, rot = new[] { r.Pitch, r.Yaw, r.Roll }, scale = new[] { compWorld.Scale3D.X, compWorld.Scale3D.Y, compWorld.Scale3D.Z } });
                    }
                }
            }
        }
        catch { }
        int d = Interlocked.Increment(ref doneCount);
        if (d % 150 == 0 || d == targets.Count)
            Console.WriteLine($"  Sublevels {d}/{targets.Count} ({sw.Elapsed.TotalSeconds:F1}s) | placements={placements.Count:N0} gameplay={gameplayActors.Count:N0} uniqueMeshes={uniqueMeshes.Count:N0}");
    });

    using (var w = new StreamWriter(Path.Combine(exDir, "placements.jsonl"), false, new UTF8Encoding(false)))
        foreach (var item in placements) w.WriteLine(JsonConvert.SerializeObject(item));
    using (var w = new StreamWriter(Path.Combine(exDir, "all_gameplay_actors.jsonl"), false, new UTF8Encoding(false)))
        foreach (var item in gameplayActors) w.WriteLine(JsonConvert.SerializeObject(item));
    File.WriteAllText(Path.Combine(exDir, "interior_lights.json"), JsonConvert.SerializeObject(interiorLights.ToArray()));
    File.WriteAllText(Path.Combine(exDir, "zipline_details.json"), JsonConvert.SerializeObject(ziplineDetails.ToArray(), Formatting.Indented));
    File.WriteAllText(Path.Combine(exDir, "terrain_meta.json"), JsonConvert.SerializeObject(terrainMeta.ToArray(), Formatting.Indented));
    File.WriteAllText(Path.Combine(exDir, "water_meta.json"), JsonConvert.SerializeObject(waterMeta.ToArray(), Formatting.Indented));

    // 2. Decode ALL Tide Prison native OpenWorldFoliageAsset cells (57 + 4*overrides footer)
    Console.WriteLine("=== 2. DECODING TIDE PRISON NATIVE FOLIAGE ===");
    var folCells = provider.Files.Keys
        .Where(k => k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) &&
                    k.Contains("/Maps/BuildMaps_HD/Tide/Runtime/", StringComparison.OrdinalIgnoreCase) &&
                    (k.Contains("/Runtime/Tree/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Runtime/Bushes/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Runtime/Grass/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Runtime/DecorationFoliage/", StringComparison.OrdinalIgnoreCase)))
        .OrderBy(k => k).ToList();

    var folTypeCache = new ConcurrentDictionary<string, string?>(StringComparer.OrdinalIgnoreCase);
    string? ResolveFolMesh(string ap)
    {
        if (string.IsNullOrWhiteSpace(ap)) return null;
        return folTypeCache.GetOrAdd(ap, p =>
        {
            try
            {
                string pkgPath = ObjPathToPkg(p);
                if (!provider.Files.ContainsKey(pkgPath)) return null;
                var pkg = provider.LoadPackage(pkgPath) as Package;
                if (pkg == null) return null;
                foreach (var l in pkg.ExportsLazy)
                {
                    UObject exObj; try { exObj = l.Value; } catch { continue; }
                    if (exObj.ExportType.Contains("FoliageType", StringComparison.OrdinalIgnoreCase))
                    {
                        if (exObj.TryGetValue(out FPackageIndex hdIdx, "HDMesh") && hdIdx != null && !hdIdx.IsNull)
                            return hdIdx.ResolvedObject?.GetPathName();
                        if (exObj.TryGetValue(out FPackageIndex mIdx, "Mesh") && mIdx != null && !mIdx.IsNull)
                            return mIdx.ResolvedObject?.GetPathName();
                    }
                }
            }
            catch { }
            return null;
        });
    }

    var folChunks = new ConcurrentBag<string>();
    var folCats = new ConcurrentDictionary<string, long>(StringComparer.OrdinalIgnoreCase);
    int folOk = 0, folErr = 0;
    Parallel.ForEach(folCells, new ParallelOptions { MaxDegreeOfParallelism = Math.Max(4, Environment.ProcessorCount / 2) }, cellPath =>
    {
        try
        {
            var pkg = provider.LoadPackage(cellPath) as Package;
            if (pkg == null) return;
            TideFoliageProbe? probe = null;
            foreach (var l in pkg.ExportsLazy)
            {
                UObject exObj; try { exObj = l.Value; } catch { continue; }
                if (exObj is TideFoliageProbe owf) { probe = owf; break; }
            }
            if (probe == null || probe.Tail == null || probe.Tail.Length < 4) return;
            string category = cellPath.Split("/Runtime/", StringSplitOptions.None)[1].Split('/')[0];
            var j = JObject.Parse(JsonConvert.SerializeObject(probe));
            var folArr = (j["Properties"] as JObject)?["FoliageData"] as JArray;
            if (folArr == null || folArr.Count == 0) return;

            byte[] b = probe.Tail;
            if (BitConverter.ToInt32(b, 0) != 1) return;
            int o = 4;
            var sb = new StringBuilder();
            for (int gi = 0; gi < folArr.Count; gi++)
            {
                string srcPath = (string?)(folArr[gi] as JObject)?["SourcePath"]?["AssetPathName"] ?? "";
                string? meshPath = ResolveFolMesh(srcPath);
                int n = BitConverter.ToInt32(b, o);
                float ox = BitConverter.ToSingle(b, o + 4), oy = BitConverter.ToSingle(b, o + 8), oz = BitConverter.ToSingle(b, o + 12);
                float extent = BitConverter.ToSingle(b, o + 16), maxscale = BitConverter.ToSingle(b, o + 20);
                o += 24;
                for (int i = 0; i < n; i++)
                {
                    short rx = BitConverter.ToInt16(b, o), ry = BitConverter.ToInt16(b, o + 2), rz = BitConverter.ToInt16(b, o + 4);
                    short rRoll = BitConverter.ToInt16(b, o + 6), rPitch = BitConverter.ToInt16(b, o + 8), rYaw = BitConverter.ToInt16(b, o + 10);
                    short rSc = BitConverter.ToInt16(b, o + 12);
                    o += 14;
                    if (!string.IsNullOrEmpty(meshPath))
                    {
                        double lx = ox + rx / 32767.0 * extent, ly = oy + ry / 32767.0 * extent, lz = oz + rz / 32767.0 * extent;
                        double roll = rRoll / 32767.0 * 360.0, pitch = rPitch / 32767.0 * 360.0, yaw = rYaw / 32767.0 * 360.0;
                        double sc = rSc / 127.0 * maxscale;
                        sb.AppendLine(JsonConvert.SerializeObject(new { layer = category, mesh = meshPath, pos = new[] { Math.Round(lx, 3), Math.Round(ly, 3), Math.Round(lz, 3) }, rot = new[] { Math.Round(pitch, 3), Math.Round(yaw, 3), Math.Round(roll, 3) }, scale = new[] { Math.Round(sc, 4), Math.Round(sc, 4), Math.Round(sc, 4) } }));
                        uniqueMeshes.AddOrUpdate(meshPath, 1, (_, c) => c + 1);
                        folCats.AddOrUpdate(category, 1, (_, c) => c + 1);
                    }
                }
                int overrides = BitConverter.ToInt32(b, o + 12);
                o += 57 + 4 * overrides;
            }
            if (sb.Length > 0) folChunks.Add(sb.ToString());
            Interlocked.Increment(ref folOk);
        }
        catch { Interlocked.Increment(ref folErr); }
    });
    using (var w = new StreamWriter(Path.Combine(exDir, "foliage_native_placements.jsonl"), false, new UTF8Encoding(false)))
        foreach (var ch in folChunks) w.Write(ch);
    Console.WriteLine($"  Native foliage: {folOk}/{folCells.Count} cells (err={folErr}) -> {folCats.Values.Sum():N0} instances: {JsonConvert.SerializeObject(folCats)}");

    // 3. Extract Tide Prison LandscapeCDLOD heightfield + HD terrain textures + radar
    Console.WriteLine("=== 3. EXTRACTING TIDE TERRAIN TEXTURES & RADAR ===");
    string terTexDir = Path.Combine(exDir, "terrain_tex");
    Directory.CreateDirectory(terTexDir);
    var tFiles = provider.Files.Keys
        .Where(k => k.Contains("/Maps/BuildMaps_HD/Tide/Runtime/LandscapeCDLOD/", StringComparison.OrdinalIgnoreCase) && k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase))
        .OrderBy(k => k).ToList();
    int tDec = 0;
    foreach (var tf in tFiles)
    {
        try
        {
            var tex = provider.LoadPackage(tf).GetExports().OfType<UTexture2D>().FirstOrDefault();
            if (tex != null && DecodeTextureToPng(tex, Path.Combine(terTexDir, Path.GetFileNameWithoutExtension(tf) + ".png"))) tDec++;
        }
        catch { }
    }
    Console.WriteLine($"  Decoded {tDec}/{tFiles.Count} Tide LandscapeCDLOD textures");

    var mapTexKeys = provider.Files.Keys
        .Where(k => k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) &&
                    k.Contains("BluePrints/Map/Textures/Tide", StringComparison.OrdinalIgnoreCase))
        .OrderBy(k => k).ToList();
    string radarDir = Path.Combine(exDir, "radar_raw");
    Directory.CreateDirectory(radarDir);
    int rOk = 0;
    foreach (var rk in mapTexKeys)
    {
        try
        {
            var tex = provider.LoadPackage(rk).GetExports().OfType<UTexture2D>().FirstOrDefault();
            if (tex != null)
            {
                int marker = rk.IndexOf("BluePrints/Map/Textures/", StringComparison.OrdinalIgnoreCase);
                string rel = (marker >= 0 ? rk[(marker + "BluePrints/Map/Textures/".Length)..] : Path.GetFileName(rk)).Replace(".uasset", ".png");
                if (DecodeTextureToPng(tex, Path.Combine(radarDir, rel))) rOk++;
            }
        }
        catch { }
    }
    Console.WriteLine($"  Decoded {rOk}/{mapTexKeys.Count} Tide radar textures");

    // 4. Export all unique StaticMeshes (glb + AggGeom physics + meta.json), materials_meta.json, and textures!
    Console.WriteLine($"=== 4. EXPORTING {uniqueMeshes.Count:N0} UNIQUE TIDE STATIC MESHES ===");
    var meshIdx = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    var allMatSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    foreach (var mk in uniqueMats.Keys) allMatSet.TryAdd(mk, 0);

    var exportOpts = new ExportOptions(meshFormat: EMeshFormat.Gltf2, meshQuality: EMeshQuality.Highest, exportMaterials: false, socketFormat: ESocketFormat.None, includeDisabledMeshSections: true);
    int mOk = 0, mErr = 0;
    Parallel.ForEach(uniqueMeshes.Keys.OrderBy(x => x), new ParallelOptions { MaxDegreeOfParallelism = 8 }, mpath =>
    {
        string h = Hash16(mpath);
        string mdir = Path.Combine(meshDir, h);
        Directory.CreateDirectory(mdir);
        try
        {
            string pkgPath = ObjPathToPkg(mpath);
            if (!provider.Files.ContainsKey(pkgPath)) { Interlocked.Increment(ref mErr); return; }
            var pkg = provider.LoadPackage(pkgPath);
            var sm = pkg.GetExports().OfType<UStaticMesh>().FirstOrDefault();
            if (sm == null) { Interlocked.Increment(ref mErr); return; }
            string glbOut = Path.Combine(mdir, h + ".glb");
            if (!File.Exists(glbOut))
            {
                using var dto = new StaticMeshDto(sm, exportOpts);
                foreach (var f in new GltfMeshFormat().BuildStaticMesh(sm.Name, sm.GetPathName(), exportOpts, dto))
                    if (f.Extension.Equals("glb", StringComparison.OrdinalIgnoreCase)) { File.WriteAllBytes(glbOut, f.Data); break; }
            }
            var matSlots = new List<object>();
            if (sm.StaticMaterials != null)
            {
                for (int si = 0; si < sm.StaticMaterials.Length; si++)
                {
                    var s = sm.StaticMaterials[si];
                    var mp2 = s.MaterialInterface?.ResolvedObject?.GetPathName();
                    if (!string.IsNullOrEmpty(mp2)) allMatSet.TryAdd(mp2, 0);
                    matSlots.Add(new { slot = si, name = s.MaterialSlotName?.Text ?? $"slot_{si}", material = mp2 });
                }
            }
            object? physMeta = null;
            if (sm.BodySetup != null && !sm.BodySetup.IsNull)
            {
                try
                {
                    var bs = sm.BodySetup.Load<UBodySetup>();
                    if (bs != null)
                    {
                        var boxes = new List<object>(); var spheres = new List<object>(); var sphyls = new List<object>(); var convexes = new List<object>();
                        var ag = bs.AggGeom;
                        if (ag?.BoxElems != null) foreach (var b in ag.BoxElems) boxes.Add(new { center = new[] { b.Center.X, b.Center.Y, b.Center.Z }, rotation = new[] { b.Rotation.Pitch, b.Rotation.Yaw, b.Rotation.Roll }, x = b.X, y = b.Y, z = b.Z });
                        if (ag?.SphereElems != null) foreach (var sp in ag.SphereElems) spheres.Add(new { center = new[] { sp.Center.X, sp.Center.Y, sp.Center.Z }, radius = sp.Radius });
                        if (ag?.SphylElems != null) foreach (var sp in ag.SphylElems) sphyls.Add(new { center = new[] { sp.Center.X, sp.Center.Y, sp.Center.Z }, rotation = new[] { sp.Rotation.Pitch, sp.Rotation.Yaw, sp.Rotation.Roll }, radius = sp.Radius, length = sp.Length });
                        if (ag?.ConvexElems != null) foreach (var cv in ag.ConvexElems) if (cv.VertexData != null && cv.VertexData.Length >= 4) convexes.Add(new { verts = cv.VertexData.Select(v => new[] { v.X, v.Y, v.Z }).ToList() });
                        string tf = bs.TryGetValue(out FName tfName, "CollisionTraceFlag") ? tfName.Text : "UNSET_DEFAULT";
                        physMeta = new { traceFlag = tf, hasPhysxObj = false, boxes, spheres, sphyls, convexes };
                    }
                }
                catch { }
            }
            var rd = sm.RenderData;
            int lod0Tris = (rd?.LODs != null && rd.LODs.Length > 0 && rd.LODs[0].IndexBuffer != null) ? rd.LODs[0].IndexBuffer.Length / 3 : 0;
            File.WriteAllText(Path.Combine(mdir, "meta.json"), JsonConvert.SerializeObject(new { hash = h, meshPath = mpath, pkgPath, name = sm.Name, hasGlb = File.Exists(glbOut), lod0Tris, materials = matSlots, physics = physMeta }, Formatting.Indented));
            meshIdx[mpath] = new { hash = h, name = sm.Name, hasGlb = File.Exists(glbOut), lod0Tris, slots = matSlots.Count };
            Interlocked.Increment(ref mOk);
        }
        catch { Interlocked.Increment(ref mErr); }
    });
    File.WriteAllText(Path.Combine(assetsDir, "mesh_index.json"), JsonConvert.SerializeObject(meshIdx, Formatting.Indented));
    Console.WriteLine($"  Meshes exported: {mOk}/{uniqueMeshes.Count} (err={mErr}) | unique materials: {allMatSet.Count}");

    var matMeta = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    var allTexSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    int matOk = 0;
    Parallel.ForEach(allMatSet.Keys.OrderBy(x => x), new ParallelOptions { MaxDegreeOfParallelism = 8 }, mpath =>
    {
        try
        {
            UObject? matObj = null;
            string pkgPath = ObjPathToPkg(mpath);
            if (provider.Files.ContainsKey(pkgPath))
            {
                var pkg = provider.LoadPackage(pkgPath) as Package;
                if (pkg != null)
                    foreach (var l in pkg.ExportsLazy)
                    {
                        UObject ex; try { ex = l.Value; } catch { continue; }
                        if (ex is UMaterialInterface || ex.ExportType.Contains("Material", StringComparison.OrdinalIgnoreCase)) { matObj = ex; break; }
                    }
            }
            if (matObj == null) return;
            var scalars = new Dictionary<string, float>(StringComparer.OrdinalIgnoreCase);
            var vectors = new Dictionary<string, JObject>(StringComparer.OrdinalIgnoreCase);
            var switches = new Dictionary<string, bool>(StringComparer.OrdinalIgnoreCase);
            var textures = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            var parentChain = new List<string>();
            string blendMode = "BLEND_Opaque"; bool twoSided = false; float opacityClip = 0.333f;
            UObject? cur = matObj;
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            while (cur != null && seen.Add(cur.GetPathName()))
            {
                parentChain.Add(cur.Name);
                var props = (JObject.Parse(JsonConvert.SerializeObject(cur))["Properties"]) as JObject;
                if (props != null)
                {
                    if (blendMode == "BLEND_Opaque") { var bm = props["BlendMode"]?.ToString() ?? props["BasePropertyOverrides"]?["BlendMode"]?.ToString(); if (!string.IsNullOrEmpty(bm)) blendMode = bm; }
                    if (!twoSided && ((bool?)props["TwoSided"] == true || (bool?)props["BasePropertyOverrides"]?["TwoSided"] == true)) twoSided = true;
                    if (props["OpacityMaskClipValue"] != null) opacityClip = (float)props["OpacityMaskClipValue"]!;
                    if (props["ScalarParameterValues"] is JArray spv)
                        foreach (var e in spv) { string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? ""; if (!string.IsNullOrEmpty(pn) && !scalars.ContainsKey(pn) && e["ParameterValue"] is JValue jv && jv.Value != null) scalars[pn] = Convert.ToSingle(jv.Value); }
                    if (props["VectorParameterValues"] is JArray vpv)
                        foreach (var e in vpv) { string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? ""; if (!string.IsNullOrEmpty(pn) && !vectors.ContainsKey(pn) && e["ParameterValue"] is JObject vo) vectors[pn] = vo; }
                    if ((props["StaticParameters"] as JObject)?["StaticSwitchParameters"] is JArray ssw)
                        foreach (var e in ssw) { string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? ""; if (!string.IsNullOrEmpty(pn) && !switches.ContainsKey(pn) && e["Value"] is JValue bv && bv.Value != null) switches[pn] = Convert.ToBoolean(bv.Value); }
                    if (props["TextureParameterValues"] is JArray tpv)
                        foreach (var e in tpv) { string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? ""; string tp = (string?)(e["ParameterValue"] as JObject)?["ObjectPath"] ?? ""; if (!string.IsNullOrEmpty(pn) && !string.IsNullOrEmpty(tp) && !textures.ContainsKey(pn)) { textures[pn] = tp; allTexSet.TryAdd(tp, 0); } }
                }
                UObject? nextParent = null;
                if (cur is UMaterialInstance mi) { try { nextParent = mi.Parent?.Load(); } catch { } }
                else if (cur.TryGetValue(out FPackageIndex pIdx, "Parent") && pIdx != null && !pIdx.IsNull) { try { nextParent = pIdx.Load(); } catch { } }
                cur = nextParent;
            }
            matMeta[mpath] = new { hash = Hash16(mpath), name = matObj.Name, blendMode, twoSided, opacityClip, parentChain, scalars, vectors, switches, textures };
            Interlocked.Increment(ref matOk);
        }
        catch { }
    });
    File.WriteAllText(Path.Combine(assetsDir, "materials_meta.json"), JsonConvert.SerializeObject(matMeta, Formatting.Indented));
    Console.WriteLine($"  Materials extracted: {matOk}/{allMatSet.Count} | unique textures: {allTexSet.Count}");

    var texIdx = new ConcurrentDictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    var texMeta = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    int texOk = 0;
    Parallel.ForEach(allTexSet.Keys.OrderBy(x => x), new ParallelOptions { MaxDegreeOfParallelism = 8 }, tpath =>
    {
        string th = Hash16(tpath);
        string pngPath = Path.Combine(texDir, th + ".png");
        try
        {
            string pkgPath = ObjPathToPkg(tpath);
            if (!provider.Files.ContainsKey(pkgPath)) return;
            var tex = provider.LoadPackage(pkgPath).GetExports().OfType<UTexture2D>().FirstOrDefault();
            if (tex == null) return;
            if (!File.Exists(pngPath)) DecodeTextureToPng(tex, pngPath);
            if (File.Exists(pngPath))
            {
                texIdx[tpath] = th + ".png";
                texMeta[tpath] = new { file = th + ".png", srgb = tex.SRGB, format = tex.Format.ToString(), width = tex.PlatformData?.SizeX ?? 0, height = tex.PlatformData?.SizeY ?? 0 };
                Interlocked.Increment(ref texOk);
            }
        }
        catch { }
    });
    File.WriteAllText(Path.Combine(assetsDir, "texture_index.json"), JsonConvert.SerializeObject(texIdx, Formatting.Indented));
    File.WriteAllText(Path.Combine(assetsDir, "texture_meta.json"), JsonConvert.SerializeObject(texMeta, Formatting.Indented));
    Console.WriteLine($"  Textures decoded: {texOk}/{allTexSet.Count} | ALL TIDE PRISON EXTRACTION DONE in {sw.Elapsed.TotalSeconds:F1}s!");
}
else if (mode == "extract-terrain")
{
    var exDir = Path.Combine(outRoot, "extracted");
    var tm = JArray.Parse(File.ReadAllText(Path.Combine(exDir, "terrain_meta.json")));
    var streamer = tm.FirstOrDefault(x => x["type"]?.ToString() == "LandscapeCollisionAssetsStreamer");
    var tDir = Path.Combine(exDir, "terrain_tiles");
    Directory.CreateDirectory(tDir);
    int tilesDecoded = 0, tilesSkipped = 0, tilesFailed = 0;
    var tileSummary = new List<object>();
    if (streamer != null)
    {
        var props = streamer["data"]?["Properties"];
        string tmpl = props?["AssetPathTemplate"]?.ToString() ?? "";
        var assets = props?["Assets"] as JArray;
        Console.WriteLine($"  Template={tmpl}, total tiles={assets?.Count ?? 0}");
        if (assets != null)
        {
            foreach (var a in assets)
            {
                var id = a["ID"];
                var b = a["Bounds"];
                double ox = (double)(b?["Origin"]?["X"] ?? 0);
                double oy = (double)(b?["Origin"]?["Y"] ?? 0);
                double oz = (double)(b?["Origin"]?["Z"] ?? 0);
                double ex_x = (double)(b?["BoxExtent"]?["X"] ?? 0);
                double ex_y = (double)(b?["BoxExtent"]?["Y"] ?? 0);
                int ix = (int)(id?["X"] ?? 0), iy = (int)(id?["Y"] ?? 0), iz = (int)(id?["Z"] ?? 0);
                string uasset = tmpl.Replace("/Game/", "DeltaForce/Content/").Replace("_X%d_Y%d_%d", $"_X{ix}_Y{iy}_{iz}") + ".uasset";
                string uexp = uasset[..^7] + ".uexp";
                if (!provider.Files.ContainsKey(uasset) || !provider.Files.ContainsKey(uexp)) { tilesFailed++; continue; }
                try
                {
                    var uassetBytes = provider.SaveAsset(uasset);
                    var expBytes = provider.SaveAsset(uexp);
                    var pkg = (Package)provider.LoadPackage(uasset);
                    foreach (var em in pkg.ExportMap.Where(x => x.ObjectName.Text.StartsWith("BodySetup")))
                    {
                        long local = em.SerialOffset - uassetBytes.Length;
                        if (local < 0 || em.SerialSize < 0 || local + em.SerialSize > expBytes.Length) continue;
                        var buf = expBytes.AsSpan((int)local, (int)em.SerialSize).ToArray();
                        int at = -1;
                        for (int i = 0; i <= buf.Length - 4; i++)
                            if (buf[i] == 83 && buf[i + 1] == 69 && buf[i + 2] == 66 && buf[i + 3] == 68) { at = i; break; }
                        if (at < 0 || at + 580 > buf.Length) continue;
                        int rows = BitConverter.ToInt32(buf, at + 312);
                        int cols = BitConverter.ToInt32(buf, at + 316);
                        int count = BitConverter.ToInt32(buf, at + 364);
                        if (rows < 2 || cols < 2 || (long)rows * cols != count) continue;
                        float lo = BitConverter.ToSingle(buf, at + 368);
                        float hi = BitConverter.ToSingle(buf, at + 372);
                        int sampleOff = -1;
                        for (int off = 376; at + (long)off + count * 4L <= buf.Length; off += 4)
                        {
                            int mn = 32767, mx = -32768; bool ok = true;
                            for (int k = 0; k < count; k++)
                            {
                                int h = BitConverter.ToInt16(buf, at + off + k * 4);
                                if (h < lo || h > hi) { ok = false; break; }
                                if (h < mn) mn = h; if (h > mx) mx = h;
                            }
                            if (ok && mn == lo && mx == hi) { sampleOff = off; break; }
                        }
                        if (sampleOff < 0) continue;
                        int begin = at + sampleOff;
                        float[] F3(int o, int n) => Enumerable.Range(0, n).Select(k => BitConverter.ToSingle(buf, at + o + 4 * k)).ToArray();
                        var shapeQ = F3(512, 4);
                        var shapeT = F3(528, 3);
                        var geomScale = F3(568, 3);
                        var heights = new short[count];
                        var mat0 = new byte[count];
                        for (int k = 0; k < count; k++)
                        {
                            heights[k] = BitConverter.ToInt16(buf, begin + k * 4);
                            mat0[k] = buf[begin + k * 4 + 2];
                        }
                        string tname = $"tile_X{ix}_Y{iy}_{iz}";
                        File.WriteAllText(Path.Combine(tDir, tname + ".json"), JsonConvert.SerializeObject(new
                        {
                            id = new[] { ix, iy, iz },
                            boundsOrigin = new[] { ox, oy, oz },
                            boundsExtent = new[] { ex_x, ex_y, (double)(b?["BoxExtent"]?["Z"] ?? 0) },
                            rows, cols, min = lo, max = hi, shapeQ, shapeT, geomScale,
                            heights, mat0
                        }));
                        tileSummary.Add(new { tname, rows, cols, boundsOrigin = new[] { ox, oy, oz }, geomScale });
                        tilesDecoded++;
                    }
                }
                catch { tilesFailed++; }
            }
        }
    }
    File.WriteAllText(Path.Combine(exDir, "terrain_tiles_summary.json"), JsonConvert.SerializeObject(tileSummary, Formatting.Indented));
    Console.WriteLine($"Tide Prison terrain heightfield tiles decoded: {tilesDecoded}, skipped: {tilesSkipped}, failed: {tilesFailed}");
}
else if (mode == "reexport-lod1")
{
    var assetsDir = Path.Combine(outRoot, "assets");
    var meshDir = Path.Combine(assetsDir, "meshes");
    var mi = JObject.Parse(File.ReadAllText(Path.Combine(assetsDir, "mesh_index.json")));
    var heavy = new List<(string Path, string Hash, int Tris)>();
    foreach (var kv in mi)
    {
        int tris = (int)(kv.Value?["lod0Tris"] ?? 0);
        if (tris > 4500)
            heavy.Add((kv.Key, kv.Value!["hash"]!.ToString(), tris));
    }
    Console.WriteLine($"Re-exporting {heavy.Count} heavy Tide Prison meshes (>4,500 tris) at UE4 artist LOD1/LOD2...");
    var optsAll = new ExportOptions(meshFormat: EMeshFormat.Gltf2, meshQuality: EMeshQuality.All, exportMaterials: false, socketFormat: ESocketFormat.None, includeDisabledMeshSections: true);
    int ok = 0, kept = 0;
    long trisBefore = 0, trisAfter = 0;
    Parallel.ForEach(heavy, new ParallelOptions { MaxDegreeOfParallelism = 8 }, item =>
    {
        try
        {
            string pkgPath = ObjPathToPkg(item.Path);
            if (!provider.Files.ContainsKey(pkgPath)) return;
            var sm = provider.LoadPackage(pkgPath).GetExports().OfType<UStaticMesh>().FirstOrDefault();
            if (sm == null) return;
            using var dto = new StaticMeshDto(sm, optsAll);
            if (dto.LODs.Count <= 1) { Interlocked.Increment(ref kept); return; }
            int pick = 1;
            if (item.Tris > 25000 && dto.LODs.Count >= 3 && (dto.LODs[2].Indices.Length / 3) >= 1200)
                pick = 2;
            var chosen = dto.LODs[pick];
            int newTris = chosen.Indices.Length / 3;
            if (newTris < 200 || newTris >= item.Tris * 0.92) { Interlocked.Increment(ref kept); return; }
            dto.LODs.Clear();
            dto.LODs.Add(chosen);
            string glbOut = Path.Combine(meshDir, item.Hash, item.Hash + ".glb");
            foreach (var f in new GltfMeshFormat().BuildStaticMesh(sm.Name, sm.GetPathName(), optsAll, dto))
                if (f.Extension.Equals("glb", StringComparison.OrdinalIgnoreCase)) { File.WriteAllBytes(glbOut, f.Data); break; }
            Interlocked.Add(ref trisBefore, item.Tris);
            Interlocked.Add(ref trisAfter, newTris);
            Interlocked.Increment(ref ok);
        }
        catch { }
    });
    Console.WriteLine($"Re-exported {ok}/{heavy.Count} heavy meshes to LOD1/LOD2 (kept={kept}) | tris: {trisBefore:N0} -> {trisAfter:N0} ({(trisBefore > 0 ? 100.0 * trisAfter / trisBefore : 100):F1}%)");
}
else if (mode == "extract-lights")
{
    var sw = Stopwatch.StartNew();
    string exDir = Path.Combine(outRoot, "extracted");
    Directory.CreateDirectory(exDir);

    var skipTokens = new[]
    {
        "PhysicsProxy", "/HLOD/", "/AIConfig/", "/Loot/", "/InnerLoot/", "/QA/",
        "ForbiddenVolume", "LandscapeCDLOD", "LandscapePhysics",
        "_Level21", "_Level22", "_Level31", "_Level51", "_Level61", "_Level62", "_Level63", "_Level64", "_Level2/"
    };
    var umaps = provider.Files.Keys
        .Where(k => k.EndsWith(".umap", StringComparison.OrdinalIgnoreCase) &&
                    (k.Contains("/Maps/BuildMaps_HD/Tide/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Maps/Tide/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Maps/Tide_Level1/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Maps/Tide_Level2/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Maps/Tide_Level3/", StringComparison.OrdinalIgnoreCase)) &&
                    !skipTokens.Any(t => k.Contains(t, StringComparison.OrdinalIgnoreCase)))
        .Distinct(StringComparer.OrdinalIgnoreCase)
        .OrderBy(k => k)
        .ToList();

    Console.WriteLine($"Scanning {umaps.Count} Tide Prison .umap sublevels for full UE4 lights + BP SCS + emissive fixtures...");
    var lights = new ConcurrentBag<Dictionary<string, object?>>();
    var emissives = new ConcurrentBag<Dictionary<string, object?>>();
    var classCounts = new ConcurrentDictionary<string, int>();
    var sourceKindCounts = new ConcurrentDictionary<string, int>();
    var layerCounts = new ConcurrentDictionary<string, int>();
    var matEmissiveCache = new ConcurrentDictionary<string, (int[] rgb, float intensity)>(StringComparer.OrdinalIgnoreCase);
    var meshMatCache = new ConcurrentDictionary<string, string?>(StringComparer.OrdinalIgnoreCase);
    var bpScsLightCache = new ConcurrentDictionary<string, List<(UObject Comp, FTransform RelTransform)>>(StringComparer.OrdinalIgnoreCase);
    int scanned = 0, errors = 0;

    (int[] rgb, float intensity) ResolveMatEmissive(string? matPath)
    {
        if (string.IsNullOrEmpty(matPath)) return (new[] { 255, 244, 224 }, 0f);
        return matEmissiveCache.GetOrAdd(matPath, mp =>
        {
            int[] fallbackRgb = new[] { 255, 244, 224 };
            float maxEm = 0f;
            float[]? foundRgb = null;
            try
            {
                string pkgPath = ObjPathToPkg(mp);
                if (!provider.Files.ContainsKey(pkgPath)) return (fallbackRgb, 0f);
                var pkg = provider.LoadPackage(pkgPath) as Package;
                UObject? cur = null;
                if (pkg != null)
                {
                    foreach (var l in pkg.ExportsLazy)
                    {
                        UObject ex; try { ex = l.Value; } catch { continue; }
                        if (ex is UMaterialInterface || ex.ExportType.Contains("Material", StringComparison.OrdinalIgnoreCase))
                        { cur = ex; break; }
                    }
                }
                var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                while (cur != null && seen.Add(cur.GetPathName()))
                {
                    var props = (JObject.Parse(JsonConvert.SerializeObject(cur))["Properties"]) as JObject;
                    if (props != null)
                    {
                        if (props["ScalarParameterValues"] is JArray spv)
                        {
                            foreach (var e in spv)
                            {
                                string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? "";
                                if ((pn.Contains("Emiss", StringComparison.OrdinalIgnoreCase) || pn.Contains("Luminous", StringComparison.OrdinalIgnoreCase)) &&
                                    e["ParameterValue"] is JValue jv && jv.Value != null)
                                {
                                    float v = Convert.ToSingle(jv.Value);
                                    if (v > maxEm) maxEm = v;
                                }
                            }
                        }
                        if (foundRgb == null && props["VectorParameterValues"] is JArray vpv)
                        {
                            foreach (var e in vpv)
                            {
                                string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? "";
                                if ((pn.Contains("Emiss", StringComparison.OrdinalIgnoreCase) || pn.Contains("LightColor", StringComparison.OrdinalIgnoreCase)) &&
                                    e["ParameterValue"] is JObject vo)
                                {
                                    float r = (float?)vo["R"] ?? 1f;
                                    float g = (float?)vo["G"] ?? 1f;
                                    float b = (float?)vo["B"] ?? 1f;
                                    if (r > 0.001f || g > 0.001f || b > 0.001f)
                                    {
                                        float mx = Math.Max(1f, Math.Max(r, Math.Max(g, b)));
                                        foundRgb = new[] { r / mx, g / mx, b / mx };
                                        break;
                                    }
                                }
                            }
                        }
                    }
                    UObject? nextParent = null;
                    if (cur is UMaterialInstance mi) { try { nextParent = mi.Parent?.Load(); } catch { } }
                    else if (cur.TryGetValue(out FPackageIndex pIdx, "Parent") && pIdx != null && !pIdx.IsNull) { try { nextParent = pIdx.Load(); } catch { } }
                    cur = nextParent;
                }
            }
            catch { }
            if (foundRgb != null)
            {
                int ri = Math.Clamp((int)Math.Round(Math.Pow(Math.Clamp(foundRgb[0], 0f, 1f), 1.0 / 2.2) * 255.0), 0, 255);
                int gi = Math.Clamp((int)Math.Round(Math.Pow(Math.Clamp(foundRgb[1], 0f, 1f), 1.0 / 2.2) * 255.0), 0, 255);
                int bi = Math.Clamp((int)Math.Round(Math.Pow(Math.Clamp(foundRgb[2], 0f, 1f), 1.0 / 2.2) * 255.0), 0, 255);
                // Fall back to warm neutral [255, 244, 224] when pure white
                if (ri >= 252 && gi >= 252 && bi >= 252)
                    return (fallbackRgb, maxEm);
                return (new[] { ri, gi, bi }, maxEm);
            }
            return (fallbackRgb, maxEm);
        });
    }

    string? ResolveMeshDefaultMat(UStaticMeshComponent smc, string meshPath)
    {
        return meshMatCache.GetOrAdd(meshPath, _ =>
        {
            try
            {
                var sm = smc.GetStaticMesh()?.Load<UStaticMesh>();
                if (sm?.StaticMaterials != null)
                {
                    foreach (var s in sm.StaticMaterials)
                    {
                        var mp = s.MaterialInterface?.ResolvedObject?.GetPathName();
                        if (!string.IsNullOrEmpty(mp)) return mp;
                    }
                }
            }
            catch { }
            return null;
        });
    }

    List<(UObject Comp, FTransform RelTransform)> ResolveBpScsLights(string? bpPkgObjPath)
    {
        if (string.IsNullOrEmpty(bpPkgObjPath)) return new();
        return bpScsLightCache.GetOrAdd(bpPkgObjPath, bp =>
        {
            var list = new List<(UObject, FTransform)>();
            try
            {
                string curPath = bp;
                var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                int guard = 0;
                while (!string.IsNullOrEmpty(curPath) && guard++ < 8)
                {
                    string pkgPath = ObjPathToPkg(curPath);
                    if (!seen.Add(pkgPath) || !provider.Files.ContainsKey(pkgPath)) break;
                    var pkg = provider.LoadPackage(pkgPath) as Package;
                    if (pkg == null) break;
                    string? superPath = null;
                    foreach (var l in pkg.ExportsLazy)
                    {
                        UObject ex; try { ex = l.Value; } catch { continue; }
                        string et = ex.ExportType ?? "";
                        if (et.Contains("LightComponent", StringComparison.OrdinalIgnoreCase) &&
                            !et.Contains("Lightmass", StringComparison.OrdinalIgnoreCase) &&
                            !et.Contains("Directional", StringComparison.OrdinalIgnoreCase) &&
                            !et.Contains("SkyLight", StringComparison.OrdinalIgnoreCase) &&
                            !et.Contains("Character", StringComparison.OrdinalIgnoreCase) &&
                            !et.Contains("Foliage", StringComparison.OrdinalIgnoreCase))
                        {
                            FVector loc = FVector.ZeroVector; FRotator rot = FRotator.ZeroRotator; FVector scl = FVector.OneVector;
                            if (ex.TryGetValue(out FVector lv, "RelativeLocation")) loc = lv;
                            if (ex.TryGetValue(out FRotator rv, "RelativeRotation")) rot = rv;
                            if (ex.TryGetValue(out FVector sv, "RelativeScale3D")) scl = sv;
                            if (scl.X == 0 && scl.Y == 0 && scl.Z == 0) scl = FVector.OneVector;
                            list.Add((ex, new FTransform(rot.Quaternion(), loc, scl)));
                        }
                        if (ex.Name.EndsWith("_C", StringComparison.OrdinalIgnoreCase) &&
                            ex.TryGetValue(out FPackageIndex sup, "SuperStruct") && sup != null && !sup.IsNull)
                        {
                            superPath = sup.ResolvedObject?.GetPathName();
                        }
                    }
                    curPath = superPath ?? "";
                }
            }
            catch { }
            return list;
        });
    }

    Parallel.ForEach(umaps, new ParallelOptions { MaxDegreeOfParallelism = Math.Max(4, Environment.ProcessorCount / 2) }, umap =>
    {
        try
        {
            var pkg = provider.LoadPackage(umap) as Package;
            if (pkg == null) return;
            var actorsWithInlineLights = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var bpActors = new List<UObject>();

            foreach (var lazy in pkg.ExportsLazy)
            {
                UObject obj;
                try { obj = lazy.Value; } catch { continue; }

                // 1. Direct / Interactor / Instanced BP LightComponents
                var rec = ExtractLightRecord(obj, umap);
                if (rec != null)
                {
                    lights.Add(rec);
                    string outerPath = obj.Outer?.GetPathName() ?? "";
                    if (!string.IsNullOrEmpty(outerPath)) actorsWithInlineLights.Add(outerPath);
                    string cls = rec["class"]?.ToString() ?? "";
                    classCounts.AddOrUpdate(cls, 1, (_, c) => c + 1);
                    sourceKindCounts.AddOrUpdate(rec["source_kind"]?.ToString() ?? "standard_light", 1, (_, c) => c + 1);
                    var parts = umap.Split('/');
                    string bucket = parts.Length >= 4 ? string.Join("/", parts.Skip(Math.Max(0, parts.Length - 3)).Take(2)) : umap;
                    layerCounts.AddOrUpdate(bucket, 1, (_, c) => c + 1);
                }

                string etype = obj.ExportType ?? "";
                if ((etype.StartsWith("LF_", StringComparison.OrdinalIgnoreCase) || etype.StartsWith("BP_", StringComparison.OrdinalIgnoreCase)) &&
                    (etype.Contains("Light", StringComparison.OrdinalIgnoreCase) || etype.Contains("Lamp", StringComparison.OrdinalIgnoreCase) || etype.Contains("HackAlarm", StringComparison.OrdinalIgnoreCase)))
                {
                    bpActors.Add(obj);
                }

                // 2. Emissive Static Mesh Area Fixtures
                if (obj is UStaticMeshComponent smc)
                {
                    var meshPath = smc.GetStaticMesh()?.ResolvedObject?.GetPathName();
                    if (string.IsNullOrEmpty(meshPath)) continue;
                    string meshLeaf = meshPath.Contains('.') ? meshPath[(meshPath.LastIndexOf('.') + 1)..] : meshPath;
                    string meshLo = meshLeaf.ToLowerInvariant();

                    bool useEm = false;
                    float emBoost = 1.0f;
                    bool hasExplicitBoost = false;
                    try
                    {
                        var j = JObject.Parse(JsonConvert.SerializeObject(smc));
                        var props = j["Properties"] as JObject;
                        var lms = props?["LightmassSettings"] as JObject;
                        if (lms != null)
                        {
                            if (lms["bUseEmissiveForStaticLighting"] != null)
                                useEm = (bool)lms["bUseEmissiveForStaticLighting"]!;
                            if (lms["EmissiveBoost"] != null)
                            {
                                emBoost = (float)lms["EmissiveBoost"]!;
                                hasExplicitBoost = true;
                            }
                        }
                    }
                    catch { }

                    bool isEmissiveName = meshLo.Contains("sm_emissive_");
                    bool isLightingFixture =
                        meshLo.Contains("decorativelamp") || meshLo.Contains("leuchtstabe") ||
                        meshLo.Contains("walllamp") || meshLo.Contains("chandelier") ||
                        meshLo.Contains("sculpture_02b") || meshLo.Contains("overheadlight") ||
                        meshLo.Contains("roundlight") || meshLo.Contains("streetlamp") ||
                        meshLo.Contains("floodlight") || meshLo.Contains("desklamp") ||
                        meshLo.Contains("floorlamp") || meshLo.Contains("tablelamp");

                    if (!useEm && !isEmissiveName && !(isLightingFixture && hasExplicitBoost && emBoost > 0f))
                        continue;

                    // Resolve emissive material RGB (OverrideMaterials first, else mesh slot)
                    string? matPath = null;
                    try
                    {
                        var j = JObject.Parse(JsonConvert.SerializeObject(smc));
                        if (j["Properties"]?["OverrideMaterials"] is JArray oma)
                        {
                            foreach (var m in oma)
                            {
                                var mp = m?["ObjectPath"]?.ToString();
                                if (!string.IsNullOrEmpty(mp)) { matPath = mp; break; }
                            }
                        }
                    }
                    catch { }
                    matPath ??= ResolveMeshDefaultMat(smc, meshPath);
                    var (emRgb, matEmInt) = ResolveMatEmissive(matPath);
                    if (!useEm && !isEmissiveName && matEmInt <= 0f)
                        continue;

                    const double TP_SCALE = 0.36;
                    const double TP_OX = -18144.0, TP_OY = -18144.0, TP_OZ = 3240.0;
                    var compWorld = ComposeChain(smc);

                    void EmitEmissive(FTransform wt, int instIdx)
                    {
                        var wp = wt.Translation;
                        var wr = wt.Rotator();
                        var ws = wt.Scale3D;
                        if (Math.Abs(wp.X) < 1.0 && Math.Abs(wp.Y) < 1.0 && Math.Abs(wp.Z) < 1.0) return;
                        double cx = Math.Round(TP_SCALE * wp.X + TP_OX, 3);
                        double cy = Math.Round(-TP_SCALE * wp.Y + TP_OY, 3);
                        double cz = Math.Round(TP_SCALE * wp.Z + TP_OZ, 3);
                        double cp = Math.Round(((-wr.Pitch % 360.0) + 360.0) % 360.0, 3);
                        double cyaw = Math.Round(((-wr.Yaw % 360.0) + 360.0) % 360.0, 3);
                        double croll = Math.Round(((wr.Roll % 360.0) + 360.0) % 360.0, 3);
                        emissives.Add(new Dictionary<string, object?>
                        {
                            ["umap"] = umap,
                            ["outer"] = smc.Outer?.Name.ToString() ?? "",
                            ["name"] = smc.Name.ToString(),
                            ["instIdx"] = instIdx,
                            ["mesh"] = meshPath,
                            ["mesh_name"] = meshLeaf,
                            ["ue_pos"] = new[] { Math.Round(wp.X, 3), Math.Round(wp.Y, 3), Math.Round(wp.Z, 3) },
                            ["ue_rot"] = new[] { Math.Round(wr.Pitch, 3), Math.Round(wr.Yaw, 3), Math.Round(wr.Roll, 3) },
                            ["cs2_pos"] = new[] { cx, cy, cz },
                            ["cs2_ang"] = new[] { cp, cyaw, croll },
                            ["scale"] = new[] { Math.Round(ws.X, 4), Math.Round(ws.Y, 4), Math.Round(ws.Z, 4) },
                            ["emissive_boost"] = Math.Round(emBoost, 2),
                            ["use_em"] = useEm,
                            ["color"] = emRgb,
                            ["mat_emissive_intensity"] = Math.Round(matEmInt, 2),
                            ["source_kind"] = "emissive_mesh",
                        });
                    }

                    if (smc is UInstancedStaticMeshComponent ismc && ismc.PerInstanceSMData != null && ismc.PerInstanceSMData.Length > 0)
                    {
                        for (int ii = 0; ii < ismc.PerInstanceSMData.Length; ii++)
                            EmitEmissive(ismc.PerInstanceSMData[ii].TransformData * compWorld, ii);
                    }
                    else
                    {
                        EmitEmissive(compWorld, -1);
                    }
                }
            }

            // 3. Fallback: Blueprint actors without inline LightComponent export in .umap -> resolve SCS template
            foreach (var actor in bpActors)
            {
                if (actorsWithInlineLights.Contains(actor.GetPathName())) continue;
                try
                {
                    if (!actor.TryGetValue(out FPackageIndex rootIdx, "RootComponent") || rootIdx == null || rootIdx.IsNull) continue;
                    var rootComp = rootIdx.Load();
                    if (rootComp == null) continue;
                    var rootWt = ComposeChain(rootComp);
                    string? clsPath = null;
                    foreach (var imp in pkg.ImportMap)
                    {
                        if (string.Equals(imp.ObjectName.Text, actor.ExportType, StringComparison.OrdinalIgnoreCase))
                        {
                            var outImp = imp.OuterIndex.IsImport ? pkg.ImportMap[-imp.OuterIndex.Index - 1] : null;
                            if (outImp != null) { clsPath = $"{outImp.ObjectName.Text}.{imp.ObjectName.Text}"; break; }
                        }
                    }
                    foreach (var (tmplComp, relTf) in ResolveBpScsLights(clsPath))
                    {
                        var wt = relTf * rootWt;
                        var rec = ExtractLightRecord(tmplComp, umap, wt, "bp_scs_light");
                        if (rec != null)
                        {
                            rec["outer"] = actor.Name;
                            lights.Add(rec);
                            string cls = rec["class"]?.ToString() ?? "";
                            classCounts.AddOrUpdate(cls, 1, (_, c) => c + 1);
                            sourceKindCounts.AddOrUpdate("bp_scs_light", 1, (_, c) => c + 1);
                        }
                    }
                }
                catch { }
            }
        }
        catch { Interlocked.Increment(ref errors); }
        finally
        {
            int n = Interlocked.Increment(ref scanned);
            if (n % 200 == 0 || n == umaps.Count)
                Console.WriteLine($"  scanned {n}/{umaps.Count} umaps, lights={lights.Count}, emissives={emissives.Count}");
        }
    });

    var list = lights
        .OrderBy(d => d["umap"]?.ToString())
        .ThenBy(d => d["outer"]?.ToString())
        .ThenBy(d => d["name"]?.ToString())
        .ToList();
    string outJson = Path.Combine(exDir, "interior_lights.json");
    File.WriteAllText(outJson, JsonConvert.SerializeObject(list, Formatting.None));

    var emList = emissives
        .OrderBy(d => d["umap"]?.ToString())
        .ThenBy(d => d["outer"]?.ToString())
        .ThenBy(d => d["name"]?.ToString())
        .ThenBy(d => Convert.ToInt32(d["instIdx"] ?? -1))
        .ToList();
    string outEmJson = Path.Combine(exDir, "tideprison_emissives.json");
    File.WriteAllText(outEmJson, JsonConvert.SerializeObject(emList, Formatting.None));

    Console.WriteLine($"DONE extract-lights in {sw.Elapsed.TotalSeconds:F1}s: scanned={scanned}, errors={errors}, total_local_lights={list.Count}, emissives={emList.Count}");
    foreach (var kv in sourceKindCounts.OrderByDescending(k => k.Value))
        Console.WriteLine($"  source_kind {kv.Value,6}  {kv.Key}");
    foreach (var kv in classCounts.OrderByDescending(k => k.Value))
        Console.WriteLine($"  class       {kv.Value,6}  {kv.Key}");
    foreach (var kv in layerCounts.OrderByDescending(k => k.Value).Take(20))
        Console.WriteLine($"  layer       {kv.Value,6}  {kv.Key}");
}
else if (mode == "extract-doors-vehicles")
{
    var sw = Stopwatch.StartNew();
    string exDir = Path.Combine(outRoot, "extracted");
    string assetsDir = Path.Combine(outRoot, "assets");
    string meshDir = Path.Combine(assetsDir, "meshes");
    string texDir = Path.Combine(assetsDir, "textures");
    Directory.CreateDirectory(exDir);
    Directory.CreateDirectory(meshDir);
    Directory.CreateDirectory(texDir);

    static string Hash16DV(string s) => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(s.ToLowerInvariant()))).ToLowerInvariant()[..16];
    static string? NormalizeAssetPathDV(string? p)
    {
        if (string.IsNullOrWhiteSpace(p)) return null;
        p = p.Trim();
        if (p.Equals("None", StringComparison.OrdinalIgnoreCase)) return null;
        if (p.StartsWith("/Game/", StringComparison.OrdinalIgnoreCase)) return "DeltaForce/Content/" + p[6..];
        if (p.StartsWith("Game/", StringComparison.OrdinalIgnoreCase)) return "DeltaForce/Content/" + p[5..];
        if (p.StartsWith("/Engine/", StringComparison.OrdinalIgnoreCase)) return "Engine/Content/" + p[8..];
        return p;
    }
    static string ObjPathToPkgDV(string objPath)
    {
        var p = objPath.Contains('.') ? objPath[..objPath.LastIndexOf('.')] : objPath;
        if (p.StartsWith("/Game/", StringComparison.OrdinalIgnoreCase)) p = "DeltaForce/Content/" + p[6..];
        else if (p.StartsWith("Game/", StringComparison.OrdinalIgnoreCase)) p = "DeltaForce/Content/" + p[5..];
        else if (p.StartsWith("/Engine/", StringComparison.OrdinalIgnoreCase)) p = "Engine/Content/" + p[8..];
        if (!p.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase)) p += ".uasset";
        return p;
    }
    static bool InTpBounds(FVector p)
    {
        if (Math.Abs(p.X) < 100.0 && Math.Abs(p.Y) < 100.0) return false;
        double cx = 0.36 * p.X - 18144.0;
        double cy = -0.36 * p.Y - 18144.0;
        return Math.Abs(cx) <= 20000.0 && Math.Abs(cy) <= 20000.0;
    }

    var propsCache = new ConcurrentDictionary<string, JObject?>(StringComparer.OrdinalIgnoreCase);
    JObject? GetProps(UObject? o)
    {
        if (o == null) return null;
        string path = o.GetPathName();
        bool cacheable = !path.Contains(":PersistentLevel.", StringComparison.OrdinalIgnoreCase);
        if (cacheable && propsCache.TryGetValue(path, out var cached)) return cached;
        JObject? props = null;
        try { props = JObject.Parse(JsonConvert.SerializeObject(o))["Properties"] as JObject; } catch { }
        if (cacheable) propsCache[path] = props;
        return props;
    }

    List<UObject> GetTemplateChain(UObject? instObj, UObject? bpTmplObj)
    {
        var list = new List<UObject>();
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        void Walk(UObject? start)
        {
            UObject? cur = start;
            int guard = 0;
            while (cur != null && guard++ < 16)
            {
                string p = cur.GetPathName();
                if (!seen.Add(p)) break;
                list.Add(cur);
                try { cur = cur.Template?.Load(); } catch { break; }
            }
        }
        Walk(instObj);
        Walk(bpTmplObj);
        return list;
    }

    (string? Mesh, List<string?> OverrideMats, FTransform LocalTr, bool Visible, bool HiddenInGame) ResolveCompProps(UObject? instObj, UObject? bpTmplObj)
    {
        var chain = GetTemplateChain(instObj, bpTmplObj);
        string? mesh = null;
        bool meshDecided = false;
        FVector? loc = null;
        FRotator? rot = null;
        FVector? scl = null;
        bool? visible = null;
        bool? hidden = null;
        var ovSlots = new Dictionary<int, string?>();
        int maxOvLen = 0;

        foreach (var obj in chain)
        {
            var pr = GetProps(obj);
            if (!meshDecided)
            {
                string? foundMesh = null;
                if (obj is UStaticMeshComponent smc)
                {
                    foundMesh = NormalizeAssetPathDV(smc.GetStaticMesh()?.ResolvedObject?.GetPathName());
                }
                if (string.IsNullOrEmpty(foundMesh) && obj.TryGetValue(out FPackageIndex smIdx, "StaticMesh") && smIdx != null && !smIdx.IsNull)
                {
                    foundMesh = NormalizeAssetPathDV(smIdx.ResolvedObject?.GetPathName());
                }
                if (string.IsNullOrEmpty(foundMesh) && pr != null && pr.ContainsKey("StaticMeshPath"))
                {
                    foundMesh = NormalizeAssetPathDV(pr["StaticMeshPath"]?["AssetPathName"]?.ToString());
                }
                if (!string.IsNullOrEmpty(foundMesh))
                {
                    mesh = foundMesh;
                    meshDecided = true;
                }
            }
            if (pr != null)
            {
                if (loc == null && pr["RelativeLocation"] is JObject rlo)
                    loc = new FVector((float)(rlo["X"] ?? 0), (float)(rlo["Y"] ?? 0), (float)(rlo["Z"] ?? 0));
                if (rot == null && pr["RelativeRotation"] is JObject rro)
                    rot = new FRotator((float)(rro["Pitch"] ?? 0), (float)(rro["Yaw"] ?? 0), (float)(rro["Roll"] ?? 0));
                if (scl == null && pr["RelativeScale3D"] is JObject rso)
                    scl = new FVector((float)(rso["X"] ?? 1), (float)(rso["Y"] ?? 1), (float)(rso["Z"] ?? 1));
                if (visible == null && pr["bVisible"] != null && pr["bVisible"]!.Type != JTokenType.Null)
                    visible = (bool)pr["bVisible"]!;
                if (hidden == null && pr["bHiddenInGame"] != null && pr["bHiddenInGame"]!.Type != JTokenType.Null)
                    hidden = (bool)pr["bHiddenInGame"]!;
                if (pr["OverrideMaterials"] is JArray oma && oma.Count > 0)
                {
                    if (oma.Count > maxOvLen) maxOvLen = oma.Count;
                    for (int i = 0; i < oma.Count; i++)
                    {
                        if (!ovSlots.ContainsKey(i) && oma[i] != null && oma[i].Type != JTokenType.Null)
                        {
                            var mp = NormalizeAssetPathDV(oma[i]["ObjectPath"]?.ToString());
                            if (!string.IsNullOrEmpty(mp)) ovSlots[i] = mp;
                        }
                    }
                }
            }
        }

        var ovList = new List<string?>();
        if (ovSlots.Count > 0)
        {
            for (int i = 0; i < maxOvLen; i++)
                ovList.Add(ovSlots.TryGetValue(i, out var m) ? m : null);
        }
        var finalLoc = loc ?? FVector.ZeroVector;
        var finalRot = rot ?? FRotator.ZeroRotator;
        var finalScl = scl ?? FVector.OneVector;
        return (mesh, ovList, new FTransform(finalRot.Quaternion(), finalLoc, finalScl), visible ?? true, hidden ?? false);
    }

    var bpHierarchyCache = new ConcurrentDictionary<string, (bool UseBaseFrame, HashSet<string> DoorLeafNames, Dictionary<string, (UObject? Template, string? ParentName, string ExportType)> Comps)>(StringComparer.OrdinalIgnoreCase);

    (bool UseBaseFrame, HashSet<string> DoorLeafNames, Dictionary<string, (UObject? Template, string? ParentName, string ExportType)> Comps) GetBpHierarchy(string clsPath)
    {
        if (string.IsNullOrWhiteSpace(clsPath))
            return (true, new HashSet<string>(StringComparer.OrdinalIgnoreCase), new Dictionary<string, (UObject?, string?, string)>(StringComparer.OrdinalIgnoreCase));

        return bpHierarchyCache.GetOrAdd(clsPath, key =>
        {
            bool? useBaseFrame = null;
            var doorLeafNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var comps = new Dictionary<string, (UObject? Template, string? ParentName, string ExportType)>(StringComparer.OrdinalIgnoreCase);
            var visited = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            string? cur = key;
            int guard = 0;

            while (!string.IsNullOrEmpty(cur) && visited.Add(cur) && guard++ < 16)
            {
                string bpPkgPath = ObjPathToPkgDV(cur);
                if (!provider.Files.ContainsKey(bpPkgPath)) break;
                Package? bpPkg;
                try { bpPkg = provider.LoadPackage(bpPkgPath) as Package; } catch { break; }
                if (bpPkg == null) break;

                string? nextSuper = null;
                var scsNodesByPath = new Dictionary<string, (string VarName, string? ParentName, UObject? Tmpl, List<string> ChildPaths)>(StringComparer.OrdinalIgnoreCase);

                foreach (var bl in bpPkg.ExportsLazy)
                {
                    UObject bo; try { bo = bl.Value; } catch { continue; }
                    if (bo is UStruct ust && ust.SuperStruct != null && !ust.SuperStruct.IsNull)
                        nextSuper = ust.SuperStruct.ResolvedObject?.GetPathName();

                    if (bo.Name.StartsWith("Default__", StringComparison.OrdinalIgnoreCase))
                    {
                        var cdoProps = GetProps(bo);
                        if (cdoProps != null)
                        {
                            if (useBaseFrame == null)
                            {
                                if (cdoProps["UseBaseFrame"] != null && cdoProps["UseBaseFrame"]!.Type != JTokenType.Null)
                                    useBaseFrame = (bool)cdoProps["UseBaseFrame"]!;
                                else if (cdoProps["bUseBaseFrame"] != null && cdoProps["bUseBaseFrame"]!.Type != JTokenType.Null)
                                    useBaseFrame = (bool)cdoProps["bUseBaseFrame"]!;
                            }
                            if (cdoProps["CachedDoorMeshComponentNames"] is JArray cdn)
                                foreach (var item in cdn)
                                {
                                    var s = item?.ToString();
                                    if (!string.IsNullOrEmpty(s)) doorLeafNames.Add(s);
                                }
                            foreach (var prop in cdoProps.Properties())
                            {
                                if (prop.Value is JObject po && po["ObjectName"]?.ToString() is string oname &&
                                    (oname.Contains("StaticMeshComponent", StringComparison.OrdinalIgnoreCase) || oname.StartsWith("DFMDesStaticMeshComponent", StringComparison.OrdinalIgnoreCase)))
                                {
                                    if (bo.TryGetValue(out FPackageIndex subIdx, prop.Name) && subIdx != null && !subIdx.IsNull)
                                    {
                                        try
                                        {
                                            var subObj = subIdx.Load();
                                            if (subObj != null && !comps.ContainsKey(subObj.Name))
                                                comps[subObj.Name] = (subObj, null, subObj.ExportType);
                                        }
                                        catch { }
                                    }
                                }
                            }
                        }
                    }
                    else if (bo.ExportType == "SCS_Node")
                    {
                        var np = GetProps(bo);
                        string varName = np?["InternalVariableName"]?.ToString() ?? "";
                        if (string.IsNullOrEmpty(varName)) continue;
                        string? parentName = np?["ParentComponentOrVariableName"]?.ToString();
                        if (string.IsNullOrEmpty(parentName) || parentName == "None") parentName = null;
                        UObject? tmpl = null;
                        if (bo.TryGetValue(out FPackageIndex ctIdx, "ComponentTemplate") && ctIdx != null && !ctIdx.IsNull)
                            try { tmpl = ctIdx.Load(); } catch { }
                        var childPaths = new List<string>();
                        if (bo.TryGetValue(out FPackageIndex[] cnArr, "ChildNodes") && cnArr != null)
                        {
                            foreach (var ci in cnArr)
                            {
                                var cp = ci?.ResolvedObject?.GetPathName();
                                if (!string.IsNullOrEmpty(cp)) childPaths.Add(cp);
                            }
                        }
                        scsNodesByPath[bo.GetPathName()] = (varName, parentName, tmpl, childPaths);
                    }
                }

                var scsChildParent = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                foreach (var kv in scsNodesByPath)
                    foreach (var cp in kv.Value.ChildPaths)
                        scsChildParent[cp] = kv.Value.VarName;

                foreach (var kv in scsNodesByPath)
                {
                    var v = kv.Value;
                    string? pName = v.ParentName ?? (scsChildParent.TryGetValue(kv.Key, out var cpName) ? cpName : null);
                    if (!comps.TryGetValue(v.VarName, out var existing))
                        comps[v.VarName] = (v.Tmpl, pName, v.Tmpl?.ExportType ?? "SceneComponent");
                    else
                        comps[v.VarName] = (existing.Template ?? v.Tmpl, existing.ParentName ?? pName, existing.ExportType);
                }

                foreach (var bl in bpPkg.ExportsLazy)
                {
                    UObject bo; try { bo = bl.Value; } catch { continue; }
                    if (bo.ExportType != "InheritableComponentHandler") continue;
                    var ip = GetProps(bo);
                    if (ip?["Records"] is JArray recs)
                    {
                        for (int ri = 0; ri < recs.Count; ri++)
                        {
                            var rec = recs[ri] as JObject;
                            string? varName = rec?["ComponentKey"]?["SCSVariableName"]?.ToString();
                            string? tmplObjPath = rec?["ComponentTemplate"]?["ObjectPath"]?.ToString();
                            if (string.IsNullOrEmpty(varName) || string.IsNullOrEmpty(tmplObjPath)) continue;
                            string tmplName = varName + "_GEN_VARIABLE";
                            UObject? tmplObj = null;
                            foreach (var bl2 in bpPkg.ExportsLazy)
                            {
                                try
                                {
                                    var o2 = bl2.Value;
                                    if (o2.Name.Equals(tmplName, StringComparison.OrdinalIgnoreCase) && !o2.Name.StartsWith("ICH-", StringComparison.OrdinalIgnoreCase))
                                    { tmplObj = o2; break; }
                                }
                                catch { }
                            }
                            if (tmplObj != null)
                            {
                                if (!comps.TryGetValue(varName, out var existing))
                                    comps[varName] = (tmplObj, null, tmplObj.ExportType);
                                else if (existing.Template == null)
                                    comps[varName] = (tmplObj, existing.ParentName, tmplObj.ExportType);
                            }
                        }
                    }
                }

                cur = nextSuper;
            }

            return (useBaseFrame ?? true, doorLeafNames, comps);
        });
    }

    static int TpUmapPriority(string u)
    {
        if (u.Contains("/Maps/Tide/", StringComparison.OrdinalIgnoreCase))
            return 0;
        if (u.Contains("/Maps/Tide_Level21/", StringComparison.OrdinalIgnoreCase))
            return 1;
        return 2;
    }

    var allUmaps = provider.Files.Keys
        .Where(k => k.EndsWith(".umap", StringComparison.OrdinalIgnoreCase) &&
                    (k.Contains("/Maps/Tide/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Maps/Tide_Level", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Maps/BuildMaps_HD/Tide/", StringComparison.OrdinalIgnoreCase)) &&
                    !k.Contains("/QA/", StringComparison.OrdinalIgnoreCase) &&
                    (k.Contains("/InterActors", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Gameplay", StringComparison.OrdinalIgnoreCase)))
        .OrderBy(TpUmapPriority)
        .ThenBy(k => k, StringComparer.OrdinalIgnoreCase)
        .ToList();

    Console.WriteLine($"Scanning {allUmaps.Count} Tide Prison InterActors/Gameplay umaps...");

    var doorCatalogCandidates = new List<(int Priority, string Actor, string ActorType, FTransform RootWt, List<Dictionary<string, object?>> Comps)>();
    var interactorCandidates = new List<(int Priority, Dictionary<string, object?> Entry)>();
    var newMeshSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    var catLock = new object();

    Parallel.ForEach(allUmaps, new ParallelOptions { MaxDegreeOfParallelism = 8 }, u =>
    {
        try
        {
            var pkg = provider.LoadPackage(u) as Package;
            if (pkg == null) return;
            int prio = TpUmapPriority(u);

            var actors = new Dictionary<string, (UObject Obj, string Type, string ClsPath, string RootCompName)>(StringComparer.OrdinalIgnoreCase);
            var compsByActor = new Dictionary<string, Dictionary<string, UObject>>(StringComparer.OrdinalIgnoreCase);

            for (int ei = 0; ei < pkg.ExportsLazy.Length; ei++)
            {
                UObject obj; try { obj = pkg.ExportsLazy[ei].Value; } catch { continue; }
                string et = obj.ExportType ?? "";
                if (et is "World" or "Level" or "Model" or "Polys" or "MetaData" or "LevelBounds" or "NavigationSystemModuleConfig" or "DFMWorldSettings") continue;
                if (!et.EndsWith("Component"))
                {
                    string etl = et.ToLowerInvariant();
                    bool isDoor = etl.Contains("door") || etl.Contains("gate");
                    bool isInteractorMeshActor = isDoor || etl.Contains("glass") || etl.Contains("window") || etl.Contains("breakable") ||
                                                 etl.Contains("containertruck") || etl.Contains("pickuptruck") || etl.Contains("truckvehicle") ||
                                                 etl.Contains("forklift") || etl.Contains("mixertruck") || etl.Contains("aerialworkplatform") ||
                                                 etl.Contains("lasercardreader");
                    if (!isInteractorMeshActor) continue;
                    string clsPath = pkg.ExportMap[ei].ClassIndex.ResolvedObject?.GetPathName() ?? "";
                    string rcName = "";
                    if (obj.TryGetValue(out FPackageIndex rcIdx, "RootComponent") && rcIdx != null && !rcIdx.IsNull)
                        rcName = rcIdx.ResolvedObject?.Name.Text ?? "";
                    actors[obj.Name] = (obj, et, clsPath, rcName);
                }
            }
            if (actors.Count == 0) return;

            foreach (var l in pkg.ExportsLazy)
            {
                UObject obj; try { obj = l.Value; } catch { continue; }
                string outerName = obj.Outer?.Name.Text ?? "";
                if (!actors.ContainsKey(outerName)) continue;
                if (!compsByActor.TryGetValue(outerName, out var dict))
                    compsByActor[outerName] = dict = new Dictionary<string, UObject>(StringComparer.OrdinalIgnoreCase);
                dict[obj.Name] = obj;
            }

            foreach (var kv in actors)
            {
                string actorName = kv.Key;
                var (actorObj, actorType, clsPath, rootCompName) = kv.Value;
                string atl = actorType.ToLowerInvariant();
                bool isDoorActor = (atl.Contains("door") || atl.Contains("gate")) && !atl.Contains("computer");
                var instComps = compsByActor.TryGetValue(actorName, out var ic) ? ic : new Dictionary<string, UObject>(StringComparer.OrdinalIgnoreCase);
                var bpH = GetBpHierarchy(clsPath);

                var allCompNames = new HashSet<string>(bpH.Comps.Keys, StringComparer.OrdinalIgnoreCase);
                foreach (var k in instComps.Keys) allCompNames.Add(k);
                if (string.IsNullOrEmpty(rootCompName))
                    rootCompName = allCompNames.Contains("DefaultSceneRoot") ? "DefaultSceneRoot" : (allCompNames.FirstOrDefault() ?? "");

                var resolved = new Dictionary<string, (string? Mesh, List<string?> OverrideMats, FTransform LocalTr, bool Visible, bool Hidden, string? ParentName, string ExportType)>(StringComparer.OrdinalIgnoreCase);
                foreach (var cname in allCompNames)
                {
                    instComps.TryGetValue(cname, out var instObj);
                    bpH.Comps.TryGetValue(cname, out var bpEntry);
                    var (mesh, ovMats, localTr, vis, hid) = ResolveCompProps(instObj, bpEntry.Template);
                    string? parentName = null;
                    if (instObj != null && instObj.TryGetValue(out FPackageIndex apIdx, "AttachParent") && apIdx != null && !apIdx.IsNull)
                        parentName = apIdx.ResolvedObject?.Name.Text;
                    if (string.IsNullOrEmpty(parentName))
                        parentName = bpEntry.ParentName;
                    string expType = instObj?.ExportType ?? bpEntry.ExportType;
                    resolved[cname] = (mesh, ovMats, localTr, vis, hid, parentName, expType);
                }

                FTransform ComposeRelToRoot(string cname, bool stopAtRoot)
                {
                    FTransform acc = FTransform.Identity;
                    var seenC = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    string? curName = cname;
                    int guard = 0;
                    while (!string.IsNullOrEmpty(curName) && seenC.Add(curName) && guard++ < 16)
                    {
                        if (stopAtRoot && curName.Equals(rootCompName, StringComparison.OrdinalIgnoreCase))
                            break;
                        if (!resolved.TryGetValue(curName, out var info)) break;
                        acc = acc * info.LocalTr;
                        curName = info.ParentName;
                    }
                    return acc;
                }

                FTransform ComposeExternalChain(UObject? startComp)
                {
                    var chain = new List<FTransform>();
                    var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    UObject? cur = startComp;
                    int guard = 0;
                    while (cur != null && guard++ < 24)
                    {
                        var path = cur.GetPathName();
                        if (!seen.Add(path)) break;
                        UObject? tmpl = null;
                        if (string.Equals(cur.Outer?.Name.Text, actorName, StringComparison.OrdinalIgnoreCase) &&
                            bpH.Comps.TryGetValue(cur.Name, out var bpE))
                            tmpl = bpE.Template;
                        var (_, _, localTr, _, _) = ResolveCompProps(cur, tmpl);
                        chain.Add(localTr);

                        UObject? next = null;
                        if (cur.TryGetValue(out FPackageIndex ap, "AttachParent") && ap != null && !ap.IsNull)
                        {
                            try { next = ap.Load(); } catch { }
                        }
                        if (next == null)
                        {
                            try
                            {
                                var outerObj = cur.Outer?.Load();
                                if (outerObj != null)
                                {
                                    if (outerObj.TryGetValue(out FPackageIndex rootIdx, "RootComponent") && rootIdx != null && !rootIdx.IsNull)
                                    {
                                        var rootComp = rootIdx.Load();
                                        if (rootComp != null && !string.Equals(rootComp.GetPathName(), path, StringComparison.OrdinalIgnoreCase))
                                            next = rootComp;
                                    }
                                    if (next == null && outerObj.TryGetValue(out FPackageIndex parentCompIdx, "ParentComponent") && parentCompIdx != null && !parentCompIdx.IsNull)
                                        next = parentCompIdx.Load();
                                }
                            }
                            catch { }
                        }
                        cur = next;
                    }
                    FTransform world = FTransform.Identity;
                    for (int i = chain.Count - 1; i >= 0; i--)
                        world = chain[i] * world;
                    return world;
                }

                FTransform rootWt;
                if (!string.IsNullOrEmpty(rootCompName) && instComps.TryGetValue(rootCompName, out var rootInstObj))
                {
                    rootWt = ComposeExternalChain(rootInstObj);
                }
                else
                {
                    rootWt = !string.IsNullOrEmpty(rootCompName) ? ComposeRelToRoot(rootCompName, false) : FTransform.Identity;
                    if (actorObj.TryGetValue(out FPackageIndex pCompIdx, "ParentComponent") && pCompIdx != null && !pCompIdx.IsNull)
                    {
                        try
                        {
                            var pComp = pCompIdx.Load();
                            if (pComp != null) rootWt = rootWt * ComposeExternalChain(pComp);
                        }
                        catch { }
                    }
                }
                if (!InTpBounds(rootWt.Translation)) continue;

                var doorCompsOut = new List<Dictionary<string, object?>>();

                foreach (var cname in allCompNames.OrderBy(x => x, StringComparer.OrdinalIgnoreCase))
                {
                    var info = resolved[cname];
                    if (!info.ExportType.Contains("StaticMeshComponent", StringComparison.OrdinalIgnoreCase)) continue;
                    if (string.IsNullOrEmpty(info.Mesh)) continue;
                    if (!info.Visible || info.Hidden) continue;
                    var relTr = ComposeRelToRoot(cname, true);
                    var worldTr = relTr * rootWt;
                    var ws = worldTr.Scale3D;
                    if (Math.Abs(ws.X) < 1e-4 || Math.Abs(ws.Y) < 1e-4 || Math.Abs(ws.Z) < 1e-4) continue;
                    if (!InTpBounds(worldTr.Translation)) continue;

                    if (isDoorActor && !bpH.UseBaseFrame && cname.Equals("SM_GEN_Building_door_05_Frame", StringComparison.OrdinalIgnoreCase))
                        continue;

                    var wr = worldTr.Rotator();
                    var rr = relTr.Rotator();
                    var rs = relTr.Scale3D;

                    lock (catLock)
                    {
                        interactorCandidates.Add((prio, new Dictionary<string, object?>
                        {
                            ["umap"] = u,
                            ["actor"] = actorName,
                            ["actorType"] = actorType,
                            ["comp"] = cname,
                            ["mesh"] = info.Mesh,
                            ["overrideMats"] = info.OverrideMats.Count > 0 ? info.OverrideMats : null,
                            ["pos"] = new[] { worldTr.Translation.X, worldTr.Translation.Y, worldTr.Translation.Z },
                            ["rot"] = new[] { wr.Pitch, wr.Yaw, wr.Roll },
                            ["scale"] = new[] { ws.X, ws.Y, ws.Z },
                        }));
                    }
                    newMeshSet.TryAdd(info.Mesh, 0);

                    if (isDoorActor)
                    {
                        string cl = cname.ToLowerInvariant();
                        string ml = info.Mesh.ToLowerInvariant();
                        if (cl.Contains("lock") || ml.Contains("electronics_lock")) continue;

                        bool isFrame = cl.Contains("frame") || ml.Contains("frame") ||
                                       cl.Contains("electronic_gate_11_00") || cl.Contains("electronic_gate_11_l") || cl.Contains("electronic_gate_11_r") ||
                                       cl.Contains("fencing") || ml.Contains("fencing");
                        bool isLeaf = !isFrame && (
                            bpH.DoorLeafNames.Contains(cname) ||
                            cl == "door" || cl == "door1" || cl == "door2" ||
                            cl.Contains("door") || cl.Contains("gate") ||
                            (info.ParentName != null && info.ParentName.Contains("DoorProxy", StringComparison.OrdinalIgnoreCase)) ||
                            cl.Contains("staticmeshcomponent"));
                        if (!isFrame && !isLeaf) continue;

                        doorCompsOut.Add(new Dictionary<string, object?>
                        {
                            ["comp"] = cname,
                            ["role"] = isFrame ? "frame" : "leaf",
                            ["mesh"] = info.Mesh,
                            ["overrideMats"] = info.OverrideMats,
                            ["rel_pos"] = new[] { relTr.Translation.X, relTr.Translation.Y, relTr.Translation.Z },
                            ["rel_rot"] = new[] { rr.Pitch, rr.Yaw, rr.Roll },
                            ["rel_scale"] = new[] { rs.X, rs.Y, rs.Z },
                            ["world_pos"] = new[] { worldTr.Translation.X, worldTr.Translation.Y, worldTr.Translation.Z },
                            ["world_rot"] = new[] { wr.Pitch, wr.Yaw, wr.Roll },
                            ["world_scale"] = new[] { ws.X, ws.Y, ws.Z },
                        });
                    }
                }

                if (isDoorActor && doorCompsOut.Count > 0)
                {
                    lock (catLock)
                        doorCatalogCandidates.Add((prio, actorName, actorType, rootWt, doorCompsOut));
                }
            }
        }
        catch { }
    });

    var doorCatalogOut = new List<object>();
    var seenDoorPos = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    foreach (var dc in doorCatalogCandidates.OrderBy(x => x.Priority).ThenBy(x => x.Actor, StringComparer.OrdinalIgnoreCase))
    {
        var rp = dc.RootWt.Translation;
        string sk = $"{Math.Round(rp.X / 5.0)},{Math.Round(rp.Y / 5.0)},{Math.Round(rp.Z / 5.0)}";
        if (!seenDoorPos.Add(sk)) continue;
        var rr = dc.RootWt.Rotator();
        var rs = dc.RootWt.Scale3D;
        doorCatalogOut.Add(new Dictionary<string, object?>
        {
            ["actor"] = dc.Actor,
            ["actorType"] = dc.ActorType,
            ["root_pos"] = new[] { rp.X, rp.Y, rp.Z },
            ["root_rot"] = new[] { rr.Pitch, rr.Yaw, rr.Roll },
            ["root_scale"] = new[] { rs.X, rs.Y, rs.Z },
            ["components"] = dc.Comps,
        });
    }
    File.WriteAllText(Path.Combine(exDir, "door_bp_catalog.json"), JsonConvert.SerializeObject(doorCatalogOut, Formatting.Indented));

    var interactorOut = new List<object>();
    var seenIaPos = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    foreach (var ic in interactorCandidates.OrderBy(x => x.Priority).ThenBy(x => x.Entry["actor"]?.ToString(), StringComparer.OrdinalIgnoreCase))
    {
        var pos = (float[])ic.Entry["pos"]!;
        string sk = $"{ic.Entry["mesh"]}|{Math.Round(pos[0])}|{Math.Round(pos[1])}|{Math.Round(pos[2])}";
        if (!seenIaPos.Add(sk)) continue;
        interactorOut.Add(ic.Entry);
    }
    File.WriteAllText(Path.Combine(exDir, "interactor_meshes.json"), JsonConvert.SerializeObject(interactorOut));

    var allMatSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    foreach (var ic in interactorCandidates)
    {
        if (ic.Entry["overrideMats"] is List<string?> oma)
            foreach (var m in oma) if (!string.IsNullOrEmpty(m)) allMatSet.TryAdd(m, 0);
    }

    var existingMeshIdx = JsonConvert.DeserializeObject<Dictionary<string, JObject>>(File.ReadAllText(Path.Combine(assetsDir, "mesh_index.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    var meshIdxConc = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    foreach (var kv in existingMeshIdx) meshIdxConc[kv.Key] = kv.Value;

    var existingMatMeta = JsonConvert.DeserializeObject<Dictionary<string, JObject>>(File.ReadAllText(Path.Combine(assetsDir, "materials_meta.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    var matMetaConc = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    foreach (var kv in existingMatMeta) matMetaConc[kv.Key] = kv.Value;

    var toExport = newMeshSet.Keys.Where(m => !meshIdxConc.ContainsKey(m)).OrderBy(x => x).ToList();
    var exportOpts = new ExportOptions(meshFormat: EMeshFormat.Gltf2, meshQuality: EMeshQuality.Highest, exportMaterials: false, socketFormat: ESocketFormat.None, includeDisabledMeshSections: true);
    int mOk = 0, mErr = 0;
    Parallel.ForEach(toExport, new ParallelOptions { MaxDegreeOfParallelism = 8 }, mpath =>
    {
        string h = Hash16DV(mpath);
        string mdir = Path.Combine(meshDir, h);
        Directory.CreateDirectory(mdir);
        try
        {
            string pkgPath = ObjPathToPkgDV(mpath);
            if (!provider.Files.ContainsKey(pkgPath)) { Interlocked.Increment(ref mErr); return; }
            var pkg = provider.LoadPackage(pkgPath);
            var sm = pkg.GetExports().OfType<UStaticMesh>().FirstOrDefault();
            if (sm == null) { Interlocked.Increment(ref mErr); return; }
            string glbOut = Path.Combine(mdir, h + ".glb");
            if (!File.Exists(glbOut))
            {
                using var dto = new StaticMeshDto(sm, exportOpts);
                foreach (var f in new GltfMeshFormat().BuildStaticMesh(sm.Name, sm.GetPathName(), exportOpts, dto))
                    if (f.Extension.Equals("glb", StringComparison.OrdinalIgnoreCase)) { File.WriteAllBytes(glbOut, f.Data); break; }
            }
            var matSlots = new List<object>();
            if (sm.StaticMaterials != null)
            {
                for (int si = 0; si < sm.StaticMaterials.Length; si++)
                {
                    var s = sm.StaticMaterials[si];
                    var mp2 = NormalizeAssetPathDV(s.MaterialInterface?.ResolvedObject?.GetPathName());
                    if (!string.IsNullOrEmpty(mp2)) allMatSet.TryAdd(mp2, 0);
                    matSlots.Add(new { slot = si, name = s.MaterialSlotName?.Text ?? $"slot_{si}", material = mp2 });
                }
            }
            object? physMeta = null;
            if (sm.BodySetup != null && !sm.BodySetup.IsNull)
            {
                try
                {
                    var bs = sm.BodySetup.Load<UBodySetup>();
                    if (bs != null)
                    {
                        var boxes = new List<object>(); var spheres = new List<object>(); var sphyls = new List<object>(); var convexes = new List<object>();
                        var ag = bs.AggGeom;
                        if (ag?.BoxElems != null) foreach (var b in ag.BoxElems) boxes.Add(new { center = new[] { b.Center.X, b.Center.Y, b.Center.Z }, rotation = new[] { b.Rotation.Pitch, b.Rotation.Yaw, b.Rotation.Roll }, x = b.X, y = b.Y, z = b.Z });
                        if (ag?.SphereElems != null) foreach (var sp in ag.SphereElems) spheres.Add(new { center = new[] { sp.Center.X, sp.Center.Y, sp.Center.Z }, radius = sp.Radius });
                        if (ag?.SphylElems != null) foreach (var sp in ag.SphylElems) sphyls.Add(new { center = new[] { sp.Center.X, sp.Center.Y, sp.Center.Z }, rotation = new[] { sp.Rotation.Pitch, sp.Rotation.Yaw, sp.Rotation.Roll }, radius = sp.Radius, length = sp.Length });
                        if (ag?.ConvexElems != null) foreach (var cv in ag.ConvexElems) if (cv.VertexData != null && cv.VertexData.Length >= 4) convexes.Add(new { verts = cv.VertexData.Select(v => new[] { v.X, v.Y, v.Z }).ToList() });
                        string tf = bs.TryGetValue(out FName tfName, "CollisionTraceFlag") ? tfName.Text : "UNSET_DEFAULT";
                        physMeta = new { traceFlag = tf, hasPhysxObj = false, boxes, spheres, sphyls, convexes };
                    }
                }
                catch { }
            }
            var rd = sm.RenderData;
            int lod0Tris = (rd?.LODs != null && rd.LODs.Length > 0 && rd.LODs[0].IndexBuffer != null) ? rd.LODs[0].IndexBuffer.Length / 3 : 0;
            File.WriteAllText(Path.Combine(mdir, "meta.json"), JsonConvert.SerializeObject(new { hash = h, meshPath = mpath, pkgPath, name = sm.Name, hasGlb = File.Exists(glbOut), lod0Tris, materials = matSlots, physics = physMeta }, Formatting.Indented));
            meshIdxConc[mpath] = new { hash = h, name = sm.Name, hasGlb = File.Exists(glbOut), lod0Tris, slots = matSlots.Count };
            Interlocked.Increment(ref mOk);
        }
        catch { Interlocked.Increment(ref mErr); }
    });
    if (mOk > 0) File.WriteAllText(Path.Combine(assetsDir, "mesh_index.json"), JsonConvert.SerializeObject(meshIdxConc, Formatting.Indented));

    foreach (var mpath in newMeshSet.Keys)
    {
        string mh = Hash16DV(mpath);
        string metaPath = Path.Combine(meshDir, mh, "meta.json");
        if (File.Exists(metaPath))
        {
            try
            {
                var mj = JObject.Parse(File.ReadAllText(metaPath));
                if (mj["materials"] is JArray ma)
                    foreach (var s in ma)
                    {
                        var mp2 = NormalizeAssetPathDV(s["material"]?.ToString());
                        if (!string.IsNullOrEmpty(mp2)) allMatSet.TryAdd(mp2, 0);
                    }
            }
            catch { }
        }
    }

    var missingMatList = allMatSet.Keys.Where(m => !matMetaConc.ContainsKey(m)).OrderBy(x => x).ToList();
    var newTexSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    int recOk = 0;
    Parallel.ForEach(missingMatList, new ParallelOptions { MaxDegreeOfParallelism = 8 }, mpath =>
    {
        try
        {
            UObject? matObj = null;
            string pkgPath = ObjPathToPkgDV(mpath);
            if (provider.Files.ContainsKey(pkgPath))
            {
                var pkg = provider.LoadPackage(pkgPath) as Package;
                if (pkg != null)
                    foreach (var l in pkg.ExportsLazy)
                    {
                        UObject ex; try { ex = l.Value; } catch { continue; }
                        if (ex is UMaterialInterface || ex.ExportType.Contains("Material", StringComparison.OrdinalIgnoreCase)) { matObj = ex; break; }
                    }
            }
            if (matObj == null) return;
            var scalars = new Dictionary<string, float>(StringComparer.OrdinalIgnoreCase);
            var vectors = new Dictionary<string, JObject>(StringComparer.OrdinalIgnoreCase);
            var switches = new Dictionary<string, bool>(StringComparer.OrdinalIgnoreCase);
            var textures = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            var parentChain = new List<string>();
            string blendMode = "BLEND_Opaque"; bool twoSided = false; float opacityClip = 0.333f;
            UObject? cur = matObj;
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            while (cur != null && seen.Add(cur.GetPathName()))
            {
                parentChain.Add(cur.Name);
                var j = JObject.Parse(JsonConvert.SerializeObject(cur));
                var props = j["Properties"] as JObject;
                if (props != null)
                {
                    if (blendMode == "BLEND_Opaque") { var bm = props["BlendMode"]?.ToString() ?? props["BasePropertyOverrides"]?["BlendMode"]?.ToString(); if (!string.IsNullOrEmpty(bm)) blendMode = bm; }
                    if (!twoSided && ((bool?)props["TwoSided"] == true || (bool?)props["BasePropertyOverrides"]?["TwoSided"] == true)) twoSided = true;
                    if (props["OpacityMaskClipValue"] != null) opacityClip = (float)props["OpacityMaskClipValue"]!;
                    if (props["ScalarParameterValues"] is JArray spv)
                        foreach (var e in spv) { string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? ""; if (!string.IsNullOrEmpty(pn) && !scalars.ContainsKey(pn) && e["ParameterValue"] is JValue jv && jv.Value != null) scalars[pn] = Convert.ToSingle(jv.Value); }
                    if (props["VectorParameterValues"] is JArray vpv)
                        foreach (var e in vpv) { string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? ""; if (!string.IsNullOrEmpty(pn) && !vectors.ContainsKey(pn) && e["ParameterValue"] is JObject vo) vectors[pn] = vo; }
                    if ((props["StaticParameters"] as JObject)?["StaticSwitchParameters"] is JArray ssw)
                        foreach (var e in ssw) { string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? ""; if (!string.IsNullOrEmpty(pn) && !switches.ContainsKey(pn) && e["Value"] is JValue bv && bv.Value != null) switches[pn] = Convert.ToBoolean(bv.Value); }
                    if (props["TextureParameterValues"] is JArray tpv)
                        foreach (var e in tpv) { string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? ""; string tp = NormalizeAssetPathDV((string?)(e["ParameterValue"] as JObject)?["ObjectPath"]) ?? ""; if (!string.IsNullOrEmpty(pn) && !string.IsNullOrEmpty(tp) && !textures.ContainsKey(pn)) { textures[pn] = tp; newTexSet.TryAdd(tp, 0); } }
                }
                UObject? nextParent = null;
                if (cur is UMaterialInstance mi) { try { nextParent = mi.Parent?.Load(); } catch { } }
                else if (cur.TryGetValue(out FPackageIndex pIdx, "Parent") && pIdx != null && !pIdx.IsNull) { try { nextParent = pIdx.Load(); } catch { } }
                cur = nextParent;
            }
            matMetaConc[mpath] = new { hash = Hash16DV(mpath), name = matObj.Name, blendMode, twoSided, opacityClip, parentChain, scalars, vectors, switches, textures };
            Interlocked.Increment(ref recOk);
        }
        catch { }
    });
    if (recOk > 0) File.WriteAllText(Path.Combine(assetsDir, "materials_meta.json"), JsonConvert.SerializeObject(matMetaConc, Formatting.Indented));

    var existingTexIdx = JsonConvert.DeserializeObject<Dictionary<string, string>>(File.ReadAllText(Path.Combine(assetsDir, "texture_index.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    var existingTexMeta = JsonConvert.DeserializeObject<Dictionary<string, JObject>>(File.ReadAllText(Path.Combine(assetsDir, "texture_meta.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    var texIdxConc = new ConcurrentDictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    var texMetaConc = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    foreach (var kv in existingTexIdx) texIdxConc[kv.Key] = kv.Value;
    foreach (var kv in existingTexMeta) texMetaConc[kv.Key] = kv.Value;
    var toDecodeTex = newTexSet.Keys.Where(t => !texMetaConc.ContainsKey(t)).OrderBy(x => x).ToList();
    int ntOk = 0;
    Parallel.ForEach(toDecodeTex, new ParallelOptions { MaxDegreeOfParallelism = 8 }, tpath =>
    {
        string th = Hash16DV(tpath);
        string pngPath = Path.Combine(texDir, th + ".png");
        try
        {
            string pkgPath = ObjPathToPkgDV(tpath);
            if (!provider.Files.ContainsKey(pkgPath)) return;
            var tex = provider.LoadPackage(pkgPath).GetExports().OfType<UTexture2D>().FirstOrDefault();
            if (tex == null) return;
            if (!File.Exists(pngPath)) DecodeTextureToPng(tex, pngPath);
            if (File.Exists(pngPath))
            {
                texIdxConc[tpath] = th + ".png";
                texMetaConc[tpath] = new { file = th + ".png", srgb = tex.SRGB, format = tex.Format.ToString(), width = tex.PlatformData?.SizeX ?? 0, height = tex.PlatformData?.SizeY ?? 0 };
                Interlocked.Increment(ref ntOk);
            }
        }
        catch { }
    });
    if (ntOk > 0)
    {
        File.WriteAllText(Path.Combine(assetsDir, "texture_index.json"), JsonConvert.SerializeObject(texIdxConc, Formatting.Indented));
        File.WriteAllText(Path.Combine(assetsDir, "texture_meta.json"), JsonConvert.SerializeObject(texMetaConc, Formatting.Indented));
    }

    Console.WriteLine($"DONE extract-doors-vehicles (TP) in {sw.Elapsed.TotalSeconds:F1}s | doorBPs={doorCatalogOut.Count} | interactor_meshes={interactorOut.Count} | newMeshes={mOk}/{toExport.Count} (err={mErr}) | newMats={recOk}/{missingMatList.Count} | newTex={ntOk}/{toDecodeTex.Count}");
}

public class TideFoliageProbe : UObject
{
    public long BaseEnd;
    public byte[]? Tail;
    public override void Deserialize(CUE4Parse.UE4.Assets.Readers.FAssetArchive ar, long validPos)
    {
        base.Deserialize(ar, validPos);
        BaseEnd = ar.Position;
        if (validPos > ar.Position)
            Tail = ar.ReadBytes((int)(validPos - ar.Position));
    }
}
