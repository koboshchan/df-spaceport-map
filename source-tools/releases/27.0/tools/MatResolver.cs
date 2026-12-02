using CUE4Parse.Compression;
using CUE4Parse.Encryption.Aes;
using CUE4Parse.FileProvider;
using CUE4Parse.GameTypes.DFHO.Assets.Exports;
using CUE4Parse.UE4.Assets;
using CUE4Parse.UE4.Assets.Exports;
using CUE4Parse.UE4.Assets.Exports.Material;
using CUE4Parse.UE4.Assets.Exports.Texture;
using CUE4Parse.UE4.Versions;
using CUE4Parse_Conversion.Options;
using CUE4Parse_Conversion.Textures;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Serilog;
using SixLabors.ImageSharp;
using SixLabors.ImageSharp.PixelFormats;

Log.Logger = new LoggerConfiguration().MinimumLevel.Error().WriteTo.Console().CreateLogger();

var extractRoot = @"F:\dfcs\df-extract-20261105";
var dfGameDir = @"F:\SteamLibrary\steamapps\common\Delta Force\Game";
var matListPath = args[0];
var outDir = args[1];

OodleHelper.Initialize(Path.Combine(extractRoot, "tools", "oodle-data-shared.dll"));

var keys = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
void LoadKeyJson(string path)
{
    if (!File.Exists(path)) return;
    var doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(path));
    if (doc.RootElement.ValueKind == System.Text.Json.JsonValueKind.Object)
    {
        if (doc.RootElement.TryGetProperty("MainKey", out var mk) && mk.ValueKind == System.Text.Json.JsonValueKind.String)
            keys["00000000000000000000000000000000"] = mk.GetString()!;
        if (doc.RootElement.TryGetProperty("Keys", out var arr) && arr.ValueKind == System.Text.Json.JsonValueKind.Array)
            foreach (var x in arr.EnumerateArray())
                keys[x.GetProperty("guid").GetString()!.Replace("-", "").ToUpperInvariant()] = x.GetProperty("key").GetString()!;
    }
    else if (doc.RootElement.ValueKind == System.Text.Json.JsonValueKind.Array)
    {
        foreach (var x in doc.RootElement.EnumerateArray())
            if (x.TryGetProperty("guid", out var gp) && x.TryGetProperty("key", out var kp))
                keys[gp.GetString()!.Replace("-", "").ToUpperInvariant()] = kp.GetString()!;
    }
}
LoadKeyJson(Path.Combine(extractRoot, "community-aes-keys.json"));
LoadKeyJson(Path.Combine(extractRoot, "verified-keys.json"));

using var provider = new StreamedFileProvider("DeltaForce", new VersionContainer(EGame.GAME_DeltaForce), StringComparer.OrdinalIgnoreCase);
provider.Initialize();
foreach (var pak in Directory.GetFiles(dfGameDir, "*.pak", SearchOption.AllDirectories))
    try { provider.RegisterVfs(pak); } catch { }
foreach (var r in provider.UnloadedVfs.ToArray())
{
    var g = r.EncryptionKeyGuid.ToString().Replace("-", "").ToUpperInvariant();
    if (keys.TryGetValue(g, out var key))
        try { provider.SubmitKey(r.EncryptionKeyGuid, new FAesKey(key)); } catch { }
}
ObjectTypeRegistry.RegisterClass("VirtualMaterialInstanceConstant", typeof(UVirtualMaterialInstanceConstant));
Console.WriteLine($"Mounted {provider.MountedVfs.Count} paks.");

Directory.CreateDirectory(outDir);
var texDir = Path.Combine(outDir, "textures");
Directory.CreateDirectory(texDir);

var matPaths = JsonConvert.DeserializeObject<List<string>>(File.ReadAllText(matListPath))!;
var resolvedMats = new JObject();
var neededTextures = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

JObject? LoadMatJson(string objPath)
{
    var uasset = objPath.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) ? objPath : objPath + ".uasset";
    try
    {
        var pkg = provider.LoadPackage(uasset);
        foreach (var exp in pkg.GetExports())
        {
            if (exp is UMaterialInterface)
            {
                return JObject.Parse(JsonConvert.SerializeObject(exp));
            }
        }
    }
    catch { }
    return null;
}

