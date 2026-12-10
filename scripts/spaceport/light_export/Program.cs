using System.Collections.Concurrent;
using System.Numerics;
using System.Text.Json;
using CUE4Parse.Compression;
using CUE4Parse.Encryption.Aes;
using CUE4Parse.FileProvider;
using CUE4Parse.UE4.Assets.Exports;
using CUE4Parse.UE4.Assets.Exports.Component;
using CUE4Parse.UE4.Assets.Objects;
using CUE4Parse.UE4.Objects.Core.Math;
using CUE4Parse.UE4.Objects.UObject;
using CUE4Parse.UE4.Versions;
using Serilog;

Log.Logger = new LoggerConfiguration().MinimumLevel.Error().WriteTo.Console().CreateLogger();

var extractRoot = @"F:\dfcs\df-extract-20261105";
var dfGameDir = @"F:\SteamLibrary\steamapps\common\Delta Force\Game";
var outJson = @"F:\dfcs\df-spaceport-single-20261201\light_export\spaceport_lights.json";
var outEmissivesJson = @"F:\dfcs\df-spaceport-single-20261201\light_export\spaceport_emissives.json";

const double OX = -240984.0, OY = -164808.0, OZ = 8052.84, SCALE = 0.36;

OodleHelper.Initialize(Path.Combine(extractRoot, "tools", "oodle-data-shared.dll"));

var keys = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
void LoadKeyJson(string path) {
    if (!File.Exists(path)) return;
    var doc = JsonDocument.Parse(File.ReadAllText(path));
    if (doc.RootElement.ValueKind == JsonValueKind.Object) {
        if (doc.RootElement.TryGetProperty("MainKey", out var mk) && mk.ValueKind == JsonValueKind.String)
            keys["00000000000000000000000000000000"] = mk.GetString()!;
        if (doc.RootElement.TryGetProperty("Keys", out var arr) && arr.ValueKind == JsonValueKind.Array)
            foreach (var x in arr.EnumerateArray())
                keys[x.GetProperty("guid").GetString()!.Replace("-", "").ToUpperInvariant()] = x.GetProperty("key").GetString()!;
    }
}
LoadKeyJson(Path.Combine(extractRoot, "community-aes-keys.json"));
LoadKeyJson(Path.Combine(extractRoot, "verified-keys.json"));

using var provider = new StreamedFileProvider("DeltaForce", new VersionContainer(EGame.GAME_DeltaForce), StringComparer.OrdinalIgnoreCase);
provider.Initialize();
foreach (var pak in Directory.GetFiles(dfGameDir, "*.pak", SearchOption.AllDirectories))
    try { provider.RegisterVfs(pak); } catch { }
foreach (var r in provider.UnloadedVfs.ToArray()) {
    var g = r.EncryptionKeyGuid.ToString().Replace("-", "").ToUpperInvariant();
    if (keys.TryGetValue(g, out var key))
        try { provider.SubmitKey(r.EncryptionKeyGuid, new FAesKey(key)); } catch { }
}
Console.WriteLine($"Mounted {provider.Files.Count:N0} files.");

// Find all SpaceCenter umaps (skipping pure physics/HLOD/AI/Loot/QA/Collision proxies)
var skipTokens = new[] { "PhysicsProxy", "/HLOD/", "/AIConfig/", "/Loot/", "/InnerLoot/", "/QA/", "ForbiddenVolume", "_Level21", "_Level22", "_Level31", "_Level51", "_Level61", "_Level62", "_Level63", "_Level64", "_Level2/" };
var umaps = provider.Files.Keys
    .Where(k => k.EndsWith(".umap", StringComparison.OrdinalIgnoreCase) &&
                k.Contains("SpaceCenter", StringComparison.OrdinalIgnoreCase) &&
                !skipTokens.Any(t => k.Contains(t, StringComparison.OrdinalIgnoreCase)))
    .Distinct(StringComparer.OrdinalIgnoreCase)
    .OrderBy(k => k)
    .ToList();

Console.WriteLine($"Scanning {umaps.Count} SpaceCenter .umap packages for lights + emissives...");

