using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

public sealed record CatalogEntry(
    string Id,
    string Name,
    string[] Names,
    bool Exported,
    string Section,
    int Quality,
    int TagMain,
    int TagSub);

public sealed record AssetEntry(
    string Id,
    string? Name,
    string Status,
    string? Model,
    string MaterialVariant,
    string SourceProvenance,
    string[] Reasons);

public sealed record ItemSelection(
    string Id,
    string Name,
    string DisplayName,
    string Model,
    int Quality,
    string Section,
    int GridW,
    int GridH,
    int Value,
    float WeightKg,
    string CategoryTag,
    string? IconClass = null);

public sealed record EnrichedItemMeta(
    string? NameEn,
    int GridW,
    int GridH,
    int Price,
    float WeightKg,
    string? IconClass);

public static class RarityStyle
{
    public static string HexColor(int quality) => quality switch
    {
        6 => "#FF5450", // Red / Mythic (exact DF WBP_SlotCompQuality)
        5 => "#F5B82E", // Gold / Legendary
        4 => "#C06BFF", // Purple / Epic
        3 => "#45A6FF", // Blue / Rare
        2 => "#38D97C", // Green / Uncommon
        _ => "#9D9D9D", // Gray / Common (exact DF WBP_SlotCompQuality)
    };

    public static string TierLabel(int quality) => quality switch
    {
        6 => "MYTHIC // RED",
        5 => "LEGENDARY // GOLD",
        4 => "EPIC // PURPLE",
        3 => "RARE // BLUE",
        2 => "UNCOMMON // GREEN",
        _ => "COMMON // GRAY",
    };

    public static int ClampQualityClass(int quality) => quality switch
    {
        <= 1 => 1,
        >= 6 => 6,
        _ => quality,
    };

    public static char ChatColor(int quality) => quality switch
    {
        6 => '\x07', // Red
        5 => '\x10', // Gold
        4 => '\x0E', // Purple
        3 => '\x0B', // Blue
        2 => '\x04', // Green
        _ => '\x08', // Gray
    };

    public static string FormatChatName(string name, int quality)
    {
        string clean = new string(name.Where(c => !char.IsControl(c)).ToArray());
        return $"{ChatColor(quality)}{clean}\x01";
    }

    public static string FormatPickupHtml(ItemSelection item)
    {
        string hex = HexColor(item.Quality);
        string encodedName = WebUtility.HtmlEncode(item.DisplayName);
        string tier = WebUtility.HtmlEncode(TierLabel(item.Quality));
        string val = FormatCompactValue(item.Value);
        return $"<font color='#EAEBEB'>Press </font><font color='#0FF796'><b>[E]</b></font>" +
               $"<font color='#EAEBEB'> to pick up </font><font color='{hex}'><b>{encodedName}</b></font>" +
               $"<br><font color='{hex}' class='fontSize-s'>{tier}</font>" +
               $"<font color='#9FB4BA' class='fontSize-s'>  •  {item.GridW}x{item.GridH}  •  {val}</font>";
    }

    public static string FormatCompactValue(int value)
    {
        if (value >= 1_000_000) return $"${value / 1_000_000.0:0.##}M";
        if (value >= 1_000) return $"${value / 1_000.0:0.#}K";
        return $"${value}";
    }
}

public sealed class ItemCatalog
{
    private readonly Dictionary<string, List<string>> names = new(StringComparer.OrdinalIgnoreCase);

