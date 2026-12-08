using System.Text.Json;
using CUE4Parse.Compression;
using CUE4Parse.Encryption.Aes;
using CUE4Parse.FileProvider;
using CUE4Parse.UE4.Assets;
using CUE4Parse.UE4.Assets.Exports;
using CUE4Parse.UE4.Assets.Exports.Animation;
using CUE4Parse.UE4.Assets.Exports.Engine;
using CUE4Parse.UE4.Assets.Exports.Material;
using CUE4Parse.UE4.Assets.Exports.StaticMesh;
using CUE4Parse.UE4.Assets.Exports.Texture;
using CUE4Parse.UE4.Versions;
using CUE4Parse_Conversion.Animations;
using CUE4Parse_Conversion.Dto;
using CUE4Parse_Conversion.Formats.Meshes;
using CUE4Parse_Conversion.Options;
using CUE4Parse_Conversion.Textures;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Serilog;
using SixLabors.ImageSharp;
using SixLabors.ImageSharp.PixelFormats;
using SixLabors.ImageSharp.Processing;

Log.Logger = new LoggerConfiguration().MinimumLevel.Error().WriteTo.Console().CreateLogger();

string extractRoot = @"F:\dfcs\df-extract-20261105";
string dfPaksDir = @"F:\SteamLibrary\steamapps\common\Delta Force\Game\DeltaForce\Content\Paks";
string outDir = @"F:\dfcs\df-containers-20261204\extracted";
string mode = args.Length > 0 ? args[0] : "probe-tables";
Directory.CreateDirectory(outDir);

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
ObjectTypeRegistry.RegisterClass("VirtualMaterialInstanceConstant", typeof(CUE4Parse.GameTypes.DFHO.Assets.Exports.UVirtualMaterialInstanceConstant));
ObjectTypeRegistry.RegisterClass("Texture2DSpriteAtlas", typeof(UTexture2D));
Console.WriteLine($"Mounted {mounted}/{pakCount} paks | Total files: {provider.Files.Count}");

bool DecodeTextureToPng(UTexture2D tex, string outPngPath, int cropX = -1, int cropY = -1, int cropW = -1, int cropH = -1)
{
    var bm = tex.Decode(new ExportOptions());
    if (bm == null) return false;
    Image<Rgba32> img;
    if (bm.PixelFormat.ToString().Contains("Bgra", StringComparison.OrdinalIgnoreCase))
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
        if (cropX >= 0 && cropY >= 0 && cropW > 0 && cropH > 0 && cropX + cropW <= img.Width && cropY + cropH <= img.Height)
        {
            using var cropped = img.Clone(ctx => ctx.Crop(new Rectangle(cropX, cropY, cropW, cropH)));
            cropped.SaveAsPng(outPngPath);
        }
        else
        {
            img.SaveAsPng(outPngPath);
        }
    }
    return true;
}

Dictionary<string, string> ExtractMaterialTextures(UMaterialInterface? matObj, string texDir)
{
    var texMap = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    if (matObj == null) return texMap;
    var q = new Queue<UMaterialInterface>();
    var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    q.Enqueue(matObj);
    while (q.Count > 0)
    {
        var cur = q.Dequeue();
        if (!seen.Add(cur.GetPathName())) continue;
        try
        {
            var j = JObject.Parse(JsonConvert.SerializeObject(cur));
            var props = j["Properties"];
            var tpv = props?["TextureParameterValues"] as JArray;
            if (tpv != null)
            {
                foreach (var entry in tpv)
                {
                    string pname = (string?)entry["ParameterInfo"]?["Name"] ?? "";
                    string tpathRef = (string?)entry["ParameterValue"]?["ObjectPath"] ?? "";
                    if (string.IsNullOrEmpty(pname) || string.IsNullOrEmpty(tpathRef) || texMap.ContainsKey(pname)) continue;
                    string pkgPath = tpathRef.Contains('.') ? tpathRef[..tpathRef.LastIndexOf('.')] : tpathRef;
                    if (!pkgPath.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase)) pkgPath += ".uasset";
                    if (provider.Files.ContainsKey(pkgPath))
                    {
                        var tex = provider.LoadPackage(pkgPath).GetExports().OfType<UTexture2D>().FirstOrDefault();
                        if (tex != null)
                        {
                            string tfile = $"{tex.Name}.png";
                            string outPng = Path.Combine(texDir, tfile);
                            if (!File.Exists(outPng))
                            {
                                try { DecodeTextureToPng(tex, outPng); } catch { }
                            }
                            if (File.Exists(outPng)) texMap[pname] = tfile;
                        }
                    }
                }
            }
            if (cur is UMaterialInstance miObj && miObj.Parent?.Load<UMaterialInterface>() is { } par)
                q.Enqueue(par);
        }
        catch { }
    }
    return texMap;
}