static bool TryGetVec3(UObject obj, string prop, out FVector v) {
    v = FVector.ZeroVector;
    if (obj.TryGetValue(out FVector fv, prop)) {
        v = fv;
        return true;
    }
    return false;
}

static bool TryGetRot(UObject obj, string prop, out FRotator r) {
    r = FRotator.ZeroRotator;
    if (obj.TryGetValue(out FRotator fr, prop)) {
        r = fr;
        return true;
    }
    return false;
}

static FTransform GetLocalTransform(UObject obj) {
    FVector loc = FVector.ZeroVector;
    FRotator rot = FRotator.ZeroRotator;
    FVector scl = FVector.OneVector;
    if (obj is USceneComponent sc) {
        loc = sc.RelativeLocation;
        rot = sc.RelativeRotation;
        scl = sc.RelativeScale3D;
    } else {
        TryGetVec3(obj, "RelativeLocation", out loc);
        TryGetRot(obj, "RelativeRotation", out rot);
        if (TryGetVec3(obj, "RelativeScale3D", out var sv)) scl = sv;
    }
    if (scl.X == 0 && scl.Y == 0 && scl.Z == 0) scl = FVector.OneVector;
    return new FTransform(rot.Quaternion(), loc, scl);
}

static FTransform ComposeAttachChain(UObject comp) {
    var chain = new List<FTransform>();
    var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    UObject? cur = comp;
    int guard = 0;
    while (cur != null && guard++ < 16) {
        if (!seen.Add(cur.GetPathName())) break;
        chain.Add(GetLocalTransform(cur));
        if (cur.TryGetValue(out FPackageIndex parentIdx, "AttachParent") && parentIdx != null && !parentIdx.IsNull) {
            try { cur = parentIdx.Load(); } catch { cur = null; }
        } else {
            cur = null;
        }
    }
    FTransform world = FTransform.Identity;
    for (int i = chain.Count - 1; i >= 0; i--)
        world = chain[i] * world;
    return world;
}

static FTransform ResolveWorldTransform(UObject comp, bool isGlobal) {
    var wt = ComposeAttachChain(comp);
    var pos = wt.Translation;
    if (!isGlobal && Math.Abs(pos.X) < 1.0 && Math.Abs(pos.Y) < 1.0 && Math.Abs(pos.Z) < 1.0) {
        try {
            var outerObj = comp.Outer?.Load();
            if (outerObj != null && outerObj.TryGetValue(out FPackageIndex rcIdx, "RootComponent") && rcIdx != null && !rcIdx.IsNull) {
                var rc = rcIdx.Load();
                if (rc != null && !string.Equals(rc.GetPathName(), comp.GetPathName(), StringComparison.OrdinalIgnoreCase)) {
                    var rwt = ComposeAttachChain(rc);
                    wt = wt * rwt;
                }
            }
        } catch { }
    }
    return wt;
}

static bool TryGetPropChain<T>(List<UObject> chain, string name, out T val) {
    foreach (var obj in chain) {
        if (obj.TryGetValue(out val, name)) return true;
    }
    val = default!;
    return false;
}

static List<UObject> BuildPropertyChain(UObject comp) {
    var chain = new List<UObject> { comp };
    var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { comp.GetPathName() };
    try {
        // Check Template / Archetype / Outer CDO inheritance
        if (comp.Template != null) {
            var tmpl = comp.Template.Load();
            if (tmpl != null && seen.Add(tmpl.GetPathName())) chain.Add(tmpl);
        }
    } catch { }
    try {
        var outerObj = comp.Outer?.Load();
        if (outerObj != null) {
            // Walk Outer's Class -> SuperStruct CDO + SCS matching component name
            UObject? clsObj = outerObj.Class?.Load();
            int guard = 0;
            while (clsObj != null && guard++ < 10) {
                if (clsObj.TryGetValue(out FPackageIndex scsIdx, "SimpleConstructionScript") && scsIdx != null && !scsIdx.IsNull) {
                    var scs = scsIdx.Load();
                    if (scs != null && scs.TryGetValue(out FPackageIndex[] nodes, "AllNodes")) {
                        foreach (var nIdx in nodes) {
                            var node = nIdx?.Load();
                            if (node == null) continue;
                            if (node.TryGetValue(out FPackageIndex ctIdx, "ComponentTemplate") && ctIdx != null && !ctIdx.IsNull) {
                                var ct = ctIdx.Load();
                                if (ct != null && (ct.Name.StartsWith(comp.Name, StringComparison.OrdinalIgnoreCase) ||
                                    string.Equals(ct.ExportType, comp.ExportType, StringComparison.OrdinalIgnoreCase))) {
                                    if (seen.Add(ct.GetPathName())) chain.Add(ct);
                                }
                            }
                        }
                    }
                }
                if (clsObj is UStruct us && us.SuperStruct != null && !us.SuperStruct.IsNull) {
                    clsObj = us.SuperStruct.Load();
                } else if (clsObj.TryGetValue(out FPackageIndex supIdx, "SuperStruct") && supIdx != null && !supIdx.IsNull) {
                    clsObj = supIdx.Load();
                } else {
                    clsObj = null;
                }
            }
        }
    } catch { }
    return chain;
}