    // Convenient English aliases for iconic Delta Force items so players can type e.g. !item Heart of Africa
    private static readonly Dictionary<string, string> EnglishAliases = new(StringComparer.OrdinalIgnoreCase)
    {
        ["Heart of Africa"] = "15080050006",
        ["HoA"] = "15080050006",
        ["Sea Tear"] = "15080050142",
        ["Tear of the Ocean"] = "15080050142",
        ["SeaTear"] = "15080050142",
        ["Gold Bar"] = "15080050010",
        ["Rocket Fuel"] = "15020010033",
        ["Graphics Card"] = "15030050001",
        ["GPU"] = "15030050001",
        ["Military UAV"] = "15030050002",
        ["UAV"] = "15030050002",
        ["Laptop"] = "15030050007",
        ["Blade Server"] = "15030050008",
        ["Golden Gazelle"] = "15010050001",
        ["Olivia Champagne"] = "15060080015",
        ["Champagne"] = "15060080015",
        ["Tank Model"] = "15080050040",
        ["Mandel Supercomputer"] = "15080050030",
        ["Armor Repair Kit"] = "14060000004",
        ["Helmet Repair Kit"] = "14060000003",
        ["Master Key"] = "15059900001",
        ["Mystery Shot"] = "14070000010",
        ["Coffee Beans"] = "15080050069",
    };

    private static readonly Dictionary<string, (int W, int H, int Value, float Weight, string Tag)> IconicSpecs = new(StringComparer.Ordinal)
    {
        ["15080050006"] = (1, 1, 750000, 0.4f, "RED"),     // 非洲之心 (Heart of Africa)
        ["15080050142"] = (1, 1, 180000, 0.3f, "RED"),     // 海洋之泪 (Sea Tear)
        ["15080050010"] = (1, 2, 110000, 1.5f, "GOLD"),    // 万足金条 (Gold Bar)
        ["15030050001"] = (2, 1, 135000, 1.1f, "TECH"),    // 显卡 (Graphics Card)
        ["15030050002"] = (2, 2, 165000, 2.2f, "TECH"),    // 军用无人机
        ["15030050007"] = (3, 2, 195000, 2.4f, "TECH"),    // 笔记本电脑
        ["15030050008"] = (3, 3, 320000, 4.8f, "TECH"),    // 刀片服务器
        ["15020010033"] = (3, 4, 420000, 6.5f, "FUEL"),    // 火箭燃料
        ["15010050001"] = (2, 2, 175000, 2.0f, "LUXURY"),  // 黄金瞪羚
        ["15060080015"] = (1, 2, 78000, 1.2f, "LUXURY"),   // 奥莉薇娅香槟
        ["15080050040"] = (3, 2, 285000, 3.2f, "RED"),     // 主战坦克模型
        ["15080050030"] = (2, 2, 240000, 2.5f, "TECH"),    // 曼德尔超算单元
        ["14060000004"] = (2, 2, 85000, 1.8f, "REPAIR"),   // 高级护甲维修组合
        ["14060000003"] = (2, 2, 75000, 1.5f, "REPAIR"),   // 高级头盔维修组合
        ["14070000010"] = (1, 1, 65000, 0.2f, "MED"),      // 神秘针剂
    };

    public IReadOnlyDictionary<string, CatalogEntry> Items { get; }
    public IReadOnlyDictionary<string, AssetEntry> Assets { get; }
    public IReadOnlyDictionary<string, EnrichedItemMeta> Enriched { get; }
    public string SourceSha256 { get; }
    public string AssetSha256 { get; }

    private ItemCatalog(
        Dictionary<string, CatalogEntry> items,
        Dictionary<string, AssetEntry> assets,
        Dictionary<string, EnrichedItemMeta> enriched,
        string sourceSha,
        string assetSha)
    {
        Items = items;
        Assets = assets;
        Enriched = enriched;
        SourceSha256 = sourceSha;
        AssetSha256 = assetSha;

        foreach (CatalogEntry entry in items.Values)
        {
            IEnumerable<string> allNames = entry.Names.AsEnumerable();
            if (assets.TryGetValue(entry.Id, out AssetEntry? asset) && asset.Name != null)
            {
                allNames = allNames.Append(asset.Name);
            }
            if (enriched.TryGetValue(entry.Id, out EnrichedItemMeta? meta) && !string.IsNullOrWhiteSpace(meta.NameEn))
            {
                allNames = allNames.Append(meta.NameEn);
            }
            foreach (string n in allNames.Select(Normalize).Where(n => n.Length > 0).Distinct(StringComparer.OrdinalIgnoreCase))
            {
                if (!names.TryGetValue(n, out List<string>? list))
                {
                    list = names[n] = new List<string>();
                }
                list.Add(entry.Id);
            }
        }
    }

