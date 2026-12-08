using CUE4Parse.Compression;
using CUE4Parse.Encryption.Aes;
using CUE4Parse.FileProvider;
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
var listPath = args[0];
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
Console.WriteLine($"Mounted {provider.MountedVfs.Count} paks ({provider.Files.Count} files).");

Directory.CreateDirectory(outDir);
var paths = JsonConvert.DeserializeObject<List<string>>(File.ReadAllText(listPath))!;
var meta = new JObject();
int ok = 0, fail = 0;

foreach (var objPath in paths)
{
    var name = objPath.Split('/').Last();
    var uasset = objPath.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase) ? objPath : objPath + ".uasset";
    try
    {
        var pkg = provider.LoadPackage(uasset);
        UTexture2D? tex = null;
        foreach (var exp in pkg.GetExports())
        {
            if (exp is UTexture2D t) { tex = t; break; }
        }
        if (tex == null) { fail++; meta[objPath] = new JObject { ["error"] = "no_tex" }; continue; }
        var bm = tex.Decode(new ExportOptions());
        if (bm == null) { fail++; meta[objPath] = new JObject { ["error"] = "decode_null" }; continue; }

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
        var dst = Path.Combine(outDir, name + ".png");
        using (img) { img.SaveAsPng(dst); }
        meta[objPath] = new JObject
        {
            ["name"] = name,
            ["file"] = dst,
            ["width"] = bm.Width,
            ["height"] = bm.Height,
            ["srgb"] = tex.SRGB,
            ["format"] = tex.Format.ToString()
        };
        ok++;
    }
    catch (Exception ex)
    {
        fail++;
        meta[objPath] = new JObject { ["error"] = ex.Message };
    }
}
File.WriteAllText(Path.Combine(outDir, "textures-meta.json"), meta.ToString(Formatting.Indented));
Console.WriteLine($"Extracted {ok}/{paths.Count} textures ({fail} failed).");
