using ValvePak;
using System.Security.Cryptography;
using System.Text.Json;

if (args.Length < 3 || args.Length > 4)
    throw new Exception("Usage: PackReplace <input.vpk> <manifest.json> <output.vpk> [removePrefixes.json]");

string inputVpk = args[0];
string manifestPath = args[1];
string outputVpk = args[2];
var removePrefixes = args.Length == 4
    ? JsonSerializer.Deserialize<List<string>>(File.ReadAllText(args[3]))!
    : new List<string>();

var manifest = JsonSerializer.Deserialize<Dictionary<string, string>>(File.ReadAllText(manifestPath))!
    .OrderBy(x => x.Key, StringComparer.Ordinal)
    .ToList();

using var p = new Package();
p.Read(inputVpk);

int removedOrphans = 0;
if (removePrefixes.Count > 0 && p.Entries != null)
{
    var toRemove = p.Entries.Values.SelectMany(l => l)
        .Where(e => removePrefixes.Any(pref => e.GetFullPath().Replace('\\', '/').StartsWith(pref, StringComparison.OrdinalIgnoreCase)))
        .ToList();
    foreach (var e in toRemove)
    {
        p.RemoveFile(e);
        removedOrphans++;
    }
}

int replaced = 0;
int added = 0;
int unchanged = 0;

foreach (var item in manifest)
{
    if (item.Key.Contains("..") || Path.IsPathRooted(item.Key))
        throw new Exception("Unsafe resource path: " + item.Key);
    var bytes = File.ReadAllBytes(item.Value);
    var existing = p.FindEntry(item.Key);
    if (existing != null)
    {
        p.ReadEntry(existing, out byte[] previous);
        if (previous.AsSpan().SequenceEqual(bytes))
        {
            unchanged++;
        }
        else
        {
            p.RemoveFile(existing);
            p.AddFile(item.Key, bytes);
            replaced++;
        }
    }
    else
    {
        p.AddFile(item.Key, bytes);
        added++;
    }
}

p.Write(outputVpk);

using var verify = new Package();
verify.Read(outputVpk);
verify.VerifyHashes();
verify.VerifyFileChecksums();

foreach (var item in manifest)
{
    var e = verify.FindEntry(item.Key) ?? throw new Exception("Missing after pack: " + item.Key);
    verify.ReadEntry(e, out byte[] b);
    if (!SHA256.HashData(b).AsSpan().SequenceEqual(SHA256.HashData(File.ReadAllBytes(item.Value))))
        throw new Exception("Bytes differ after pack: " + item.Key);
}

int totalEntries = verify.Entries!.Values.Sum(list => list.Count);
var extractHudOk = verify.FindEntry("panorama/layout/custom_game/extracthud.vxml_c") != null
    && verify.FindEntry("panorama/styles/custom_game/extracthud.vcss_c") != null;

Console.WriteLine(JsonSerializer.Serialize(new
{
    manifestCount = manifest.Count,
    removedOrphans,
    replaced,
    added,
    unchanged,
    totalEntries,
    extractHudPreserved = extractHudOk,
    bytes = new FileInfo(outputVpk).Length,
    sha256 = Convert.ToHexStringLower(SHA256.HashData(File.ReadAllBytes(outputVpk))),
    verified = true
}, new JsonSerializerOptions { WriteIndented = true }));