var matColorCache = new ConcurrentDictionary<string, int[]>(StringComparer.OrdinalIgnoreCase);

int[] ResolveEmissiveRgb(UObject comp) {
    int[] fallback = new[] { 255, 244, 224 };
    var matList = new List<UObject>();
    try {
        if (comp.TryGetValue(out FPackageIndex[] ovMats, "OverrideMaterials")) {
            foreach (var m in ovMats) {
                if (m != null && !m.IsNull) {
                    var mo = m.Load();
                    if (mo != null) matList.Add(mo);
                }
            }
        }
        if (matList.Count == 0 && comp.TryGetValue(out FPackageIndex smIdx, "StaticMesh") && smIdx != null && !smIdx.IsNull) {
            var sm = smIdx.Load();
            if (sm != null && sm.TryGetValue(out FStructFallback[] smMats, "StaticMaterials")) {
                foreach (var entry in smMats) {
                    if (entry.TryGetValue(out FPackageIndex miIdx, "MaterialInterface") && miIdx != null && !miIdx.IsNull) {
                        var mo = miIdx.Load();
                        if (mo != null) matList.Add(mo);
                    }
                }
            }
        }
    } catch { }

    foreach (var mat in matList) {
        var key = mat.GetPathName();
        if (matColorCache.TryGetValue(key, out var cached)) return cached;

        int[]? found = null;
        try {
            UObject? curMat = mat;
            int guard = 0;
            while (curMat != null && guard++ < 8 && found == null) {
                if (curMat.TryGetValue(out FStructFallback[] vecParams, "VectorParameterValues")) {
                    foreach (var vp in vecParams) {
                        string pname = "";
                        if (vp.TryGetValue(out FStructFallback pinfo, "ParameterInfo") && pinfo.TryGetValue(out FName fn, "Name"))
                            pname = fn.Text;
                        else if (vp.TryGetValue(out FName fn2, "ParameterName"))
                            pname = fn2.Text;

                        if (pname.Contains("Emissive", StringComparison.OrdinalIgnoreCase) ||
                            pname.Contains("SelfIllum", StringComparison.OrdinalIgnoreCase)) {
                            if (vp.TryGetValue(out FLinearColor lc, "ParameterValue") && (lc.R > 0.001f || lc.G > 0.001f || lc.B > 0.001f)) {
                                float mx = Math.Max(lc.R, Math.Max(lc.G, lc.B));
                                float nr = mx > 1.0f ? lc.R / mx : lc.R;
                                float ng = mx > 1.0f ? lc.G / mx : lc.G;
                                float nb = mx > 1.0f ? lc.B / mx : lc.B;
                                int sr = Math.Clamp((int)Math.Round(Math.Pow(Math.Clamp(nr, 0f, 1f), 1.0 / 2.2) * 255.0), 0, 255);
                                int sg = Math.Clamp((int)Math.Round(Math.Pow(Math.Clamp(ng, 0f, 1f), 1.0 / 2.2) * 255.0), 0, 255);
                                int sb = Math.Clamp((int)Math.Round(Math.Pow(Math.Clamp(nb, 0f, 1f), 1.0 / 2.2) * 255.0), 0, 255);
                                if (sr >= 248 && sg >= 248 && sb >= 248)
                                    found = fallback;
                                else
                                    found = new[] { sr, sg, sb };
                                break;
                            }
                        }
                    }
                }
                if (found == null && curMat.TryGetValue(out FPackageIndex parIdx, "Parent") && parIdx != null && !parIdx.IsNull)
                    curMat = parIdx.Load();
                else
                    curMat = null;
            }
        } catch { }

        var res = found ?? fallback;
        matColorCache.TryAdd(key, res);
        if (found != null) return res;
    }
    return fallback;
}