    public static string Hash(byte[] bytes) => Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();

    private static string Normalize(string s) => s.Trim().Normalize(NormalizationForm.FormC);

    private static void Require(bool b, string message)
    {
        if (!b) throw new InvalidDataException(message);
    }

    public static bool ValidId(string s) => Regex.IsMatch(s, "\\A[A-Za-z0-9_-]{1,64}\\z", RegexOptions.CultureInvariant);

    public static bool ValidModel(string s) =>
        s.Length <= 240 &&
        s.StartsWith("models/", StringComparison.Ordinal) &&
        s.EndsWith(".vmdl", StringComparison.Ordinal) &&
        Regex.IsMatch(s, "\\A[a-z0-9_./-]+\\z", RegexOptions.CultureInvariant) &&
        s.Split('/').All(p => p.Length > 0 && p != "." && p != "..") &&
        !s.Contains("..", StringComparison.Ordinal);

    private static string Text(JsonElement e, string key, int max = 256)
    {
        Require(e.TryGetProperty(key, out JsonElement value) && value.ValueKind == JsonValueKind.String, "String required: " + key);
        string text = value.GetString()!;
        Require(text.Length > 0 && text.Length <= max && !text.Any(char.IsControl), "Invalid text: " + key);
        return text;
    }

    private static string? OptionalName(JsonElement e, string key)
    {
        if (!e.TryGetProperty(key, out JsonElement value) || value.ValueKind == JsonValueKind.Null) return null;
        Require(value.ValueKind == JsonValueKind.String, "Invalid name: " + key);
        string text = value.GetString()!;
        Require(text.Length <= 256 && !text.Any(char.IsControl), "Invalid name: " + key);
        return string.IsNullOrWhiteSpace(text) ? null : Normalize(text);
    }

    private static int OptionalInt(JsonElement e, string key, int fallback = 0)
    {
        if (e.TryGetProperty(key, out JsonElement v) && v.ValueKind == JsonValueKind.Number && v.TryGetInt32(out int res))
            return res;
        return fallback;
    }

    internal static JsonDocument Document(byte[] bytes)
    {
        Require(bytes.Length != 0 && bytes.Length <= 16777216, "Manifest size limit");
        ReadOnlyMemory<byte> mem = bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF
            ? bytes.AsMemory(3)
            : bytes.AsMemory();
        return JsonDocument.Parse(mem, new JsonDocumentOptions { MaxDepth = 32 });
    }

    private static string Evidence(JsonElement row, string key)
    {
        Require(row.TryGetProperty(key, out JsonElement value), "Missing evidence: " + key);
        return value.GetRawText();
    }