foreach (var matPath in matPaths)
{
    var chain = new List<(string Path, JObject Json)>();
    var visited = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    string? cur = matPath;
    while (!string.IsNullOrEmpty(cur) && visited.Add(cur))
    {
        var jo = LoadMatJson(cur);
        if (jo == null) break;
        chain.Add((cur, jo));
        var parentObj = jo["Properties"]?["Parent"] as JObject;
        var parentPath = (string?)parentObj?["ObjectPath"];
        if (string.IsNullOrEmpty(parentPath)) break;
        cur = parentPath.Split('.')[0];
    }

    var texs = new JObject();
    var scas = new JObject();
    var vecs = new JObject();
    var sws = new JObject();
    string blendMode = "Opaque";
    bool twoSided = false;

    // Walk from root -> leaf so child overrides parent
    for (int i = chain.Count - 1; i >= 0; i--)
    {
        var props = chain[i].Json["Properties"] as JObject;
        if (props == null) continue;

        var bpo = props["BasePropertyOverrides"] as JObject;
        var bm = (string?)props["BlendMode"] ?? (string?)bpo?["BlendMode"];
        if (!string.IsNullOrEmpty(bm)) blendMode = bm;
        if (props["TwoSided"] is JValue tv1 && tv1.Type == JTokenType.Boolean) twoSided = (bool)tv1;
        if (bpo?["TwoSided"] is JValue tv2 && tv2.Type == JTokenType.Boolean) twoSided = (bool)tv2;

        if (props["TextureParameterValues"] is JArray tArr)
        {
            foreach (var it in tArr.OfType<JObject>())
            {
                var n = (string?)(it["ParameterInfo"] as JObject)?["Name"] ?? (string?)it["ParameterName"];
                var op = (string?)(it["ParameterValue"] as JObject)?["ObjectPath"];
                if (!string.IsNullOrEmpty(n) && !string.IsNullOrEmpty(op))
                {
                    var clean = op.Split('.')[0];
                    texs[n] = clean;
                }
            }
        }
        if (props["ScalarParameterValues"] is JArray sArr)
        {
            foreach (var it in sArr.OfType<JObject>())
            {
                var n = (string?)(it["ParameterInfo"] as JObject)?["Name"] ?? (string?)it["ParameterName"];
                if (!string.IsNullOrEmpty(n) && it["ParameterValue"] != null && it["ParameterValue"]!.Type != JTokenType.Null)
                    scas[n] = it["ParameterValue"]!.DeepClone();
            }
        }
        if (props["VectorParameterValues"] is JArray vArr)
        {
            foreach (var it in vArr.OfType<JObject>())
            {
                var n = (string?)(it["ParameterInfo"] as JObject)?["Name"] ?? (string?)it["ParameterName"];
                if (!string.IsNullOrEmpty(n) && it["ParameterValue"] != null && it["ParameterValue"]!.Type != JTokenType.Null)
                    vecs[n] = it["ParameterValue"]!.DeepClone();
            }
        }
        if ((props["StaticParameters"] as JObject)?["StaticSwitchParameters"] is JArray swArr)
        {
            foreach (var it in swArr.OfType<JObject>())
            {
                var n = (string?)(it["ParameterInfo"] as JObject)?["Name"] ?? (string?)it["ParameterName"];
                if (!string.IsNullOrEmpty(n) && it["Value"] != null && it["Value"]!.Type != JTokenType.Null)
                    sws[n] = it["Value"]!.DeepClone();
            }
        }
    }

    foreach (var kv in texs)
    {
        var tp = (string?)kv.Value;
        if (!string.IsNullOrEmpty(tp)) neededTextures.Add(tp);
    }

    var rootName = chain.Count > 0 ? chain.Last().Path.Split('/').Last() : "UNKNOWN";
    var shortName = matPath.Split('/').Last();
    resolvedMats[matPath] = new JObject
    {
        ["name"] = shortName,
        ["path"] = matPath,
        ["root"] = rootName,
        ["chain"] = new JArray(chain.Select(c => c.Path)),
        ["blendMode"] = blendMode,
        ["twoSided"] = twoSided,
        ["texs"] = texs,
        ["scas"] = scas,
        ["vecs"] = vecs,
        ["switches"] = sws
    };
    Console.WriteLine($"  {shortName,-56} | root={rootName,-32} | {blendMode,-20} | tx={texs.Count} sc={scas.Count} vc={vecs.Count}");
}

File.WriteAllText(Path.Combine(outDir, "resolved_materials.json"), resolvedMats.ToString(Formatting.Indented));
Console.WriteLine($"\nExtracting {neededTextures.Count} unique textures...");

var texMeta = new JObject();
int ok = 0, fail = 0;
foreach (var objPath in neededTextures.OrderBy(x => x))
{
    var name = objPath.Split('/').Last();
    var dst = Path.Combine(texDir, name + ".png");
    var uasset = objPath.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) ? objPath : objPath + ".uasset";
    try
    {
        var pkg = provider.LoadPackage(uasset);
        UTexture2D? tex = null;
        foreach (var exp in pkg.GetExports())
            if (exp is UTexture2D t) { tex = t; break; }
        if (tex == null) { fail++; continue; }

        if (!File.Exists(dst))
        {
            var bm = tex.Decode(new ExportOptions());
            if (bm == null) { fail++; continue; }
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
            using (img) { img.SaveAsPng(dst); }
            texMeta[objPath] = new JObject { ["name"] = name, ["file"] = dst, ["width"] = bm.Width, ["height"] = bm.Height, ["srgb"] = tex.SRGB, ["format"] = tex.Format.ToString() };
        }
        else
        {
            texMeta[objPath] = new JObject { ["name"] = name, ["file"] = dst, ["srgb"] = tex.SRGB, ["format"] = tex.Format.ToString() };
        }
        ok++;
    }
    catch (Exception ex)
    {
        fail++;
        texMeta[objPath] = new JObject { ["error"] = ex.Message };
    }
}
File.WriteAllText(Path.Combine(outDir, "textures_meta.json"), texMeta.ToString(Formatting.Indented));
Console.WriteLine($"Done! Extracted {ok}/{neededTextures.Count} textures ({fail} failed).");