static (double[] cs2Pos, double[] cs2Ang) ToCs2(FVector wPos, FRotator wRot) {
    double cx = Math.Round(SCALE * wPos.X + OX, 3);
    double cy = Math.Round(-SCALE * wPos.Y + OY, 3);
    double cz = Math.Round(SCALE * wPos.Z + OZ, 3);
    double cp = Math.Round((-wRot.Pitch % 360.0 + 360.0) % 360.0, 3);
    double cyaw = Math.Round((-wRot.Yaw % 360.0 + 360.0) % 360.0, 3);
    double croll = Math.Round((wRot.Roll % 360.0 + 360.0) % 360.0, 3);
    return (new[] { cx, cy, cz }, new[] { cp, cyaw, croll });
}

var results = new ConcurrentBag<Dictionary<string, object?>>();
var emissiveResults = new ConcurrentBag<Dictionary<string, object?>>();
var classCounts = new ConcurrentDictionary<string, int>();
var sourceKindCounts = new ConcurrentDictionary<string, int>();
int scanned = 0, errors = 0;

Parallel.ForEach(umaps, new ParallelOptions { MaxDegreeOfParallelism = 12 }, umap => {
    try {
        var pkg = provider.LoadPackage(umap);
        var exports = pkg.GetExports().ToList();
        var lightOutersInUmap = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        foreach (var exp in exports) {
            var cls = exp.ExportType ?? "";

            // 1) Emissive StaticMeshComponents
            if (cls.Contains("StaticMeshComponent", StringComparison.OrdinalIgnoreCase)) {
                string meshName = "";
                if (exp.TryGetValue(out FPackageIndex smIdx, "StaticMesh") && smIdx != null && !smIdx.IsNull) {
                    meshName = smIdx.Name;
                }
                bool useEm = false;
                float emBoost = 1.0f;
                if (exp.TryGetValue(out FStructFallback lm, "LightmassSettings")) {
                    if (lm.TryGetValue(out bool bEm, "bUseEmissiveForStaticLighting")) useEm = bEm;
                    if (lm.TryGetValue(out float eb, "EmissiveBoost")) emBoost = eb;
                }
                bool isFixtureName = !string.IsNullOrEmpty(meshName) && (
                    meshName.Contains("SM_Emissive_", StringComparison.OrdinalIgnoreCase) ||
                    meshName.Contains("Leuchtstabe", StringComparison.OrdinalIgnoreCase) ||
                    meshName.Contains("WallLamp_05", StringComparison.OrdinalIgnoreCase) ||
                    meshName.Contains("DecorativeLamp_", StringComparison.OrdinalIgnoreCase) ||
                    meshName.Contains("VisitorCenter_Sculpture_02B", StringComparison.OrdinalIgnoreCase));

                if (useEm || (isFixtureName && emBoost > 0f)) {
                    bool visible = !exp.TryGetValue(out bool bv, "bVisible") || bv;
                    bool hidden = exp.TryGetValue(out bool bh, "bHiddenInGame") && bh;
                    if (visible && !hidden) {
                        var wt = ResolveWorldTransform(exp, false);
                        var wPos = wt.Translation;
                        var wRot = wt.Rotator();
                        var wScale = wt.Scale3D;
                        if (!(Math.Abs(wPos.X) < 1.0 && Math.Abs(wPos.Y) < 1.0 && Math.Abs(wPos.Z) < 1.0)) {
                            var (cs2Pos, cs2Ang) = ToCs2(wPos, wRot);
                            var rgb = ResolveEmissiveRgb(exp);
                            emissiveResults.Add(new Dictionary<string, object?> {
                                ["umap"] = umap,
                                ["outer"] = exp.Outer?.Name.ToString() ?? "",
                                ["name"] = exp.Name.ToString(),
                                ["mesh"] = meshName,
                                ["ue_pos"] = new[] { Math.Round(wPos.X, 2), Math.Round(wPos.Y, 2), Math.Round(wPos.Z, 2) },
                                ["ue_rot"] = new[] { Math.Round(wRot.Pitch, 2), Math.Round(wRot.Yaw, 2), Math.Round(wRot.Roll, 2) },
                                ["cs2_pos"] = cs2Pos,
                                ["cs2_ang"] = cs2Ang,
                                ["scale"] = new[] { Math.Round(wScale.X, 3), Math.Round(wScale.Y, 3), Math.Round(wScale.Z, 3) },
                                ["emissive_boost"] = Math.Round(emBoost, 2),
                                ["use_em"] = useEm,
                                ["color"] = rgb,
                                ["source_kind"] = "emissive_mesh",
                            });
                        }
                    }
                }
                continue;
            }

            // 2) LightComponents (Standard + InteractorLightComponent)
            if (!cls.Contains("LightComponent", StringComparison.OrdinalIgnoreCase)) continue;

            bool isInteractor = cls.Equals("InteractorLightComponent", StringComparison.OrdinalIgnoreCase);
            bool isGlobal = cls.Contains("Directional", StringComparison.OrdinalIgnoreCase) || cls.Contains("SkyLight", StringComparison.OrdinalIgnoreCase);

            var wtLight = ResolveWorldTransform(exp, isGlobal);
            var wPosL = wtLight.Translation;
            var wRotL = wtLight.Rotator();

            // Skip origin-zero local template components if still at [0,0,0] after RootComponent fallback
            if (!isGlobal && Math.Abs(wPosL.X) < 1.0 && Math.Abs(wPosL.Y) < 1.0 && Math.Abs(wPosL.Z) < 1.0)
                continue;

            var outerName = exp.Outer?.Name.ToString() ?? "";
            if (!string.IsNullOrEmpty(outerName))
                lightOutersInUmap.Add(outerName);

            var propChain = BuildPropertyChain(exp);

            float intensity = 0f;
            if (TryGetPropChain(propChain, "Intensity", out float fInt)) intensity = fInt;
            else intensity = isGlobal ? 3.14f : (isInteractor ? 3200f : 5000f);
            if (isInteractor && intensity < 0f) intensity = 3200f;

            string intensityUnits = "Default";
            if (TryGetPropChain(propChain, "IntensityUnits", out object? iuObj) && iuObj != null)
                intensityUnits = iuObj.ToString() ?? "Default";

            int r = 255, g = 255, b = 255;
            if (TryGetPropChain(propChain, "LightColor", out FColor fc)) { r = fc.R; g = fc.G; b = fc.B; }
            else if (TryGetPropChain(propChain, "LightColor", out FLinearColor flc)) {
                r = Math.Clamp((int)(flc.R * 255), 0, 255);
                g = Math.Clamp((int)(flc.G * 255), 0, 255);
                b = Math.Clamp((int)(flc.B * 255), 0, 255);
            }

            bool useTemp = TryGetPropChain(propChain, "bUseTemperature", out bool bt) && bt;
            float temp = TryGetPropChain(propChain, "Temperature", out float ft) ? ft : 6500f;
            float atten = TryGetPropChain(propChain, "AttenuationRadius", out float fa) ? fa : 1000f;
            float srcRad = TryGetPropChain(propChain, "SourceRadius", out float fsr) ? fsr : 0f;
            float innerCone = TryGetPropChain(propChain, "InnerConeAngle", out float fic) ? fic : 0f;
            bool hasOuterCone = TryGetPropChain(propChain, "OuterConeAngle", out float foc);
            float outerCone = hasOuterCone ? foc : 44f;
            float srcW = TryGetPropChain(propChain, "SourceWidth", out float fsw) ? fsw : 64f;
            float srcH = TryGetPropChain(propChain, "SourceHeight", out float fsh) ? fsh : 64f;
            bool visibleL = !TryGetPropChain(propChain, "bVisible", out bool bvL) || bvL;
            bool hiddenL = TryGetPropChain(propChain, "bHiddenInGame", out bool bhL) && bhL;
            bool affectsWorld = !TryGetPropChain(propChain, "bAffectsWorld", out bool baw) || baw;
            bool castShadows = !TryGetPropChain(propChain, "CastShadows", out bool bcs) || bcs;
            float indirect = TryGetPropChain(propChain, "IndirectLightingIntensity", out float fin) ? fin : 1.0f;
            string mobility = TryGetPropChain(propChain, "Mobility", out object? mob) && mob != null ? mob.ToString()! : "Static";

            string emittedClass = cls;
            string sourceKind = "standard_light";
            if (isInteractor) {
                emittedClass = (hasOuterCone && outerCone < 85f) ? "SpotLightComponent" : "PointLightComponent";
                sourceKind = "interactor_light";
            }

            classCounts.AddOrUpdate(emittedClass, 1, (_, c) => c + 1);
            sourceKindCounts.AddOrUpdate(sourceKind, 1, (_, c) => c + 1);

            var (cx, cy) = ToCs2(wPosL, wRotL);
            results.Add(new Dictionary<string, object?> {
                ["umap"] = umap,
                ["outer"] = outerName,
                ["name"] = exp.Name.ToString(),
                ["class"] = emittedClass,
                ["orig_class"] = cls,
                ["source_kind"] = sourceKind,
                ["ue_pos"] = new[] { Math.Round(wPosL.X, 2), Math.Round(wPosL.Y, 2), Math.Round(wPosL.Z, 2) },
                ["ue_rot"] = new[] { Math.Round(wRotL.Pitch, 2), Math.Round(wRotL.Yaw, 2), Math.Round(wRotL.Roll, 2) },
                ["cs2_pos"] = cx,
                ["cs2_ang"] = cy,
                ["color"] = new[] { r, g, b },
                ["use_temp"] = useTemp,
                ["temp"] = Math.Round(temp, 1),
                ["intensity"] = Math.Round(intensity, 3),
                ["units"] = intensityUnits,
                ["atten_ue"] = Math.Round(atten, 1),
                ["atten_cs2"] = Math.Round(atten * SCALE, 1),
                ["src_rad_cs2"] = Math.Round(srcRad * SCALE, 1),
                ["inner_cone"] = Math.Round(innerCone, 1),
                ["outer_cone"] = Math.Round(outerCone, 1),
                ["rect_w_cs2"] = Math.Round(srcW * SCALE, 1),
                ["rect_h_cs2"] = Math.Round(srcH * SCALE, 1),
                ["visible"] = visibleL,
                ["hidden"] = hiddenL,
                ["affects_world"] = affectsWorld,
                ["cast_shadows"] = castShadows,
                ["indirect"] = Math.Round(indirect, 2),
                ["mobility"] = mobility,
            });
        }

        // 3) Check LF_ / BP_ placed actors that lack an explicit LightComponent export in this umap (Blueprint SCS fallback)
        foreach (var exp in exports) {
            var cls = exp.ExportType ?? "";
            if (!(cls.StartsWith("LF_", StringComparison.OrdinalIgnoreCase) || cls.StartsWith("BP_", StringComparison.OrdinalIgnoreCase)))
                continue;
            if (lightOutersInUmap.Contains(exp.Name))
                continue;
            if (!exp.TryGetValue(out FPackageIndex rcIdx, "RootComponent") || rcIdx == null || rcIdx.IsNull)
                continue;
            UObject? rc = null;
            try { rc = rcIdx.Load(); } catch { }
            if (rc == null) continue;
            var actorWt = ComposeAttachChain(rc);
            var actorPos = actorWt.Translation;
            if (Math.Abs(actorPos.X) < 1.0 && Math.Abs(actorPos.Y) < 1.0 && Math.Abs(actorPos.Z) < 1.0)
                continue;

            // Walk BlueprintGeneratedClass -> SimpleConstructionScript -> AllNodes
            try {
                UObject? clsObj = exp.Class?.Load();
                int guard = 0;
                var seenScs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                while (clsObj != null && guard++ < 8) {
                    if (clsObj.TryGetValue(out FPackageIndex scsIdx, "SimpleConstructionScript") && scsIdx != null && !scsIdx.IsNull) {
                        var scs = scsIdx.Load();
                        if (scs != null && scs.TryGetValue(out FPackageIndex[] nodes, "AllNodes")) {
                            foreach (var nIdx in nodes) {
                                var node = nIdx?.Load();
                                if (node == null) continue;
                                if (!node.TryGetValue(out FPackageIndex ctIdx, "ComponentTemplate") || ctIdx == null || ctIdx.IsNull)
                                    continue;
                                var ct = ctIdx.Load();
                                if (ct == null) continue;
                                var ctCls = ct.ExportType ?? "";
                                if (!ctCls.Contains("LightComponent", StringComparison.OrdinalIgnoreCase)) continue;
                                if (!seenScs.Add(ct.Name)) continue;

                                var ctWt = GetLocalTransform(ct) * actorWt;
                                var wPosL = ctWt.Translation;
                                var wRotL = ctWt.Rotator();

                                float intensity = ct.TryGetValue(out float fInt, "Intensity") ? fInt : 3200f;
                                if (intensity < 0f) intensity = 3200f;
                                if (intensity <= 0f) continue;

                                bool isInteractor = ctCls.Equals("InteractorLightComponent", StringComparison.OrdinalIgnoreCase);
                                string intensityUnits = ct.TryGetValue(out object? iuObj, "IntensityUnits") && iuObj != null ? iuObj.ToString() ?? "Default" : "Default";
                                int r = 255, g = 255, b = 255;
                                if (ct.TryGetValue(out FColor fc, "LightColor")) { r = fc.R; g = fc.G; b = fc.B; }
                                else if (ct.TryGetValue(out FLinearColor flc, "LightColor")) {
                                    r = Math.Clamp((int)(flc.R * 255), 0, 255);
                                    g = Math.Clamp((int)(flc.G * 255), 0, 255);
                                    b = Math.Clamp((int)(flc.B * 255), 0, 255);
                                }
                                bool useTemp = ct.TryGetValue(out bool bt, "bUseTemperature") && bt;
                                float temp = ct.TryGetValue(out float ft, "Temperature") ? ft : 6500f;
                                float atten = ct.TryGetValue(out float fa, "AttenuationRadius") ? fa : 1000f;
                                float srcRad = ct.TryGetValue(out float fsr, "SourceRadius") ? fsr : 0f;
                                float innerCone = ct.TryGetValue(out float fic, "InnerConeAngle") ? fic : 0f;
                                bool hasOuterCone = ct.TryGetValue(out float foc, "OuterConeAngle");
                                float outerCone = hasOuterCone ? foc : 44f;
                                float srcW = ct.TryGetValue(out float fsw, "SourceWidth") ? fsw : 64f;
                                float srcH = ct.TryGetValue(out float fsh, "SourceHeight") ? fsh : 64f;
                                bool visibleL = !ct.TryGetValue(out bool bvL, "bVisible") || bvL;
                                bool hiddenL = ct.TryGetValue(out bool bhL, "bHiddenInGame") && bhL;
                                bool affectsWorld = !ct.TryGetValue(out bool baw, "bAffectsWorld") || baw;
                                bool castShadows = !ct.TryGetValue(out bool bcs, "CastShadows") || bcs;
                                float indirect = ct.TryGetValue(out float fin, "IndirectLightingIntensity") ? fin : 1.0f;
                                string mobility = ct.TryGetValue(out object? mob, "Mobility") && mob != null ? mob.ToString()! : "Static";

                                string emittedClass = isInteractor ? ((hasOuterCone && outerCone < 85f) ? "SpotLightComponent" : "PointLightComponent") : ctCls;
                                classCounts.AddOrUpdate(emittedClass, 1, (_, c) => c + 1);
                                sourceKindCounts.AddOrUpdate("bp_scs_light", 1, (_, c) => c + 1);

                                var (cx, cy) = ToCs2(wPosL, wRotL);
                                results.Add(new Dictionary<string, object?> {
                                    ["umap"] = umap,
                                    ["outer"] = exp.Name,
                                    ["name"] = ct.Name,
                                    ["class"] = emittedClass,
                                    ["orig_class"] = ctCls,
                                    ["source_kind"] = "bp_scs_light",
                                    ["ue_pos"] = new[] { Math.Round(wPosL.X, 2), Math.Round(wPosL.Y, 2), Math.Round(wPosL.Z, 2) },
                                    ["ue_rot"] = new[] { Math.Round(wRotL.Pitch, 2), Math.Round(wRotL.Yaw, 2), Math.Round(wRotL.Roll, 2) },
                                    ["cs2_pos"] = cx,
                                    ["cs2_ang"] = cy,
                                    ["color"] = new[] { r, g, b },
                                    ["use_temp"] = useTemp,
                                    ["temp"] = Math.Round(temp, 1),
                                    ["intensity"] = Math.Round(intensity, 3),
                                    ["units"] = intensityUnits,
                                    ["atten_ue"] = Math.Round(atten, 1),
                                    ["atten_cs2"] = Math.Round(atten * SCALE, 1),
                                    ["src_rad_cs2"] = Math.Round(srcRad * SCALE, 1),
                                    ["inner_cone"] = Math.Round(innerCone, 1),
                                    ["outer_cone"] = Math.Round(outerCone, 1),
                                    ["rect_w_cs2"] = Math.Round(srcW * SCALE, 1),
                                    ["rect_h_cs2"] = Math.Round(srcH * SCALE, 1),
                                    ["visible"] = visibleL,
                                    ["hidden"] = hiddenL,
                                    ["affects_world"] = affectsWorld,
                                    ["cast_shadows"] = castShadows,
                                    ["indirect"] = Math.Round(indirect, 2),
                                    ["mobility"] = mobility,
                                });
                            }
                        }
                    }
                    if (clsObj is UStruct us && us.SuperStruct != null && !us.SuperStruct.IsNull)
                        clsObj = us.SuperStruct.Load();
                    else if (clsObj.TryGetValue(out FPackageIndex supIdx, "SuperStruct") && supIdx != null && !supIdx.IsNull)
                        clsObj = supIdx.Load();
                    else
                        clsObj = null;
                }
            } catch { }
        }
    } catch {
        Interlocked.Increment(ref errors);
    } finally {
        int n = Interlocked.Increment(ref scanned);
        if (n % 200 == 0) Console.WriteLine($"  scanned {n}/{umaps.Count} umaps, lights={results.Count}, emissives={emissiveResults.Count}");
    }
});