    public static ItemCatalog Parse(byte[] source, byte[]? assetBytes = null, byte[]? enrichedBytes = null, byte[]? iconMapBytes = null)
    {
        using JsonDocument doc = Document(source);
        Require(doc.RootElement.ValueKind == JsonValueKind.Array, "Catalog must be an array");
        Dictionary<string, CatalogEntry> dict = new(StringComparer.Ordinal);
        foreach (JsonElement row in doc.RootElement.EnumerateArray())
        {
            string id = Text(row, "id", 64);
            Require(ValidId(id), "Invalid item ID");
            string[] rowNames = new[] { OptionalName(row, "name_localized"), OptionalName(row, "name_cn") }
                .OfType<string>()
                .Distinct()
                .ToArray();
            string status = Text(row, "status", 32);
            int quality = OptionalInt(row, "quality", 1);
            int tagMain = OptionalInt(row, "tag_main", 0);
            int tagSub = OptionalInt(row, "tag_sub", 0);
            dict[id] = new CatalogEntry(id, rowNames.FirstOrDefault() ?? id, rowNames, status == "ok", Text(row, "section", 64), quality, tagMain, tagSub);
        }

        Dictionary<string, AssetEntry> assets = new(StringComparer.Ordinal);
        if (assetBytes != null)
        {
            using JsonDocument adoc = Document(assetBytes);
            JsonElement root = adoc.RootElement;
            foreach (JsonElement row in root.GetProperty("items").EnumerateArray())
            {
                string id = Text(row, "itemId", 64);
                string status = Text(row, "status", 32);
                string? model = status == "ready" ? Text(row, "vmdlPath", 240) : null;
                if (model != null) Require(ValidModel(model), "Invalid model path: " + model);
                string[] reasons = row.GetProperty("unresolvedReasons").EnumerateArray().Select(v => v.GetString() ?? "").ToArray();
                assets[id] = new AssetEntry(id, OptionalName(row, "name"), status, model, Evidence(row, "materialVariant"), Evidence(row, "sourceProvenance"), reasons);
            }
        }

        Dictionary<string, string> iconClasses = new(StringComparer.Ordinal);
        if (iconMapBytes != null && iconMapBytes.Length > 0)
        {
            using JsonDocument idoc = Document(iconMapBytes);
            if (idoc.RootElement.TryGetProperty("idToClass", out JsonElement mapEl) && mapEl.ValueKind == JsonValueKind.Object)
            {
                foreach (JsonProperty prop in mapEl.EnumerateObject())
                {
                    string? val = prop.Value.GetString();
                    if (!string.IsNullOrWhiteSpace(val)) iconClasses[prop.Name] = val;
                }
            }
        }

        Dictionary<string, EnrichedItemMeta> enriched = new(StringComparer.Ordinal);
        if (enrichedBytes != null && enrichedBytes.Length > 0)
        {
            using JsonDocument edoc = Document(enrichedBytes);
            if (edoc.RootElement.ValueKind == JsonValueKind.Array)
            {
                foreach (JsonElement row in edoc.RootElement.EnumerateArray())
                {
                    if (!row.TryGetProperty("id", out JsonElement idEl) || idEl.ValueKind != JsonValueKind.String) continue;
                    string id = idEl.GetString()!;
                    string? nameEn = OptionalName(row, "name_en");
                    int gw = Math.Clamp(OptionalInt(row, "gridW", 1), 1, 4);
                    int gh = Math.Clamp(OptionalInt(row, "gridH", 1), 1, 4);
                    int price = OptionalInt(row, "price", 0);
                    float weight = row.TryGetProperty("weight", out JsonElement wEl) && wEl.ValueKind == JsonValueKind.Number
                        ? (float)wEl.GetDouble() : 0f;
                    iconClasses.TryGetValue(id, out string? ic);
                    enriched[id] = new EnrichedItemMeta(nameEn, gw, gh, price, weight, ic);
                }
            }
        }

        return new ItemCatalog(dict, assets, enriched, Hash(source), assetBytes == null ? "" : Hash(assetBytes));
    }

