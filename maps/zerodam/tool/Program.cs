using System.Collections.Concurrent;
using System.Diagnostics;
using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using CUE4Parse.Compression;
using CUE4Parse.Encryption.Aes;
using CUE4Parse.FileProvider;
using CUE4Parse.GameTypes.DFHO.Assets.Exports;
using CUE4Parse.UE4.Assets;
using CUE4Parse.UE4.Assets.Exports;
using CUE4Parse.UE4.Assets.Objects;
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
string dfPaksDir = @"F:\SteamLibrary\steamapps\common\Delta Force\Game\DeltaForce\Content\Paks";
string outRoot = @"F:\dfcs\df-zerodam-20261208";
string mode = args.Length > 0 ? args[0] : "extract-placements";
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
        {
            foreach (var x in arr.EnumerateArray())
            {
                var g = x.GetProperty("guid").GetString()?.Replace("-", "").ToUpperInvariant();
                var k = x.GetProperty("key").GetString();
                if (!string.IsNullOrEmpty(g) && !string.IsNullOrEmpty(k)) keys[g] = k;
            }
        }
    }
    else if (doc.RootElement.ValueKind == JsonValueKind.Array)
    {
        foreach (var x in doc.RootElement.EnumerateArray())
        {
            if (x.TryGetProperty("guid", out var gp) && x.TryGetProperty("key", out var kp))
            {
                var g = gp.GetString()?.Replace("-", "").ToUpperInvariant();
                var k = kp.GetString();
                if (!string.IsNullOrEmpty(g) && !string.IsNullOrEmpty(k)) keys[g] = k;
            }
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
    {
        try { provider.SubmitKey(r.EncryptionKeyGuid, new FAesKey(key)); mounted++; } catch { }
    }
}
// VirtualMaterialInstanceConstant: keep default UObject deserialization or fallback cleanly if DFHO custom struct differs
if (mode != "extract-finish")
    ObjectTypeRegistry.RegisterClass("VirtualMaterialInstanceConstant", typeof(UVirtualMaterialInstanceConstant));
if (mode == "extract-native-foliage")
    ObjectTypeRegistry.RegisterClass("OpenWorldFoliageAsset", typeof(OpenWorldFoliageProbe));
ObjectTypeRegistry.RegisterClass("Texture2DSpriteAtlas", typeof(UTexture2D));
Console.WriteLine($"Mounted {mounted}/{pakCount} paks | Total files: {provider.Files.Count}");

static FTransform ComposeChain(USceneComponent comp)
{
    var chain = new List<FTransform>();
    var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    USceneComponent? cur = comp;
    while (cur != null)
    {
        var path = cur.GetPathName();
        if (!seen.Add(path)) break;
        var loc = cur.RelativeLocation;
        var rot = cur.RelativeRotation.Quaternion();
        var scl = cur.RelativeScale3D;
        if (scl.X == 0 && scl.Y == 0 && scl.Z == 0) scl = FVector.OneVector;
        chain.Add(new FTransform(rot, loc, scl));
        if (cur.AttachParent == null || cur.AttachParent.IsNull) break;
        try { cur = cur.AttachParent.Load<USceneComponent>(); }
        catch { break; }
    }
    // chain[0] = child, chain[^1] = root -> accumulate parent * child
    FTransform world = FTransform.Identity;
    for (int i = chain.Count - 1; i >= 0; i--)
        world = chain[i] * world;
    return world;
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

if (mode == "extract-placements")
{
    var sw = Stopwatch.StartNew();
    string exDir = Path.Combine(outRoot, "extracted");
    Directory.CreateDirectory(exDir);

    var allowedRuntimeLayers = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
    {
        "BigMeshGroup", "MidMeshGroup", "SmallMeshGroup",
        "Decorations", "Decorations_HQ", "Decorations_SQ", "Decorations_SSQ",
        "Default", "POIResident", "Landmark",
        "Tree", "Bushes", "DecorationFoliage", "Grass",
        "WaterData", "LandscapeCDLOD", "LandscapePhysics",
    };

    var damUmaps = provider.Files.Keys
        .Where(k => k.EndsWith(".umap", StringComparison.OrdinalIgnoreCase) && k.Contains("Dam_Iris", StringComparison.OrdinalIgnoreCase))
        .OrderBy(k => k)
        .ToList();

    var targets = new List<(string Umap, string Scope, string Layer)>();
    foreach (var u in damUmaps)
    {
        var lo = u.ToLowerInvariant();
        if (lo.Contains("/maps/buildmaps_hd/dam_iris_long3/runtime/"))
        {
            var rest = u.Split("/Runtime/", StringSplitOptions.None)[1];
            var layer = rest.Split('/')[0];
            if (allowedRuntimeLayers.Contains(layer))
                targets.Add((u, "shared", layer));
        }
        else if (lo.Contains("/maps/buildmaps_hd/dam_iris_underground/runtime/"))
        {
            var rest = u.Split("/Runtime/", StringSplitOptions.None)[1];
            var layer = rest.Split('/')[0];
            if (allowedRuntimeLayers.Contains(layer))
                targets.Add((u, "underground", layer));
        }
        else if (lo.Contains("/maps/buildmaps_hd/dam_iris_level42/runtime/waterdata"))
        {
            targets.Add((u, "underground", "WaterData"));
        }
        else if (lo.Contains("/maps/buildmaps_hd/dam_iris_dynamicrequest/dam_iris_withoutevent/runtime/"))
        {
            var rest = u.Split("/Runtime/", StringSplitOptions.None)[1];
            var layer = rest.Split('/')[0];
            if (allowedRuntimeLayers.Contains(layer))
                targets.Add((u, "without_event", layer));
        }
        else if (lo.Contains("/maps/buildmaps_hd/dam_iris_dynamicrequest/dam_iris_withevent/runtime/"))
        {
            var rest = u.Split("/Runtime/", StringSplitOptions.None)[1];
            var layer = rest.Split('/')[0];
            if (allowedRuntimeLayers.Contains(layer))
                targets.Add((u, "with_event", layer));
        }
        else if (lo.EndsWith("/maps/dam_iris_long3/genericconfig/landmark/dambody.umap") ||
                 lo.Contains("/maps/dam_iris_long3/generatemesh/generatewater_hd/"))
        {
            targets.Add((u, "shared", "LandmarkWater"));
        }
        else if (lo.Contains("/maps/dam_iris_long3/interactors/") ||
                 lo.Contains("/maps/dam_iris_long3/interactors_hd/") ||
                 lo.Contains("/maps/dam_iris_underground/interactors/"))
        {
            if (!lo.Contains("/qa/"))
                targets.Add((u, "gameplay", "InterActors"));
        }
        else if (lo.Contains("/maps/dam_iris_level1/gameplayconfig/") ||
                 lo.Contains("/maps/dam_iris_level2/gameplayconfig/") ||
                 lo.Contains("/maps/dam_iris_level21/gameplayconfig/") ||
                 lo.Contains("/maps/dam_iris_level22/gameplayconfig/"))
        {
            targets.Add((u, "gameplay_cfg", u.Split('/')[3]));
        }
    }

    Console.WriteLine($"Selected {targets.Count} Dam_Iris .umap sublevels for extraction:");
    foreach (var g in targets.GroupBy(t => $"{t.Scope}/{t.Layer}").OrderBy(g => g.Key))
        Console.WriteLine($"  {g.Count(),4}  {g.Key}");

    var placements = new ConcurrentBag<object>();
    var gameplayActors = new ConcurrentBag<object>();
    var terrainMeta = new ConcurrentBag<object>();
    var uniqueMeshes = new ConcurrentDictionary<string, int>(StringComparer.OrdinalIgnoreCase);
    var uniqueMats = new ConcurrentDictionary<string, int>(StringComparer.OrdinalIgnoreCase);
    int doneCount = 0, errCount = 0;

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
                    var j = JObject.Parse(JsonConvert.SerializeObject(obj));
                    terrainMeta.Add(new { umap = t.Umap, layer = t.Layer, name = obj.Name, type = etype, data = j });
                    continue;
                }

                // Gameplay / InterActors / GameplayConfig (doors, ziplines, containers, loot, spawns, extractions, volumes)
                if (t.Scope is "gameplay" or "gameplay_cfg")
                {
                    bool isInteresting =
                        etype.Contains("Door", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Zipline", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Rope", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Collect", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Container", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Loot", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Item", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Spawn", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("PlayerStart", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Born", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Evac", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Exit", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Extract", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Ladder", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Gate", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Switch", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Lever", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("Elevator", StringComparison.OrdinalIgnoreCase) ||
                        etype.Contains("BP_", StringComparison.OrdinalIgnoreCase) ||
                        obj is UStaticMeshComponent;

                    if (isInteresting && obj is USceneComponent gsc)
                    {
                        var wt = ComposeChain(gsc);
                        var rot = wt.Rotator();
                        var outer = obj.Outer;
                        var outerObj = outer?.Load();
                        string actorName = outer?.Name.Text ?? obj.Name;
                        string actorType = outerObj?.ExportType ?? outer?.Class?.Name.Text ?? etype;
                        string? meshPath = null;
                        if (obj is UStaticMeshComponent gsmc)
                            meshPath = gsmc.GetStaticMesh()?.ResolvedObject?.GetPathName();

                        var extra = new Dictionary<string, object?>();
                        if (outerObj != null)
                        {
                            try
                            {
                                var oj = JObject.Parse(JsonConvert.SerializeObject(outerObj));
                                var props = oj["Properties"] as JObject;
                                if (props != null)
                                {
                                    foreach (var k in new[] { "ItemID", "ContainerID", "BoxID", "LootGroupID", "Tag", "Tags", "bIsLocked", "bCanOpen", "StartPoint", "EndPoint", "ZiplineLength", "DoorType", "OpenAngle", "TeamId", "GroupId", "BirthGroup", "EvacName", "ExitName", "DisplayName" })
                                    {
                                        if (props[k] != null) extra[k] = props[k];
                                    }
                                }
                            }
                            catch { }
                        }
                        gameplayActors.Add(new
                        {
                            umap = t.Umap,
                            scope = t.Scope,
                            layer = t.Layer,
                            actorName,
                            actorType,
                            compName = obj.Name,
                            compType = etype,
                            mesh = meshPath,
                            pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z },
                            rot = new[] { rot.Pitch, rot.Yaw, rot.Roll },
                            scale = new[] { wt.Scale3D.X, wt.Scale3D.Y, wt.Scale3D.Z },
                            extra
                        });
                    }
                    continue;
                }

                // StaticMeshComponent / InstancedStaticMeshComponent / HierarchicalInstancedStaticMeshComponent
                if (obj is UStaticMeshComponent smc)
                {
                    var smRef = smc.GetStaticMesh();
                    var meshPath = smRef?.ResolvedObject?.GetPathName();
                    if (string.IsNullOrEmpty(meshPath)) continue;

                    uniqueMeshes.AddOrUpdate(meshPath, 1, (_, c) => c + 1);

                    // OverrideMaterials & BodyInstance collision profile
                    List<string?>? overrideMats = null;
                    string? colEnabled = null;
                    string? colProfile = null;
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
                            placements.Add(new
                            {
                                scope = t.Scope,
                                layer = t.Layer,
                                umap = t.Umap,
                                actor = obj.Outer?.Name.Text ?? obj.Name,
                                comp = obj.Name,
                                instIdx = idx++,
                                mesh = meshPath,
                                overrideMats,
                                colEnabled,
                                colProfile,
                                pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z },
                                rot = new[] { r.Pitch, r.Yaw, r.Roll },
                                scale = new[] { wt.Scale3D.X, wt.Scale3D.Y, wt.Scale3D.Z }
                            });
                        }
                    }
                    else
                    {
                        var r = compWorld.Rotator();
                        placements.Add(new
                        {
                            scope = t.Scope,
                            layer = t.Layer,
                            umap = t.Umap,
                            actor = obj.Outer?.Name.Text ?? obj.Name,
                            comp = obj.Name,
                            instIdx = -1,
                            mesh = meshPath,
                            overrideMats,
                            colEnabled,
                            colProfile,
                            pos = new[] { compWorld.Translation.X, compWorld.Translation.Y, compWorld.Translation.Z },
                            rot = new[] { r.Pitch, r.Yaw, r.Roll },
                            scale = new[] { compWorld.Scale3D.X, compWorld.Scale3D.Y, compWorld.Scale3D.Z }
                        });
                    }
                }
            }
        }
        catch (Exception ex)
        {
            Interlocked.Increment(ref errCount);
            Console.WriteLine($"ERR {t.Umap}: {ex.Message}");
        }
        int d = Interlocked.Increment(ref doneCount);
        if (d % 100 == 0 || d == targets.Count)
            Console.WriteLine($"  Progress {d}/{targets.Count} ({sw.Elapsed.TotalSeconds:F1}s) | placements={placements.Count:N0} gameplay={gameplayActors.Count:N0} uniqueMeshes={uniqueMeshes.Count:N0}");
    });

    // Write placements.jsonl (streaming, fast)
    string plPath = Path.Combine(exDir, "placements.jsonl");
    using (var swPl = new StreamWriter(plPath))
    {
        foreach (var item in placements)
            swPl.WriteLine(JsonConvert.SerializeObject(item));
    }
    string gpPath = Path.Combine(exDir, "gameplay_actors.jsonl");
    using (var swGp = new StreamWriter(gpPath))
    {
        foreach (var item in gameplayActors)
            swGp.WriteLine(JsonConvert.SerializeObject(item));
    }
    File.WriteAllText(Path.Combine(exDir, "terrain_meta.json"), JsonConvert.SerializeObject(terrainMeta.ToArray(), Formatting.Indented));
    File.WriteAllText(Path.Combine(exDir, "unique_meshes.json"), JsonConvert.SerializeObject(uniqueMeshes.OrderByDescending(kv => kv.Value).ToDictionary(kv => kv.Key, kv => kv.Value), Formatting.Indented));
    File.WriteAllText(Path.Combine(exDir, "unique_override_mats.json"), JsonConvert.SerializeObject(uniqueMats.OrderByDescending(kv => kv.Value).ToDictionary(kv => kv.Key, kv => kv.Value), Formatting.Indented));

    // Also locate & dump Zero Dam radar ClipMap tiles from BluePrints/Map/Textures
    var mapTexKeys = provider.Files.Keys
        .Where(k => k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) &&
                    k.Contains("BluePrints/Map/Textures", StringComparison.OrdinalIgnoreCase) &&
                    (k.Contains("Dam", StringComparison.OrdinalIgnoreCase) || k.Contains("Iris", StringComparison.OrdinalIgnoreCase)))
        .OrderBy(k => k)
        .ToList();
    Console.WriteLine($"Found {mapTexKeys.Count} Dam/Iris radar textures in BluePrints/Map/Textures!");
    File.WriteAllLines(Path.Combine(exDir, "radar_texture_paths.txt"), mapTexKeys);
    string radarDir = Path.Combine(exDir, "radar_raw");
    Directory.CreateDirectory(radarDir);
    int radarSaved = 0;
    foreach (var rk in mapTexKeys)
    {
        try
        {
            var tex = provider.LoadPackage(rk).GetExports().OfType<UTexture2D>().FirstOrDefault();
            if (tex != null)
            {
                string rel = rk.Split("BluePrints/Map/Textures/", StringSplitOptions.None)[1].Replace(".uasset", ".png");
                if (DecodeTextureToPng(tex, Path.Combine(radarDir, rel))) radarSaved++;
            }
        }
        catch { }
    }
    Console.WriteLine($"DONE in {sw.Elapsed.TotalSeconds:F1}s! placements={placements.Count:N0} gameplay={gameplayActors.Count:N0} uniqueMeshes={uniqueMeshes.Count:N0} terrainExports={terrainMeta.Count} radarSaved={radarSaved}/{mapTexKeys.Count} errors={errCount}");
}
else if (mode == "extract-extra")
{
    var sw = Stopwatch.StartNew();
    string exDir = Path.Combine(outRoot, "extracted");
    Directory.CreateDirectory(exDir);

    // 1. Inspect & extract Foliage (Tree, Bushes, DecorationFoliage, Grass, WaterData)
    var folUmaps = provider.Files.Keys
        .Where(k => k.EndsWith(".umap", StringComparison.OrdinalIgnoreCase) &&
                    (k.Contains("BuildMaps_HD/Dam_Iris_Long3/Runtime/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("BuildMaps_HD/Dam_Iris_Underground/Runtime/", StringComparison.OrdinalIgnoreCase)) &&
                    (k.Contains("/Tree/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Bushes/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/DecorationFoliage/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/WaterData/", StringComparison.OrdinalIgnoreCase)))
        .OrderBy(k => k).ToList();

    Console.WriteLine($"=== 1. INSPECTING {folUmaps.Count} FOLIAGE/WATER UMAPS ===");
    var foliagePlacements = new List<object>();
    var waterExports = new List<object>();
    foreach (var fu in folUmaps)
    {
        try
        {
            var pkg = provider.LoadPackage(fu) as Package;
            if (pkg == null) continue;
            var exports = new List<UObject>();
            foreach (var l in pkg.ExportsLazy) { try { exports.Add(l.Value); } catch { } }
            var clsCounts = exports.GroupBy(e => e.ExportType).OrderByDescending(g => g.Count()).Take(8);
            Console.WriteLine($"  {Path.GetFileName(fu)} ({exports.Count}): " + string.Join(", ", clsCounts.Select(g => $"{g.Key}:{g.Count()}")));
            foreach (var obj in exports)
            {
                if (fu.Contains("/WaterData/", StringComparison.OrdinalIgnoreCase))
                {
                    if (obj.ExportType != "World" && obj.ExportType != "Level" && obj.ExportType != "Model")
                        waterExports.Add(new { umap = fu, name = obj.Name, type = obj.ExportType, data = JObject.Parse(JsonConvert.SerializeObject(obj)) });
                    continue;
                }
                if (obj is UInstancedStaticMeshComponent ismc)
                {
                    var meshPath = ismc.GetStaticMesh()?.ResolvedObject?.GetPathName();
                    if (string.IsNullOrEmpty(meshPath)) continue;
                    var cw = ComposeChain(ismc);
                    if (ismc.PerInstanceSMData != null)
                    {
                        foreach (var inst in ismc.PerInstanceSMData)
                        {
                            var wt = inst.TransformData * cw;
                            var r = wt.Rotator();
                            foliagePlacements.Add(new { umap = fu, mesh = meshPath, pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z }, rot = new[] { r.Pitch, r.Yaw, r.Roll }, scale = new[] { wt.Scale3D.X, wt.Scale3D.Y, wt.Scale3D.Z } });
                        }
                    }
                }
                else if (obj.ExportType.Contains("Foliage", StringComparison.OrdinalIgnoreCase) || obj.ExportType.Contains("ISM", StringComparison.OrdinalIgnoreCase) || obj.ExportType.Contains("Tree", StringComparison.OrdinalIgnoreCase))
                {
                    var j = JObject.Parse(JsonConvert.SerializeObject(obj));
                    var props = j["Properties"] as JObject;
                    Console.WriteLine($"    FoliageObj {obj.ExportType} '{obj.Name}' props: " + string.Join(",", (props?.Properties().Select(p => p.Name) ?? Array.Empty<string>()).Take(15)));
                }
            }
        }
        catch (Exception e) { Console.WriteLine($"  ERR {fu}: {e.Message}"); }
    }
    File.WriteAllText(Path.Combine(exDir, "foliage_placements.json"), JsonConvert.SerializeObject(foliagePlacements));
    File.WriteAllText(Path.Combine(exDir, "water_exports.json"), JsonConvert.SerializeObject(waterExports, Formatting.Indented));
    Console.WriteLine($"Foliage placements: {foliagePlacements.Count:N0} | Water exports: {waterExports.Count}");

    // 2. Decode ALL LandscapePhysics PhysX 3.4 SEBD heightfield tiles!
    Console.WriteLine("=== 2. DECODING LANDSCAPE PHYSICS HEIGHTFIELD TILES ===");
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
                // Keep all tiles overlapping playable + surrounding mountains (X=270k..440k, Y=-860k..-680k)
                if (ox + ex_x < 270000 || ox - ex_x > 440000 || oy + ex_y < -860000 || oy - ex_y > -680000)
                {
                    tilesSkipped++;
                    continue;
                }
                int ix = (int)(id?["X"] ?? 0), iy = (int)(id?["Y"] ?? 0), iz = (int)(id?["Z"] ?? 0);
                string pkgRel = tmpl.Replace("/Game/", "DeltaForce/Content/")
                    .Replace("%d", "{0}");
                // Replace the 3 %d placeholders in order
                string uasset = string.Format(
                    tmpl.Replace("/Game/", "DeltaForce/Content/").Replace("_X%d_Y%d_%d", $"_X{ix}_Y{iy}_{iz}"),
                    ix, iy, iz) + ".uasset";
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
    Console.WriteLine($"Terrain heightfield tiles decoded: {tilesDecoded}, skipped: {tilesSkipped}, failed: {tilesFailed}");

    // 3. Full Actor-level dump for Gameplay (Doors, Ziplines, Containers, Loot, Spawns, Extractions)
    Console.WriteLine("=== 3. EXTRACTING FULL GAMEPLAY ACTORS (ACTORS + ROOT TRANSFORMS) ===");
    var gpUmaps = provider.Files.Keys
        .Where(k => k.EndsWith(".umap", StringComparison.OrdinalIgnoreCase) &&
                    (k.Contains("/Maps/Dam_Iris_Long3/InterActors/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Maps/Dam_Iris_Long3/InterActors_HD/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Maps/Dam_Iris_Underground/InterActors/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Maps/Dam_Iris_Level2/GameplayConfig/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Maps/Dam_Iris_Level1/GameplayConfig/", StringComparison.OrdinalIgnoreCase)) &&
                    !k.Contains("/QA/", StringComparison.OrdinalIgnoreCase))
        .OrderBy(k => k).ToList();

    var allGpActors = new ConcurrentBag<object>();
    Parallel.ForEach(gpUmaps, new ParallelOptions { MaxDegreeOfParallelism = 8 }, u =>
    {
        try
        {
            var pkg = provider.LoadPackage(u) as Package;
            if (pkg == null) return;
            foreach (var lazy in pkg.ExportsLazy)
            {
                UObject obj;
                try { obj = lazy.Value; } catch { continue; }
                string et = obj.ExportType;
                if (et is "World" or "Level" or "Model" or "Polys" or "MetaData" or "LevelBounds" or "NavigationSystemModuleConfig" or "DFMWorldSettings" || et.EndsWith("Component")) continue;
                var j = JObject.Parse(JsonConvert.SerializeObject(obj));
                var props = j["Properties"] as JObject;
                if (props == null) continue;
                // Resolve RootComponent transform
                var rcRef = props["RootComponent"]?["ObjectPath"]?.ToString();
                float[]? pos = null, rot = null, scl = null;
                if (obj.TryGetValue(out CUE4Parse.UE4.Objects.UObject.FPackageIndex rcIdx, "RootComponent") && rcIdx != null && !rcIdx.IsNull)
                {
                    try
                    {
                        var rc = rcIdx.Load<USceneComponent>();
                        if (rc != null)
                        {
                            var wt = ComposeChain(rc);
                            var r = wt.Rotator();
                            pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z };
                            rot = new[] { r.Pitch, r.Yaw, r.Roll };
                            scl = new[] { wt.Scale3D.X, wt.Scale3D.Y, wt.Scale3D.Z };
                        }
                    }
                    catch { }
                }
                if (pos == null) continue;
                // Keep concise metadata
                var keepProps = new Dictionary<string, object?>();
                foreach (var p in props.Properties())
                {
                    if (p.Name is "RootComponent" or "InstanceComponents" or "BlueprintCreatedComponents" or "PrimaryActorTick") continue;
                    var s = p.Value.ToString();
                    if (s.Length < 400) keepProps[p.Name] = p.Value;
                }
                allGpActors.Add(new { umap = u, name = obj.Name, type = et, pos, rot, scale = scl, props = keepProps });
            }
        }
        catch { }
    });
    using (var swA = new StreamWriter(Path.Combine(exDir, "all_gameplay_actors.jsonl")))
    {
        foreach (var a in allGpActors) swA.WriteLine(JsonConvert.SerializeObject(a));
    }
    Console.WriteLine($"DONE extract-extra in {sw.Elapsed.TotalSeconds:F1}s! allGameplayActors={allGpActors.Count:N0}, terrainTiles={tilesDecoded}, foliage={foliagePlacements.Count:N0}");
}
else if (mode == "export-assets")
{
    var sw = Stopwatch.StartNew();
    string exDir = Path.Combine(outRoot, "extracted");
    string assetsDir = Path.Combine(outRoot, "assets");
    string meshDir = Path.Combine(assetsDir, "meshes");
    string texDir = Path.Combine(assetsDir, "textures");
    Directory.CreateDirectory(meshDir);
    Directory.CreateDirectory(texDir);

    static string Hash16(string s) => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(s.ToLowerInvariant()))).ToLowerInvariant()[..16];

    static string ObjPathToPkg(string objPath)
    {
        var p = objPath.Contains('.') ? objPath[..objPath.LastIndexOf('.')] : objPath;
        if (p.StartsWith("/Game/", StringComparison.OrdinalIgnoreCase))
            p = "DeltaForce/Content/" + p[6..];
        if (!p.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase)) p += ".uasset";
        return p;
    }

    static bool ExportPhysxTriMesh(byte[]? data, string outPath)
    {
        if (data == null || data.Length < 40) return false;
        byte[] pat = new byte[] { (byte)'N', (byte)'X', (byte)'S', 1, (byte)'M', (byte)'E', (byte)'S', (byte)'H' };
        int idx = -1;
        for (int i = 0; i <= data.Length - pat.Length; i++)
        {
            bool ok = true;
            for (int j = 0; j < pat.Length; j++) if (data[i + j] != pat[j]) { ok = false; break; }
            if (ok) { idx = i; break; }
        }
        if (idx < 0 || idx + 28 > data.Length) return false;
        uint flags = BitConverter.ToUInt32(data, idx + 16);
        uint nbVerts = BitConverter.ToUInt32(data, idx + 20);
        uint nbTris = BitConverter.ToUInt32(data, idx + 24);
        if (nbVerts == 0 || nbTris == 0 || nbVerts > 5_000_000 || nbTris > 10_000_000) return false;
        int vOff = idx + 28;
        bool idx16 = (flags & 8) != 0;
        long vBytes = (long)nbVerts * 12;
        long iBytes = (long)nbTris * 3 * (idx16 ? 2 : 4);
        if (vOff + vBytes + iBytes > data.Length) return false;
        using var swObj = new StreamWriter(outPath, false, Encoding.ASCII);
        var ci = CultureInfo.InvariantCulture;
        for (uint i = 0; i < nbVerts; i++)
        {
            int o = vOff + (int)(i * 12);
            swObj.WriteLine($"v {BitConverter.ToSingle(data, o).ToString("F4", ci)} {BitConverter.ToSingle(data, o + 4).ToString("F4", ci)} {BitConverter.ToSingle(data, o + 8).ToString("F4", ci)}");
        }
        int iOff = vOff + (int)vBytes;
        for (uint t = 0; t < nbTris; t++)
        {
            int o = iOff + (int)(t * 3 * (idx16 ? 2 : 4));
            uint a = idx16 ? BitConverter.ToUInt16(data, o) : BitConverter.ToUInt32(data, o);
            uint b = idx16 ? BitConverter.ToUInt16(data, o + (idx16 ? 2 : 4)) : BitConverter.ToUInt32(data, o + 4);
            uint c = idx16 ? BitConverter.ToUInt16(data, o + (idx16 ? 4 : 8)) : BitConverter.ToUInt32(data, o + 8);
            swObj.WriteLine($"f {a + 1} {b + 1} {c + 1}");
        }
        return true;
    }

    // 1. Stream-extract Trees & Bushes foliage placements from FoliageAssetsStreamer
    Console.WriteLine("=== 1. EXTRACTING TREES & BUSHES FOLIAGE ===");
    var foliageOut = new List<object>();
    var folStreamerUmaps = provider.Files.Keys
        .Where(k => k.EndsWith(".umap", StringComparison.OrdinalIgnoreCase) &&
                    (k.Contains("BuildMaps_HD/Dam_Iris_Long3/Runtime/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("BuildMaps_HD/Dam_Iris_Underground/Runtime/", StringComparison.OrdinalIgnoreCase)) &&
                    (k.Contains("/Tree/", StringComparison.OrdinalIgnoreCase) || k.Contains("/Bushes/", StringComparison.OrdinalIgnoreCase)))
        .OrderBy(k => k).ToList();

    foreach (var fu in folStreamerUmaps)
    {
        var pkg = provider.LoadPackage(fu) as Package;
        if (pkg == null) continue;
        foreach (var l in pkg.ExportsLazy)
        {
            UObject obj; try { obj = l.Value; } catch { continue; }
            if (obj.ExportType != "FoliageAssetsStreamer") continue;
            var j = JObject.Parse(JsonConvert.SerializeObject(obj));
            var props = j["Properties"] as JObject;
            string tmpl = props?["AssetPathTemplate"]?.ToString() ?? "";
            var assets = props?["Assets"] as JArray;
            if (assets == null || string.IsNullOrEmpty(tmpl)) continue;
            string kind = fu.Contains("/Tree/", StringComparison.OrdinalIgnoreCase) ? "tree" : "bush";
            int tileOk = 0;
            foreach (var a in assets)
            {
                var id = a["ID"];
                var b = a["Bounds"];
                double ox = (double)(b?["Origin"]?["X"] ?? 0), oy = (double)(b?["Origin"]?["Y"] ?? 0);
                double ex_x = (double)(b?["BoxExtent"]?["X"] ?? 0), ex_y = (double)(b?["BoxExtent"]?["Y"] ?? 0);
                if (ox + ex_x < 295000 || ox - ex_x > 425000 || oy + ex_y < -825000 || oy - ex_y > -705000) continue;
                int ix = (int)(id?["X"] ?? 0), iy = (int)(id?["Y"] ?? 0), iz = (int)(id?["Z"] ?? 0);
                // Replace %d placeholders sequentially
                string rel = tmpl.Replace("/Game/", "DeltaForce/Content/");
                foreach (var val in new[] { ix, iy, iz })
                {
                    int pIdx = rel.IndexOf("%d", StringComparison.Ordinal);
                    if (pIdx >= 0) rel = rel[..pIdx] + val.ToString() + rel[(pIdx + 2)..];
                }
                string uasset = rel + ".uasset";
                if (!provider.Files.ContainsKey(uasset)) continue;
                try
                {
                    var fpkg = provider.LoadPackage(uasset) as Package;
                    if (fpkg == null) continue;
                    foreach (var fl in fpkg.ExportsLazy)
                    {
                        UObject fobj; try { fobj = fl.Value; } catch { continue; }
                        if (fobj is UInstancedStaticMeshComponent fism && fism.PerInstanceSMData != null)
                        {
                            var mp = fism.GetStaticMesh()?.ResolvedObject?.GetPathName();
                            if (string.IsNullOrEmpty(mp)) continue;
                            var cw = ComposeChain(fism);
                            foreach (var inst in fism.PerInstanceSMData)
                            {
                                var wt = inst.TransformData * cw;
                                var r = wt.Rotator();
                                if (wt.Translation.X < 295000 || wt.Translation.X > 425000 || wt.Translation.Y < -825000 || wt.Translation.Y > -705000) continue;
                                foliageOut.Add(new { scope = "foliage", layer = kind, mesh = mp, pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z }, rot = new[] { r.Pitch, r.Yaw, r.Roll }, scale = new[] { wt.Scale3D.X, wt.Scale3D.Y, wt.Scale3D.Z } });
                            }
                            tileOk++;
                        }
                    }
                }
                catch { }
            }
            Console.WriteLine($"  FoliageStreamer {Path.GetFileName(fu)} ({kind}): tiles={tileOk}, totalFoliage={foliageOut.Count:N0}");
        }
    }
    File.WriteAllText(Path.Combine(exDir, "foliage_placements.json"), JsonConvert.SerializeObject(foliageOut));

    // 2. Collect unique meshes & override materials within Zero Dam map bounds
    Console.WriteLine("=== 2. COLLECTING UNIQUE MESHES & OVERRIDE MATERIALS ===");
    var meshSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    var matSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    int keptPl = 0;
    foreach (var ln in File.ReadLines(Path.Combine(exDir, "placements.jsonl")))
    {
        var jo = JObject.Parse(ln);
        string sc = jo["scope"]?.ToString() ?? "";
        var pos = jo["pos"] as JArray;
        double x = (double)(pos?[0] ?? 0), y = (double)(pos?[1] ?? 0);
        bool keep = sc is "underground" or "without_event" or "with_event" ||
                    (x >= 295000 && x <= 425000 && y >= -825000 && y <= -705000);
        if (!keep) continue;
        keptPl++;
        var mp = jo["mesh"]?.ToString();
        if (!string.IsNullOrEmpty(mp)) meshSet.Add(mp);
        if (jo["overrideMats"] is JArray oma)
        {
            foreach (var m in oma)
            {
                var matp = m?.ToString();
                if (!string.IsNullOrEmpty(matp)) matSet.TryAdd(matp, 0);
            }
        }
    }
    foreach (dynamic f in foliageOut) meshSet.Add((string)f.mesh);
    // Also add terrain master material
    matSet.TryAdd("DeltaForce/Content/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/LandscapeCDLOD/MI_Terrain_Dam_Iris_HD_CDLOD.0", 0);
    Console.WriteLine($"Kept placements: {keptPl:N0} + foliage {foliageOut.Count:N0} | Unique meshes to export: {meshSet.Count:N0}");

    // 3. Parallel-export every unique UStaticMesh -> GLB + exact UE4 BodySetup physics + collect mesh material slots
    Console.WriteLine("=== 3. EXPORTING MESHES (GLB + UE4 PHYSICS) ===");
    var meshIndex = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    int mDone = 0, mOk = 0, mErr = 0, mPhysx = 0;
    var meshList = meshSet.OrderBy(x => x).ToList();
    var exportOpts = new ExportOptions(meshFormat: EMeshFormat.Gltf2, meshQuality: EMeshQuality.Highest, exportMaterials: false, socketFormat: ESocketFormat.None, includeDisabledMeshSections: true);

    Parallel.ForEach(meshList, new ParallelOptions { MaxDegreeOfParallelism = Math.Max(4, Environment.ProcessorCount / 2) }, meshObjPath =>
    {
        string h16 = Hash16(meshObjPath);
        string mOutDir = Path.Combine(meshDir, h16);
        string metaPath = Path.Combine(mOutDir, "meta.json");
        string glbPath = Path.Combine(mOutDir, $"{h16}.glb");
        string pkgPath = ObjPathToPkg(meshObjPath);
        try
        {
            if (!provider.Files.ContainsKey(pkgPath)) { Interlocked.Increment(ref mErr); return; }
            var pkg = provider.LoadPackage(pkgPath) as Package;
            if (pkg == null) { Interlocked.Increment(ref mErr); return; }
            UStaticMesh? sm = null;
            UBodySetup? body = null;
            foreach (var l in pkg.ExportsLazy)
            {
                UObject ex; try { ex = l.Value; } catch { continue; }
                if (sm == null && ex is UStaticMesh s) sm = s;
                if (body == null && ex is UBodySetup bs) body = bs;
            }
            if (sm == null) { Interlocked.Increment(ref mErr); return; }
            if (body == null) try { body = sm.BodySetup?.ResolvedObject?.Object?.Value as UBodySetup; } catch { }

            Directory.CreateDirectory(mOutDir);

            // Export visual GLB if not already exported
            if (!File.Exists(glbPath))
            {
                using var dto = new StaticMeshDto(sm, exportOpts);
                var files = new GltfMeshFormat().BuildStaticMesh(sm.Name, sm.GetPathName(), exportOpts, dto);
                foreach (var f in files)
                {
                    if (f.Extension.Equals("glb", StringComparison.OrdinalIgnoreCase))
                    {
                        File.WriteAllBytes(glbPath, f.Data);
                        break;
                    }
                }
            }

            // Collect material slots
            var matSlots = new List<object>();
            if (sm.StaticMaterials != null)
            {
                for (int si = 0; si < sm.StaticMaterials.Length; si++)
                {
                    var slot = sm.StaticMaterials[si];
                    string? matPath = slot.MaterialInterface?.ResolvedObject?.GetPathName();
                    if (!string.IsNullOrEmpty(matPath)) matSet.TryAdd(matPath, 0);
                    matSlots.Add(new { slot = si, name = slot.MaterialSlotName?.Text ?? $"slot_{si}", material = matPath });
                }
            }

            // Collect exact UE4 BodySetup physics
            var boxes = new List<object>();
            var spheres = new List<object>();
            var sphyls = new List<object>();
            var convexes = new List<object>();
            string traceFlag = "UNSET_DEFAULT";
            bool hasPhysxObj = false;

            if (body != null)
            {
                var ptf = body.Properties.FirstOrDefault(x => x.Name.Text.Equals("CollisionTraceFlag", StringComparison.OrdinalIgnoreCase));
                if (ptf?.Tag?.GenericValue != null) traceFlag = ptf.Tag.GenericValue.ToString()!;
                var agg = body.AggGeom;
                if (agg != null)
                {
                    foreach (var b in agg.BoxElems)
                        boxes.Add(new { center = new[] { b.Center.X, b.Center.Y, b.Center.Z }, rotation = new[] { b.Rotation.Pitch, b.Rotation.Yaw, b.Rotation.Roll }, x = b.X, y = b.Y, z = b.Z });
                    foreach (var s in agg.SphereElems)
                        spheres.Add(new { center = new[] { s.Center.X, s.Center.Y, s.Center.Z }, radius = s.Radius });
                    foreach (var s in agg.SphylElems)
                        sphyls.Add(new { center = new[] { s.Center.X, s.Center.Y, s.Center.Z }, rotation = new[] { s.Rotation.Pitch, s.Rotation.Yaw, s.Rotation.Roll }, radius = s.Radius, length = s.Length });
                    foreach (var c in agg.ConvexElems)
                    {
                        var verts = c.VertexData?.Select(v => new[] { v.X, v.Y, v.Z }).ToArray() ?? Array.Empty<float[]>();
                        var tr = c.Transform;
                        convexes.Add(new
                        {
                            verts,
                            transform = new
                            {
                                rotation = new[] { tr.Rotation.X, tr.Rotation.Y, tr.Rotation.Z, tr.Rotation.W },
                                translation = new[] { tr.Translation.X, tr.Translation.Y, tr.Translation.Z },
                                scale = new[] { tr.Scale3D.X, tr.Scale3D.Y, tr.Scale3D.Z }
                            }
                        });
                    }
                }
                // Check CookedFormatData["PhysXPC"] for complex tri-mesh
                if (body.CookedFormatData?.Formats != null)
                {
                    foreach (var kv in body.CookedFormatData.Formats)
                    {
                        if (kv.Key.Text.Contains("PhysX", StringComparison.OrdinalIgnoreCase) && kv.Value?.Data != null)
                        {
                            string physObjPath = Path.Combine(mOutDir, $"{h16}.physx.obj");
                            if (ExportPhysxTriMesh(kv.Value.Data, physObjPath))
                            {
                                hasPhysxObj = true;
                                Interlocked.Increment(ref mPhysx);
                            }
                            break;
                        }
                    }
                }
            }

            // Section collision flags & bounds
            var rd = sm.RenderData;
            float[] boundsOrigin = rd?.Bounds != null ? new[] { rd.Bounds.Origin.X, rd.Bounds.Origin.Y, rd.Bounds.Origin.Z } : new float[3];
            float[] boundsExtent = rd?.Bounds != null ? new[] { rd.Bounds.BoxExtent.X, rd.Bounds.BoxExtent.Y, rd.Bounds.BoxExtent.Z } : new float[3];
            int lod0Tris = (rd?.LODs != null && rd.LODs.Length > 0 && rd.LODs[0].IndexBuffer != null) ? rd.LODs[0].IndexBuffer.Length / 3 : 0;

            var metaObj = new
            {
                hash = h16,
                meshPath = meshObjPath,
                pkgPath,
                name = sm.Name,
                hasGlb = File.Exists(glbPath),
                lod0Tris,
                boundsOrigin,
                boundsExtent,
                materials = matSlots,
                physics = new
                {
                    traceFlag,
                    hasPhysxObj,
                    boxes,
                    spheres,
                    sphyls,
                    convexes
                }
            };
            File.WriteAllText(metaPath, JsonConvert.SerializeObject(metaObj));
            meshIndex[meshObjPath] = new { hash = h16, name = sm.Name, hasGlb = File.Exists(glbPath), lod0Tris, hasPhysxObj, simpleCount = boxes.Count + spheres.Count + sphyls.Count + convexes.Count, traceFlag };
            Interlocked.Increment(ref mOk);
        }
        catch { Interlocked.Increment(ref mErr); }

        int d = Interlocked.Increment(ref mDone);
        if (d % 250 == 0 || d == meshList.Count)
            Console.WriteLine($"  Meshes {d}/{meshList.Count} ({sw.Elapsed.TotalSeconds:F1}s) | ok={mOk} err={mErr} physxTri={mPhysx} uniqueMats={matSet.Count}");
    });
    File.WriteAllText(Path.Combine(assetsDir, "mesh_index.json"), JsonConvert.SerializeObject(meshIndex, Formatting.Indented));

    // 4. Extract full Material metadata + collect all unique Texture2D paths
    Console.WriteLine($"=== 4. EXTRACTING {matSet.Count:N0} MATERIAL METADATA ===");
    var matMeta = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    var texSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    var matList = matSet.Keys.OrderBy(x => x).ToList();
    int matDone = 0;

    Parallel.ForEach(matList, new ParallelOptions { MaxDegreeOfParallelism = 8 }, mpath =>
    {
        try
        {
            string pkgPath = ObjPathToPkg(mpath);
            if (!provider.Files.ContainsKey(pkgPath)) return;
            var matObj = provider.LoadPackage(pkgPath).GetExports().OfType<UMaterialInterface>().FirstOrDefault();
            if (matObj == null) return;

            var parentChain = new List<string>();
            var scalars = new Dictionary<string, float>(StringComparer.OrdinalIgnoreCase);
            var vectors = new Dictionary<string, JToken>(StringComparer.OrdinalIgnoreCase);
            var switches = new Dictionary<string, bool>(StringComparer.OrdinalIgnoreCase);
            var textures = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            string blendMode = "BLEND_Opaque";
            bool twoSided = false;
            float opacityClip = 0.3333f;

            UMaterialInterface? cur = matObj;
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            while (cur != null && seen.Add(cur.GetPathName()))
            {
                parentChain.Add(cur.Name);
                var j = JObject.Parse(JsonConvert.SerializeObject(cur));
                var props = j["Properties"] as JObject;
                if (props != null)
                {
                    if (blendMode == "BLEND_Opaque")
                    {
                        var bm = props["BlendMode"]?.ToString() ?? props["BasePropertyOverrides"]?["BlendMode"]?.ToString();
                        if (!string.IsNullOrEmpty(bm)) blendMode = bm;
                    }
                    if (!twoSided)
                    {
                        if ((bool?)props["TwoSided"] == true || (bool?)props["BasePropertyOverrides"]?["TwoSided"] == true)
                            twoSided = true;
                    }
                    if (props["OpacityMaskClipValue"] != null) opacityClip = (float)props["OpacityMaskClipValue"]!;
                    else if (props["BasePropertyOverrides"]?["OpacityMaskClipValue"] != null) opacityClip = (float)props["BasePropertyOverrides"]!["OpacityMaskClipValue"]!;

                    if (props["ScalarParameterValues"] is JArray spv)
                        foreach (var e in spv)
                        {
                            string pn = (string?)e["ParameterInfo"]?["Name"] ?? "";
                            if (!string.IsNullOrEmpty(pn) && !scalars.ContainsKey(pn) && e["ParameterValue"] != null)
                                scalars[pn] = (float)e["ParameterValue"]!;
                        }
                    if (props["VectorParameterValues"] is JArray vpv)
                        foreach (var e in vpv)
                        {
                            string pn = (string?)e["ParameterInfo"]?["Name"] ?? "";
                            if (!string.IsNullOrEmpty(pn) && !vectors.ContainsKey(pn) && e["ParameterValue"] != null)
                                vectors[pn] = e["ParameterValue"]!;
                        }
                    if (props["StaticParameters"]?["StaticSwitchParameters"] is JArray ssw)
                        foreach (var e in ssw)
                        {
                            string pn = (string?)e["ParameterInfo"]?["Name"] ?? "";
                            if (!string.IsNullOrEmpty(pn) && !switches.ContainsKey(pn) && e["Value"] != null)
                                switches[pn] = (bool)e["Value"]!;
                        }
                    if (props["TextureParameterValues"] is JArray tpv)
                        foreach (var e in tpv)
                        {
                            string pn = (string?)e["ParameterInfo"]?["Name"] ?? "";
                            string tp = (string?)e["ParameterValue"]?["ObjectPath"] ?? "";
                            if (!string.IsNullOrEmpty(pn) && !string.IsNullOrEmpty(tp) && !textures.ContainsKey(pn))
                            {
                                textures[pn] = tp;
                                texSet.TryAdd(tp, 0);
                            }
                        }
                }
                cur = (cur is UMaterialInstance mi) ? mi.Parent?.Load<UMaterialInterface>() : null;
            }
            matMeta[mpath] = new { hash = Hash16(mpath), name = matObj.Name, blendMode, twoSided, opacityClip, parentChain, scalars, vectors, switches, textures };
        }
        catch { }
        int d = Interlocked.Increment(ref matDone);
        if (d % 400 == 0 || d == matList.Count)
            Console.WriteLine($"  Materials {d}/{matList.Count} ({sw.Elapsed.TotalSeconds:F1}s) | uniqueTex={texSet.Count}");
    });
    File.WriteAllText(Path.Combine(assetsDir, "materials_meta.json"), JsonConvert.SerializeObject(matMeta, Formatting.Indented));

    // 5. Parallel-decode every unique Texture2D -> PNG (deduped by hash16!)
    Console.WriteLine($"=== 5. DECODING {texSet.Count:N0} UNIQUE TEXTURES ===");
    var texIndex = new ConcurrentDictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    var texList = texSet.Keys.OrderBy(x => x).ToList();
    int tDone = 0, tOk = 0, tErr = 0;

    Parallel.ForEach(texList, new ParallelOptions { MaxDegreeOfParallelism = Math.Max(4, Environment.ProcessorCount / 2) }, tpath =>
    {
        string th = Hash16(tpath);
        string pngPath = Path.Combine(texDir, th + ".png");
        try
        {
            if (File.Exists(pngPath))
            {
                texIndex[tpath] = th + ".png";
                Interlocked.Increment(ref tOk);
            }
            else
            {
                string pkgPath = ObjPathToPkg(tpath);
                if (provider.Files.ContainsKey(pkgPath))
                {
                    var tex = provider.LoadPackage(pkgPath).GetExports().OfType<UTexture2D>().FirstOrDefault();
                    if (tex != null && DecodeTextureToPng(tex, pngPath))
                    {
                        texIndex[tpath] = th + ".png";
                        Interlocked.Increment(ref tOk);
                    }
                    else Interlocked.Increment(ref tErr);
                }
                else Interlocked.Increment(ref tErr);
            }
        }
        catch { Interlocked.Increment(ref tErr); }
        int d = Interlocked.Increment(ref tDone);
        if (d % 500 == 0 || d == texList.Count)
            Console.WriteLine($"  Textures {d}/{texList.Count} ({sw.Elapsed.TotalSeconds:F1}s) | ok={tOk} err={tErr}");
    });
    File.WriteAllText(Path.Combine(assetsDir, "texture_index.json"), JsonConvert.SerializeObject(texIndex, Formatting.Indented));
    Console.WriteLine($"DONE export-assets in {sw.Elapsed.TotalSeconds:F1}s! meshes={mOk}/{meshList.Count} (physxTri={mPhysx}), mats={matMeta.Count}/{matList.Count}, textures={tOk}/{texList.Count}");
}
else if (mode == "extract-fix")
{
    var sw = Stopwatch.StartNew();
    string exDir = Path.Combine(outRoot, "extracted");
    string assetsDir = Path.Combine(outRoot, "assets");
    string meshDir = Path.Combine(assetsDir, "meshes");
    string texDir = Path.Combine(assetsDir, "textures");
    Directory.CreateDirectory(meshDir);
    Directory.CreateDirectory(texDir);

    static string Hash16(string s) => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(s.ToLowerInvariant()))).ToLowerInvariant()[..16];
    static string ObjPathToPkg(string objPath)
    {
        var p = objPath.Contains('.') ? objPath[..objPath.LastIndexOf('.')] : objPath;
        if (p.StartsWith("/Game/", StringComparison.OrdinalIgnoreCase))
            p = "DeltaForce/Content/" + p[6..];
        else if (p.StartsWith("/Engine/", StringComparison.OrdinalIgnoreCase))
            p = "Engine/Content/" + p[8..];
        if (!p.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase)) p += ".uasset";
        return p;
    }

    // 1. FOLIAGE (Tree + Bushes + DecorationFoliage): inspect actual AssetPathTemplate & matching files in provider!
    Console.WriteLine("=== 1. FIXING FOLIAGE STREAMER (TREES & BUSHES) ===");
    var foliageOut = new List<object>();
    var newMeshSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    var folStreamerUmaps = provider.Files.Keys
        .Where(k => k.EndsWith(".umap", StringComparison.OrdinalIgnoreCase) &&
                    (k.Contains("BuildMaps_HD/Dam_Iris_Long3/Runtime/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("BuildMaps_HD/Dam_Iris_Underground/Runtime/", StringComparison.OrdinalIgnoreCase)) &&
                    (k.Contains("/Tree/", StringComparison.OrdinalIgnoreCase) || k.Contains("/Bushes/", StringComparison.OrdinalIgnoreCase)))
        .OrderBy(k => k).ToList();

    foreach (var fu in folStreamerUmaps)
    {
        var pkg = provider.LoadPackage(fu) as Package;
        if (pkg == null) continue;
        foreach (var l in pkg.ExportsLazy)
        {
            UObject obj; try { obj = l.Value; } catch { continue; }
            if (obj.ExportType != "FoliageAssetsStreamer") continue;
            var j = JObject.Parse(JsonConvert.SerializeObject(obj));
            var props = j["Properties"] as JObject;
            string tmpl = props?["AssetPathTemplate"]?.ToString() ?? "";
            var assets = props?["Assets"] as JArray;
            string kind = fu.Contains("/Tree/", StringComparison.OrdinalIgnoreCase) ? "tree" : "bush";
            Console.WriteLine($"  Streamer {Path.GetFileName(fu)}: tmpl='{tmpl}', assets={assets?.Count ?? 0}");
            if (assets == null || string.IsNullOrEmpty(tmpl)) continue;

            // Find actual files in the same directory to see exact naming pattern
            string tmplDir = tmpl.Replace("/Game/", "DeltaForce/Content/");
            int slash = tmplDir.LastIndexOf('/');
            string dirPrefix = slash > 0 ? tmplDir[..(slash + 1)] : "";
            var sampleFiles = provider.Files.Keys.Where(k => k.StartsWith(dirPrefix, StringComparison.OrdinalIgnoreCase) && k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase)).Take(5).ToList();
            Console.WriteLine($"    dirPrefix='{dirPrefix}' sampleFiles={sampleFiles.Count}: " + string.Join(", ", sampleFiles.Select(Path.GetFileName)));

            // Load EVERY foliage tile .uasset in that folder!
            var tileFiles = provider.Files.Keys
                .Where(k => k.StartsWith(dirPrefix, StringComparison.OrdinalIgnoreCase) && k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase))
                .OrderBy(k => k).ToList();
            int tileOk = 0, ismCount = 0;
            foreach (var uasset in tileFiles)
            {
                try
                {
                    var fpkg = provider.LoadPackage(uasset) as Package;
                    if (fpkg == null) continue;
                    bool hadAny = false;
                    foreach (var fl in fpkg.ExportsLazy)
                    {
                        UObject fobj; try { fobj = fl.Value; } catch { continue; }
                        if (fobj is UInstancedStaticMeshComponent fism && fism.PerInstanceSMData != null && fism.PerInstanceSMData.Length > 0)
                        {
                            var mp = fism.GetStaticMesh()?.ResolvedObject?.GetPathName();
                            if (string.IsNullOrEmpty(mp)) continue;
                            var cw = ComposeChain(fism);
                            foreach (var inst in fism.PerInstanceSMData)
                            {
                                var wt = inst.TransformData * cw;
                                var r = wt.Rotator();
                                if (wt.Translation.X < 295000 || wt.Translation.X > 425000 || wt.Translation.Y < -825000 || wt.Translation.Y > -705000) continue;
                                foliageOut.Add(new { scope = "foliage", layer = kind, mesh = mp, pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z }, rot = new[] { r.Pitch, r.Yaw, r.Roll }, scale = new[] { wt.Scale3D.X, wt.Scale3D.Y, wt.Scale3D.Z } });
                                newMeshSet.TryAdd(mp, 0);
                                hadAny = true;
                            }
                            ismCount++;
                        }
                        else if (fobj is UStaticMeshComponent fsmc)
                        {
                            var mp = fsmc.GetStaticMesh()?.ResolvedObject?.GetPathName();
                            if (string.IsNullOrEmpty(mp)) continue;
                            var wt = ComposeChain(fsmc);
                            if (wt.Translation.X < 295000 || wt.Translation.X > 425000 || wt.Translation.Y < -825000 || wt.Translation.Y > -705000) continue;
                            var r = wt.Rotator();
                            foliageOut.Add(new { scope = "foliage", layer = kind, mesh = mp, pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z }, rot = new[] { r.Pitch, r.Yaw, r.Roll }, scale = new[] { wt.Scale3D.X, wt.Scale3D.Y, wt.Scale3D.Z } });
                            newMeshSet.TryAdd(mp, 0);
                            hadAny = true;
                        }
                        else if (fobj.ExportType.Contains("Foliage", StringComparison.OrdinalIgnoreCase) && tileOk == 0 && ismCount == 0)
                        {
                            var fj = JObject.Parse(JsonConvert.SerializeObject(fobj));
                            var fp = fj["Properties"] as JObject;
                            Console.WriteLine($"    [DEBUG tile={Path.GetFileName(uasset)}] {fobj.ExportType} '{fobj.Name}' props: " + string.Join(",", (fp?.Properties().Select(p => p.Name) ?? Array.Empty<string>()).Take(12)));
                        }
                    }
                    if (hadAny) tileOk++;
                }
                catch { }
            }
            Console.WriteLine($"    Result ({kind}): tileFiles={tileFiles.Count}, tileOk={tileOk}, ismCount={ismCount}, foliageTotal={foliageOut.Count:N0}");
        }
    }
    File.WriteAllText(Path.Combine(exDir, "foliage_placements.json"), JsonConvert.SerializeObject(foliageOut));

    // 2. EXTRACT INTERACTOR VISUAL STATIC MESHES (DOORS, TRUCK GLASS PANELS) + ZIPLINE ENDPOINTS + LOOSE LOOT + INTERIOR LIGHTS
    Console.WriteLine("=== 2. EXTRACTING INTERACTOR MESHES, ZIPLINE ENDPOINTS, LOOSE LOOT & LIGHTS ===");
    var interactorMeshes = new ConcurrentBag<object>();
    var ziplineDetails = new ConcurrentBag<object>();
    var looseLootPoints = new ConcurrentBag<object>();
    var interiorLights = new ConcurrentBag<object>();

    // Inspect BP CDO static mesh cache for door/vehicle glass BPs
    var bpMeshCache = new ConcurrentDictionary<string, List<(string MeshPath, FTransform RelTr)>>(StringComparer.OrdinalIgnoreCase);

    List<(string MeshPath, FTransform RelTr)> GetBlueprintMeshes(Package pkg, FPackageIndex? clsIdx)
    {
        if (clsIdx == null || clsIdx.IsNull) return new();
        string? clsPath = clsIdx.ResolvedObject?.GetPathName();
        if (string.IsNullOrEmpty(clsPath)) return new();
        return bpMeshCache.GetOrAdd(clsPath, key =>
        {
            var list = new List<(string, FTransform)>();
            try
            {
                string bpPkgPath = ObjPathToPkg(key);
                if (!provider.Files.ContainsKey(bpPkgPath)) return list;
                var bpPkg = provider.LoadPackage(bpPkgPath) as Package;
                if (bpPkg == null) return list;
                foreach (var bl in bpPkg.ExportsLazy)
                {
                    UObject bo; try { bo = bl.Value; } catch { continue; }
                    if (bo is UStaticMeshComponent bsmc)
                    {
                        var mp = bsmc.GetStaticMesh()?.ResolvedObject?.GetPathName();
                        if (!string.IsNullOrEmpty(mp))
                        {
                            var scl = bsmc.RelativeScale3D;
                            if (scl.X == 0 && scl.Y == 0 && scl.Z == 0) scl = FVector.OneVector;
                            list.Add((mp, new FTransform(bsmc.RelativeRotation.Quaternion(), bsmc.RelativeLocation, scl)));
                        }
                    }
                }
            }
            catch { }
            return list;
        });
    }

    var allDamUmaps = provider.Files.Keys
        .Where(k => k.EndsWith(".umap", StringComparison.OrdinalIgnoreCase) && k.Contains("Dam_Iris", StringComparison.OrdinalIgnoreCase) && !k.Contains("/QA/", StringComparison.OrdinalIgnoreCase))
        .OrderBy(k => k).ToList();

    var lightUmaps = allDamUmaps.Where(u =>
        u.Contains("Light", StringComparison.OrdinalIgnoreCase) ||
        u.Contains("Lighting", StringComparison.OrdinalIgnoreCase) ||
        u.Contains("ClientConfig", StringComparison.OrdinalIgnoreCase) ||
        u.Contains("Underground", StringComparison.OrdinalIgnoreCase)).ToList();
    Console.WriteLine($"  Candidate light/config umaps: {lightUmaps.Count}");

    var gpAndCfgUmaps = allDamUmaps.Where(u =>
        u.Contains("/InterActors/", StringComparison.OrdinalIgnoreCase) ||
        u.Contains("/InterActors_HD/", StringComparison.OrdinalIgnoreCase) ||
        u.Contains("/GameplayConfig/", StringComparison.OrdinalIgnoreCase) ||
        u.Contains("/Loot/", StringComparison.OrdinalIgnoreCase) ||
        u.Contains("/InnerLoot/", StringComparison.OrdinalIgnoreCase)).ToList();
    Console.WriteLine($"  Gameplay/InterActor/Loot umaps: {gpAndCfgUmaps.Count}");

    Parallel.ForEach(gpAndCfgUmaps, new ParallelOptions { MaxDegreeOfParallelism = 8 }, u =>
    {
        try
        {
            var pkg = provider.LoadPackage(u) as Package;
            if (pkg == null) return;
            foreach (var l in pkg.ExportsLazy)
            {
                UObject obj; try { obj = l.Value; } catch { continue; }
                string et = obj.ExportType;
                string etl = et.ToLowerInvariant();

                // Zipline components (RopeGreenPoint / RopeRedPointExit / Zipline)
                if (obj is USceneComponent zsc && obj.Outer != null)
                {
                    string outerType = obj.Outer.Class?.Name.Text ?? "";
                    if (outerType.Contains("Zipline", StringComparison.OrdinalIgnoreCase) ||
                        obj.Name.Contains("Rope", StringComparison.OrdinalIgnoreCase) ||
                        obj.Name.Contains("Zip", StringComparison.OrdinalIgnoreCase))
                    {
                        var wt = ComposeChain(zsc);
                        var r = wt.Rotator();
                        ziplineDetails.Add(new
                        {
                            umap = u,
                            actor = obj.Outer.Name.Text,
                            actorType = outerType,
                            comp = obj.Name,
                            compType = et,
                            pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z },
                            rot = new[] { r.Pitch, r.Yaw, r.Roll }
                        });
                    }
                }

                // Loose loot spawn points (InventoryItem / Pickup / ItemSpawn / LootSpawn / LootPoint / FallingItem / GenerateItem)
                if (etl.Contains("loot") || etl.Contains("pickup") || etl.Contains("itemspawn") || etl.Contains("spawnpoint") || etl.Contains("dropitem") || etl.Contains("collectpoint") || etl.Contains("generateitem") || etl.Contains("goods"))
                {
                    if (!et.EndsWith("Component"))
                    {
                        float[]? pos = null, rot = null;
                        if (obj.TryGetValue(out FPackageIndex rcIdx, "RootComponent") && rcIdx != null && !rcIdx.IsNull)
                        {
                            try
                            {
                                var rc = rcIdx.Load<USceneComponent>();
                                if (rc != null)
                                {
                                    var wt = ComposeChain(rc);
                                    var r = wt.Rotator();
                                    pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z };
                                    rot = new[] { r.Pitch, r.Yaw, r.Roll };
                                }
                            }
                            catch { }
                        }
                        if (pos != null)
                        {
                            var j = JObject.Parse(JsonConvert.SerializeObject(obj));
                            var props = j["Properties"] as JObject;
                            var keep = new Dictionary<string, string>();
                            if (props != null)
                                foreach (var p in props.Properties())
                                    if (p.Name is not ("RootComponent" or "InstanceComponents" or "BlueprintCreatedComponents" or "PrimaryActorTick"))
                                    {
                                        var s = p.Value.ToString();
                                        if (s.Length < 200) keep[p.Name] = s;
                                    }
                            looseLootPoints.Add(new { umap = u, name = obj.Name, type = et, pos, rot, props = keep });
                        }
                    }
                }

                // Doors & Vehicle Glass/Panels visual static meshes (from instance StaticMeshComponent OR BP CDO!)
                if (!et.EndsWith("Component") &&
                    (etl.Contains("rotatedoor") || etl.Contains("_door_") || etl.Contains("glass") || etl.Contains("containertruck") || etl.Contains("pickuptruck") || etl.Contains("truckvehicle")))
                {
                    if (obj.TryGetValue(out FPackageIndex rcIdx, "RootComponent") && rcIdx != null && !rcIdx.IsNull)
                    {
                        try
                        {
                            var rc = rcIdx.Load<USceneComponent>();
                            if (rc != null)
                            {
                                var rootWt = ComposeChain(rc);
                                var clsIdx = obj.Class != null ? new FPackageIndex(pkg, 0) : null;
                                // First check Blueprint Class meshes via Class index on export
                                var em = pkg.ExportMap.FirstOrDefault(x => x.ObjectName.Text == obj.Name);
                                var bpMeshes = em != null ? GetBlueprintMeshes(pkg, em.ClassIndex) : new();
                                foreach (var (mp, relTr) in bpMeshes)
                                {
                                    var wt = relTr * rootWt;
                                    var r = wt.Rotator();
                                    interactorMeshes.Add(new
                                    {
                                        umap = u, actor = obj.Name, actorType = et, mesh = mp,
                                        pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z },
                                        rot = new[] { r.Pitch, r.Yaw, r.Roll },
                                        scale = new[] { wt.Scale3D.X, wt.Scale3D.Y, wt.Scale3D.Z }
                                    });
                                    newMeshSet.TryAdd(mp, 0);
                                }
                            }
                        }
                        catch { }
                    }
                }
            }
        }
        catch { }
    });

    // Also extract UE4 PointLight / SpotLight / RectLight from lighting & underground sublevels!
    Parallel.ForEach(lightUmaps, new ParallelOptions { MaxDegreeOfParallelism = 8 }, u =>
    {
        try
        {
            var pkg = provider.LoadPackage(u) as Package;
            if (pkg == null) return;
            foreach (var l in pkg.ExportsLazy)
            {
                UObject obj; try { obj = l.Value; } catch { continue; }
                string et = obj.ExportType;
                if (et is "PointLightComponent" or "SpotLightComponent" or "RectLightComponent")
                {
                    if (obj is USceneComponent lsc)
                    {
                        var wt = ComposeChain(lsc);
                        if (wt.Translation.X < 295000 || wt.Translation.X > 425000 || wt.Translation.Y < -825000 || wt.Translation.Y > -705000) continue;
                        var j = JObject.Parse(JsonConvert.SerializeObject(obj));
                        var props = j["Properties"] as JObject;
                        float intensity = (float)(props?["Intensity"] ?? 1000.0);
                        float atten = (float)(props?["AttenuationRadius"] ?? 800.0);
                        var lc = props?["LightColor"];
                        int cr = (int)(lc?["R"] ?? 255), cg = (int)(lc?["G"] ?? 240), cb = (int)(lc?["B"] ?? 220);
                        bool visible = (bool)(props?["bVisible"] ?? true);
                        if (!visible || intensity <= 0.1f) continue;
                        interiorLights.Add(new
                        {
                            umap = u, name = obj.Outer?.Name.Text ?? obj.Name, type = et,
                            pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z },
                            intensity, atten, color = new[] { cr, cg, cb }
                        });
                    }
                }
            }
        }
        catch { }
    });

    File.WriteAllText(Path.Combine(exDir, "interactor_meshes.json"), JsonConvert.SerializeObject(interactorMeshes.ToArray()));
    File.WriteAllText(Path.Combine(exDir, "zipline_details.json"), JsonConvert.SerializeObject(ziplineDetails.ToArray(), Formatting.Indented));
    File.WriteAllText(Path.Combine(exDir, "loose_loot_actors.json"), JsonConvert.SerializeObject(looseLootPoints.ToArray(), Formatting.Indented));
    File.WriteAllText(Path.Combine(exDir, "interior_lights.json"), JsonConvert.SerializeObject(interiorLights.ToArray()));
    Console.WriteLine($"  InterActor meshes={interactorMeshes.Count:N0}, zipline comps={ziplineDetails.Count}, looseLoot={looseLootPoints.Count}, lights={interiorLights.Count:N0}");

    // 3. SEARCH FOR ZERO DAM MINIMAP / RADAR WORLD BOUNDS + LOOSE LOOT DATATABLES!
    Console.WriteLine("=== 3. SEARCHING FOR ZERO DAM RADAR CONFIG & LOOT TABLES ===");
    var cfgHits = provider.Files.Keys
        .Where(k => k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) &&
                    ((k.Contains("Map", StringComparison.OrdinalIgnoreCase) && (k.Contains("Config", StringComparison.OrdinalIgnoreCase) || k.Contains("MiniMap", StringComparison.OrdinalIgnoreCase) || k.Contains("BigMap", StringComparison.OrdinalIgnoreCase))) ||
                     (k.Contains("Dam", StringComparison.OrdinalIgnoreCase) && (k.Contains("MapInfo", StringComparison.OrdinalIgnoreCase) || k.Contains("Loot", StringComparison.OrdinalIgnoreCase)))))
        .OrderBy(k => k).Take(80).ToList();
    File.WriteAllLines(Path.Combine(exDir, "map_config_candidates.txt"), cfgHits);
    Console.WriteLine($"  Found {cfgHits.Count} MapConfig/Loot candidate uassets (saved to map_config_candidates.txt)");
    foreach (var ck in cfgHits.Where(x => x.Contains("Map", StringComparison.OrdinalIgnoreCase) && x.Contains("Table", StringComparison.OrdinalIgnoreCase) || x.Contains("MapInfo", StringComparison.OrdinalIgnoreCase) || x.Contains("MiniMap", StringComparison.OrdinalIgnoreCase)).Take(15))
        Console.WriteLine($"    {ck}");

    // 4. EXPORT ANY NEW MESHES (FOLIAGE + INTERACTORS) & FIX ALL MISSING MATERIALS + GENERATE texture_meta.json!
    Console.WriteLine($"=== 4. EXPORTING NEW MESHES ({newMeshSet.Count}) + MISSING MATERIALS + TEXTURE_META ===");
    var existingMeshIdx = JsonConvert.DeserializeObject<Dictionary<string, JObject>>(File.ReadAllText(Path.Combine(assetsDir, "mesh_index.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    var existingMatMeta = JsonConvert.DeserializeObject<Dictionary<string, JObject>>(File.ReadAllText(Path.Combine(assetsDir, "materials_meta.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    var existingTexIdx = JsonConvert.DeserializeObject<Dictionary<string, string>>(File.ReadAllText(Path.Combine(assetsDir, "texture_index.json"))) ?? new(StringComparer.OrdinalIgnoreCase);

    var toExportMeshes = newMeshSet.Keys.Where(m => !existingMeshIdx.ContainsKey(m)).OrderBy(x => x).ToList();
    var allMatSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    foreach (var k in existingMatMeta.Keys) allMatSet.TryAdd(k, 0);

    // Also gather ALL referenced material paths from existing mesh metas + placements overrideMats!
    foreach (var ln in File.ReadLines(Path.Combine(exDir, "placements.jsonl")))
    {
        var jo = JObject.Parse(ln);
        if (jo["overrideMats"] is JArray oma)
            foreach (var m in oma) { var s = m?.ToString(); if (!string.IsNullOrEmpty(s)) allMatSet.TryAdd(s, 0); }
    }
    foreach (var mdir in Directory.EnumerateDirectories(meshDir))
    {
        string mp = Path.Combine(mdir, "meta.json");
        if (!File.Exists(mp)) continue;
        try
        {
            var mj = JObject.Parse(File.ReadAllText(mp));
            if (mj["materials"] is JArray ma)
                foreach (var sl in ma) { var s = sl["material"]?.ToString(); if (!string.IsNullOrEmpty(s)) allMatSet.TryAdd(s, 0); }
        }
        catch { }
    }

    var exportOpts = new ExportOptions(meshFormat: EMeshFormat.Gltf2, meshQuality: EMeshQuality.Highest, exportMaterials: false, socketFormat: ESocketFormat.None, includeDisabledMeshSections: true);
    int nmOk = 0, nmErr = 0;
    var meshIdxConc = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    foreach (var kv in existingMeshIdx) meshIdxConc[kv.Key] = kv.Value;

    Parallel.ForEach(toExportMeshes, new ParallelOptions { MaxDegreeOfParallelism = 8 }, meshObjPath =>
    {
        string h16 = Hash16(meshObjPath);
        string mOutDir = Path.Combine(meshDir, h16);
        string glbPath = Path.Combine(mOutDir, $"{h16}.glb");
        string pkgPath = ObjPathToPkg(meshObjPath);
        try
        {
            if (!provider.Files.ContainsKey(pkgPath)) { Interlocked.Increment(ref nmErr); return; }
            var pkg = provider.LoadPackage(pkgPath) as Package;
            if (pkg == null) { Interlocked.Increment(ref nmErr); return; }
            UStaticMesh? sm = null; UBodySetup? body = null;
            foreach (var l in pkg.ExportsLazy)
            {
                UObject ex; try { ex = l.Value; } catch { continue; }
                if (sm == null && ex is UStaticMesh s) sm = s;
                if (body == null && ex is UBodySetup bs) body = bs;
            }
            if (sm == null) { Interlocked.Increment(ref nmErr); return; }
            Directory.CreateDirectory(mOutDir);
            if (!File.Exists(glbPath))
            {
                using var dto = new StaticMeshDto(sm, exportOpts);
                foreach (var f in new GltfMeshFormat().BuildStaticMesh(sm.Name, sm.GetPathName(), exportOpts, dto))
                    if (f.Extension.Equals("glb", StringComparison.OrdinalIgnoreCase)) { File.WriteAllBytes(glbPath, f.Data); break; }
            }
            var matSlots = new List<object>();
            if (sm.StaticMaterials != null)
            {
                for (int si = 0; si < sm.StaticMaterials.Length; si++)
                {
                    var slot = sm.StaticMaterials[si];
                    string? matPath = slot.MaterialInterface?.ResolvedObject?.GetPathName();
                    if (!string.IsNullOrEmpty(matPath)) allMatSet.TryAdd(matPath, 0);
                    matSlots.Add(new { slot = si, name = slot.MaterialSlotName?.Text ?? $"slot_{si}", material = matPath });
                }
            }
            var rd = sm.RenderData;
            int lod0Tris = (rd?.LODs != null && rd.LODs.Length > 0 && rd.LODs[0].IndexBuffer != null) ? rd.LODs[0].IndexBuffer.Length / 3 : 0;
            File.WriteAllText(Path.Combine(mOutDir, "meta.json"), JsonConvert.SerializeObject(new
            {
                hash = h16, meshPath = meshObjPath, pkgPath, name = sm.Name, hasGlb = File.Exists(glbPath), lod0Tris,
                materials = matSlots,
                physics = new { traceFlag = "UNSET_DEFAULT", hasPhysxObj = false, boxes = Array.Empty<object>(), spheres = Array.Empty<object>(), sphyls = Array.Empty<object>(), convexes = Array.Empty<object>() }
            }));
            meshIdxConc[meshObjPath] = new { hash = h16, name = sm.Name, hasGlb = File.Exists(glbPath), lod0Tris, hasPhysxObj = false, simpleCount = 0, traceFlag = "UNSET_DEFAULT" };
            Interlocked.Increment(ref nmOk);
        }
        catch { Interlocked.Increment(ref nmErr); }
    });
    File.WriteAllText(Path.Combine(assetsDir, "mesh_index.json"), JsonConvert.SerializeObject(meshIdxConc, Formatting.Indented));
    Console.WriteLine($"  New meshes exported: {nmOk}/{toExportMeshes.Count} (err={nmErr})");

    // Extract missing materials (including UVirtualMaterialInstanceConstant / /Engine/ / nested exports!)
    var matMetaConc = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    foreach (var kv in existingMatMeta) matMetaConc[kv.Key] = kv.Value;
    var missingMatList = allMatSet.Keys.Where(m => !matMetaConc.ContainsKey(m)).OrderBy(x => x).ToList();
    var texSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    foreach (var kv in existingTexIdx) texSet.TryAdd(kv.Key, 0);
    int fixedMats = 0, stillMissing = 0;

    Parallel.ForEach(missingMatList, new ParallelOptions { MaxDegreeOfParallelism = 8 }, mpath =>
    {
        try
        {
            string pkgPath = ObjPathToPkg(mpath);
            if (!provider.Files.ContainsKey(pkgPath)) { Interlocked.Increment(ref stillMissing); return; }
            var pkg = provider.LoadPackage(pkgPath) as Package;
            if (pkg == null) { Interlocked.Increment(ref stillMissing); return; }
            UMaterialInterface? matObj = null;
            foreach (var l in pkg.ExportsLazy)
            {
                UObject ex; try { ex = l.Value; } catch { continue; }
                if (ex is UMaterialInterface mi) { matObj = mi; break; }
            }
            if (matObj == null) { Interlocked.Increment(ref stillMissing); return; }

            var parentChain = new List<string>();
            var scalars = new Dictionary<string, float>(StringComparer.OrdinalIgnoreCase);
            var vectors = new Dictionary<string, JToken>(StringComparer.OrdinalIgnoreCase);
            var switches = new Dictionary<string, bool>(StringComparer.OrdinalIgnoreCase);
            var textures = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            string blendMode = "BLEND_Opaque";
            bool twoSided = false;
            float opacityClip = 0.3333f;

            UMaterialInterface? cur = matObj;
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            while (cur != null && seen.Add(cur.GetPathName()))
            {
                parentChain.Add(cur.Name);
                var j = JObject.Parse(JsonConvert.SerializeObject(cur));
                var props = j["Properties"] as JObject;
                if (props != null)
                {
                    if (blendMode == "BLEND_Opaque")
                    {
                        var bm = props["BlendMode"]?.ToString() ?? props["BasePropertyOverrides"]?["BlendMode"]?.ToString();
                        if (!string.IsNullOrEmpty(bm)) blendMode = bm;
                    }
                    if (!twoSided && ((bool?)props["TwoSided"] == true || (bool?)props["BasePropertyOverrides"]?["TwoSided"] == true))
                        twoSided = true;
                    if (props["OpacityMaskClipValue"] != null) opacityClip = (float)props["OpacityMaskClipValue"]!;
                    else if (props["BasePropertyOverrides"]?["OpacityMaskClipValue"] != null) opacityClip = (float)props["BasePropertyOverrides"]!["OpacityMaskClipValue"]!;

                    if (props["ScalarParameterValues"] is JArray spv)
                        foreach (var e in spv) { string pn = (string?)e["ParameterInfo"]?["Name"] ?? ""; if (!string.IsNullOrEmpty(pn) && !scalars.ContainsKey(pn) && e["ParameterValue"] != null) scalars[pn] = (float)e["ParameterValue"]!; }
                    if (props["VectorParameterValues"] is JArray vpv)
                        foreach (var e in vpv) { string pn = (string?)e["ParameterInfo"]?["Name"] ?? ""; if (!string.IsNullOrEmpty(pn) && !vectors.ContainsKey(pn) && e["ParameterValue"] != null) vectors[pn] = e["ParameterValue"]!; }
                    if (props["StaticParameters"]?["StaticSwitchParameters"] is JArray ssw)
                        foreach (var e in ssw) { string pn = (string?)e["ParameterInfo"]?["Name"] ?? ""; if (!string.IsNullOrEmpty(pn) && !switches.ContainsKey(pn) && e["Value"] != null) switches[pn] = (bool)e["Value"]!; }
                    if (props["TextureParameterValues"] is JArray tpv)
                        foreach (var e in tpv)
                        {
                            string pn = (string?)e["ParameterInfo"]?["Name"] ?? "";
                            string tp = (string?)e["ParameterValue"]?["ObjectPath"] ?? "";
                            if (!string.IsNullOrEmpty(pn) && !string.IsNullOrEmpty(tp) && !textures.ContainsKey(pn))
                            {
                                textures[pn] = tp;
                                texSet.TryAdd(tp, 0);
                            }
                        }
                }
                cur = (cur is UMaterialInstance mi) ? mi.Parent?.Load<UMaterialInterface>() : null;
            }
            matMetaConc[mpath] = new { hash = Hash16(mpath), name = matObj.Name, blendMode, twoSided, opacityClip, parentChain, scalars, vectors, switches, textures };
            Interlocked.Increment(ref fixedMats);
        }
        catch { Interlocked.Increment(ref stillMissing); }
    });
    File.WriteAllText(Path.Combine(assetsDir, "materials_meta.json"), JsonConvert.SerializeObject(matMetaConc, Formatting.Indented));
    Console.WriteLine($"  Missing materials recovered: {fixedMats}/{missingMatList.Count} (stillMissing={stillMissing}) | total mats={matMetaConc.Count}");

    // Decode any new textures + build texture_meta.json (srgb, format, width, height) for ALL textures!
    var texIdxConc = new ConcurrentDictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    foreach (var kv in existingTexIdx) texIdxConc[kv.Key] = kv.Value;
    var texMetaConc = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    int tmDone = 0;
    var allTexList = texSet.Keys.OrderBy(x => x).ToList();

    Parallel.ForEach(allTexList, new ParallelOptions { MaxDegreeOfParallelism = 8 }, tpath =>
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
                texIdxConc[tpath] = th + ".png";
                texMetaConc[tpath] = new
                {
                    file = th + ".png",
                    srgb = tex.SRGB,
                    format = tex.Format.ToString(),
                    width = tex.PlatformData?.SizeX ?? 0,
                    height = tex.PlatformData?.SizeY ?? 0
                };
            }
        }
        catch { }
        int d = Interlocked.Increment(ref tmDone);
        if (d % 1000 == 0 || d == allTexList.Count)
            Console.WriteLine($"  TexMeta {d}/{allTexList.Count} ({sw.Elapsed.TotalSeconds:F1}s) | meta={texMetaConc.Count}");
    });
    File.WriteAllText(Path.Combine(assetsDir, "texture_index.json"), JsonConvert.SerializeObject(texIdxConc, Formatting.Indented));
    File.WriteAllText(Path.Combine(assetsDir, "texture_meta.json"), JsonConvert.SerializeObject(texMetaConc, Formatting.Indented));
    Console.WriteLine($"DONE extract-fix in {sw.Elapsed.TotalSeconds:F1}s!");
}
else if (mode == "extract-foliage-probe")
{
    string exDir = Path.Combine(outRoot, "extracted");
    string assetsDir = Path.Combine(outRoot, "assets");
    static string ObjPathToPkg(string objPath)
    {
        var p = objPath.Contains('.') ? objPath[..objPath.LastIndexOf('.')] : objPath;
        if (p.StartsWith("/Game/", StringComparison.OrdinalIgnoreCase)) p = "DeltaForce/Content/" + p[6..];
        else if (p.StartsWith("/Engine/", StringComparison.OrdinalIgnoreCase)) p = "Engine/Content/" + p[8..];
        if (!p.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase)) p += ".uasset";
        return p;
    }

    // 1. Dump MapInfoConfig for Dam / Iris
    Console.WriteLine("=== MAP INFO CONFIG (DAM / IRIS) ===");
    var mapCfgs = provider.Files.Keys
        .Where(k => k.Contains("BluePrints/Map/MapInfoConfig/", StringComparison.OrdinalIgnoreCase) &&
                    k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) &&
                    (k.Contains("Dam", StringComparison.OrdinalIgnoreCase) || k.Contains("Iris", StringComparison.OrdinalIgnoreCase) || k.Contains("SOL", StringComparison.OrdinalIgnoreCase)))
        .OrderBy(k => k).ToList();
    foreach (var mc in mapCfgs) Console.WriteLine("  CFG: " + mc);
    var mapCfgOut = new List<object>();
    foreach (var mc in mapCfgs.Take(12))
    {
        try
        {
            var pkg = provider.LoadPackage(mc) as Package;
            if (pkg == null) continue;
            foreach (var l in pkg.ExportsLazy)
            {
                try
                {
                    var o = l.Value;
                    var j = JObject.Parse(JsonConvert.SerializeObject(o));
                    mapCfgOut.Add(new { file = mc, name = o.Name, type = o.ExportType, data = j });
                }
                catch { }
            }
        }
        catch { }
    }
    File.WriteAllText(Path.Combine(exDir, "dam_map_info_config.json"), JsonConvert.SerializeObject(mapCfgOut, Formatting.Indented));

    // 2. Inspect 1 OpenWorldFoliageAsset (Tree_X32_Y-59)
    Console.WriteLine("=== OPEN WORLD FOLIAGE ASSET SCHEMA ===");
    string sampleTree = "DeltaForce/Content/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/Tree/TreeStreamer/Tree_X32_Y-59.uasset";
    if (provider.Files.ContainsKey(sampleTree))
    {
        var pkg = provider.LoadPackage(sampleTree) as Package;
        if (pkg != null)
        {
            foreach (var l in pkg.ExportsLazy)
            {
                var o = l.Value;
                var js = JsonConvert.SerializeObject(o, Formatting.Indented);
                Console.WriteLine(js.Length > 2500 ? js[..2500] : js);
                File.WriteAllText(Path.Combine(exDir, "sample_tree_tile.json"), js);
            }
        }
    }

    // 3. Check why 412 materials were missing
    Console.WriteLine("=== SAMPLE MISSING MATERIALS ===");
    var existingMatMeta = JsonConvert.DeserializeObject<Dictionary<string, JObject>>(File.ReadAllText(Path.Combine(assetsDir, "materials_meta.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    var checkedN = 0;
    foreach (var ln in File.ReadLines(Path.Combine(exDir, "placements.jsonl")))
    {
        var jo = JObject.Parse(ln);
        if (jo["overrideMats"] is JArray oma)
        {
            foreach (var m in oma)
            {
                var s = m?.ToString();
                if (string.IsNullOrEmpty(s) || existingMatMeta.ContainsKey(s)) continue;
                string pkgPath = ObjPathToPkg(s);
                bool exists = provider.Files.ContainsKey(pkgPath);
                string exTypes = "";
                if (exists)
                {
                    try
                    {
                        var p = provider.LoadPackage(pkgPath) as Package;
                        exTypes = string.Join(",", p?.ExportsLazy.Select(x => { try { return x.Value.ExportType; } catch { return "ERR"; } }) ?? Array.Empty<string>());
                    }
                    catch (Exception ex) { exTypes = "EX:" + ex.Message; }
                }
                Console.WriteLine($"  MISS: {s} -> pkg={pkgPath} exists={exists} exports=[{exTypes}]");
                checkedN++;
                if (checkedN >= 15) break;
            }
        }
        if (checkedN >= 15) break;
    }
}
else if (mode == "extract-finish")
{
    var sw = Stopwatch.StartNew();
    string exDir = Path.Combine(outRoot, "extracted");
    string assetsDir = Path.Combine(outRoot, "assets");
    string meshDir = Path.Combine(assetsDir, "meshes");
    string texDir = Path.Combine(assetsDir, "textures");
    static string Hash16(string s) => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(s.ToLowerInvariant()))).ToLowerInvariant()[..16];
    static string ObjPathToPkg(string objPath)
    {
        var p = objPath.Contains('.') ? objPath[..objPath.LastIndexOf('.')] : objPath;
        if (p.StartsWith("/Game/", StringComparison.OrdinalIgnoreCase)) p = "DeltaForce/Content/" + p[6..];
        else if (p.StartsWith("/Engine/", StringComparison.OrdinalIgnoreCase)) p = "Engine/Content/" + p[8..];
        if (!p.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase)) p += ".uasset";
        return p;
    }

    // 1. EXTRACT TREES & BUSHES FROM OpenWorldFoliageAsset (PhysicsData.SerialBodyInstances + FoliageData -> Mesh)
    Console.WriteLine("=== 1. EXTRACTING TREES & BUSHES FROM OpenWorldFoliageAsset ===");
    var foliageTypeToMesh = new ConcurrentDictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    string? ResolveFoliageMesh(string sourcePath)
    {
        if (foliageTypeToMesh.TryGetValue(sourcePath, out var cached)) return cached;
        try
        {
            string pkgPath = ObjPathToPkg(sourcePath);
            if (!provider.Files.ContainsKey(pkgPath)) return null;
            var pkg = provider.LoadPackage(pkgPath) as Package;
            if (pkg == null) return null;
            foreach (var l in pkg.ExportsLazy)
            {
                UObject o; try { o = l.Value; } catch { continue; }
                var j = JObject.Parse(JsonConvert.SerializeObject(o));
                var mp = j["Properties"]?["Mesh"]?["ObjectPath"]?.ToString();
                if (!string.IsNullOrEmpty(mp))
                {
                    foliageTypeToMesh[sourcePath] = mp;
                    return mp;
                }
            }
        }
        catch { }
        return null;
    }

    var bodyNameToMesh = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    var foliageOut = new List<object>();
    var newMeshSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);

    foreach (var (kind, dirPrefix) in new[]
    {
        ("tree", "DeltaForce/Content/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/Tree/TreeStreamer/"),
        ("bush", "DeltaForce/Content/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/Bushes/BushesStreamer/"),
    })
    {
        var tileFiles = provider.Files.Keys
            .Where(k => k.StartsWith(dirPrefix, StringComparison.OrdinalIgnoreCase) && k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase))
            .OrderBy(k => k).ToList();
        int tilesWithInst = 0, instCount = 0;
        foreach (var tf in tileFiles)
        {
            try
            {
                var pkg = provider.LoadPackage(tf) as Package;
                if (pkg == null) continue;
                foreach (var l in pkg.ExportsLazy)
                {
                    UObject o; try { o = l.Value; } catch { continue; }
                    if (o.ExportType != "OpenWorldFoliageAsset") continue;
                    var j = JObject.Parse(JsonConvert.SerializeObject(o));
                    var props = j["Properties"] as JObject;
                    if (props == null) continue;
                    var bMin = props["Bounds"]?["Min"];
                    var bMax = props["Bounds"]?["Max"];
                    if (bMin == null || bMax == null) continue;
                    double cx = ((double)bMin["X"]! + (double)bMax["X"]!) * 0.5;
                    double cy = ((double)bMin["Y"]! + (double)bMax["Y"]!) * 0.5;
                    double cz = ((double)bMin["Z"]! + (double)bMax["Z"]!) * 0.5;
                    if (cx < 290000 || cx > 430000 || cy < -830000 || cy > -700000) continue;

                    // Map FoliageData SourcePath -> actual StaticMesh path & short stem
                    var localStemToMesh = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                    if (props["FoliageData"] is JArray fda)
                    {
                        foreach (var fd in fda)
                        {
                            string sp = fd["SourcePath"]?["AssetPathName"]?.ToString() ?? "";
                            if (string.IsNullOrEmpty(sp)) continue;
                            var mp = ResolveFoliageMesh(sp);
                            if (!string.IsNullOrEmpty(mp))
                            {
                                string stem = Path.GetFileNameWithoutExtension(mp.Split('.')[0]);
                                localStemToMesh[stem] = mp;
                                bodyNameToMesh[stem] = mp;
                            }
                        }
                    }

                    if (props["PhysicsData"]?["SerialBodyInstances"] is JArray sbi && sbi.Count > 0)
                    {
                        bool any = false;
                        foreach (var bi in sbi)
                        {
                            var loc = bi["Location"];
                            var rot = bi["Rotation"];
                            var scl = bi["Scaling"];
                            string bsName = bi["BodySetup"]?["ObjectName"]?.ToString() ?? "";
                            if (loc == null || string.IsNullOrEmpty(bsName)) continue;
                            // ObjectName looks like "PhysXSerialBodySetup'SM_TR_Olive_3m_HD_3104859819'"
                            int q1 = bsName.IndexOf('\''), q2 = bsName.LastIndexOf('\'');
                            string inner = (q1 >= 0 && q2 > q1) ? bsName[(q1 + 1)..q2] : bsName;
                            int lastUs = inner.LastIndexOf('_');
                            string meshStem = lastUs > 0 ? inner[..lastUs] : inner;

                            if (!localStemToMesh.TryGetValue(meshStem, out string? mp) && !bodyNameToMesh.TryGetValue(meshStem, out mp))
                            {
                                // Fallback: search provider for meshStem.uasset
                                var found = provider.Files.Keys.FirstOrDefault(k => k.EndsWith("/" + meshStem + ".uasset", StringComparison.OrdinalIgnoreCase));
                                if (found != null)
                                {
                                    mp = found[..^7] + "." + meshStem;
                                    bodyNameToMesh[meshStem] = mp;
                                }
                            }
                            if (string.IsNullOrEmpty(mp)) continue;

                            double wx = cx + (double)loc["X"]!;
                            double wy = cy + (double)loc["Y"]!;
                            double wz = cz + (double)loc["Z"]!;
                            if (wx < 295000 || wx > 425000 || wy < -825000 || wy > -705000) continue;

                            var quat = new FQuat((float)(rot?["X"] ?? 0), (float)(rot?["Y"] ?? 0), (float)(rot?["Z"] ?? 0), (float)(rot?["W"] ?? 1));
                            var r = quat.Rotator();
                            double sx = (double)(scl?["X"] ?? 1.0), sy = (double)(scl?["Y"] ?? 1.0), sz = (double)(scl?["Z"] ?? 1.0);
                            foliageOut.Add(new { scope = "foliage", layer = kind, mesh = mp, pos = new[] { wx, wy, wz }, rot = new[] { r.Pitch, r.Yaw, r.Roll }, scale = new[] { sx, sy, sz } });
                            newMeshSet.TryAdd(mp, 0);
                            instCount++;
                            any = true;
                        }
                        if (any) tilesWithInst++;
                    }
                }
            }
            catch { }
        }
        Console.WriteLine($"  {kind}: tilesWithInst={tilesWithInst}/{tileFiles.Count}, instances={instCount:N0}, uniqueTypes={foliageTypeToMesh.Count}");
    }
    File.WriteAllText(Path.Combine(exDir, "foliage_placements.json"), JsonConvert.SerializeObject(foliageOut));

    // 2. EXPORT NEW FOLIAGE MESHES
    var existingMeshIdx = JsonConvert.DeserializeObject<Dictionary<string, JObject>>(File.ReadAllText(Path.Combine(assetsDir, "mesh_index.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    var meshIdxConc = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    foreach (var kv in existingMeshIdx) meshIdxConc[kv.Key] = kv.Value;

    var allMatSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    var existingMatMeta = JsonConvert.DeserializeObject<Dictionary<string, JObject>>(File.ReadAllText(Path.Combine(assetsDir, "materials_meta.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    foreach (var k in existingMatMeta.Keys) allMatSet.TryAdd(k, 0);

    var toExportMeshes = newMeshSet.Keys.Where(m => !existingMeshIdx.ContainsKey(m)).OrderBy(x => x).ToList();
    var exportOpts = new ExportOptions(meshFormat: EMeshFormat.Gltf2, meshQuality: EMeshQuality.Highest, exportMaterials: false, socketFormat: ESocketFormat.None, includeDisabledMeshSections: true);
    int fmOk = 0, fmErr = 0;
    Parallel.ForEach(toExportMeshes, new ParallelOptions { MaxDegreeOfParallelism = 8 }, meshObjPath =>
    {
        string h16 = Hash16(meshObjPath);
        string mOutDir = Path.Combine(meshDir, h16);
        string glbPath = Path.Combine(mOutDir, $"{h16}.glb");
        string pkgPath = ObjPathToPkg(meshObjPath);
        try
        {
            if (!provider.Files.ContainsKey(pkgPath)) { Interlocked.Increment(ref fmErr); return; }
            var pkg = provider.LoadPackage(pkgPath) as Package;
            if (pkg == null) { Interlocked.Increment(ref fmErr); return; }
            UStaticMesh? sm = null;
            foreach (var l in pkg.ExportsLazy) { UObject ex; try { ex = l.Value; } catch { continue; } if (ex is UStaticMesh s) { sm = s; break; } }
            if (sm == null) { Interlocked.Increment(ref fmErr); return; }
            Directory.CreateDirectory(mOutDir);
            if (!File.Exists(glbPath))
            {
                using var dto = new StaticMeshDto(sm, exportOpts);
                foreach (var f in new GltfMeshFormat().BuildStaticMesh(sm.Name, sm.GetPathName(), exportOpts, dto))
                    if (f.Extension.Equals("glb", StringComparison.OrdinalIgnoreCase)) { File.WriteAllBytes(glbPath, f.Data); break; }
            }
            var matSlots = new List<object>();
            if (sm.StaticMaterials != null)
            {
                for (int si = 0; si < sm.StaticMaterials.Length; si++)
                {
                    var slot = sm.StaticMaterials[si];
                    string? matPath = slot.MaterialInterface?.ResolvedObject?.GetPathName();
                    if (!string.IsNullOrEmpty(matPath)) allMatSet.TryAdd(matPath, 0);
                    matSlots.Add(new { slot = si, name = slot.MaterialSlotName?.Text ?? $"slot_{si}", material = matPath });
                }
            }
            var rd = sm.RenderData;
            int lod0Tris = (rd?.LODs != null && rd.LODs.Length > 0 && rd.LODs[0].IndexBuffer != null) ? rd.LODs[0].IndexBuffer.Length / 3 : 0;
            File.WriteAllText(Path.Combine(mOutDir, "meta.json"), JsonConvert.SerializeObject(new
            {
                hash = h16, meshPath = meshObjPath, pkgPath, name = sm.Name, hasGlb = File.Exists(glbPath), lod0Tris,
                materials = matSlots,
                physics = new { traceFlag = "UNSET_DEFAULT", hasPhysxObj = false, boxes = Array.Empty<object>(), spheres = Array.Empty<object>(), sphyls = Array.Empty<object>(), convexes = Array.Empty<object>() }
            }));
            meshIdxConc[meshObjPath] = new { hash = h16, name = sm.Name, hasGlb = File.Exists(glbPath), lod0Tris, hasPhysxObj = false, simpleCount = 0, traceFlag = "UNSET_DEFAULT" };
            Interlocked.Increment(ref fmOk);
        }
        catch { Interlocked.Increment(ref fmErr); }
    });
    File.WriteAllText(Path.Combine(assetsDir, "mesh_index.json"), JsonConvert.SerializeObject(meshIdxConc, Formatting.Indented));
    Console.WriteLine($"  Foliage meshes exported: {fmOk}/{toExportMeshes.Count} (err={fmErr})");

    // 3. RECOVER ALL VirtualMaterialInstanceConstant & MISSING MATERIALS!
    Console.WriteLine("=== 3. RECOVERING ALL VirtualMaterialInstanceConstant MATERIALS ===");
    foreach (var ln in File.ReadLines(Path.Combine(exDir, "placements.jsonl")))
    {
        var jo = JObject.Parse(ln);
        if (jo["overrideMats"] is JArray oma)
            foreach (var m in oma) { var s = m?.ToString(); if (!string.IsNullOrEmpty(s)) allMatSet.TryAdd(s, 0); }
    }
    foreach (var mdir in Directory.EnumerateDirectories(meshDir))
    {
        string mp = Path.Combine(mdir, "meta.json");
        if (!File.Exists(mp)) continue;
        try
        {
            var mj = JObject.Parse(File.ReadAllText(mp));
            if (mj["materials"] is JArray ma)
                foreach (var sl in ma) { var s = sl["material"]?.ToString(); if (!string.IsNullOrEmpty(s)) allMatSet.TryAdd(s, 0); }
        }
        catch { }
    }

    var matMetaConc = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    foreach (var kv in existingMatMeta) matMetaConc[kv.Key] = kv.Value;
    var missingMatList = allMatSet.Keys.Where(m => !matMetaConc.ContainsKey(m)).OrderBy(x => x).ToList();
    var newTexSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    int recOk = 0, recErr = 0;

    Parallel.ForEach(missingMatList, new ParallelOptions { MaxDegreeOfParallelism = 8 }, mpath =>
    {
        try
        {
            string pkgPath = ObjPathToPkg(mpath);
            int exportIdx = -1;
            if (!provider.Files.ContainsKey(pkgPath))
            {
                string umapPath = pkgPath[..^7] + ".umap";
                if (provider.Files.ContainsKey(umapPath))
                {
                    pkgPath = umapPath;
                    int dot = mpath.LastIndexOf('.');
                    if (dot > 0 && int.TryParse(mpath[(dot + 1)..], out int parsedIdx))
                        exportIdx = parsedIdx;
                }
                else
                {
                    Interlocked.Increment(ref recErr);
                    return;
                }
            }
            var pkg = provider.LoadPackage(pkgPath) as Package;
            if (pkg == null) { Interlocked.Increment(ref recErr); return; }
            UObject? matObj = null;
            if (exportIdx >= 0 && exportIdx < pkg.ExportsLazy.Length)
            {
                try
                {
                    var ex = pkg.ExportsLazy[exportIdx].Value;
                    if (ex is UMaterialInterface || ex.ExportType.Contains("Material", StringComparison.OrdinalIgnoreCase))
                        matObj = ex;
                }
                catch { }
            }
            if (matObj == null)
            {
                foreach (var l in pkg.ExportsLazy)
                {
                    UObject ex; try { ex = l.Value; } catch { continue; }
                    if (ex is UMaterialInterface || ex.ExportType.Contains("Material", StringComparison.OrdinalIgnoreCase))
                    {
                        matObj = ex;
                        break;
                    }
                }
            }
            if (matObj == null) { Interlocked.Increment(ref recErr); return; }

            var parentChain = new List<string>();
            var scalars = new Dictionary<string, float>(StringComparer.OrdinalIgnoreCase);
            var vectors = new Dictionary<string, JToken>(StringComparer.OrdinalIgnoreCase);
            var switches = new Dictionary<string, bool>(StringComparer.OrdinalIgnoreCase);
            var textures = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            string blendMode = "BLEND_Opaque";
            bool twoSided = false;
            float opacityClip = 0.3333f;

            UObject? cur = matObj;
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            while (cur != null && seen.Add(cur.GetPathName()))
            {
                parentChain.Add(cur.Name);
                var j = JObject.Parse(JsonConvert.SerializeObject(cur));
                var props = j["Properties"] as JObject;
                if (props != null)
                {
                    if (blendMode == "BLEND_Opaque")
                    {
                        var bm = props["BlendMode"]?.ToString() ?? props["BasePropertyOverrides"]?["BlendMode"]?.ToString();
                        if (!string.IsNullOrEmpty(bm)) blendMode = bm;
                    }
                    if (!twoSided && ((bool?)props["TwoSided"] == true || (bool?)props["BasePropertyOverrides"]?["TwoSided"] == true))
                        twoSided = true;
                    if (props["OpacityMaskClipValue"] != null) opacityClip = (float)props["OpacityMaskClipValue"]!;
                    else if (props["BasePropertyOverrides"]?["OpacityMaskClipValue"] != null) opacityClip = (float)props["BasePropertyOverrides"]!["OpacityMaskClipValue"]!;

                    if (props["ScalarParameterValues"] is JArray spv)
                        foreach (var e in spv) { string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? ""; if (!string.IsNullOrEmpty(pn) && !scalars.ContainsKey(pn) && e["ParameterValue"] is JValue jv && jv.Value != null) scalars[pn] = Convert.ToSingle(jv.Value); }
                    if (props["VectorParameterValues"] is JArray vpv)
                        foreach (var e in vpv) { string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? ""; if (!string.IsNullOrEmpty(pn) && !vectors.ContainsKey(pn) && e["ParameterValue"] is JObject vo) vectors[pn] = vo; }
                    if ((props["StaticParameters"] as JObject)?["StaticSwitchParameters"] is JArray ssw)
                        foreach (var e in ssw) { string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? ""; if (!string.IsNullOrEmpty(pn) && !switches.ContainsKey(pn) && e["Value"] is JValue bv && bv.Value != null) switches[pn] = Convert.ToBoolean(bv.Value); }
                    if (props["TextureParameterValues"] is JArray tpv)
                        foreach (var e in tpv)
                        {
                            string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? "";
                            string tp = (string?)(e["ParameterValue"] as JObject)?["ObjectPath"] ?? "";
                            if (!string.IsNullOrEmpty(pn) && !string.IsNullOrEmpty(tp) && !textures.ContainsKey(pn))
                            {
                                textures[pn] = tp;
                                newTexSet.TryAdd(tp, 0);
                            }
                        }
                }
                UObject? nextParent = null;
                if (cur is UMaterialInstance mi)
                {
                    try { nextParent = mi.Parent?.Load(); } catch { }
                }
                else if (cur.TryGetValue(out FPackageIndex pIdx, "Parent") && pIdx != null && !pIdx.IsNull)
                {
                    try { nextParent = pIdx.Load(); } catch { }
                }
                cur = nextParent;
            }
            matMetaConc[mpath] = new { hash = Hash16(mpath), name = matObj.Name, blendMode, twoSided, opacityClip, parentChain, scalars, vectors, switches, textures };
            Interlocked.Increment(ref recOk);
        }
        catch (Exception ex) { int e = Interlocked.Increment(ref recErr); if (e <= 10) Console.WriteLine($"  REC_ERR [{mpath}]: {ex.GetType().Name}: {ex.Message}"); }
    });
    File.WriteAllText(Path.Combine(assetsDir, "materials_meta.json"), JsonConvert.SerializeObject(matMetaConc, Formatting.Indented));
    Console.WriteLine($"  Recovered materials: {recOk}/{missingMatList.Count} (err={recErr}) | total mats={matMetaConc.Count}");

    // Decode newly referenced textures + update texture_index.json & texture_meta.json
    var existingTexIdx = JsonConvert.DeserializeObject<Dictionary<string, string>>(File.ReadAllText(Path.Combine(assetsDir, "texture_index.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    var existingTexMeta = JsonConvert.DeserializeObject<Dictionary<string, JObject>>(File.ReadAllText(Path.Combine(assetsDir, "texture_meta.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    var texIdxConc = new ConcurrentDictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    var texMetaConc = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    foreach (var kv in existingTexIdx) texIdxConc[kv.Key] = kv.Value;
    foreach (var kv in existingTexMeta) texMetaConc[kv.Key] = kv.Value;

    var toDecodeTex = newTexSet.Keys.Where(t => !texMetaConc.ContainsKey(t)).OrderBy(x => x).ToList();
    int ntOk = 0, ntErr = 0;
    Parallel.ForEach(toDecodeTex, new ParallelOptions { MaxDegreeOfParallelism = 8 }, tpath =>
    {
        string th = Hash16(tpath);
        string pngPath = Path.Combine(texDir, th + ".png");
        try
        {
            string pkgPath = ObjPathToPkg(tpath);
            if (!provider.Files.ContainsKey(pkgPath)) { Interlocked.Increment(ref ntErr); return; }
            var tex = provider.LoadPackage(pkgPath).GetExports().OfType<UTexture2D>().FirstOrDefault();
            if (tex == null) { Interlocked.Increment(ref ntErr); return; }
            if (!File.Exists(pngPath)) DecodeTextureToPng(tex, pngPath);
            if (File.Exists(pngPath))
            {
                texIdxConc[tpath] = th + ".png";
                texMetaConc[tpath] = new { file = th + ".png", srgb = tex.SRGB, format = tex.Format.ToString(), width = tex.PlatformData?.SizeX ?? 0, height = tex.PlatformData?.SizeY ?? 0 };
                Interlocked.Increment(ref ntOk);
            }
            else Interlocked.Increment(ref ntErr);
        }
        catch { Interlocked.Increment(ref ntErr); }
    });
    File.WriteAllText(Path.Combine(assetsDir, "texture_index.json"), JsonConvert.SerializeObject(texIdxConc, Formatting.Indented));
    File.WriteAllText(Path.Combine(assetsDir, "texture_meta.json"), JsonConvert.SerializeObject(texMetaConc, Formatting.Indented));
    Console.WriteLine($"  New textures decoded: {ntOk}/{toDecodeTex.Count} (err={ntErr}) | total texMeta={texMetaConc.Count}");
    Console.WriteLine($"DONE extract-finish in {sw.Elapsed.TotalSeconds:F1}s!");
}
else if (mode == "extract-fix2")
{
    var sw = Stopwatch.StartNew();
    string exDir = Path.Combine(outRoot, "extracted");
    string assetsDir = Path.Combine(outRoot, "assets");
    string meshDir = Path.Combine(assetsDir, "meshes");
    string texDir = Path.Combine(assetsDir, "textures");
    static string Hash16(string s) => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(s.ToLowerInvariant()))).ToLowerInvariant()[..16];
    static string ObjPathToPkg(string objPath)
    {
        var p = objPath.Contains('.') ? objPath[..objPath.LastIndexOf('.')] : objPath;
        if (p.StartsWith("/Game/", StringComparison.OrdinalIgnoreCase)) p = "DeltaForce/Content/" + p[6..];
        else if (p.StartsWith("/Engine/", StringComparison.OrdinalIgnoreCase)) p = "Engine/Content/" + p[8..];
        if (!p.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase)) p += ".uasset";
        return p;
    }

    // 1. FIX FOLIAGE POSITIONS (use PhysicsData.Position instead of Bounds.Center!) + CHECK GRASS / DECORATIONFOLIAGE
    Console.WriteLine("=== 1. FIXING FOLIAGE (PhysicsData.Position) + SCANNING GRASS/DECOR ===");
    foreach (var sub in new[] { "/Grass/", "/DecorationFoliage/", "/Breakable/" })
    {
        var hits = provider.Files.Keys.Where(k => k.Contains("Dam_Iris", StringComparison.OrdinalIgnoreCase) && k.Contains(sub, StringComparison.OrdinalIgnoreCase)).Take(10).ToList();
        var total = provider.Files.Keys.Count(k => k.Contains("Dam_Iris", StringComparison.OrdinalIgnoreCase) && k.Contains(sub, StringComparison.OrdinalIgnoreCase));
        Console.WriteLine($"  Dam_Iris {sub}: total={total}, samples={string.Join(", ", hits.Select(Path.GetFileName))}");
    }

    var foliageTypeToMesh = new ConcurrentDictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    string? ResolveFoliageMesh(string sourcePath)
    {
        if (foliageTypeToMesh.TryGetValue(sourcePath, out var cached)) return cached;
        try
        {
            string pkgPath = ObjPathToPkg(sourcePath);
            if (!provider.Files.ContainsKey(pkgPath)) return null;
            var pkg = provider.LoadPackage(pkgPath) as Package;
            if (pkg == null) return null;
            foreach (var l in pkg.ExportsLazy)
            {
                UObject o; try { o = l.Value; } catch { continue; }
                if (o.TryGetValue(out FPackageIndex mIdx, "Mesh") && mIdx != null && !mIdx.IsNull)
                {
                    var mp = mIdx.ResolvedObject?.GetPathName();
                    if (!string.IsNullOrEmpty(mp)) { foliageTypeToMesh[sourcePath] = mp; return mp; }
                }
            }
        }
        catch { }
        return null;
    }

    var bodyNameToMesh = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    var foliageOut = new List<object>();
    var newMeshSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);

    foreach (var (kind, dirPrefix) in new[]
    {
        ("tree", "DeltaForce/Content/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/Tree/TreeStreamer/"),
        ("bush", "DeltaForce/Content/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/Bushes/BushesStreamer/"),
        ("decor", "DeltaForce/Content/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/DecorationFoliage/"),
        ("grass", "DeltaForce/Content/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/Grass/"),
    })
    {
        var tileFiles = provider.Files.Keys
            .Where(k => k.StartsWith(dirPrefix, StringComparison.OrdinalIgnoreCase) && k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase))
            .OrderBy(k => k).ToList();
        int tilesWithInst = 0, instCount = 0;
        foreach (var tf in tileFiles)
        {
            try
            {
                var pkg = provider.LoadPackage(tf) as Package;
                if (pkg == null) continue;
                foreach (var l in pkg.ExportsLazy)
                {
                    UObject o; try { o = l.Value; } catch { continue; }
                    if (o.ExportType != "OpenWorldFoliageAsset") continue;
                    var j = JObject.Parse(JsonConvert.SerializeObject(o));
                    var props = j["Properties"] as JObject;
                    if (props == null) continue;
                    // CRITICAL FIX: SerialBodyInstances.Location is relative to PhysicsData.Position, NOT Bounds.Center!
                    var physPos = props["PhysicsData"]?["Position"];
                    var bMin = props["Bounds"]?["Min"];
                    var bMax = props["Bounds"]?["Max"];
                    double cx, cy, cz;
                    if (physPos != null)
                    {
                        cx = (double)physPos["X"]!;
                        cy = (double)physPos["Y"]!;
                        cz = (double)physPos["Z"]!;
                    }
                    else if (bMin != null && bMax != null)
                    {
                        cx = ((double)bMin["X"]! + (double)bMax["X"]!) * 0.5;
                        cy = ((double)bMin["Y"]! + (double)bMax["Y"]!) * 0.5;
                        cz = ((double)bMin["Z"]! + (double)bMax["Z"]!) * 0.5;
                    }
                    else continue;
                    if (cx < 290000 || cx > 430000 || cy < -830000 || cy > -700000) continue;

                    var localStemToMesh = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                    if (props["FoliageData"] is JArray fda)
                    {
                        foreach (var fd in fda)
                        {
                            string sp = fd["SourcePath"]?["AssetPathName"]?.ToString() ?? "";
                            if (string.IsNullOrEmpty(sp)) continue;
                            var mp = ResolveFoliageMesh(sp);
                            if (!string.IsNullOrEmpty(mp))
                            {
                                string stem = Path.GetFileNameWithoutExtension(mp.Split('.')[0]);
                                localStemToMesh[stem] = mp;
                                bodyNameToMesh[stem] = mp;
                            }
                        }
                    }

                    if (props["PhysicsData"]?["SerialBodyInstances"] is JArray sbi && sbi.Count > 0)
                    {
                        bool any = false;
                        foreach (var bi in sbi)
                        {
                            var loc = bi["Location"];
                            var rot = bi["Rotation"];
                            var scl = bi["Scaling"];
                            string bsName = bi["BodySetup"]?["ObjectName"]?.ToString() ?? "";
                            if (loc == null || string.IsNullOrEmpty(bsName)) continue;
                            int q1 = bsName.IndexOf('\''), q2 = bsName.LastIndexOf('\'');
                            string inner = (q1 >= 0 && q2 > q1) ? bsName[(q1 + 1)..q2] : bsName;
                            int lastUs = inner.LastIndexOf('_');
                            string meshStem = lastUs > 0 ? inner[..lastUs] : inner;

                            if (!localStemToMesh.TryGetValue(meshStem, out string? mp) && !bodyNameToMesh.TryGetValue(meshStem, out mp))
                            {
                                var found = provider.Files.Keys.FirstOrDefault(k => k.EndsWith("/" + meshStem + ".uasset", StringComparison.OrdinalIgnoreCase));
                                if (found != null) { mp = found[..^7] + "." + meshStem; bodyNameToMesh[meshStem] = mp; }
                            }
                            if (string.IsNullOrEmpty(mp)) continue;

                            double wx = cx + (double)loc["X"]!;
                            double wy = cy + (double)loc["Y"]!;
                            double wz = cz + (double)loc["Z"]!;
                            if (wx < 295000 || wx > 425000 || wy < -825000 || wy > -705000) continue;

                            var quat = new FQuat((float)(rot?["X"] ?? 0), (float)(rot?["Y"] ?? 0), (float)(rot?["Z"] ?? 0), (float)(rot?["W"] ?? 1));
                            var r = quat.Rotator();
                            double sx = (double)(scl?["X"] ?? 1.0), sy = (double)(scl?["Y"] ?? 1.0), sz = (double)(scl?["Z"] ?? 1.0);
                            foliageOut.Add(new { scope = "foliage", layer = kind, mesh = mp, pos = new[] { wx, wy, wz }, rot = new[] { r.Pitch, r.Yaw, r.Roll }, scale = new[] { sx, sy, sz } });
                            newMeshSet.TryAdd(mp, 0);
                            instCount++;
                            any = true;
                        }
                        if (any) tilesWithInst++;
                    }
                }
            }
            catch { }
        }
        Console.WriteLine($"  {kind}: files={tileFiles.Count}, tilesWithInst={tilesWithInst}, instances={instCount:N0}");
    }
    File.WriteAllText(Path.Combine(exDir, "foliage_placements.json"), JsonConvert.SerializeObject(foliageOut));

    // 2. EXTRACT ALL DOOR LEAVES, DOOR FRAMES & BREAKABLE GLASS FROM INTERACTORS UMAPS (instance StaticMeshComponent + BP hierarchy!)
    Console.WriteLine("=== 2. EXTRACTING DOORS & BREAKABLE GLASS FROM INTERACTORS ===");
    // Helper: read StaticMesh / RelativeTransform from ANY StaticMeshComponent or GPStaticMeshComponent!
    static string? TryGetStaticMeshPath(UObject o)
    {
        if (o is UStaticMeshComponent smc) return smc.GetStaticMesh()?.ResolvedObject?.GetPathName();
        if (o.TryGetValue(out FPackageIndex smIdx, "StaticMesh") && smIdx != null && !smIdx.IsNull)
            return smIdx.ResolvedObject?.GetPathName();
        return null;
    }
    static FTransform ReadRelTransform(UObject o)
    {
        if (o is USceneComponent sc)
        {
            var s = sc.RelativeScale3D;
            if (s.X == 0 && s.Y == 0 && s.Z == 0) s = FVector.OneVector;
            return new FTransform(sc.RelativeRotation.Quaternion(), sc.RelativeLocation, s);
        }
        FVector loc = o.TryGetValue(out FVector lv, "RelativeLocation") ? lv : FVector.ZeroVector;
        FRotator rot = o.TryGetValue(out FRotator rv, "RelativeRotation") ? rv : FRotator.ZeroRotator;
        FVector scl = o.TryGetValue(out FVector sv, "RelativeScale3D") ? sv : FVector.OneVector;
        if (scl.X == 0 && scl.Y == 0 && scl.Z == 0) scl = FVector.OneVector;
        return new FTransform(rot.Quaternion(), loc, scl);
    }
    static FTransform ComposeAnyChain(UObject o, int depth = 0)
    {
        if (depth > 16) return FTransform.Identity;
        if (o is USceneComponent sc) return ComposeChain(sc);
        var local = ReadRelTransform(o);
        if (o.TryGetValue(out FPackageIndex ap, "AttachParent") && ap != null && !ap.IsNull)
        {
            try
            {
                var parent = ap.Load();
                if (parent != null) return local * ComposeAnyChain(parent, depth + 1);
            }
            catch { }
        }
        return local;
    }

    var bpCompCache = new ConcurrentDictionary<string, Dictionary<string, (string MeshPath, FTransform RelTr)>>(StringComparer.OrdinalIgnoreCase);
    Dictionary<string, (string MeshPath, FTransform RelTr)> GetBpStaticMeshesByName(string clsPath)
    {
        return bpCompCache.GetOrAdd(clsPath, key =>
        {
            var dict = new Dictionary<string, (string, FTransform)>(StringComparer.OrdinalIgnoreCase);
            var visited = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            string? cur = key;
            while (!string.IsNullOrEmpty(cur) && visited.Add(cur))
            {
                try
                {
                    string bpPkgPath = ObjPathToPkg(cur);
                    if (!provider.Files.ContainsKey(bpPkgPath)) break;
                    var bpPkg = provider.LoadPackage(bpPkgPath) as Package;
                    if (bpPkg == null) break;
                    string? nextSuper = null;
                    foreach (var bl in bpPkg.ExportsLazy)
                    {
                        UObject bo; try { bo = bl.Value; } catch { continue; }
                        if (bo is UStruct ust && ust.SuperStruct != null && !ust.SuperStruct.IsNull)
                            nextSuper = ust.SuperStruct.ResolvedObject?.GetPathName();
                        if (bo is UStaticMeshComponent || bo.ExportType.Contains("StaticMeshComponent", StringComparison.OrdinalIgnoreCase))
                        {
                            var mp = TryGetStaticMeshPath(bo);
                            if (!string.IsNullOrEmpty(mp))
                            {
                                string cname = bo.Name.Replace("_GEN_VARIABLE", "");
                                if (!dict.ContainsKey(cname))
                                    dict[cname] = (mp, ReadRelTransform(bo));
                            }
                        }
                    }
                    cur = nextSuper;
                }
                catch { break; }
            }
            return dict;
        });
    }

    var allInteractorUmaps = provider.Files.Keys
        .Where(k => k.EndsWith(".umap", StringComparison.OrdinalIgnoreCase) &&
                    k.Contains("Dam_Iris", StringComparison.OrdinalIgnoreCase) &&
                    !k.Contains("/QA/", StringComparison.OrdinalIgnoreCase) &&
                    (k.Contains("/InterActors/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/InterActors_HD/", StringComparison.OrdinalIgnoreCase)))
        .OrderBy(k => k).ToList();

    var doorAndGlassOut = new ConcurrentBag<object>();
    var containerBpClassPaths = new ConcurrentDictionary<string, string>(StringComparer.OrdinalIgnoreCase);

    Parallel.ForEach(allInteractorUmaps, new ParallelOptions { MaxDegreeOfParallelism = 8 }, u =>
    {
        try
        {
            var pkg = provider.LoadPackage(u) as Package;
            if (pkg == null) return;
            // Map actor Name -> (ExportType, ClassPath, RootWorldTransform)
            var actorInfo = new Dictionary<string, (string Type, string ClsPath, FTransform RootWt)>(StringComparer.OrdinalIgnoreCase);
            var handledActorComp = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            for (int ei = 0; ei < pkg.ExportsLazy.Length; ei++)
            {
                UObject obj; try { obj = pkg.ExportsLazy[ei].Value; } catch { continue; }
                string et = obj.ExportType;
                string etl = et.ToLowerInvariant();
                if (!et.EndsWith("Component"))
                {
                    string clsPath = pkg.ExportMap[ei].ClassIndex.ResolvedObject?.GetPathName() ?? "";
                    if (etl.Contains("interactorcontainer") || etl.Contains("singleitemcontainer") || etl.Contains("interact_shoppingbag") || etl.Contains("interact_nest") || etl.Contains("interact_welllid"))
                    {
                        if (!string.IsNullOrEmpty(clsPath)) containerBpClassPaths[et] = clsPath;
                    }
                    if (etl.Contains("door") || etl.Contains("glass") || etl.Contains("window") || etl.Contains("breakable") || etl.Contains("containertruck") || etl.Contains("pickuptruck") || etl.Contains("truckvehicle"))
                    {
                        if (obj.TryGetValue(out FPackageIndex rcIdx, "RootComponent") && rcIdx != null && !rcIdx.IsNull)
                        {
                            try
                            {
                                var rc = rcIdx.Load<USceneComponent>();
                                if (rc != null)
                                    actorInfo[obj.Name] = (et, clsPath, ComposeChain(rc));
                            }
                            catch { }
                        }
                    }
                }
            }

            // 2a. Extract ALL instance StaticMeshComponents & GPStaticMeshComponents belonging to those Door/Glass/Vehicle actors!
            foreach (var l in pkg.ExportsLazy)
            {
                UObject obj; try { obj = l.Value; } catch { continue; }
                if (obj is not UStaticMeshComponent && !obj.ExportType.Contains("StaticMeshComponent", StringComparison.OrdinalIgnoreCase)) continue;
                string outerName = obj.Outer?.Name.Text ?? "";
                if (!actorInfo.TryGetValue(outerName, out var ai)) continue;
                string? mp = TryGetStaticMeshPath(obj);
                if (string.IsNullOrEmpty(mp))
                {
                    var bpMap = GetBpStaticMeshesByName(ai.ClsPath);
                    if (bpMap.TryGetValue(obj.Name, out var bm)) mp = bm.MeshPath;
                }
                if (string.IsNullOrEmpty(mp)) continue;
                var wt = ComposeAnyChain(obj);
                if (wt.Translation.X < 295000 || wt.Translation.X > 425000 || wt.Translation.Y < -825000 || wt.Translation.Y > -705000) continue;
                var r = wt.Rotator();
                doorAndGlassOut.Add(new
                {
                    umap = u, actor = outerName, actorType = ai.Type, comp = obj.Name, mesh = mp,
                    pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z },
                    rot = new[] { r.Pitch, r.Yaw, r.Roll },
                    scale = new[] { wt.Scale3D.X, wt.Scale3D.Y, wt.Scale3D.Z }
                });
                newMeshSet.TryAdd(mp, 0);
                handledActorComp.Add(outerName + "|" + obj.Name);
            }

            // 2b. Also add BP-inherited StaticMeshComponents that weren't overridden in the umap!
            foreach (var kv in actorInfo)
            {
                var (aType, clsPath, rootWt) = kv.Value;
                if (string.IsNullOrEmpty(clsPath)) continue;
                var bpMap = GetBpStaticMeshesByName(clsPath);
                foreach (var bkv in bpMap)
                {
                    if (handledActorComp.Contains(kv.Key + "|" + bkv.Key)) continue;
                    var wt = bkv.Value.RelTr * rootWt;
                    if (wt.Translation.X < 295000 || wt.Translation.X > 425000 || wt.Translation.Y < -825000 || wt.Translation.Y > -705000) continue;
                    var r = wt.Rotator();
                    doorAndGlassOut.Add(new
                    {
                        umap = u, actor = kv.Key, actorType = aType, comp = bkv.Key, mesh = bkv.Value.MeshPath,
                        pos = new[] { wt.Translation.X, wt.Translation.Y, wt.Translation.Z },
                        rot = new[] { r.Pitch, r.Yaw, r.Roll },
                        scale = new[] { wt.Scale3D.X, wt.Scale3D.Y, wt.Scale3D.Z }
                    });
                    newMeshSet.TryAdd(bkv.Value.MeshPath, 0);
                }
            }
        }
        catch { }
    });
    File.WriteAllText(Path.Combine(exDir, "interactor_meshes.json"), JsonConvert.SerializeObject(doorAndGlassOut));
    Console.WriteLine($"  Extracted interactor door/glass/vehicle meshes: {doorAndGlassOut.Count:N0} (unique container BPs: {containerBpClassPaths.Count})");

    // 3. INSPECT ALL CONTAINER BP INTERNAL SKELETAL/STATIC MESH RELATIVE ROTATION & LOCATION!
    Console.WriteLine("=== 3. INSPECTING CONTAINER BP INTERNAL ROTATIONS ===");
    var containerBpOffsets = new Dictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    foreach (var kv in containerBpClassPaths.OrderBy(x => x.Key))
    {
        var comps = new List<object>();
        var visited = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        string? cur = kv.Value;
        while (!string.IsNullOrEmpty(cur) && visited.Add(cur))
        {
            try
            {
                string bpPkgPath = ObjPathToPkg(cur);
                if (!provider.Files.ContainsKey(bpPkgPath)) break;
                var bpPkg = provider.LoadPackage(bpPkgPath) as Package;
                if (bpPkg == null) break;
                string? nextSuper = null;
                foreach (var bl in bpPkg.ExportsLazy)
                {
                    UObject bo; try { bo = bl.Value; } catch { continue; }
                    if (bo is UStruct ust2 && ust2.SuperStruct != null && !ust2.SuperStruct.IsNull)
                        nextSuper = ust2.SuperStruct.ResolvedObject?.GetPathName();
                    if (bo.ExportType.Contains("SkeletalMesh", StringComparison.OrdinalIgnoreCase) || bo.ExportType.Contains("StaticMesh", StringComparison.OrdinalIgnoreCase))
                    {
                        string? meshRef = TryGetStaticMeshPath(bo);
                        if (string.IsNullOrEmpty(meshRef) && bo.TryGetValue(out FPackageIndex skIdx, "SkeletalMesh") && skIdx != null && !skIdx.IsNull)
                            meshRef = skIdx.ResolvedObject?.GetPathName();
                        var tr = ReadRelTransform(bo);
                        var rr = tr.Rotator();
                        comps.Add(new
                        {
                            bp = cur.Split('.').Last(),
                            comp = bo.Name,
                            type = bo.ExportType,
                            mesh = meshRef,
                            loc = new[] { tr.Translation.X, tr.Translation.Y, tr.Translation.Z },
                            rot = new[] { rr.Pitch, rr.Yaw, rr.Roll },
                            scale = new[] { tr.Scale3D.X, tr.Scale3D.Y, tr.Scale3D.Z }
                        });
                    }
                }
                cur = nextSuper;
            }
            catch { break; }
        }
        containerBpOffsets[kv.Key] = new { clsPath = kv.Value, comps };
        var firstWithMesh = comps.FirstOrDefault();
        Console.WriteLine($"  {kv.Key}: {comps.Count} mesh comps");
    }
    File.WriteAllText(Path.Combine(exDir, "container_bp_offsets.json"), JsonConvert.SerializeObject(containerBpOffsets, Formatting.Indented));

    // 4. EXPORT ANY NEW MESHES + MATERIALS + TEXTURES (doors/glass/etc.)
    var existingMeshIdx = JsonConvert.DeserializeObject<Dictionary<string, JObject>>(File.ReadAllText(Path.Combine(assetsDir, "mesh_index.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    var meshIdxConc = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    foreach (var kv in existingMeshIdx) meshIdxConc[kv.Key] = kv.Value;

    var allMatSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    var existingMatMeta = JsonConvert.DeserializeObject<Dictionary<string, JObject>>(File.ReadAllText(Path.Combine(assetsDir, "materials_meta.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    var matMetaConc = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    foreach (var kv in existingMatMeta) matMetaConc[kv.Key] = kv.Value;

    var toExport = newMeshSet.Keys.Where(m => !meshIdxConc.ContainsKey(m)).OrderBy(x => x).ToList();
    var exportOpts = new ExportOptions(meshFormat: EMeshFormat.Gltf2, meshQuality: EMeshQuality.Highest, exportMaterials: false, socketFormat: ESocketFormat.None, includeDisabledMeshSections: true);
    Console.WriteLine($"=== 4. EXPORTING {toExport.Count} NEW DOOR/GLASS MESHES ===");
    int mOk = 0, mErr = 0;
    Parallel.ForEach(toExport, new ParallelOptions { MaxDegreeOfParallelism = 8 }, mpath =>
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
                        var boxes = new List<object>();
                        var spheres = new List<object>();
                        var sphyls = new List<object>();
                        var convexes = new List<object>();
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
    File.WriteAllText(Path.Combine(assetsDir, "mesh_index.json"), JsonConvert.SerializeObject(meshIdxConc, Formatting.Indented));
    Console.WriteLine($"  New meshes exported: {mOk}/{toExport.Count} (err={mErr})");

    var missingMatList = allMatSet.Keys.Where(m => !matMetaConc.ContainsKey(m)).OrderBy(x => x).ToList();
    var newTexSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    int recOk = 0;
    Parallel.ForEach(missingMatList, new ParallelOptions { MaxDegreeOfParallelism = 8 }, mpath =>
    {
        try
        {
            UObject? matObj = null;
            string pkgPath = ObjPathToPkg(mpath);
            if (provider.Files.ContainsKey(pkgPath))
            {
                var pkg = provider.LoadPackage(pkgPath) as Package;
                if (pkg != null)
                {
                    foreach (var l in pkg.ExportsLazy)
                    {
                        UObject ex; try { ex = l.Value; } catch { continue; }
                        if (ex is UMaterialInterface || ex.ExportType.Contains("Material", StringComparison.OrdinalIgnoreCase)) { matObj = ex; break; }
                    }
                }
            }
            if (matObj == null) return;
            var scalars = new Dictionary<string, float>(StringComparer.OrdinalIgnoreCase);
            var vectors = new Dictionary<string, JObject>(StringComparer.OrdinalIgnoreCase);
            var switches = new Dictionary<string, bool>(StringComparer.OrdinalIgnoreCase);
            var textures = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            var parentChain = new List<string>();
            string blendMode = "BLEND_Opaque";
            bool twoSided = false;
            float opacityClip = 0.333f;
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
                        foreach (var e in tpv) { string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? ""; string tp = (string?)(e["ParameterValue"] as JObject)?["ObjectPath"] ?? ""; if (!string.IsNullOrEmpty(pn) && !string.IsNullOrEmpty(tp) && !textures.ContainsKey(pn)) { textures[pn] = tp; newTexSet.TryAdd(tp, 0); } }
                }
                UObject? nextParent = null;
                if (cur is UMaterialInstance mi) { try { nextParent = mi.Parent?.Load(); } catch { } }
                else if (cur.TryGetValue(out FPackageIndex pIdx, "Parent") && pIdx != null && !pIdx.IsNull) { try { nextParent = pIdx.Load(); } catch { } }
                cur = nextParent;
            }
            matMetaConc[mpath] = new { hash = Hash16(mpath), name = matObj.Name, blendMode, twoSided, opacityClip, parentChain, scalars, vectors, switches, textures };
            Interlocked.Increment(ref recOk);
        }
        catch { }
    });
    File.WriteAllText(Path.Combine(assetsDir, "materials_meta.json"), JsonConvert.SerializeObject(matMetaConc, Formatting.Indented));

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
                texIdxConc[tpath] = th + ".png";
                texMetaConc[tpath] = new { file = th + ".png", srgb = tex.SRGB, format = tex.Format.ToString(), width = tex.PlatformData?.SizeX ?? 0, height = tex.PlatformData?.SizeY ?? 0 };
                Interlocked.Increment(ref ntOk);
            }
        }
        catch { }
    });
    File.WriteAllText(Path.Combine(assetsDir, "texture_index.json"), JsonConvert.SerializeObject(texIdxConc, Formatting.Indented));
    File.WriteAllText(Path.Combine(assetsDir, "texture_meta.json"), JsonConvert.SerializeObject(texMetaConc, Formatting.Indented));
    Console.WriteLine($"  New mats={recOk}/{missingMatList.Count}, new tex={ntOk}/{toDecodeTex.Count} | DONE extract-fix2 in {sw.Elapsed.TotalSeconds:F1}s!");
}
else if (mode == "extract-terrain-tex")
{
    string terTexDir = Path.Combine(outRoot, "extracted", "terrain_tex");
    Directory.CreateDirectory(terTexDir);

    // 1. Inspect MI_Terrain_Dam_Iris_HD_CDLOD + WeightmapClipmap + CDLODAsset_Header
    foreach (var p in new[]
    {
        "DeltaForce/Content/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/LandscapeCDLOD/MI_Terrain_Dam_Iris_HD_CDLOD.uasset",
        "DeltaForce/Content/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/LandscapeCDLOD/WeightmapClipmap.uasset",
        "DeltaForce/Content/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/LandscapeCDLOD/Asset/CDLODAsset_Header.uasset",
    })
    {
        if (!provider.Files.ContainsKey(p)) continue;
        var pkg = provider.LoadPackage(p) as Package;
        if (pkg == null) continue;
        Console.WriteLine($"=== {Path.GetFileName(p)} ===");
        foreach (var l in pkg.ExportsLazy)
        {
            UObject o; try { o = l.Value; } catch { continue; }
            var js = JsonConvert.SerializeObject(o, Formatting.Indented);
            File.WriteAllText(Path.Combine(terTexDir, Path.GetFileNameWithoutExtension(p) + "_" + o.Name + ".json"), js);
            Console.WriteLine($"  {o.ExportType} {o.Name} (len={js.Length})");
        }
    }

    // 2. Decode ALL TAHD_Iris_C_DTA_0 (albedo) and TAHD_Iris_N_DTA_1 (normal) terrain textures!
    var tFiles = provider.Files.Keys
        .Where(k => k.Contains("Dam_Iris_Long3/Runtime/LandscapeCDLOD/TAHD_Iris_", StringComparison.OrdinalIgnoreCase) && k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase))
        .OrderBy(k => k).ToList();
    int decOk = 0;
    foreach (var tf in tFiles)
    {
        try
        {
            var tex = provider.LoadPackage(tf).GetExports().OfType<UTexture2D>().FirstOrDefault();
            if (tex == null) continue;
            string outPng = Path.Combine(terTexDir, tex.Name + ".png");
            DecodeTextureToPng(tex, outPng);
            if (File.Exists(outPng)) decOk++;
        }
        catch { }
    }
    Console.WriteLine($"Decoded {decOk}/{tFiles.Count} TAHD_Iris terrain HD textures -> {terTexDir}");

    // 3. Also check if there is a BaseColor / Satellite / Mip terrain clipmap in LandscapeCDLOD!
    var wmFiles = provider.Files.Keys
        .Where(k => k.Contains("Dam_Iris_Long3/Runtime/LandscapeCDLOD/WeightmapClipmap/", StringComparison.OrdinalIgnoreCase) && k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase))
        .OrderBy(k => k).ToList();
    Console.WriteLine($"WeightmapClipmap tiles: {wmFiles.Count}, samples: {string.Join(", ", wmFiles.Take(8).Select(Path.GetFileName))}");
    // Decode ALL Mip2 or Mip3 (coarser full-map weightmap tiles!) or list mip levels
    var mipCounts = wmFiles.GroupBy(f => Path.GetFileName(f).Split('_')[0]).Select(g => $"{g.Key}:{g.Count()}");
    Console.WriteLine("  Weightmap mips: " + string.Join(", ", mipCounts));

    // Decode the highest Mip (fewest tiles covering full map!) so we can stitch full-map layer weights in Python!
    var highestMip = wmFiles.GroupBy(f => Path.GetFileName(f).Split('_')[0]).OrderByDescending(g => g.Key).FirstOrDefault();
    if (highestMip != null)
    {
        string wmDir = Path.Combine(terTexDir, "weightmap_" + highestMip.Key);
        Directory.CreateDirectory(wmDir);
        int wOk = 0;
        foreach (var wf in highestMip)
        {
            try
            {
                var tex = provider.LoadPackage(wf).GetExports().OfType<UTexture2D>().FirstOrDefault();
                if (tex == null) continue;
                string outPng = Path.Combine(wmDir, Path.GetFileNameWithoutExtension(wf) + ".png");
                DecodeTextureToPng(tex, outPng);
                if (File.Exists(outPng)) wOk++;
            }
            catch { }
        }
        Console.WriteLine($"  Decoded {wOk}/{highestMip.Count()} {highestMip.Key} weightmap tiles -> {wmDir}");
    }

    // 4. Dump raw bytes of 1 BushesStreamer uexp so we can inspect the binary foliage instance layout!
    string sampleBush = "DeltaForce/Content/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/Bushes/BushesStreamer/Bushes_X30_Y-58.uexp";
    if (provider.Files.TryGetValue(sampleBush, out var gf))
    {
        var bytes = gf.Read();
        File.WriteAllBytes(Path.Combine(terTexDir, "sample_bush.uexp"), bytes);
        Console.WriteLine($"Saved sample_bush.uexp ({bytes.Length} bytes)");
    }
}
else if (mode == "inspect-terrain-foliage")
{
    Console.WriteLine("=== 1. LANDSCAPE / TERRAIN TEXTURES & MATERIALS IN DAM_IRIS ===");
    var landFiles = provider.Files.Keys
        .Where(k => k.Contains("Dam_Iris", StringComparison.OrdinalIgnoreCase) &&
                    (k.Contains("Landscape", StringComparison.OrdinalIgnoreCase) || k.Contains("Terrain", StringComparison.OrdinalIgnoreCase)) &&
                    k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase))
        .OrderBy(k => k).ToList();
    Console.WriteLine($"  Dam_Iris Landscape/Terrain uassets: {landFiles.Count}");
    foreach (var f in landFiles.Where(x => !x.Contains("Height", StringComparison.OrdinalIgnoreCase)).Take(40))
        Console.WriteLine("   " + f);

    // Inspect LandscapeCDLOD umap exports for terrain material / VT / weightmap textures!
    var cdlodUmaps = provider.Files.Keys
        .Where(k => k.Contains("Dam_Iris_Long3/Runtime/LandscapeCDLOD", StringComparison.OrdinalIgnoreCase) && k.EndsWith(".umap", StringComparison.OrdinalIgnoreCase))
        .OrderBy(k => k).ToList();
    Console.WriteLine($"  LandscapeCDLOD umaps: {cdlodUmaps.Count}");
    foreach (var cu in cdlodUmaps.Take(3))
    {
        Console.WriteLine($"  Inspecting {cu}:");
        var pkg = provider.LoadPackage(cu) as Package;
        if (pkg == null) continue;
        foreach (var l in pkg.ExportsLazy)
        {
            UObject o; try { o = l.Value; } catch { continue; }
            if (o.ExportType.Contains("Landscape", StringComparison.OrdinalIgnoreCase) || o.ExportType.Contains("Terrain", StringComparison.OrdinalIgnoreCase))
            {
                var js = JsonConvert.SerializeObject(o, Formatting.Indented);
                Console.WriteLine($"    {o.ExportType} {o.Name} (len={js.Length}): {(js.Length > 1500 ? js[..1500] : js)}");
            }
        }
    }

    // 2. Inspect 1 BushesStreamer + 1 DecorationFoliage + 1 Grass uasset & its raw uexp bytes/FoliageData!
    Console.WriteLine("\n=== 2. BUSHES / DECOR / GRASS STREAMER SCHEMA ===");
    foreach (var dirPrefix in new[]
    {
        "DeltaForce/Content/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/Bushes/BushesStreamer/",
        "DeltaForce/Content/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/DecorationFoliage/",
        "DeltaForce/Content/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/Grass/",
    })
    {
        var sample = provider.Files.Keys
            .Where(k => k.StartsWith(dirPrefix, StringComparison.OrdinalIgnoreCase) && k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) && k.Contains("_X", StringComparison.OrdinalIgnoreCase))
            .OrderByDescending(k => provider.Files[k].Size)
            .FirstOrDefault();
        if (sample == null) continue;
        string uexp = sample[..^7] + ".uexp";
        long uexpSz = provider.Files.ContainsKey(uexp) ? provider.Files[uexp].Size : 0;
        Console.WriteLine($"\n  SAMPLE: {sample} (uasset={provider.Files[sample].Size}, uexp={uexpSz})");
        var pkg = provider.LoadPackage(sample) as Package;
        if (pkg == null) continue;
        foreach (var l in pkg.ExportsLazy)
        {
            UObject o; try { o = l.Value; } catch { continue; }
            var js = JsonConvert.SerializeObject(o, Formatting.Indented);
            Console.WriteLine($"    Export {o.ExportType} {o.Name}: {(js.Length > 1800 ? js[..1800] : js)}");
        }
    }
}
else if (mode == "extract-native-foliage")
{
    var sw = Stopwatch.StartNew();
    string exDir = Path.Combine(outRoot, "extracted");
    string assetsDir = Path.Combine(outRoot, "assets");
    string meshDir = Path.Combine(assetsDir, "meshes");
    string texDir = Path.Combine(assetsDir, "textures");
    Directory.CreateDirectory(exDir);
    Directory.CreateDirectory(meshDir);
    Directory.CreateDirectory(texDir);

    static string Hash16NF(string s)
    {
        var b = SHA256.HashData(Encoding.UTF8.GetBytes(s.ToLowerInvariant()));
        return Convert.ToHexString(b)[..16].ToLowerInvariant();
    }
    static string ObjPathToPkgNF(string objPath)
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

    // 1. Find all Zero Dam OpenWorldFoliageAsset cell uassets (Tree, Bushes, Grass, DecorationFoliage)
    var cellFiles = provider.Files.Keys
        .Where(k =>
            k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) &&
            (k.Contains("/Maps/BuildMaps_HD/Dam_Iris_Long3/Runtime/", StringComparison.OrdinalIgnoreCase) ||
             k.Contains("/Maps/BuildMaps_HD/Dam_Iris_Underground/Runtime/", StringComparison.OrdinalIgnoreCase)) &&
            (k.Contains("/Runtime/Tree/", StringComparison.OrdinalIgnoreCase) ||
             k.Contains("/Runtime/Bushes/", StringComparison.OrdinalIgnoreCase) ||
             k.Contains("/Runtime/Grass/", StringComparison.OrdinalIgnoreCase) ||
             k.Contains("/Runtime/DecorationFoliage/", StringComparison.OrdinalIgnoreCase)))
        .OrderBy(k => k)
        .ToList();
    Console.WriteLine($"Scanning {cellFiles.Count} Zero Dam foliage uassets for OpenWorldFoliageAsset native tails...");

    // Cache FoliageType_InstancedStaticMesh -> HDMesh / Mesh ObjectPath
    var foliageTypeMeshCache = new ConcurrentDictionary<string, string?>(StringComparer.OrdinalIgnoreCase);
    string? ResolveFoliageTypeMesh(string assetPathName)
    {
        if (string.IsNullOrWhiteSpace(assetPathName)) return null;
        return foliageTypeMeshCache.GetOrAdd(assetPathName, ap =>
        {
            try
            {
                string pkgPath = ObjPathToPkgNF(ap);
                if (!provider.Files.ContainsKey(pkgPath)) return null;
                var pkg = provider.LoadPackage(pkgPath) as Package;
                if (pkg == null) return null;
                foreach (var l in pkg.ExportsLazy)
                {
                    UObject o; try { o = l.Value; } catch { continue; }
                    if (o.ExportType.Contains("FoliageType", StringComparison.OrdinalIgnoreCase))
                    {
                        if (o.TryGetValue(out FPackageIndex hdIdx, "HDMesh") && hdIdx != null && !hdIdx.IsNull)
                            return hdIdx.ResolvedObject?.GetPathName();
                        if (o.TryGetValue(out FPackageIndex mIdx, "Mesh") && mIdx != null && !mIdx.IsNull)
                            return mIdx.ResolvedObject?.GetPathName();
                    }
                }
            }
            catch { }
            return null;
        });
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

    var allLines = new ConcurrentBag<string>();
    var catCounts = new ConcurrentDictionary<string, long>(StringComparer.OrdinalIgnoreCase);
    var meshCounts = new ConcurrentDictionary<string, long>(StringComparer.OrdinalIgnoreCase);
    var unmappedTypes = new ConcurrentDictionary<string, int>(StringComparer.OrdinalIgnoreCase);
    var parseErrors = new ConcurrentBag<string>();
    int cellsDecoded = 0, cellsSkipped = 0;
    double maxDistCm = 0.0, maxAngDeg = 0.0;
    int bodyChecks = 0;
    object statLock = new();

    Parallel.ForEach(cellFiles, new ParallelOptions { MaxDegreeOfParallelism = Math.Max(4, Environment.ProcessorCount / 2) }, cellPath =>
    {
        try
        {
            var pkg = provider.LoadPackage(cellPath) as Package;
            if (pkg == null) return;
            OpenWorldFoliageProbe? probe = null;
            foreach (var l in pkg.ExportsLazy)
            {
                UObject exObj; try { exObj = l.Value; } catch { continue; }
                if (exObj is OpenWorldFoliageProbe owf) { probe = owf; break; }
            }
            if (probe == null || probe.Tail == null || probe.Tail.Length < 4)
            {
                Interlocked.Increment(ref cellsSkipped);
                return;
            }

            string rest = cellPath.Split("/Runtime/", StringSplitOptions.None)[1];
            string category = rest.Split('/')[0];
            var j = JObject.Parse(JsonConvert.SerializeObject(probe));
            var props = j["Properties"] as JObject;
            var folArr = props?["FoliageData"] as JArray;
            if (folArr == null || folArr.Count == 0)
            {
                Interlocked.Increment(ref cellsSkipped);
                return;
            }

            byte[] b = probe.Tail;
            int version = BitConverter.ToInt32(b, 0);
            if (version != 1)
            {
                parseErrors.Add($"{cellPath}: unexpected version {version}");
                return;
            }
            int o = 4;
            var cellRows = new List<(double[] Loc, double[] Quat, double Scale, string? Mesh)>();
            var sb = new StringBuilder();

            for (int gi = 0; gi < folArr.Count; gi++)
            {
                var t = folArr[gi] as JObject;
                string srcPath = (string?)t?["SourcePath"]?["AssetPathName"] ?? "";
                string? meshPath = ResolveFoliageTypeMesh(srcPath);
                if (string.IsNullOrEmpty(meshPath))
                    unmappedTypes.AddOrUpdate(srcPath, 1, (_, c) => c + 1);

                int n = BitConverter.ToInt32(b, o);
                if (n < 0 || n >= 2_000_000)
                    throw new Exception($"Bad count {n} at offset {o}");
                float ox = BitConverter.ToSingle(b, o + 4);
                float oy = BitConverter.ToSingle(b, o + 8);
                float oz = BitConverter.ToSingle(b, o + 12);
                float extent = BitConverter.ToSingle(b, o + 16);
                float maxscale = BitConverter.ToSingle(b, o + 20);
                o += 24;

                for (int i = 0; i < n; i++)
                {
                    short rx = BitConverter.ToInt16(b, o);
                    short ry = BitConverter.ToInt16(b, o + 2);
                    short rz = BitConverter.ToInt16(b, o + 4);
                    short rRoll = BitConverter.ToInt16(b, o + 6);
                    short rPitch = BitConverter.ToInt16(b, o + 8);
                    short rYaw = BitConverter.ToInt16(b, o + 10);
                    short rSc = BitConverter.ToInt16(b, o + 12);
                    o += 14;

                    double lx = ox + rx / 32767.0 * extent;
                    double ly = oy + ry / 32767.0 * extent;
                    double lz = oz + rz / 32767.0 * extent;
                    double roll = rRoll / 32767.0 * 360.0;
                    double pitch = rPitch / 32767.0 * 360.0;
                    double yaw = rYaw / 32767.0 * 360.0;
                    double sc = rSc / 127.0 * maxscale;

                    if (!string.IsNullOrEmpty(meshPath))
                    {
                        var rowObj = new
                        {
                            layer = category,
                            mesh = meshPath,
                            pos = new[] { Math.Round(lx, 3), Math.Round(ly, 3), Math.Round(lz, 3) },
                            rot = new[] { Math.Round(pitch, 3), Math.Round(yaw, 3), Math.Round(roll, 3) },
                            scale = new[] { Math.Round(sc, 4), Math.Round(sc, 4), Math.Round(sc, 4) },
                            cell = Path.GetFileNameWithoutExtension(cellPath),
                        };
                        sb.AppendLine(JsonConvert.SerializeObject(rowObj));
                        meshCounts.AddOrUpdate(meshPath, 1, (_, c) => c + 1);
                        catCounts.AddOrUpdate(category, 1, (_, c) => c + 1);
                    }
                    if (cellRows.Count < 10000)
                        cellRows.Add((new[] { lx, ly, lz }, EulerRpyToUeQuat(roll, pitch, yaw), sc, meshPath));
                }

                int overrides = BitConverter.ToInt32(b, o + 12);
                if (overrides < 0 || overrides >= 64)
                    throw new Exception($"Bad overrides {overrides} at offset {o}");
                o += 57 + 4 * overrides;
            }

            if (o + 4 > b.Length)
                throw new Exception($"Missing trailer at offset {o}/{b.Length}");
            int trailerLen = BitConverter.ToInt32(b, o);
            if (o + 4 + trailerLen != b.Length)
                throw new Exception($"Trailer mismatch: {o}+4+{trailerLen} != {b.Length}");

            if (sb.Length > 0) allLines.Add(sb.ToString());
            Interlocked.Increment(ref cellsDecoded);

            // Validate against SerialBodyInstances if present
            var phys = props?["PhysicsData"] as JObject;
            var pPos = phys?["Position"] as JObject;
            var bodies = phys?["SerialBodyInstances"] as JArray;
            if (pPos != null && bodies != null && bodies.Count > 0 && cellRows.Count > 0)
            {
                double px = (double)(pPos["X"] ?? 0.0), py = (double)(pPos["Y"] ?? 0.0), pz = (double)(pPos["Z"] ?? 0.0);
                for (int bi = 0; bi < Math.Min(bodies.Count, 5); bi++)
                {
                    var body = bodies[bi] as JObject;
                    var bl = body?["Location"] as JObject;
                    var br = body?["Rotation"] as JObject;
                    if (bl == null || br == null) continue;
                    double bx = px + (double)(bl["X"] ?? 0.0);
                    double by = py + (double)(bl["Y"] ?? 0.0);
                    double bz = pz + (double)(bl["Z"] ?? 0.0);
                    double qx = (double)(br["X"] ?? 0.0), qy = (double)(br["Y"] ?? 0.0), qz = (double)(br["Z"] ?? 0.0), qw = (double)(br["W"] ?? 1.0);
                    double bestD2 = double.MaxValue;
                    double[]? bestQ = null;
                    foreach (var r in cellRows)
                    {
                        double dx = bx - r.Loc[0], dy = by - r.Loc[1], dz = bz - r.Loc[2];
                        double d2 = dx * dx + dy * dy + dz * dz;
                        if (d2 < bestD2) { bestD2 = d2; bestQ = r.Quat; }
                    }
                    if (bestQ != null)
                    {
                        double dist = Math.Sqrt(bestD2);
                        double dot = Math.Min(1.0, Math.Abs(qx * bestQ[0] + qy * bestQ[1] + qz * bestQ[2] + qw * bestQ[3]));
                        double ang = 2.0 * Math.Acos(dot) * 180.0 / Math.PI;
                        lock (statLock)
                        {
                            bodyChecks++;
                            if (dist > maxDistCm) maxDistCm = dist;
                            if (ang > maxAngDeg) maxAngDeg = ang;
                        }
                    }
                }
            }
        }
        catch (Exception ex)
        {
            parseErrors.Add($"{cellPath}: {ex.Message}");
        }
    });

    string outJsonl = Path.Combine(exDir, "foliage_native_placements.jsonl");
    using (var w = new StreamWriter(outJsonl, false, Encoding.UTF8))
    {
        foreach (var chunk in allLines) w.Write(chunk);
    }

    long totalInst = catCounts.Values.Sum();
    var summaryObj = new
    {
        cellsScanned = cellFiles.Count,
        cellsDecoded,
        cellsSkipped,
        totalInstances = totalInst,
        categories = catCounts.OrderBy(kv => kv.Key).ToDictionary(kv => kv.Key, kv => kv.Value),
        uniqueMeshes = meshCounts.Count,
        unmappedTypes = unmappedTypes.ToDictionary(kv => kv.Key, kv => kv.Value),
        parseErrorCount = parseErrors.Count,
        parseErrors = parseErrors.Take(20).ToList(),
        validation = new { bodyChecks, maxDistCm = Math.Round(maxDistCm, 4), maxAngDeg = Math.Round(maxAngDeg, 4) },
    };
    File.WriteAllText(Path.Combine(exDir, "foliage_native_summary.json"), JsonConvert.SerializeObject(summaryObj, Formatting.Indented));
    Console.WriteLine($"Decoded {cellsDecoded}/{cellFiles.Count} cells ({parseErrors.Count} errors) -> {totalInst:N0} foliage instances across {meshCounts.Count} unique meshes!");
    foreach (var kv in catCounts.OrderBy(x => x.Key))
        Console.WriteLine($"  {kv.Key,-20} {kv.Value,10:N0}");
    Console.WriteLine($"  Physics body validation ({bodyChecks} checks): maxDist={maxDistCm:F3} cm, maxAngle={maxAngDeg:F4} deg");

    // 2. Export any missing foliage meshes, materials, and textures!
    var existingMeshIdx = JsonConvert.DeserializeObject<Dictionary<string, JObject>>(File.ReadAllText(Path.Combine(assetsDir, "mesh_index.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    var meshIdxConc = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    foreach (var kv in existingMeshIdx) meshIdxConc[kv.Key] = kv.Value;

    var existingMatMeta = JsonConvert.DeserializeObject<Dictionary<string, JObject>>(File.ReadAllText(Path.Combine(assetsDir, "materials_meta.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    var matMetaConc = new ConcurrentDictionary<string, object>(StringComparer.OrdinalIgnoreCase);
    foreach (var kv in existingMatMeta) matMetaConc[kv.Key] = kv.Value;

    var allMatSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    var toExport = meshCounts.Keys.Where(m => !meshIdxConc.ContainsKey(m)).OrderBy(x => x).ToList();
    var exportOpts = new ExportOptions(meshFormat: EMeshFormat.Gltf2, meshQuality: EMeshQuality.Highest, exportMaterials: false, socketFormat: ESocketFormat.None, includeDisabledMeshSections: true);
    Console.WriteLine($"Exporting {toExport.Count} new foliage StaticMeshes...");
    int mOk = 0, mErr = 0;
    Parallel.ForEach(toExport, new ParallelOptions { MaxDegreeOfParallelism = 8 }, mpath =>
    {
        string h = Hash16NF(mpath);
        string mdir = Path.Combine(meshDir, h);
        Directory.CreateDirectory(mdir);
        try
        {
            string pkgPath = ObjPathToPkgNF(mpath);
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
            var rd = sm.RenderData;
            int lod0Tris = (rd?.LODs != null && rd.LODs.Length > 0 && rd.LODs[0].IndexBuffer != null) ? rd.LODs[0].IndexBuffer.Length / 3 : 0;
            File.WriteAllText(Path.Combine(mdir, "meta.json"), JsonConvert.SerializeObject(new { hash = h, meshPath = mpath, pkgPath, name = sm.Name, hasGlb = File.Exists(glbOut), lod0Tris, materials = matSlots, physics = (object?)null }, Formatting.Indented));
            meshIdxConc[mpath] = new { hash = h, name = sm.Name, hasGlb = File.Exists(glbOut), lod0Tris, slots = matSlots.Count };
            Interlocked.Increment(ref mOk);
        }
        catch { Interlocked.Increment(ref mErr); }
    });
    File.WriteAllText(Path.Combine(assetsDir, "mesh_index.json"), JsonConvert.SerializeObject(meshIdxConc, Formatting.Indented));
    Console.WriteLine($"  New foliage meshes exported: {mOk}/{toExport.Count} (err={mErr})");

    var missingMatList = allMatSet.Keys.Where(m => !matMetaConc.ContainsKey(m)).OrderBy(x => x).ToList();
    var newTexSet = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    int recOk = 0;
    Parallel.ForEach(missingMatList, new ParallelOptions { MaxDegreeOfParallelism = 8 }, mpath =>
    {
        try
        {
            UObject? matObj = null;
            string pkgPath = ObjPathToPkgNF(mpath);
            if (provider.Files.ContainsKey(pkgPath))
            {
                var pkg = provider.LoadPackage(pkgPath) as Package;
                if (pkg != null)
                {
                    foreach (var l in pkg.ExportsLazy)
                    {
                        UObject ex; try { ex = l.Value; } catch { continue; }
                        if (ex is UMaterialInterface || ex.ExportType.Contains("Material", StringComparison.OrdinalIgnoreCase)) { matObj = ex; break; }
                    }
                }
            }
            if (matObj == null) return;
            var scalars = new Dictionary<string, float>(StringComparer.OrdinalIgnoreCase);
            var vectors = new Dictionary<string, JObject>(StringComparer.OrdinalIgnoreCase);
            var switches = new Dictionary<string, bool>(StringComparer.OrdinalIgnoreCase);
            var textures = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            var parentChain = new List<string>();
            string blendMode = "BLEND_Opaque";
            bool twoSided = false;
            float opacityClip = 0.333f;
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
                        foreach (var e in tpv) { string pn = (string?)(e["ParameterInfo"] as JObject)?["Name"] ?? ""; string tp = (string?)(e["ParameterValue"] as JObject)?["ObjectPath"] ?? ""; if (!string.IsNullOrEmpty(pn) && !string.IsNullOrEmpty(tp) && !textures.ContainsKey(pn)) { textures[pn] = tp; newTexSet.TryAdd(tp, 0); } }
                }
                UObject? nextParent = null;
                if (cur is UMaterialInstance mi) { try { nextParent = mi.Parent?.Load(); } catch { } }
                else if (cur.TryGetValue(out FPackageIndex pIdx, "Parent") && pIdx != null && !pIdx.IsNull) { try { nextParent = pIdx.Load(); } catch { } }
                cur = nextParent;
            }
            matMetaConc[mpath] = new { hash = Hash16NF(mpath), name = matObj.Name, blendMode, twoSided, opacityClip, parentChain, scalars, vectors, switches, textures };
            Interlocked.Increment(ref recOk);
        }
        catch { }
    });
    File.WriteAllText(Path.Combine(assetsDir, "materials_meta.json"), JsonConvert.SerializeObject(matMetaConc, Formatting.Indented));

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
        string th = Hash16NF(tpath);
        string pngPath = Path.Combine(texDir, th + ".png");
        try
        {
            string pkgPath = ObjPathToPkgNF(tpath);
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
    File.WriteAllText(Path.Combine(assetsDir, "texture_index.json"), JsonConvert.SerializeObject(texIdxConc, Formatting.Indented));
    File.WriteAllText(Path.Combine(assetsDir, "texture_meta.json"), JsonConvert.SerializeObject(texMetaConc, Formatting.Indented));
    Console.WriteLine($"  New foliage mats={recOk}/{missingMatList.Count}, new tex={ntOk}/{toDecodeTex.Count} | DONE extract-native-foliage in {sw.Elapsed.TotalSeconds:F1}s!");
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

    static int ZdUmapPriority(string u)
    {
        if (u.Contains("/Maps/Dam_Iris_Long3/", StringComparison.OrdinalIgnoreCase) ||
            u.Contains("/Maps/Dam_Iris_Underground/", StringComparison.OrdinalIgnoreCase))
            return 0;
        if (u.Contains("/Maps/Dam_Iris_Level1/", StringComparison.OrdinalIgnoreCase) ||
            u.Contains("/Maps/Dam_Iris_Level2/", StringComparison.OrdinalIgnoreCase))
            return 1;
        return 2;
    }

    var allUmaps = provider.Files.Keys
        .Where(k => k.EndsWith(".umap", StringComparison.OrdinalIgnoreCase) &&
                    k.Contains("Dam_Iris", StringComparison.OrdinalIgnoreCase) &&
                    !k.Contains("/QA/", StringComparison.OrdinalIgnoreCase) &&
                    (k.Contains("/InterActors/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/InterActors_HD/", StringComparison.OrdinalIgnoreCase) ||
                     k.Contains("/Gameplay", StringComparison.OrdinalIgnoreCase)))
        .OrderBy(ZdUmapPriority)
        .ThenBy(k => k, StringComparer.OrdinalIgnoreCase)
        .ToList();

    Console.WriteLine($"Scanning {allUmaps.Count} Zero Dam InterActors/Gameplay umaps...");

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
            int prio = ZdUmapPriority(u);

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
                                                 etl.Contains("forklift") || etl.Contains("mixertruck") || etl.Contains("aerialworkplatform");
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
                var rPos = rootWt.Translation;
                if (rPos.X < 295000 || rPos.X > 425000 || rPos.Y < -825000 || rPos.Y > -705000) continue;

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
                    if (worldTr.Translation.X < 295000 || worldTr.Translation.X > 425000 || worldTr.Translation.Y < -825000 || worldTr.Translation.Y > -705000) continue;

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

    Console.WriteLine($"DONE extract-doors-vehicles (ZD) in {sw.Elapsed.TotalSeconds:F1}s | doorBPs={doorCatalogOut.Count} | interactor_meshes={interactorOut.Count} | newMeshes={mOk}/{toExport.Count} (err={mErr}) | newMats={recOk}/{missingMatList.Count} | newTex={ntOk}/{toDecodeTex.Count}");
}
else if (mode == "export-mesh-list")
{
    // usage: export-mesh-list <file.json: ["DeltaForce/Content/.../X.X", ...]>   (exports GLB + meta.json + mesh_index entry for each static mesh)
    string assetsDir = Path.Combine(outRoot, "assets");
    string meshDir = Path.Combine(assetsDir, "meshes");
    static string Hash16EL(string s) => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(s.ToLowerInvariant()))).ToLowerInvariant()[..16];
    static string? NormEL(string? p)
    {
        if (string.IsNullOrWhiteSpace(p) || p.Trim().Equals("None", StringComparison.OrdinalIgnoreCase)) return null;
        p = p.Trim();
        if (p.StartsWith("/Game/", StringComparison.OrdinalIgnoreCase)) return "DeltaForce/Content/" + p[6..];
        if (p.StartsWith("Game/", StringComparison.OrdinalIgnoreCase)) return "DeltaForce/Content/" + p[5..];
        if (p.StartsWith("/Engine/", StringComparison.OrdinalIgnoreCase)) return "Engine/Content/" + p[8..];
        return p;
    }
    var listPaths = JsonConvert.DeserializeObject<List<string>>(File.ReadAllText(args[1])) ?? new List<string>();
    var idxAll = JsonConvert.DeserializeObject<Dictionary<string, JObject>>(File.ReadAllText(Path.Combine(assetsDir, "mesh_index.json"))) ?? new(StringComparer.OrdinalIgnoreCase);
    var exportOpts2 = new ExportOptions(meshFormat: EMeshFormat.Gltf2, meshQuality: EMeshQuality.Highest, exportMaterials: false, socketFormat: ESocketFormat.None, includeDisabledMeshSections: true);
    foreach (var mpath in listPaths)
    {
        string h = Hash16EL(mpath);
        string mdir = Path.Combine(meshDir, h);
        Directory.CreateDirectory(mdir);
        string pkgPath = mpath.Contains('.') ? mpath[..mpath.LastIndexOf('.')] : mpath;
        if (!pkgPath.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase)) pkgPath += ".uasset";
        if (!provider.Files.ContainsKey(pkgPath)) { Console.WriteLine($"MISSING pkg {pkgPath}"); continue; }
        var pkg = provider.LoadPackage(pkgPath);
        var sm = pkg.GetExports().OfType<UStaticMesh>().FirstOrDefault();
        if (sm == null) { Console.WriteLine($"NOT A STATICMESH {pkgPath}"); continue; }
        string glbOut = Path.Combine(mdir, h + ".glb");
        using (var dto = new StaticMeshDto(sm, exportOpts2))
            foreach (var f in new GltfMeshFormat().BuildStaticMesh(sm.Name, sm.GetPathName(), exportOpts2, dto))
                if (f.Extension.Equals("glb", StringComparison.OrdinalIgnoreCase)) { File.WriteAllBytes(glbOut, f.Data); break; }
        var matSlots = new List<object>();
        if (sm.StaticMaterials != null)
            for (int si = 0; si < sm.StaticMaterials.Length; si++)
            {
                var s = sm.StaticMaterials[si];
                var mp2 = NormEL(s.MaterialInterface?.ResolvedObject?.GetPathName());
                matSlots.Add(new { slot = si, name = s.MaterialSlotName?.Text ?? $"slot_{si}", material = mp2 });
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
        idxAll[mpath] = JObject.FromObject(new { hash = h, name = sm.Name, hasGlb = File.Exists(glbOut), lod0Tris, slots = matSlots.Count });
        Console.WriteLine($"EXPORTED {mpath} -> {h} tris={lod0Tris} slots={matSlots.Count}");
        foreach (dynamic ms in matSlots) Console.WriteLine($"  slot {ms.slot} {ms.name} {ms.material}");
    }
    File.WriteAllText(Path.Combine(assetsDir, "mesh_index.json"), JsonConvert.SerializeObject(idxAll, Formatting.Indented));
}
else if (mode == "extract-lights")
{
    var sw = Stopwatch.StartNew();
    string exDir = Path.Combine(outRoot, "extracted");
    Directory.CreateDirectory(exDir);

    const double SCALE = 0.36;
    const double OX = -129600.0, OY = -275760.0, OZ = 6120.0;

    static string ObjPathToPkgL(string objPath)
    {
        var p = objPath.Contains('.') ? objPath[..objPath.LastIndexOf('.')] : objPath;
        if (p.StartsWith("/Game/", StringComparison.OrdinalIgnoreCase))
            p = "DeltaForce/Content/" + p[6..];
        else if (p.StartsWith("/Engine/", StringComparison.OrdinalIgnoreCase))
            p = "Engine/Content/" + p[8..];
        if (!p.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase)) p += ".uasset";
        return p;
    }

    static FTransform ComposeLightChain(UObject o, out bool visitedRootCandidate, string? rootPath = null)
    {
        visitedRootCandidate = false;
        var chain = new List<FTransform>();
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        UObject? cur = o;
        int guard = 0;
        while (cur != null && guard++ < 16)
        {
            var path = cur.GetPathName();
            if (!seen.Add(path)) break;
            if (!string.IsNullOrEmpty(rootPath) && string.Equals(path, rootPath, StringComparison.OrdinalIgnoreCase))
                visitedRootCandidate = true;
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
                try { cur = ap.Load(); } catch { cur = null; }
            }
            else
            {
                cur = null;
            }
        }
        FTransform world = FTransform.Identity;
        for (int i = chain.Count - 1; i >= 0; i--)
            world = chain[i] * world;
        return world;
    }

    static void ReadLightColor(UObject exp, ref int r, ref int g, ref int b)
    {
        if (exp.TryGetValue(out FColor fc, "LightColor")) { r = fc.R; g = fc.G; b = fc.B; }
        else if (exp.TryGetValue(out FLinearColor flc, "LightColor"))
        {
            r = Math.Clamp((int)(flc.R * 255), 0, 255);
            g = Math.Clamp((int)(flc.G * 255), 0, 255);
            b = Math.Clamp((int)(flc.B * 255), 0, 255);
        }
    }

    // Cache Blueprint SCS/CDO light templates for LF_* / BP_* / InteractorLightComponent actors
    var bpLightCache = new ConcurrentDictionary<string, List<(string CompName, string Cls, FTransform RelTr, UObject Obj)>>(StringComparer.OrdinalIgnoreCase);
    List<(string CompName, string Cls, FTransform RelTr, UObject Obj)> GetBpLightTemplates(string? clsPath)
    {
        if (string.IsNullOrEmpty(clsPath)) return new();
        return bpLightCache.GetOrAdd(clsPath, key =>
        {
            var list = new List<(string, string, FTransform, UObject)>();
            var seenNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var visited = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            string? cur = key;
            while (!string.IsNullOrEmpty(cur) && visited.Add(cur))
            {
                try
                {
                    string bpPkgPath = ObjPathToPkgL(cur);
                    if (!provider.Files.ContainsKey(bpPkgPath)) break;
                    var bpPkg = provider.LoadPackage(bpPkgPath) as Package;
                    if (bpPkg == null) break;
                    string? nextSuper = null;
                    // Skip generic master templates unless no concrete SCS lights exist; prefer SCS_Node ComponentTemplates
                    var scsTemplates = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    foreach (var bl in bpPkg.ExportsLazy)
                    {
                        UObject bo; try { bo = bl.Value; } catch { continue; }
                        if (bo.ExportType == "SCS_Node" && bo.TryGetValue(out FPackageIndex ctIdx, "ComponentTemplate") && ctIdx != null && !ctIdx.IsNull)
                        {
                            try
                            {
                                var ct = ctIdx.Load();
                                if (ct != null) scsTemplates.Add(ct.GetPathName());
                            }
                            catch { }
                        }
                    }
                    bool isMasterBp = cur.Contains("LF_Lighting_Master", StringComparison.OrdinalIgnoreCase) ||
                                      cur.Contains("LF_InteractiveLight_Master", StringComparison.OrdinalIgnoreCase);
                    foreach (var bl in bpPkg.ExportsLazy)
                    {
                        UObject bo; try { bo = bl.Value; } catch { continue; }
                        if (bo is UStruct ust && ust.SuperStruct != null && !ust.SuperStruct.IsNull)
                            nextSuper = ust.SuperStruct.ResolvedObject?.GetPathName();
                        if (isMasterBp && list.Count > 0) continue;
                        var bcls = bo.ExportType ?? "";
                        if (!bcls.Contains("LightComponent", StringComparison.OrdinalIgnoreCase)) continue;
                        if (scsTemplates.Count > 0 && !scsTemplates.Contains(bo.GetPathName())) continue;
                        if (bcls.Contains("Directional", StringComparison.OrdinalIgnoreCase) ||
                            bcls.Contains("SkyLight", StringComparison.OrdinalIgnoreCase) ||
                            bcls.Contains("Lightmass", StringComparison.OrdinalIgnoreCase) ||
                            bcls.Contains("CharacterLight", StringComparison.OrdinalIgnoreCase))
                            continue;
                        if (!(bcls.Contains("PointLightComponent", StringComparison.OrdinalIgnoreCase) ||
                              bcls.Contains("SpotLightComponent", StringComparison.OrdinalIgnoreCase) ||
                              bcls.Contains("RectLightComponent", StringComparison.OrdinalIgnoreCase) ||
                              bcls.Contains("InteractorLightComponent", StringComparison.OrdinalIgnoreCase)))
                            continue;
                        if (bo.TryGetValue(out bool bv, "bVisible") && !bv) continue;
                        if (bo.TryGetValue(out bool baw, "bAffectsWorld") && !baw) continue;
                        string cname = bo.Name.Replace("_GEN_VARIABLE", "");
                        if (!seenNames.Add(cname)) continue;
                        var tr = ComposeLightChain(bo, out _);
                        list.Add((cname, bcls, tr, bo));
                    }
                    cur = nextSuper;
                }
                catch { break; }
            }
            return list;
        });
    }

    // Cache mesh default material paths + material emissive RGB
    var meshFirstMatCache = new ConcurrentDictionary<string, string?>(StringComparer.OrdinalIgnoreCase);
    string? GetMeshDefaultMatPath(string meshPath)
    {
        return meshFirstMatCache.GetOrAdd(meshPath, mp =>
        {
            try
            {
                string pkgPath = ObjPathToPkgL(mp);
                if (!provider.Files.ContainsKey(pkgPath)) return null;
                var pkg = provider.LoadPackage(pkgPath) as Package;
                UStaticMesh? sm = null;
                if (pkg != null)
                {
                    foreach (var l in pkg.ExportsLazy)
                    {
                        try { if (l.Value is UStaticMesh s) { sm = s; break; } } catch { }
                    }
                }
                if (sm?.StaticMaterials != null)
                {
                    foreach (var slot in sm.StaticMaterials)
                    {
                        var m = slot.MaterialInterface?.ResolvedObject?.GetPathName();
                        if (!string.IsNullOrEmpty(m)) return m;
                    }
                }
            }
            catch { }
            return null;
        });
    }

    var matEmissiveRgbCache = new ConcurrentDictionary<string, int[]>(StringComparer.OrdinalIgnoreCase);
    int[] ResolveMaterialEmissiveRgb(string? matPath)
    {
        var fallback = new[] { 255, 244, 224 };
        if (string.IsNullOrEmpty(matPath)) return fallback;
        return matEmissiveRgbCache.GetOrAdd(matPath, mp =>
        {
            try
            {
                string pkgPath = ObjPathToPkgL(mp);
                if (!provider.Files.ContainsKey(pkgPath)) return fallback;
                var pkg = provider.LoadPackage(pkgPath) as Package;
                if (pkg == null) return fallback;
                UObject? cur = null;
                foreach (var l in pkg.ExportsLazy)
                {
                    try
                    {
                        var ex = l.Value;
                        if (ex is UMaterialInterface || ex.ExportType.Contains("Material", StringComparison.OrdinalIgnoreCase))
                        {
                            cur = ex;
                            break;
                        }
                    }
                    catch { }
                }
                var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                while (cur != null && seen.Add(cur.GetPathName()))
                {
                    var j = JObject.Parse(JsonConvert.SerializeObject(cur));
                    var props = j["Properties"] as JObject;
                    if (props?["VectorParameterValues"] is JArray vpv)
                    {
                        foreach (var e in vpv)
                        {
                            string pn = (string?)e["ParameterInfo"]?["Name"] ?? "";
                            if (pn.Contains("EmissiveColor", StringComparison.OrdinalIgnoreCase) ||
                                pn.Contains("EmissionColor", StringComparison.OrdinalIgnoreCase) ||
                                pn.Equals("Emissive", StringComparison.OrdinalIgnoreCase))
                            {
                                var pv = e["ParameterValue"] as JObject;
                                if (pv != null)
                                {
                                    double fr = (double)(pv["R"] ?? 1.0);
                                    double fg = (double)(pv["G"] ?? 1.0);
                                    double fb = (double)(pv["B"] ?? 1.0);
                                    double mx = Math.Max(fr, Math.Max(fg, fb));
                                    if (mx > 0.01)
                                    {
                                        if (mx > 1.0) { fr /= mx; fg /= mx; fb /= mx; }
                                        // Guard against UE4 magenta/pink placeholder EmissionColor_Bright (e.g., MI_FutureTech_Lighting_Emmsive_01_2)
                                        if (fr > 0.7 && fg < 0.2 && fb > 0.35) return fallback;
                                        int ri = Math.Clamp((int)Math.Round(Math.Pow(Math.Clamp(fr, 0, 1), 1.0 / 2.2) * 255), 0, 255);
                                        int gi = Math.Clamp((int)Math.Round(Math.Pow(Math.Clamp(fg, 0, 1), 1.0 / 2.2) * 255), 0, 255);
                                        int bi = Math.Clamp((int)Math.Round(Math.Pow(Math.Clamp(fb, 0, 1), 1.0 / 2.2) * 255), 0, 255);
                                        if (ri >= 250 && gi >= 250 && bi >= 250) return fallback;
                                        return new[] { ri, gi, bi };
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
            return fallback;
        });
    }

    var skipTokens = new[]
    {
        "PhysicsProxy", "/HLOD/", "/AIConfig/", "/Loot/", "/InnerLoot/", "/QA/",
        "ForbiddenVolume", "/LandscapeCDLOD/", "/LandscapePhysics/",
        "/Tree/", "/Bushes/", "/Grass/", "/DecorationFoliage/",
    };
    var lightUmaps = provider.Files.Keys
        .Where(k => k.EndsWith(".umap", StringComparison.OrdinalIgnoreCase) &&
                    k.Contains("Dam_Iris", StringComparison.OrdinalIgnoreCase) &&
                    !skipTokens.Any(t => k.Contains(t, StringComparison.OrdinalIgnoreCase)))
        .Distinct(StringComparer.OrdinalIgnoreCase)
        .OrderBy(k => k)
        .ToList();

    Console.WriteLine($"Scanning {lightUmaps.Count} Dam_Iris .umap packages for lights & emissives...");

    var results = new ConcurrentBag<Dictionary<string, object?>>();
    var emissives = new ConcurrentBag<Dictionary<string, object?>>();
    var classCounts = new ConcurrentDictionary<string, int>(StringComparer.OrdinalIgnoreCase);
    var sourceKindCounts = new ConcurrentDictionary<string, int>(StringComparer.OrdinalIgnoreCase);
    var umapCounts = new ConcurrentDictionary<string, int>(StringComparer.OrdinalIgnoreCase);
    int scanned = 0, errors = 0;

    Parallel.ForEach(lightUmaps, new ParallelOptions { MaxDegreeOfParallelism = 12 }, umap =>
    {
        try
        {
            var pkg = provider.LoadPackage(umap) as Package;
            if (pkg == null) return;

            var actorExports = new List<(UObject Actor, string ClsPath, FTransform RootWt)>();
            var handledActorLights = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var actorsWithLightComps = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            for (int ei = 0; ei < pkg.ExportsLazy.Length; ei++)
            {
                UObject exp;
                try { exp = pkg.ExportsLazy[ei].Value; } catch { continue; }
                var cls = exp.ExportType ?? "";

                // Track BP / LF actors for SCS LightComponent inheritance fallback
                if (!cls.EndsWith("Component", StringComparison.OrdinalIgnoreCase) &&
                    (cls.StartsWith("LF_", StringComparison.OrdinalIgnoreCase) || cls.StartsWith("BP_", StringComparison.OrdinalIgnoreCase)))
                {
                    string clsPath = pkg.ExportMap[ei].ClassIndex.ResolvedObject?.GetPathName() ?? "";
                    if (!string.IsNullOrEmpty(clsPath) &&
                        (cls.StartsWith("LF_", StringComparison.OrdinalIgnoreCase) ||
                         clsPath.Contains("PhysicLighting", StringComparison.OrdinalIgnoreCase) ||
                         cls.Contains("Light", StringComparison.OrdinalIgnoreCase) ||
                         cls.Contains("Alarm", StringComparison.OrdinalIgnoreCase) ||
                         cls.Contains("Lamp", StringComparison.OrdinalIgnoreCase)))
                    {
                        if (exp.TryGetValue(out FPackageIndex rcIdx, "RootComponent") && rcIdx != null && !rcIdx.IsNull)
                        {
                            try
                            {
                                var rc = rcIdx.Load();
                                if (rc != null)
                                    actorExports.Add((exp, clsPath, ComposeLightChain(rc, out _)));
                            }
                            catch { }
                        }
                    }
                }

                // 1 & 2. Direct LightComponents + InteractorLightComponent
                if (cls.Contains("LightComponent", StringComparison.OrdinalIgnoreCase))
                {
                    bool isInteractor = cls.Contains("InteractorLightComponent", StringComparison.OrdinalIgnoreCase);
                    if (!isInteractor &&
                        cls is not ("PointLightComponent" or "SpotLightComponent" or "RectLightComponent") &&
                        !cls.EndsWith("PointLightComponent", StringComparison.OrdinalIgnoreCase) &&
                        !cls.EndsWith("SpotLightComponent", StringComparison.OrdinalIgnoreCase) &&
                        !cls.EndsWith("RectLightComponent", StringComparison.OrdinalIgnoreCase))
                    {
                        continue;
                    }

                    UObject? outerObj = null;
                    UObject? rootComp = null;
                    string? rootPath = null;
                    try
                    {
                        outerObj = exp.Outer?.Load();
                        if (outerObj != null && outerObj.TryGetValue(out FPackageIndex rcIdx, "RootComponent") && rcIdx != null && !rcIdx.IsNull)
                        {
                            rootComp = rcIdx.Load();
                            rootPath = rootComp?.GetPathName();
                        }
                    }
                    catch { }

                    var wt = ComposeLightChain(exp, out bool visitedRoot, rootPath);
                    var wPos = wt.Translation;
                    var wRot = wt.Rotator();

                    // Fallback to Outer actor's RootComponent whenever component local/chain pos is [0,0,0]
                    if (Math.Abs(wPos.X) < 1.0 && Math.Abs(wPos.Y) < 1.0 && Math.Abs(wPos.Z) < 1.0 && rootComp != null && !visitedRoot)
                    {
                        var rwt = ComposeLightChain(rootComp, out _);
                        wt = wt * rwt;
                        wPos = wt.Translation;
                        wRot = wt.Rotator();
                    }

                    if (Math.Abs(wPos.X) < 1.0 && Math.Abs(wPos.Y) < 1.0 && Math.Abs(wPos.Z) < 1.0)
                        continue;

                    // Resolve inherited SCS/CDO template properties if needed
                    UObject? bpTmpl = null;
                    string outerClsPath = "";
                    if (outerObj != null)
                    {
                        try
                        {
                            var em = pkg.ExportMap.FirstOrDefault(x => x.ObjectName.Text == outerObj.Name);
                            outerClsPath = em?.ClassIndex.ResolvedObject?.GetPathName() ?? "";
                            if (!string.IsNullOrEmpty(outerClsPath))
                            {
                                var tmpls = GetBpLightTemplates(outerClsPath);
                                bpTmpl = tmpls.FirstOrDefault(t => t.CompName.Equals(exp.Name, StringComparison.OrdinalIgnoreCase) || exp.Name.StartsWith(t.CompName, StringComparison.OrdinalIgnoreCase)).Obj
                                         ?? tmpls.FirstOrDefault().Obj;
                            }
                        }
                        catch { }
                    }

                    bool visible = exp.TryGetValue(out bool bv, "bVisible") ? bv : (bpTmpl == null || !bpTmpl.TryGetValue(out bool bv2, "bVisible") || bv2);
                    bool hidden = exp.TryGetValue(out bool bh, "bHiddenInGame") ? bh : (bpTmpl != null && bpTmpl.TryGetValue(out bool bh2, "bHiddenInGame") && bh2);
                    bool affectsWorld = exp.TryGetValue(out bool baw, "bAffectsWorld") ? baw : (bpTmpl == null || !bpTmpl.TryGetValue(out bool baw2, "bAffectsWorld") || baw2);
                    if (!visible || !affectsWorld) continue;

                    bool hasInt = exp.TryGetValue(out float intensity, "Intensity");
                    if ((!hasInt || intensity < 0f) && bpTmpl != null && bpTmpl.TryGetValue(out float btInt, "Intensity") && btInt > 0f)
                    {
                        intensity = btInt;
                        hasInt = true;
                    }
                    bool isBpActor = (outerObj?.ExportType ?? "").StartsWith("LF_", StringComparison.OrdinalIgnoreCase) ||
                                     (outerObj?.ExportType ?? "").StartsWith("BP_", StringComparison.OrdinalIgnoreCase);
                    if (isInteractor || isBpActor)
                    {
                        if (!hasInt || intensity < 0f) intensity = 3200f;
                    }
                    else if (!hasInt)
                    {
                        intensity = 5000f;
                    }
                    if (intensity <= 0.0f) continue;

                    string intensityUnits = "Default";
                    if (exp.TryGetValue(out object? iuObj, "IntensityUnits") && iuObj != null)
                        intensityUnits = iuObj.ToString() ?? "Default";
                    else if (bpTmpl != null && bpTmpl.TryGetValue(out object? iuObj2, "IntensityUnits") && iuObj2 != null)
                        intensityUnits = iuObj2.ToString() ?? "Default";

                    bool bUseInvSq = exp.TryGetValue(out bool binv, "bUseInverseSquaredFalloff") ? binv : (bpTmpl == null || !bpTmpl.TryGetValue(out bool binv2, "bUseInverseSquaredFalloff") || binv2);

                    int r = 255, g = 255, b = 255;
                    if (exp.TryGetValue(out FColor _) || exp.TryGetValue(out FLinearColor _))
                        ReadLightColor(exp, ref r, ref g, ref b);
                    else if (bpTmpl != null)
                        ReadLightColor(bpTmpl, ref r, ref g, ref b);

                    bool useTemp = exp.TryGetValue(out bool bt, "bUseTemperature") ? bt : (bpTmpl != null && bpTmpl.TryGetValue(out bool bt2, "bUseTemperature") && bt2);
                    float temp = exp.TryGetValue(out float ft, "Temperature") ? ft : (bpTmpl != null && bpTmpl.TryGetValue(out float ft2, "Temperature") ? ft2 : 6500f);
                    float atten = exp.TryGetValue(out float fa, "AttenuationRadius") ? fa : (bpTmpl != null && bpTmpl.TryGetValue(out float fa2, "AttenuationRadius") ? fa2 : 1000f);
                    float srcRad = exp.TryGetValue(out float fsr, "SourceRadius") ? fsr : (bpTmpl != null && bpTmpl.TryGetValue(out float fsr2, "SourceRadius") ? fsr2 : 0f);
                    float innerCone = exp.TryGetValue(out float fic, "InnerConeAngle") ? fic : (bpTmpl != null && bpTmpl.TryGetValue(out float fic2, "InnerConeAngle") ? fic2 : 0f);
                    bool hasOuterCone = exp.TryGetValue(out float outerCone, "OuterConeAngle");
                    if (!hasOuterCone && bpTmpl != null) hasOuterCone = bpTmpl.TryGetValue(out outerCone, "OuterConeAngle");
                    if (!hasOuterCone) outerCone = 44f;
                    float srcW = exp.TryGetValue(out float fsw, "SourceWidth") ? fsw : (bpTmpl != null && bpTmpl.TryGetValue(out float fsw2, "SourceWidth") ? fsw2 : 64f);
                    float srcH = exp.TryGetValue(out float fsh, "SourceHeight") ? fsh : (bpTmpl != null && bpTmpl.TryGetValue(out float fsh2, "SourceHeight") ? fsh2 : 64f);
                    bool castShadows = exp.TryGetValue(out bool bcs, "CastShadows") ? bcs : (bpTmpl == null || !bpTmpl.TryGetValue(out bool bcs2, "CastShadows") || bcs2);
                    float indirect = exp.TryGetValue(out float fin, "IndirectLightingIntensity") ? fin : (bpTmpl != null && bpTmpl.TryGetValue(out float fin2, "IndirectLightingIntensity") ? fin2 : 1.0f);
                    string mobility = exp.TryGetValue(out object? mob, "Mobility") && mob != null ? mob.ToString()! : "Static";

                    string mappedType = cls;
                    string sourceKind = "direct_light";
                    if (isInteractor)
                    {
                        sourceKind = "interactor_light";
                        mappedType = (hasOuterCone && outerCone < 85.0f) ? "SpotLightComponent" : "PointLightComponent";
                    }

                    string outerName = exp.Outer?.Name.Text ?? "";
                    if (!string.IsNullOrEmpty(outerName))
                    {
                        handledActorLights.Add($"{outerName}|{exp.Name.Replace("_GEN_VARIABLE", "")}");
                        actorsWithLightComps.Add(outerName);
                    }

                    double cx = Math.Round(SCALE * wPos.X + OX, 3);
                    double cy = Math.Round(-SCALE * wPos.Y + OY, 3);
                    double cz = Math.Round(SCALE * wPos.Z + OZ, 3);
                    double cp = Math.Round((-wRot.Pitch % 360.0 + 360.0) % 360.0, 3);
                    double cyaw = Math.Round((-wRot.Yaw % 360.0 + 360.0) % 360.0, 3);
                    double croll = Math.Round((wRot.Roll % 360.0 + 360.0) % 360.0, 3);

                    classCounts.AddOrUpdate(cls, 1, (_, c) => c + 1);
                    sourceKindCounts.AddOrUpdate(sourceKind, 1, (_, c) => c + 1);
                    umapCounts.AddOrUpdate(umap, 1, (_, c) => c + 1);

                    results.Add(new Dictionary<string, object?>
                    {
                        ["umap"] = umap,
                        ["outer"] = outerName,
                        ["name"] = outerName != "" ? outerName : exp.Name,
                        ["comp_name"] = exp.Name,
                        ["type"] = mappedType,
                        ["class"] = cls,
                        ["source_kind"] = sourceKind,
                        ["pos"] = new[] { Math.Round(wPos.X, 2), Math.Round(wPos.Y, 2), Math.Round(wPos.Z, 2) },
                        ["ue_pos"] = new[] { Math.Round(wPos.X, 2), Math.Round(wPos.Y, 2), Math.Round(wPos.Z, 2) },
                        ["ue_rot"] = new[] { Math.Round(wRot.Pitch, 2), Math.Round(wRot.Yaw, 2), Math.Round(wRot.Roll, 2) },
                        ["cs2_pos"] = new[] { cx, cy, cz },
                        ["cs2_ang"] = new[] { cp, cyaw, croll },
                        ["color"] = new[] { r, g, b },
                        ["use_temp"] = useTemp,
                        ["temp"] = Math.Round(temp, 1),
                        ["intensity"] = Math.Round(intensity, 3),
                        ["units"] = intensityUnits,
                        ["bUseInverseSquaredFalloff"] = bUseInvSq,
                        ["indirect"] = Math.Round(indirect, 2),
                        ["atten"] = Math.Round(atten, 1),
                        ["atten_ue"] = Math.Round(atten, 1),
                        ["atten_cs2"] = Math.Round(atten * SCALE, 1),
                        ["src_rad_cs2"] = Math.Round(srcRad * SCALE, 1),
                        ["rect_w_cs2"] = Math.Round(srcW * SCALE, 1),
                        ["rect_h_cs2"] = Math.Round(srcH * SCALE, 1),
                        ["inner_cone"] = Math.Round(innerCone, 1),
                        ["outer_cone"] = Math.Round(outerCone, 1),
                        ["visible"] = visible,
                        ["hidden"] = hidden,
                        ["affects_world"] = affectsWorld,
                        ["cast_shadows"] = castShadows,
                        ["mobility"] = mobility,
                    });
                    continue;
                }

                // 3. Emissive Static Mesh Area Fixtures (bUseEmissiveForStaticLighting == true or SM_Emissive_* / emissive fixtures)
                if (exp is UStaticMeshComponent smc)
                {
                    var meshPath = smc.GetStaticMesh()?.ResolvedObject?.GetPathName();
                    if (string.IsNullOrEmpty(meshPath)) continue;

                    bool useEm = false;
                    float emBoost = 1.0f;
                    bool hasLmProp = false;
                    if (smc.TryGetValue(out FStructFallback lmSettings, "LightmassSettings") && lmSettings != null)
                    {
                        hasLmProp = true;
                        if (lmSettings.TryGetValue(out bool bue, "bUseEmissiveForStaticLighting")) useEm = bue;
                        if (lmSettings.TryGetValue(out float eb, "EmissiveBoost")) emBoost = eb;
                    }

                    bool isSmEmissive = meshPath.Contains("SM_Emissive_", StringComparison.OrdinalIgnoreCase);
                    bool isDecorLampWithBoost = hasLmProp && emBoost > 0.0f &&
                        (meshPath.Contains("DecorativeLamp", StringComparison.OrdinalIgnoreCase) ||
                         meshPath.Contains("Leuchtstabe", StringComparison.OrdinalIgnoreCase) ||
                         meshPath.Contains("IndustrialDecorate_03", StringComparison.OrdinalIgnoreCase) ||
                         meshPath.Contains("Sculpture_02B", StringComparison.OrdinalIgnoreCase) ||
                         meshPath.Contains("WallLamp", StringComparison.OrdinalIgnoreCase));
                    if (!(useEm || isSmEmissive || isDecorLampWithBoost)) continue;

                    bool visible = !smc.TryGetValue(out bool bv, "bVisible") || bv;
                    if (!visible) continue;

                    string? rootPath = null;
                    UObject? rootComp = null;
                    try
                    {
                        var outerObj = smc.Outer?.Load();
                        if (outerObj != null && outerObj.TryGetValue(out FPackageIndex rcIdx, "RootComponent") && rcIdx != null && !rcIdx.IsNull)
                        {
                            rootComp = rcIdx.Load();
                            rootPath = rootComp?.GetPathName();
                        }
                    }
                    catch { }

                    var compWorld = ComposeLightChain(smc, out bool visitedRoot, rootPath);
                    if (Math.Abs(compWorld.Translation.X) < 1.0 && Math.Abs(compWorld.Translation.Y) < 1.0 && Math.Abs(compWorld.Translation.Z) < 1.0 && rootComp != null && !visitedRoot)
                        compWorld = compWorld * ComposeLightChain(rootComp, out _);

                    string? matPath = null;
                    if (smc.TryGetValue(out FPackageIndex[] ovMats, "OverrideMaterials") && ovMats != null)
                    {
                        foreach (var om in ovMats)
                        {
                            if (om != null && !om.IsNull) { matPath = om.ResolvedObject?.GetPathName(); if (!string.IsNullOrEmpty(matPath)) break; }
                        }
                    }
                    if (string.IsNullOrEmpty(matPath)) matPath = GetMeshDefaultMatPath(meshPath);
                    var emColor = ResolveMaterialEmissiveRgb(matPath);

                    var instTransforms = new List<FTransform>();
                    if (smc is UInstancedStaticMeshComponent ismc && ismc.PerInstanceSMData != null && ismc.PerInstanceSMData.Length > 0)
                    {
                        foreach (var inst in ismc.PerInstanceSMData)
                            instTransforms.Add(inst.TransformData * compWorld);
                    }
                    else
                    {
                        instTransforms.Add(compWorld);
                    }

                    foreach (var wt in instTransforms)
                    {
                        var wPos = wt.Translation;
                        if (Math.Abs(wPos.X) < 1.0 && Math.Abs(wPos.Y) < 1.0 && Math.Abs(wPos.Z) < 1.0) continue;
                        var wRot = wt.Rotator();

                        double cx = Math.Round(SCALE * wPos.X + OX, 3);
                        double cy = Math.Round(-SCALE * wPos.Y + OY, 3);
                        double cz = Math.Round(SCALE * wPos.Z + OZ, 3);
                        double cp = Math.Round((-wRot.Pitch % 360.0 + 360.0) % 360.0, 3);
                        double cyaw = Math.Round((-wRot.Yaw % 360.0 + 360.0) % 360.0, 3);
                        double croll = Math.Round((wRot.Roll % 360.0 + 360.0) % 360.0, 3);

                        emissives.Add(new Dictionary<string, object?>
                        {
                            ["umap"] = umap,
                            ["outer"] = smc.Outer?.Name.Text ?? "",
                            ["comp_name"] = smc.Name,
                            ["mesh"] = meshPath,
                            ["ue_pos"] = new[] { Math.Round(wPos.X, 2), Math.Round(wPos.Y, 2), Math.Round(wPos.Z, 2) },
                            ["ue_rot"] = new[] { Math.Round(wRot.Pitch, 2), Math.Round(wRot.Yaw, 2), Math.Round(wRot.Roll, 2) },
                            ["cs2_pos"] = new[] { cx, cy, cz },
                            ["cs2_ang"] = new[] { cp, cyaw, croll },
                            ["scale"] = new[] { Math.Round(wt.Scale3D.X, 4), Math.Round(wt.Scale3D.Y, 4), Math.Round(wt.Scale3D.Z, 4) },
                            ["emissive_boost"] = Math.Round(emBoost, 2),
                            ["use_em"] = useEm,
                            ["color"] = emColor,
                            ["material"] = matPath,
                            ["source_kind"] = "emissive_mesh",
                        });
                    }
                }
            }

            // 2b. Emit inherited Blueprint SCS LightComponents on LF_* / BP_* actors that lacked .umap component exports
            foreach (var (actor, clsPath, rootWt) in actorExports)
            {
                if (actorsWithLightComps.Contains(actor.Name)) continue;
                var rPos = rootWt.Translation;
                if (Math.Abs(rPos.X) < 1.0 && Math.Abs(rPos.Y) < 1.0 && Math.Abs(rPos.Z) < 1.0) continue;
                var tmpls = GetBpLightTemplates(clsPath);
                if (tmpls.Count == 0) continue;
                foreach (var (compName, tcls, relTr, tmplObj) in tmpls)
                {
                    if (handledActorLights.Contains($"{actor.Name}|{compName}")) continue;
                    bool visible = !tmplObj.TryGetValue(out bool bv, "bVisible") || bv;
                    bool hidden = tmplObj.TryGetValue(out bool bh, "bHiddenInGame") && bh;
                    bool affectsWorld = !tmplObj.TryGetValue(out bool baw, "bAffectsWorld") || baw;
                    if (!visible || !affectsWorld) continue;

                    float intensity = tmplObj.TryGetValue(out float fInt, "Intensity") ? fInt : 3200f;
                    if (intensity <= 0.0f) intensity = 3200f;

                    var wt = relTr * rootWt;
                    var wPos = wt.Translation;
                    var wRot = wt.Rotator();
                    if (Math.Abs(wPos.X) < 1.0 && Math.Abs(wPos.Y) < 1.0 && Math.Abs(wPos.Z) < 1.0) continue;

                    int r = 255, g = 255, b = 255;
                    ReadLightColor(tmplObj, ref r, ref g, ref b);
                    bool useTemp = tmplObj.TryGetValue(out bool bt, "bUseTemperature") && bt;
                    float temp = tmplObj.TryGetValue(out float ft, "Temperature") ? ft : 6500f;
                    float atten = tmplObj.TryGetValue(out float fa, "AttenuationRadius") ? fa : 1000f;
                    float srcRad = tmplObj.TryGetValue(out float fsr, "SourceRadius") ? fsr : 0f;
                    float innerCone = tmplObj.TryGetValue(out float fic, "InnerConeAngle") ? fic : 0f;
                    bool hasOuterCone = tmplObj.TryGetValue(out float outerCone, "OuterConeAngle");
                    if (!hasOuterCone) outerCone = 44f;
                    float srcW = tmplObj.TryGetValue(out float fsw, "SourceWidth") ? fsw : 64f;
                    float srcH = tmplObj.TryGetValue(out float fsh, "SourceHeight") ? fsh : 64f;
                    bool castShadows = !tmplObj.TryGetValue(out bool bcs, "CastShadows") || bcs;
                    float indirect = tmplObj.TryGetValue(out float fin, "IndirectLightingIntensity") ? fin : 1.0f;
                    string mobility = tmplObj.TryGetValue(out object? mob, "Mobility") && mob != null ? mob.ToString()! : "Static";
                    string intensityUnits = tmplObj.TryGetValue(out object? iuObj, "IntensityUnits") && iuObj != null ? iuObj.ToString() ?? "Default" : "Default";
                    bool bUseInvSq = !tmplObj.TryGetValue(out bool binv, "bUseInverseSquaredFalloff") || binv;

                    string mappedType = tcls;
                    if (tcls.Contains("InteractorLightComponent", StringComparison.OrdinalIgnoreCase))
                        mappedType = (hasOuterCone && outerCone < 85.0f) ? "SpotLightComponent" : "PointLightComponent";

                    double cx = Math.Round(SCALE * wPos.X + OX, 3);
                    double cy = Math.Round(-SCALE * wPos.Y + OY, 3);
                    double cz = Math.Round(SCALE * wPos.Z + OZ, 3);
                    double cp = Math.Round((-wRot.Pitch % 360.0 + 360.0) % 360.0, 3);
                    double cyaw = Math.Round((-wRot.Yaw % 360.0 + 360.0) % 360.0, 3);
                    double croll = Math.Round((wRot.Roll % 360.0 + 360.0) % 360.0, 3);

                    classCounts.AddOrUpdate(tcls, 1, (_, c) => c + 1);
                    sourceKindCounts.AddOrUpdate("bp_scs_light", 1, (_, c) => c + 1);
                    umapCounts.AddOrUpdate(umap, 1, (_, c) => c + 1);

                    results.Add(new Dictionary<string, object?>
                    {
                        ["umap"] = umap,
                        ["outer"] = actor.Name,
                        ["name"] = actor.Name,
                        ["comp_name"] = compName,
                        ["type"] = mappedType,
                        ["class"] = tcls,
                        ["source_kind"] = "bp_scs_light",
                        ["pos"] = new[] { Math.Round(wPos.X, 2), Math.Round(wPos.Y, 2), Math.Round(wPos.Z, 2) },
                        ["ue_pos"] = new[] { Math.Round(wPos.X, 2), Math.Round(wPos.Y, 2), Math.Round(wPos.Z, 2) },
                        ["ue_rot"] = new[] { Math.Round(wRot.Pitch, 2), Math.Round(wRot.Yaw, 2), Math.Round(wRot.Roll, 2) },
                        ["cs2_pos"] = new[] { cx, cy, cz },
                        ["cs2_ang"] = new[] { cp, cyaw, croll },
                        ["color"] = new[] { r, g, b },
                        ["use_temp"] = useTemp,
                        ["temp"] = Math.Round(temp, 1),
                        ["intensity"] = Math.Round(intensity, 3),
                        ["units"] = intensityUnits,
                        ["bUseInverseSquaredFalloff"] = bUseInvSq,
                        ["indirect"] = Math.Round(indirect, 2),
                        ["atten"] = Math.Round(atten, 1),
                        ["atten_ue"] = Math.Round(atten, 1),
                        ["atten_cs2"] = Math.Round(atten * SCALE, 1),
                        ["src_rad_cs2"] = Math.Round(srcRad * SCALE, 1),
                        ["rect_w_cs2"] = Math.Round(srcW * SCALE, 1),
                        ["rect_h_cs2"] = Math.Round(srcH * SCALE, 1),
                        ["inner_cone"] = Math.Round(innerCone, 1),
                        ["outer_cone"] = Math.Round(outerCone, 1),
                        ["visible"] = visible,
                        ["hidden"] = hidden,
                        ["affects_world"] = affectsWorld,
                        ["cast_shadows"] = castShadows,
                        ["mobility"] = mobility,
                    });
                }
            }
        }
        catch { Interlocked.Increment(ref errors); }
        finally
        {
            int n = Interlocked.Increment(ref scanned);
            if (n % 200 == 0 || n == lightUmaps.Count)
                Console.WriteLine($"  scanned {n}/{lightUmaps.Count} umaps, lights={results.Count}, emissives={emissives.Count}");
        }
    });

    var list = results.OrderBy(d => d["umap"]?.ToString()).ThenBy(d => d["outer"]?.ToString()).ThenBy(d => d["comp_name"]?.ToString()).ToList();
    string outJson = Path.Combine(exDir, "interior_lights.json");
    File.WriteAllText(outJson, System.Text.Json.JsonSerializer.Serialize(list));

    var emList = emissives.OrderBy(d => d["umap"]?.ToString()).ThenBy(d => d["outer"]?.ToString()).ThenBy(d => d["comp_name"]?.ToString()).ToList();
    string outEmJson = Path.Combine(exDir, "zerodam_emissives.json");
    File.WriteAllText(outEmJson, System.Text.Json.JsonSerializer.Serialize(emList));

    Console.WriteLine($"DONE extract-lights in {sw.Elapsed.TotalSeconds:F1}s! scanned={scanned}, errors={errors}, extracted={list.Count} -> {outJson}, emissives={emList.Count} -> {outEmJson}");
    foreach (var kv in sourceKindCounts.OrderByDescending(k => k.Value))
        Console.WriteLine($"  [kind] {kv.Value,6}  {kv.Key}");
    foreach (var kv in classCounts.OrderByDescending(k => k.Value))
        Console.WriteLine($"  [cls ] {kv.Value,6}  {kv.Key}");
    foreach (var kv in umapCounts.GroupBy(u => string.Join("/", u.Key.Split('/').Take(5))).OrderByDescending(g => g.Sum(x => x.Value)).Take(15))
        Console.WriteLine($"  {kv.Sum(x => x.Value),6}  {kv.Key}");
}

public class OpenWorldFoliageProbe : UObject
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