var list = results.OrderBy(d => d["umap"]?.ToString()).ThenBy(d => d["outer"]?.ToString()).ThenBy(d => d["name"]?.ToString()).ToList();
var emList = emissiveResults.OrderBy(d => d["umap"]?.ToString()).ThenBy(d => d["outer"]?.ToString()).ThenBy(d => d["name"]?.ToString()).ToList();
Console.WriteLine($"\nDONE: scanned {scanned} umaps (errors={errors}), extracted {list.Count} light components and {emList.Count} emissive meshes!");
Console.WriteLine("By emitted class:");
foreach (var kv in classCounts.OrderByDescending(k => k.Value))
    Console.WriteLine($"  {kv.Value,6}  {kv.Key}");
Console.WriteLine("By source_kind:");
foreach (var kv in sourceKindCounts.OrderByDescending(k => k.Value))
    Console.WriteLine($"  {kv.Value,6}  {kv.Key}");

File.WriteAllText(outJson, JsonSerializer.Serialize(list, new JsonSerializerOptions { WriteIndented = false }));
Console.WriteLine($"Wrote {outJson} ({new FileInfo(outJson).Length:N0} bytes)");
File.WriteAllText(outEmissivesJson, JsonSerializer.Serialize(emList, new JsonSerializerOptions { WriteIndented = false }));
Console.WriteLine($"Wrote {outEmissivesJson} ({new FileInfo(outEmissivesJson).Length:N0} bytes)");