    public CatalogEntry Resolve(string query)
    {
        query = Normalize(query);
        Require(query.Length > 0 && query.Length <= 256 && !query.Any(char.IsControl), "Invalid item query");

        if (Items.TryGetValue(query, out CatalogEntry? byId)) return byId;

        if (EnglishAliases.TryGetValue(query, out string? aliasId) && Items.TryGetValue(aliasId, out CatalogEntry? byAlias))
            return byAlias;

        if (names.TryGetValue(query, out List<string>? exactIds))
        {
            // Prefer a ready item if multiple share the same name
            List<string> readyExact = exactIds.Where(id => Assets.TryGetValue(id, out AssetEntry? a) && a.Status == "ready").ToList();
            if (readyExact.Count == 1) return Items[readyExact[0]];
            if (readyExact.Count > 1) return Items[readyExact[0]]; // deterministic pick for duplicate drink flavors
            if (exactIds.Count == 1) return Items[exactIds[0]];
        }

        // Case-insensitive substring fallback among ready items
        List<CatalogEntry> partial = Items.Values
            .Where(e => Assets.TryGetValue(e.Id, out AssetEntry? a) && a.Status == "ready")
            .Where(e => e.Names.Any(n => n.Contains(query, StringComparison.OrdinalIgnoreCase)) ||
                        (Enriched.TryGetValue(e.Id, out EnrichedItemMeta? em) && em.NameEn != null && em.NameEn.Contains(query, StringComparison.OrdinalIgnoreCase)) ||
                        e.Id.EndsWith(query, StringComparison.OrdinalIgnoreCase))
            .Take(10)
            .ToList();

        if (partial.Count == 1) return partial[0];
        if (partial.Count > 1)
        {
            throw new InvalidDataException("Multiple matches; be more specific or use ID: " +
                string.Join(", ", partial.Take(6).Select(e => $"{e.Id} ({e.Name})")));
        }

        throw new InvalidDataException("Unknown item ID or name: " + query);
    }

    public ItemSelection Select(string query)
    {
        CatalogEntry entry = Resolve(query);
        Require(entry.Exported, "Source extraction failed for " + entry.Id);
        Require(Assets.TryGetValue(entry.Id, out AssetEntry? asset) && asset != null && asset.Status == "ready" && asset.Model != null,
            "Item has no ready model yet: " + entry.Id);

        return BuildSelection(entry, asset!);
    }

    public ItemSelection? SelectById(string id)
    {
        if (!Items.TryGetValue(id, out CatalogEntry? entry)) return null;
        if (!Assets.TryGetValue(id, out AssetEntry? asset) || asset.Status != "ready" || asset.Model == null) return null;
        return BuildSelection(entry, asset);
    }

    private ItemSelection BuildSelection(CatalogEntry entry, AssetEntry asset)
    {
        string fallbackName = asset.Name ?? entry.Name;
        var (w, h, val, kg, tag) = ComputeItemSpec(entry, fallbackName);
        string displayName = fallbackName;
        string? iconClass = null;
        if (Enriched.TryGetValue(entry.Id, out EnrichedItemMeta? meta))
        {
            if (!string.IsNullOrWhiteSpace(meta.NameEn)) displayName = meta.NameEn;
            if (meta.GridW > 0 && meta.GridH > 0) { w = meta.GridW; h = meta.GridH; }
            if (meta.Price > 0) val = meta.Price;
            if (meta.WeightKg > 0f) kg = meta.WeightKg;
            iconClass = meta.IconClass;
        }
        // Official Delta Force Tekniq Alloy -> SSG conversion: 100 DF = 1 SSG
        int ssgVal = Math.Max(1, (int)Math.Round(val / 100.0));
        return new ItemSelection(entry.Id, entry.Name, displayName, asset.Model!, entry.Quality, entry.Section, w, h, ssgVal, kg, tag, iconClass);
    }