if (mode == "find-extra-clips")
{
    // For all candidate container meshes, find ALL AnimSequence assets in their folder or parent folder!
    var targetMeshes = new[] {
        "DeltaForce/Content/Models/Props/Collect/props_collect_box_557/props_collect_box_557_3P.uasset",
        "DeltaForce/Content/Models/Props/Collect/props_collect_box_548/props_collect_box_548_3P.uasset",
        "DeltaForce/Content/Models/Props/Collect/props_collect_box_660/props_collect_box_660_3P.uasset",
        "DeltaForce/Content/Models/SceneObjects/props_collect_box_655/props_collect_box_655_3P.uasset",
        "DeltaForce/Content/Models/SceneObjects/props_container_Locker_797/props_container_Locker_797_3P.uasset",
        "DeltaForce/Content/Models/SceneObjects/Bag/SM_GEN_Feature_Day_Bag_01/SM_GEN_Feature_Day_Bag_01.uasset",
        "DeltaForce/Content/Models/SceneObjects/Bag/SM_GEN_Feature_Medikit_little_01/SM_GEN_Feature_Medikit_little_01.uasset",
        "DeltaForce/Content/Models/SceneObjects/SM_Feature_TrashCan_01/SM_Feature_TrashCan_01.uasset",
        "DeltaForce/Content/Models/SceneObjects/SM_Feature_NotebookComputer_01/SM_Feature_NotebookComputer_01.uasset",
        "DeltaForce/Content/Models/SceneObjects/suitcase/SM_GEN_Furniture_suitcase_01.uasset",
        "DeltaForce/Content/Models/SceneObjects/machine/SM_GEN_Feature_vending_machine01.uasset",
        "DeltaForce/Content/Models/SceneObjects/Icebox/fridge.uasset",
        "DeltaForce/Content/Models/SceneObjects/SM_GEN_Feature_Closestool_01/SM_GEN_Feature_Closestool_01.uasset",
        "DeltaForce/Content/Models/SceneObjects/SM_GEN_Featue_Cellar_01/SM_GEN_Featue_Cellar_01_open.uasset",
        "DeltaForce/Content/Models/Props/container/Prop_Container_InsulatedMedicalBox_1468/Prop_Container_InsulatedMedicalBox_1468_3P_Skin.uasset",
        "DeltaForce/Content/Models/Props/container/props_Container_ArknightsSupplies_1246/props_Container_ArknightsSupplies_1246_3P.uasset",
        "DeltaForce/Content/Models/Props/container/Prop_Container_ProtectionSuit_1454/Prop_Container_ProtectionSuit_1454_1P.uasset",
        "DeltaForce/Content/Models/Props/container/Prop_Container_RadioactiveContainers_1455/Prop_Container_RadioactiveContainers_1455_1P.uasset",
        "DeltaForce/Content/Models/SceneObjects/Prop_Container_MetalBox_1517/Prop_Container_MetalBox_1517_3P.uasset",
        "DeltaForce/Content/Models/SceneObjects/Prop_Container_NukesBackpack_1469/Prop_Container_NukesBackpack_1469_1P.uasset",
        "DeltaForce/Content/Models/SceneObjects/Prop_Container_ShieldingBox_1524/Prop_Container_ShieldingBox_1524_1P.uasset",
        "DeltaForce/Content/Models/SceneObjects/Prop_Container_WasteContainer_1560/Prop_Container_WasteContainer_1560_3P.uasset",
        "DeltaForce/Content/Models/Props/Collect/SM_Feature_Goldcoins_01/SM_Feature_Goldcoins_01.uasset",
    };
    var outList = new List<object>();
    foreach (var m in targetMeshes)
    {
        var actual = provider.Files.Keys.FirstOrDefault(k => k.Equals(m, StringComparison.OrdinalIgnoreCase));
        if (actual == null) { Console.WriteLine($"  MISSING: {m}"); continue; }
        string dir = actual[..actual.LastIndexOf('/')];
        var anims = provider.Files.Keys
            .Where(k => k.StartsWith(dir + "/", StringComparison.OrdinalIgnoreCase) && k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) &&
                        (k.Contains("Anim", StringComparison.OrdinalIgnoreCase) || k.Contains("Open", StringComparison.OrdinalIgnoreCase) || k.Contains("Close", StringComparison.OrdinalIgnoreCase) || k.Contains("Idle", StringComparison.OrdinalIgnoreCase)))
            .Where(k => !k.Equals(actual, StringComparison.OrdinalIgnoreCase) && !k.Contains("Physics", StringComparison.OrdinalIgnoreCase) && !k.Contains("Skeleton", StringComparison.OrdinalIgnoreCase) && !k.Contains("ABP_", StringComparison.OrdinalIgnoreCase))
            .OrderBy(k => k).ToList();
        outList.Add(new { mesh = actual, anims });
        Console.WriteLine($"  OK {Path.GetFileNameWithoutExtension(actual),-44} anims={anims.Count} -> {string.Join(", ", anims.Select(a => Path.GetFileNameWithoutExtension(a)))}");
    }
    // Also check BirdNest!
    var nests = provider.Files.Keys.Where(k => k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) && (k.Contains("BirdNest", StringComparison.OrdinalIgnoreCase) || k.Contains("Bird_Nest", StringComparison.OrdinalIgnoreCase) || k.Contains("Nest", StringComparison.OrdinalIgnoreCase) && k.Contains("Prop", StringComparison.OrdinalIgnoreCase))).OrderBy(k => k).ToList();
    Console.WriteLine($"BirdNest candidates ({nests.Count}):");
    foreach (var n in nests.Take(25)) Console.WriteLine("  NEST: " + n);
    File.WriteAllText(Path.Combine(outDir, "extra_container_clips.json"), JsonConvert.SerializeObject(outList, Formatting.Indented));
}
else if (mode == "find-extra-containers")
{
    // Scan ALL SkeletalMesh assets with Open/Close anims in Models/Props/Collect, Models/Props/container, Models/SceneObjects, or named BirdNest/Locker/Stash/Backpack/Safe/Crate/Suitcase!
    var anims = provider.Files.Keys
        .Where(k => k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) &&
                    (k.Contains("/Anim", StringComparison.OrdinalIgnoreCase) || k.Contains("_Open", StringComparison.OrdinalIgnoreCase) || k.Contains("_Close", StringComparison.OrdinalIgnoreCase)) &&
                    (k.Contains("Models/Props/", StringComparison.OrdinalIgnoreCase) || k.Contains("Models/SceneObjects/", StringComparison.OrdinalIgnoreCase) || k.Contains("PropAppear/", StringComparison.OrdinalIgnoreCase)) &&
                    (k.Contains("Open", StringComparison.OrdinalIgnoreCase) || k.Contains("Close", StringComparison.OrdinalIgnoreCase)))
        .OrderBy(k => k)
        .ToList();
    var byDir = new Dictionary<string, List<string>>(StringComparer.OrdinalIgnoreCase);
    foreach (var a in anims)
    {
        var parts = a.Split('/');
        // folder above Anim/Anims
        int idx = Array.FindIndex(parts, p => p.Equals("Anim", StringComparison.OrdinalIgnoreCase) || p.Equals("Anims", StringComparison.OrdinalIgnoreCase));
        string folder = idx > 0 ? string.Join("/", parts.Take(idx)) : string.Join("/", parts.Take(parts.Length - 1));
        if (!byDir.TryGetValue(folder, out var list)) byDir[folder] = list = new List<string>();
        list.Add(a);
    }
    Console.WriteLine($"Total animated prop folders with Open/Close: {byDir.Count}");
    var found = new List<object>();
    foreach (var kv in byDir.OrderBy(x => x.Key))
    {
        string folder = kv.Key;
        var meshes = provider.Files.Keys
            .Where(k => k.StartsWith(folder + "/", StringComparison.OrdinalIgnoreCase) && k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) &&
                        !k.Contains("/Anim", StringComparison.OrdinalIgnoreCase) && !k.Contains("/Material", StringComparison.OrdinalIgnoreCase) && !k.Contains("/Texture", StringComparison.OrdinalIgnoreCase))
            .OrderBy(k => k).ToList();
        string? skPath = null;
        foreach (var mp in meshes)
        {
            if (mp.Contains("Skeleton", StringComparison.OrdinalIgnoreCase) || mp.Contains("Physics", StringComparison.OrdinalIgnoreCase) || mp.Contains("MI_", StringComparison.OrdinalIgnoreCase) || mp.Contains("T_", StringComparison.OrdinalIgnoreCase)) continue;
            try
            {
                var pkg = provider.LoadPackage(mp);
                if (pkg.ExportsLazy.Any(e => e.Value is USkinnedAsset))
                {
                    skPath = mp;
                    break;
                }
            }
            catch { }
        }
        if (skPath != null)
        {
            found.Add(new { folder, mesh = skPath, anims = kv.Value });
            Console.WriteLine($"  ANIM_CNT: {skPath} (anims={kv.Value.Count})");
        }
    }
    File.WriteAllText(Path.Combine(outDir, "all_animated_containers_pak.json"), JsonConvert.SerializeObject(found, Formatting.Indented));
}
else if (mode == "list-all-containers")
{
    var bps = provider.Files.Keys
        .Where(k => k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) &&
                    k.Contains("BP_InteractorContainer", StringComparison.OrdinalIgnoreCase))
        .OrderBy(k => k)
        .ToList();
    Console.WriteLine($"Total BP_InteractorContainer blueprints: {bps.Count}");
    var results = new List<object>();
    foreach (var bp in bps)
    {
        try
        {
            var pkg = provider.LoadPackage(bp);
            var exports = pkg.GetExports().ToList();
            string? skMesh = null;
            string? smMesh = null;
            foreach (var ex in exports)
            {
                var j = JObject.Parse(JsonConvert.SerializeObject(ex));
                var props = j["Properties"] as JObject;
                if (props == null) continue;
                var sm = props["SkeletalMesh"]?["ObjectPath"]?.ToString();
                if (!string.IsNullOrEmpty(sm)) skMesh ??= sm;
                var stm = props["StaticMesh"]?["ObjectPath"]?.ToString();
                if (!string.IsNullOrEmpty(stm)) smMesh ??= stm;
            }
            string bpName = Path.GetFileNameWithoutExtension(bp);
            results.Add(new { bpName, bpPath = bp, skMesh, smMesh });
            Console.WriteLine($"  {bpName,-46} | SK={skMesh ?? "-"} | SM={smMesh ?? "-"}");
        }
        catch (Exception e) { Console.WriteLine($"  ERR {bp}: {e.Message}"); }
    }
    File.WriteAllText(Path.Combine(outDir, "all_bp_containers.json"), JsonConvert.SerializeObject(results, Formatting.Indented));
}
else if (mode == "probe-r13n")
{
    var r13Dir = Path.Combine(outDir, "r13n_tables");
    Directory.CreateDirectory(r13Dir);
    var r13Files = provider.Files.Keys
        .Where(k => k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) && k.Contains("/R13N/", StringComparison.OrdinalIgnoreCase) && k.Contains("DataTables", StringComparison.OrdinalIgnoreCase))
        .OrderBy(k => k)
        .ToList();
    Console.WriteLine($"R13N DataTables count: {r13Files.Count}");
    File.WriteAllLines(Path.Combine(r13Dir, "r13n_list.txt"), r13Files);
    var wanted = r13Files.Where(k =>
        k.Contains("Loot", StringComparison.OrdinalIgnoreCase) ||
        k.Contains("Box", StringComparison.OrdinalIgnoreCase) ||
        k.Contains("Container", StringComparison.OrdinalIgnoreCase) ||
        k.Contains("Search", StringComparison.OrdinalIgnoreCase) ||
        k.Contains("Drop", StringComparison.OrdinalIgnoreCase) ||
        k.Contains("Collect", StringComparison.OrdinalIgnoreCase) ||
        k.Contains("Safe", StringComparison.OrdinalIgnoreCase) ||
        k.Contains("Item", StringComparison.OrdinalIgnoreCase) && !k.Contains("CommonItemAssets", StringComparison.OrdinalIgnoreCase) && !k.Contains("GameItem.uasset", StringComparison.OrdinalIgnoreCase))
        .ToList();
    Console.WriteLine($"Wanted R13N loot/container/item tables ({wanted.Count}):");
    foreach (var w in wanted) Console.WriteLine("  " + w);
    foreach (var m in wanted.Take(60))
    {
        try
        {
            var ex = provider.LoadPackage(m).GetExports().ToList();
            if (ex.Count == 0) continue;
            string fn = Path.GetFileNameWithoutExtension(m) + ".json";
            string outp = Path.Combine(r13Dir, fn);
            if (File.Exists(outp)) outp = Path.Combine(r13Dir, Path.GetFileNameWithoutExtension(m) + "_" + Math.Abs(m.GetHashCode()) + ".json");
            File.WriteAllText(outp, JsonConvert.SerializeObject(ex, Formatting.Indented));
            Console.WriteLine($"  DUMPED {Path.GetFileName(outp)} ({new FileInfo(outp).Length:N0} B)");
        }
        catch (Exception e) { Console.WriteLine($"  SKIP {m}: {e.Message}"); }
    }
    // Extract GameItem.locres EN cleanly without overwriting!
    string giLoc = "DeltaForce/Content/Localization/GameItem/en/GameItem.locres";
    if (provider.TryCreateReader(giLoc, out var reader))
    {
        var res = new CUE4Parse.UE4.Localization.FTextLocalizationResource(reader);
        var enMap = new Dictionary<string, string>();
        foreach (var ns in res.Entries)
            foreach (var kv in ns.Value)
                enMap[kv.Key.Str] = kv.Value.LocalizedString;
        File.WriteAllText(Path.Combine(r13Dir, "en_gameitem_loc.json"), JsonConvert.SerializeObject(enMap, Formatting.Indented));
        Console.WriteLine($"  SAVED en_gameitem_loc.json: {enMap.Count} EN strings!");
    }
}
else if (mode == "probe-sol")
{
    var solDir = Path.Combine(outDir, "sol_tables");
    Directory.CreateDirectory(solDir);
    var solFiles = provider.Files.Keys
        .Where(k => k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase))
        .Where(k =>
            k.Contains("/DataTables/SOL/", StringComparison.OrdinalIgnoreCase) ||
            k.Contains("/DataTables/Common/", StringComparison.OrdinalIgnoreCase) ||
            k.Contains("SearchTime", StringComparison.OrdinalIgnoreCase) ||
            k.Contains("ContainerBox", StringComparison.OrdinalIgnoreCase) ||
            k.Contains("LootBox", StringComparison.OrdinalIgnoreCase) ||
            k.Contains("GameItem", StringComparison.OrdinalIgnoreCase) && k.Contains("LOC_", StringComparison.OrdinalIgnoreCase))
        .OrderBy(k => k)
        .ToList();
    Console.WriteLine($"SOL/Common/LOC matches: {solFiles.Count}");
    File.WriteAllLines(Path.Combine(solDir, "sol_list.txt"), solFiles);
    foreach (var m in solFiles) Console.WriteLine("  " + m);

    // Also check .locres files for English GameItem names!
    var locres = provider.Files.Keys.Where(k => k.EndsWith(".locres", StringComparison.OrdinalIgnoreCase)).OrderBy(k => k).ToList();
    Console.WriteLine($"Locres files ({locres.Count}):");
    foreach (var l in locres.Take(30)) Console.WriteLine("  " + l);

    // Dump all SOL DataTables (<= 60) + all English .locres if found
    foreach (var m in solFiles.Where(x => x.Contains("/DataTables/SOL/", StringComparison.OrdinalIgnoreCase) && !x.Contains("SeamlessMap", StringComparison.OrdinalIgnoreCase)).Take(50))
    {
        try
        {
            var ex = provider.LoadPackage(m).GetExports().ToList();
            if (ex.Count == 0) continue;
            string fn = Path.GetFileNameWithoutExtension(m) + ".json";
            string outp = Path.Combine(solDir, fn);
            if (File.Exists(outp)) outp = Path.Combine(solDir, Path.GetFileNameWithoutExtension(m) + "_" + Math.Abs(m.GetHashCode()) + ".json");
            File.WriteAllText(outp, JsonConvert.SerializeObject(ex, Formatting.Indented));
            Console.WriteLine($"  DUMPED {Path.GetFileName(outp)} ({new FileInfo(outp).Length:N0} B)");
        }
        catch (Exception e) { Console.WriteLine($"  SKIP {m}: {e.Message}"); }
    }
    // Check for Game.locres in en/en-US and parse with TextLocalizationResource!
    foreach (var lr in locres.Where(x => x.Contains("/en/", StringComparison.OrdinalIgnoreCase) || x.Contains("/en-US/", StringComparison.OrdinalIgnoreCase)))
    {
        try
        {
            if (provider.TryCreateReader(lr, out var reader))
            {
                var res = new CUE4Parse.UE4.Localization.FTextLocalizationResource(reader);
                var enMap = new Dictionary<string, string>();
                foreach (var ns in res.Entries)
                {
                    if (ns.Key.Str.Contains("LOC_GameItem", StringComparison.OrdinalIgnoreCase) || ns.Key.Str.Contains("GameItem", StringComparison.OrdinalIgnoreCase))
                    {
                        foreach (var kv in ns.Value) enMap[kv.Key.Str] = kv.Value.LocalizedString;
                    }
                }
                if (enMap.Count > 0)
                {
                    string outp = Path.Combine(solDir, "en_gameitem_loc.json");
                    File.WriteAllText(outp, JsonConvert.SerializeObject(enMap, Formatting.Indented));
                    Console.WriteLine($"  EXTRACTED EN LOC_GameItem from {lr}: {enMap.Count} strings!");
                }
            }
        }
        catch (Exception e) { Console.WriteLine($"  LOCRES {lr} ERR: {e.Message}"); }
    }
}
else if (mode == "probe-tables")
{
    var tablesDir = Path.Combine(outDir, "tables");
    Directory.CreateDirectory(tablesDir);

    var matches = provider.Files.Keys
        .Where(k => k.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase))
        .Where(k =>
            k.Contains("EnumLoot", StringComparison.OrdinalIgnoreCase) ||
            k.Contains("LootBox", StringComparison.OrdinalIgnoreCase) ||
            (k.Contains("Container", StringComparison.OrdinalIgnoreCase) && (k.Contains("Table", StringComparison.OrdinalIgnoreCase) || k.Contains("Data", StringComparison.OrdinalIgnoreCase) || k.Contains("Config", StringComparison.OrdinalIgnoreCase))) ||
            k.Contains("ItemSearch", StringComparison.OrdinalIgnoreCase) ||
            k.Contains("SearchTime", StringComparison.OrdinalIgnoreCase) ||
            k.Contains("DropTable", StringComparison.OrdinalIgnoreCase) ||
            k.Contains("LootTable", StringComparison.OrdinalIgnoreCase) ||
            k.Contains("LootPool", StringComparison.OrdinalIgnoreCase) ||
            k.Contains("LootGroup", StringComparison.OrdinalIgnoreCase) ||
            k.Contains("LootDrop", StringComparison.OrdinalIgnoreCase) ||
            k.Contains("BoxLoot", StringComparison.OrdinalIgnoreCase) ||
            k.Contains("InventoryBox", StringComparison.OrdinalIgnoreCase) ||
            k.Contains("SOL_Loot", StringComparison.OrdinalIgnoreCase) ||
            (k.Contains("DataTables/", StringComparison.OrdinalIgnoreCase) && (k.Contains("Loot", StringComparison.OrdinalIgnoreCase) || k.Contains("Box", StringComparison.OrdinalIgnoreCase) || k.Contains("Drop", StringComparison.OrdinalIgnoreCase) || k.Contains("Search", StringComparison.OrdinalIgnoreCase) || k.Contains("Collect", StringComparison.OrdinalIgnoreCase) || k.Contains("Container", StringComparison.OrdinalIgnoreCase) || k.Contains("Item", StringComparison.OrdinalIgnoreCase))) ||
            k.Contains("LOC_GameItem", StringComparison.OrdinalIgnoreCase))
        .OrderBy(k => k)
        .ToList();

    Console.WriteLine($"Found {matches.Count} loot/container/loc table candidates:");
    File.WriteAllLines(Path.Combine(tablesDir, "table_candidates.txt"), matches);
    foreach (var m in matches.Take(120)) Console.WriteLine("  " + m);

    int dumped = 0;
    foreach (var m in matches)
    {
        if (m.Contains("BP_Interactor", StringComparison.OrdinalIgnoreCase)) continue;
        if (m.Contains("/Models/", StringComparison.OrdinalIgnoreCase) || m.Contains("/Texture", StringComparison.OrdinalIgnoreCase) || m.Contains("/Material", StringComparison.OrdinalIgnoreCase)) continue;
        if (m.Contains("CommonItemAssets_", StringComparison.OrdinalIgnoreCase) || Path.GetFileNameWithoutExtension(m).Equals("GameItem", StringComparison.OrdinalIgnoreCase)) continue;
        try
        {
            var exports = provider.LoadPackage(m).GetExports().ToList();
            if (exports.Count == 0) continue;
            string safeName = Path.GetFileNameWithoutExtension(m);
            string parentDir = m.Split('/').Reverse().Skip(1).FirstOrDefault() ?? "";
            string outName = safeName + (m.Contains("Localization", StringComparison.OrdinalIgnoreCase) || m.Contains("StringTables", StringComparison.OrdinalIgnoreCase) ? "_" + parentDir : "") + ".json";
            string outPath = Path.Combine(tablesDir, outName);
            if (File.Exists(outPath)) outPath = Path.Combine(tablesDir, $"{safeName}_{Math.Abs(m.GetHashCode())}.json");
            File.WriteAllText(outPath, JsonConvert.SerializeObject(exports, Formatting.Indented));
            Console.WriteLine($"  DUMPED {Path.GetFileName(outPath)} ({new FileInfo(outPath).Length:N0} B) <- {m}");
            dumped++;
            if (dumped >= 80) break;
        }
        catch (Exception ex)
        {
            Console.WriteLine($"  SKIP {m}: {ex.Message}");
        }
    }
}
else if (mode == "export-container-anims")
{
    string specPath = args[1];
    string animOut = args[2];
    Directory.CreateDirectory(animOut);
    using var specDoc = JsonDocument.Parse(File.ReadAllText(specPath));
    var opt = new ExportOptions(meshFormat: EMeshFormat.Gltf2, meshQuality: EMeshQuality.Highest, exportMaterials: false, socketFormat: ESocketFormat.None, includeDisabledMeshSections: true);

    foreach (var item in specDoc.RootElement.EnumerateArray())
    {
        string id = item.GetProperty("id").GetString()!;
        string meshPath = item.GetProperty("mesh").GetString()!;
        var itemDir = Path.Combine(animOut, id);
        Directory.CreateDirectory(itemDir);
        Console.WriteLine($"=== Container {id}: {meshPath} ===");
        try
        {
            var meshPkg = provider.LoadPackage(meshPath);
            var mesh = meshPkg.ExportsLazy.Select(x => x.Value).OfType<USkinnedAsset>().First();
            using (var dto = new SkeletalMeshDto(mesh, opt))
            {
                var files = new GltfMeshFormat().BuildSkeletalMesh(mesh.Name, mesh.GetPathName(), opt, dto);
                foreach (var f in files)
                    File.WriteAllBytes(Path.Combine(itemDir, id + (f.NameSuffix ?? "") + "." + f.Extension), f.Data);
            }

            var matInfo = new List<object>();
            var texDir = Path.Combine(itemDir, "textures");
            Directory.CreateDirectory(texDir);
            for (int mi = 0; mi < mesh.SkeletalMaterials.Length; mi++)
            {
                var s = mesh.SkeletalMaterials[mi];
                var matObj = s.MaterialInterface?.Load<UMaterialInterface>();
                var slotName = s.MaterialSlotName?.Text ?? matObj?.Name ?? $"mat_{mi}";
                var texMap = ExtractMaterialTextures(matObj, texDir);
                matInfo.Add(new { slot = mi, name = slotName, material = matObj?.GetPathName(), textures = texMap });
            }
            File.WriteAllText(Path.Combine(itemDir, "materials.json"), JsonConvert.SerializeObject(matInfo, Formatting.Indented));

            var refSkel = mesh.ReferenceSkeleton;
            var clipsOut = new Dictionary<string, object>();
            foreach (var clipProp in item.GetProperty("clips").EnumerateObject())
            {
                string clipKey = clipProp.Name;
                string? clipPath = clipProp.Value.GetString();
                if (string.IsNullOrWhiteSpace(clipPath)) continue;
                try
                {
                    var animPkg = provider.LoadPackage(clipPath);
                    var anim = animPkg.ExportsLazy.Select(x => x.Value).OfType<UAnimSequence>().First();
                    var set = AnimConverter.ConvertAnims(anim);
                    var seq = set.Sequences.Single();
                    var sr = set.Skeleton.ReferenceSkeleton;
                    var bones = new List<object>();
                    for (int bi = 0; bi < refSkel.FinalRefBoneInfo.Length; bi++)
                    {
                        var binfo = refSkel.FinalRefBoneInfo[bi];
                        var rest = refSkel.FinalRefBonePose[bi];
                        int si = Array.FindIndex(sr.FinalRefBoneInfo, b => b.Name.Text == binfo.Name.Text);
                        var frames = new List<object>();
                        int nf = Math.Max(1, seq.NumFrames);
                        for (int fi = 0; fi < nf; fi++)
                        {
                            var q = rest.Rotation;
                            var t = rest.Translation;
                            var s = rest.Scale3D;
                            if (si >= 0 && si < seq.Tracks.Count)
                            {
                                var tr = seq.Tracks[si];
                                tr.GetBoneTransform(fi, seq.NumFrames, ref q, ref t, ref s);
                                seq.RetargetBoneTransform(si, rest, ref q, ref t, ref s);
                            }
                            frames.Add(new { f = fi, t = new[] { t.X, t.Y, t.Z }, q = new[] { q.X, q.Y, q.Z, q.W }, s = new[] { s.X, s.Y, s.Z } });
                        }
                        bones.Add(new { name = binfo.Name.Text, parent = binfo.ParentIndex, rest = new { t = new[] { rest.Translation.X, rest.Translation.Y, rest.Translation.Z }, q = new[] { rest.Rotation.X, rest.Rotation.Y, rest.Rotation.Z, rest.Rotation.W }, s = new[] { rest.Scale3D.X, rest.Scale3D.Y, rest.Scale3D.Z } }, frames });
                    }
                    clipsOut[clipKey] = new { path = clipPath, numFrames = seq.NumFrames, fps = seq.FramesPerSecond, duration = seq.AnimEndTime, bones };
                    Console.WriteLine($"  CLIP {clipKey}: {seq.NumFrames} frames @ {seq.FramesPerSecond:F1}fps ({seq.AnimEndTime:F2}s)");
                }
                catch (Exception ex)
                {
                    Console.WriteLine($"  CLIP {clipKey} ERR: {ex.Message}");
                }
            }
            File.WriteAllText(Path.Combine(itemDir, "animations.json"), JsonConvert.SerializeObject(clipsOut));
        }
        catch (Exception ex)
        {
            Console.WriteLine($"  ERR {id}: {ex.Message}");
        }
    }
}
else if (mode == "export-items")
{
    string jobsPath = args[1];
    string itemsOut = args[2];
    Directory.CreateDirectory(itemsOut);
    using var doc = JsonDocument.Parse(File.ReadAllText(jobsPath));
    var opt = new ExportOptions(meshFormat: EMeshFormat.Gltf2, meshQuality: EMeshQuality.Highest, exportMaterials: false, socketFormat: ESocketFormat.None, includeDisabledMeshSections: true);
    int ok = 0, fail = 0;
    foreach (var job in doc.RootElement.EnumerateArray())
    {
        string key = job.GetProperty("key").GetString()!;
        string meshPath = job.GetProperty("mesh").GetString()!;
        string? iconPath = job.TryGetProperty("icon", out var ip) ? ip.GetString() : null;
        var jDir = Path.Combine(itemsOut, key);
        Directory.CreateDirectory(jDir);
        string doneMarker = Path.Combine(jDir, "done.json");
        if (File.Exists(doneMarker)) { ok++; continue; }

        try
        {
            string? glbRel = null;
            var matInfo = new List<object>();
            var texDir = Path.Combine(jDir, "textures");
            Directory.CreateDirectory(texDir);

            string pkgPath = meshPath.Contains('.') ? meshPath[..meshPath.LastIndexOf('.')] : meshPath;
            if (pkgPath.StartsWith("/Game/", StringComparison.OrdinalIgnoreCase))
                pkgPath = "DeltaForce/Content/" + pkgPath[6..];
            if (!pkgPath.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase))
                pkgPath += ".uasset";

            var pkg = provider.LoadPackage(pkgPath);
            var exports = pkg.GetExports().ToList();
            UStaticMesh? sm = exports.OfType<UStaticMesh>().FirstOrDefault();
            USkinnedAsset? sk = exports.OfType<USkinnedAsset>().FirstOrDefault();
            if (sm != null)
            {
                using var dto = new StaticMeshDto(sm, opt);
                var files = new GltfMeshFormat().BuildStaticMesh(sm.Name, sm.GetPathName(), opt, dto);
                foreach (var f in files)
                {
                    string outF = Path.Combine(jDir, key + (f.NameSuffix ?? "") + "." + f.Extension);
                    File.WriteAllBytes(outF, f.Data);
                    if (f.Extension.Equals("glb", StringComparison.OrdinalIgnoreCase)) glbRel = outF;
                }
                if (sm.StaticMaterials != null)
                {
                    for (int mi = 0; mi < sm.StaticMaterials.Length; mi++)
                    {
                        var m = sm.StaticMaterials[mi];
                        var matObj = m.MaterialInterface?.Load<UMaterialInterface>();
                        var slotName = m.MaterialSlotName?.ToString() ?? matObj?.Name ?? $"mat_{mi}";
                        var texMap = ExtractMaterialTextures(matObj, texDir);
                        matInfo.Add(new { slot = mi, name = slotName, material = matObj?.GetPathName(), textures = texMap });
                    }
                }
            }
            else if (sk != null)
            {
                using var dto = new SkeletalMeshDto(sk, opt);
                var files = new GltfMeshFormat().BuildSkeletalMesh(sk.Name, sk.GetPathName(), opt, dto);
                foreach (var f in files)
                {
                    string outF = Path.Combine(jDir, key + (f.NameSuffix ?? "") + "." + f.Extension);
                    File.WriteAllBytes(outF, f.Data);
                    if (f.Extension.Equals("glb", StringComparison.OrdinalIgnoreCase)) glbRel = outF;
                }
                    for (int mi = 0; mi < sk.SkeletalMaterials.Length; mi++)
                    {
                        var m = sk.SkeletalMaterials[mi];
                        var matObj = m.MaterialInterface?.Load<UMaterialInterface>();
                        var slotName = m.MaterialSlotName?.ToString() ?? matObj?.Name ?? $"mat_{mi}";
                        var texMap = ExtractMaterialTextures(matObj, texDir);
                        matInfo.Add(new { slot = mi, name = slotName, material = matObj?.GetPathName(), textures = texMap });
                    }
            }
            else
            {
                throw new Exception("No StaticMesh or SkeletalMesh in " + pkgPath);
            }

            string? iconOut = null;
            if (!string.IsNullOrWhiteSpace(iconPath))
            {
                try
                {
                    string ipkg = iconPath.Contains('.') ? iconPath[..iconPath.LastIndexOf('.')] : iconPath;
                    if (ipkg.StartsWith("/Game/", StringComparison.OrdinalIgnoreCase))
                        ipkg = "DeltaForce/Content/" + ipkg[6..];
                    if (!ipkg.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase))
                        ipkg += ".uasset";
                    if (provider.Files.ContainsKey(ipkg))
                    {
                        var iex = provider.LoadPackage(ipkg).GetExports().ToList();
                        UTexture2D? tex = iex.OfType<UTexture2D>().FirstOrDefault();
                        int cx = -1, cy = -1, cw = -1, ch = -1;
                        if (tex == null)
                        {
                            foreach (var ob in iex)
                            {
                                var jo = JObject.Parse(JsonConvert.SerializeObject(ob));
                                var r = (string?)jo["Properties"]?["BakedSourceTexture"]?["ObjectPath"];
                                if (!string.IsNullOrEmpty(r))
                                {
                                    string tpkg = r.Contains('.') ? r[..r.LastIndexOf('.')] : r;
                                    if (!tpkg.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase)) tpkg += ".uasset";
                                    if (provider.Files.ContainsKey(tpkg))
                                    {
                                        tex = provider.LoadPackage(tpkg).GetExports().OfType<UTexture2D>().FirstOrDefault();
                                        var uv = jo["Properties"]?["BakedSourceUV"];
                                        var dim = jo["Properties"]?["BakedSourceDimension"];
                                        if (uv != null && dim != null)
                                        {
                                            cx = (int)Math.Round((double)(uv["X"] ?? 0));
                                            cy = (int)Math.Round((double)(uv["Y"] ?? 0));
                                            cw = (int)Math.Round((double)(dim["X"] ?? 0));
                                            ch = (int)Math.Round((double)(dim["Y"] ?? 0));
                                        }
                                        break;
                                    }
                                }
                            }
                        }
                        if (tex != null)
                        {
                            string ipng = Path.Combine(jDir, "icon.png");
                            if (DecodeTextureToPng(tex, ipng, cx, cy, cw, ch)) iconOut = ipng;
                        }
                    }
                }
                catch { }
            }

            File.WriteAllText(doneMarker, JsonConvert.SerializeObject(new { key, mesh = pkgPath, glb = glbRel, materials = matInfo, icon = iconOut }));
            ok++;
            if (ok % 25 == 0) Console.WriteLine($"  exported {ok} items (fail={fail})...");
        }
        catch (Exception ex)
        {
            fail++;
            File.WriteAllText(Path.Combine(jDir, "error.txt"), ex.Message);
        }
    }
    Console.WriteLine($"ITEMS EXPORT DONE: ok={ok} fail={fail}");
}