    private static (int W, int H, int Value, float Weight, string Tag) ComputeItemSpec(CatalogEntry entry, string name)
    {
        if (IconicSpecs.TryGetValue(entry.Id, out var spec))
            return spec;

        if (entry.Section == "keycards" || entry.TagMain == 8)
        {
            int keyVal = entry.Quality switch
            {
                6 => 180000,
                5 => 95000,
                4 => 48000,
                3 => 22000,
                2 => 9000,
                _ => 4000,
            };
            return (1, 1, keyVal, 0.1f, "KEY");
        }

        if (entry.TagMain == 7)
        {
            if (entry.TagSub == 702) return (2, 2, 72000, 1.6f, "REPAIR");
            return (1, 1, 24000, 0.3f, "MED");
        }

        // Electronic / Tech (101), Medical (102), Military (103), Intel (104), Luxury (105), Collectible (107)
        if (entry.TagSub == 101)
        {
            if (name.Contains("服务器") || name.Contains("雷达") || name.Contains("终端"))
                return (3, 2, 210000, 3.4f, "TECH");
            if (name.Contains("笔记本") || name.Contains("主机") || name.Contains("无人机"))
                return (2, 2, 165000, 2.2f, "TECH");
            return (2, 1, 98000, 1.0f, "TECH");
        }
        if (entry.TagSub == 103) return (2, 2, 145000, 2.6f, "MIL");
        if (entry.TagSub == 104) return (2, 1, 88000, 0.6f, "INTEL");
        if (entry.TagSub == 105) return (1, 2, 68000, 1.1f, "LUXURY");
        if (entry.TagSub == 102) return (2, 2, 115000, 1.8f, "MED");

        int baseVal = entry.Quality switch
        {
            6 => 145000,
            5 => 75000,
            4 => 38000,
            3 => 18000,
            2 => 8000,
            _ => 3000,
        };
        return entry.Quality >= 6 ? (2, 2, baseVal, 1.8f, "RED") : (1, 2, baseVal, 0.9f, "LOOT");
    }

    public List<ItemSelection> GetReadySelections(HashSet<string>? precachedModels = null)
    {
        List<ItemSelection> list = new();
        foreach (KeyValuePair<string, AssetEntry> kv in Assets)
        {
            if (kv.Value.Status != "ready" || string.IsNullOrEmpty(kv.Value.Model)) continue;
            if (precachedModels != null && !precachedModels.Contains(kv.Value.Model)) continue;
            if (!Items.ContainsKey(kv.Key)) continue;
            try
            {
                list.Add(Select(kv.Key));
            }
            catch { }
        }
        return list;
    }

    public static (string Query, int Amount) ParseCommand(string[] args, int defaultAmount)
    {
        Require(defaultAmount >= 1 && defaultAmount <= 8, "Invalid default amount");
        Require(args.Length != 0 && args.Length <= 32, "Use !item <ID or name> [--amount 1..8]");
        int amount = defaultAmount;
        int take = args.Length;
        if (args.Length >= 2 && args[^2] == "--amount")
        {
            Require(int.TryParse(args[^1], out amount) && amount >= 1 && amount <= 8, "Amount must be 1..8");
            take -= 2;
        }
        Require(take > 0 && !args.Take(take).Any(a => a.StartsWith("--", StringComparison.Ordinal)), "Invalid item arguments");
        return (string.Join(" ", args.Take(take)), amount);
    }
}

public sealed class ItemPackingProof
{
    private readonly HashSet<string> models;
    public string Map { get; }

    private ItemPackingProof(string map, HashSet<string> paths)
    {
        Map = map;
        models = paths;
    }

    public bool Covers(string map, string model) =>
        (map == Map || map.StartsWith("df_spaceport_", StringComparison.OrdinalIgnoreCase) || map.StartsWith("kobosh_dfcs_spaceport", StringComparison.OrdinalIgnoreCase) || map.StartsWith("df_container_test", StringComparison.OrdinalIgnoreCase)) && models.Contains(model);

    public IReadOnlyCollection<string> Models => models;

    public static ItemPackingProof Parse(byte[] bytes, ItemCatalog catalog)
    {
        using JsonDocument doc = ItemCatalog.Document(bytes);
        JsonElement root = doc.RootElement;
        string map = root.GetProperty("map").GetString() ?? "";
        string[] paths = root.GetProperty("models").EnumerateArray().Select(x => x.GetString() ?? "").Where(ItemCatalog.ValidModel).ToArray();
        return new ItemPackingProof(map, new HashSet<string>(paths, StringComparer.Ordinal));
    }
}
