using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using CounterStrikeSharp.API;
using CounterStrikeSharp.API.Core;
using CounterStrikeSharp.API.Modules.Commands;

public sealed partial class ItemSpawner
{
    private const string SsgBindingsPath = "/debugtest/itemspawner/ssg_bindings.json";
    private const string DefaultSsgVerificationUri = "https://ssg200x.kjt.lol/link";
    private static readonly string[] SsgRequestedScopes = new[]
    {
        "profile",
        "balance:read",
        "balance:debit",
        "balance:credit",
    };

    // Unique per plugin boot so raidMatchId=1 after restart never collides with old Idempotency-Keys
    private readonly string ssgBootNonce = Guid.NewGuid().ToString("N")[..8];

    private sealed class SsgUserBinding
    {
        public string AppUserId { get; set; } = "";
        public string GrantId { get; set; } = "";
        public string DisplayName { get; set; } = "";
        public string[] GrantedScopes { get; set; } = Array.Empty<string>();
        public string LinkedAtUtc { get; set; } = "";
    }

    private sealed class SsgLinkUiState
    {
        public bool ModalOpen;
        public bool CheckingBalance;
        public bool IsLiveLinked;
        public bool IsLocalOnboarded;
        public string LinkRequestId = "";
        public string DeviceToken = "";
        public string UserCode = "";
        public string VerificationUri = DefaultSsgVerificationUri;
        public string StatusText = "LINK REQUIRED";
        public string Subtitle = "Link your Steam account to your SSG Wallet to buy Armory gear and cash out extracted loot.";
        public string FootNote = "";
        public float PollIntervalSeconds = 5.0f;
        public float NextAutoPollAt;
        public DateTime ExpiresAtUtc = DateTime.MinValue;
    }

    private readonly Dictionary<ulong, int> ssgBalances = new();
    private readonly Dictionary<ulong, SsgUserBinding> ssgBindings = new();
    private readonly Dictionary<ulong, SsgLinkUiState> ssgLinkStates = new();
    private readonly HashSet<ulong> ssgLinkInFlight = new();
    private readonly HttpClient ssgHttp = new() { Timeout = TimeSpan.FromSeconds(25) };
    private readonly SemaphoreSlim ssgMoneyGate = new(1, 1);

    private static string? SsgApiOrigin => Environment.GetEnvironmentVariable("SSG_API_ORIGIN")?.Trim().TrimEnd('/');
    private static string? SsgClientId => Environment.GetEnvironmentVariable("SSG_CLIENT_ID")?.Trim();
    private static string? SsgAppSecret => Environment.GetEnvironmentVariable("SSG_APP_SECRET")?.Trim();
    private static bool IsSsgLiveConfigured =>
        !string.IsNullOrEmpty(SsgApiOrigin) &&
        !string.IsNullOrEmpty(SsgClientId) &&
        !string.IsNullOrEmpty(SsgAppSecret);

    private SsgLinkUiState GetSsgLinkState(ulong steamId)
    {
        if (!ssgLinkStates.TryGetValue(steamId, out SsgLinkUiState? st))
        {
            st = new SsgLinkUiState();
            ssgLinkStates[steamId] = st;
        }
        return st;
    }

    private bool TryGetBoundAppUserId(ulong steamId, out string appUserId)
    {
        if (ssgBindings.TryGetValue(steamId, out SsgUserBinding? b) && !string.IsNullOrWhiteSpace(b.AppUserId))
        {
            appUserId = b.AppUserId;
            return true;
        }
        appUserId = "";
        return false;
    }

    private bool IsPlayerSsgLinked(ulong steamId)
    {
        return IsSsgLiveConfigured &&
               TryGetBoundAppUserId(steamId, out _) &&
               ssgLinkStates.TryGetValue(steamId, out var st) &&
               st.IsLiveLinked;
    }

    private bool IsPlayerLinkGateOpen(ulong steamId)
    {
        if (!IsPlayerSsgLinked(steamId)) return true;
        return ssgLinkStates.TryGetValue(steamId, out var st) && st.ModalOpen;
    }

    private void LoadSsgBindings()
    {
        ssgBindings.Clear();
        try
        {
            if (!File.Exists(SsgBindingsPath)) return;
            string txt = File.ReadAllText(SsgBindingsPath);
            var parsed = JsonSerializer.Deserialize<Dictionary<string, SsgUserBinding>>(txt);
            if (parsed != null)
            {
                foreach (var kv in parsed)
                {
                    if (ulong.TryParse(kv.Key, out ulong sid) && kv.Value != null && !string.IsNullOrWhiteSpace(kv.Value.AppUserId))
                    {
                        ssgBindings[sid] = kv.Value;
                    }
                }
            }
            Log($"SSG_BINDINGS loaded count={ssgBindings.Count}");
        }
        catch (Exception ex)
        {
            Log("SSG_BINDINGS load err: " + ex.Message);
        }
    }

    private void SaveSsgBindings()
    {
        var snapshot = new Dictionary<string, SsgUserBinding>(ssgBindings.Count);
        foreach (var kv in ssgBindings)
            snapshot[kv.Key.ToString()] = kv.Value;

        string json = JsonSerializer.Serialize(snapshot, new JsonSerializerOptions { WriteIndented = true });
        _ = Task.Run(() =>
        {
            try
            {
                string? dir = Path.GetDirectoryName(SsgBindingsPath);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                string tmp = SsgBindingsPath + ".tmp";
                File.WriteAllText(tmp, json);
                File.Move(tmp, SsgBindingsPath, overwrite: true);
            }
            catch (Exception ex)
            {
                Log("SSG_BINDINGS save err: " + ex.Message);
            }
        });
    }

    private static string SanitizePlainText(string? raw, int maxLen, string fallback)
    {
        if (string.IsNullOrWhiteSpace(raw)) return fallback;
        StringBuilder sb = new(Math.Min(raw.Length, maxLen));
        foreach (char c in raw)
        {
            if (c < 0x20 || c == 0x7F || c == '<' || c == '>') continue;
            sb.Append(c);
            if (sb.Length >= maxLen) break;
        }
        string clean = sb.ToString().Trim();
        return string.IsNullOrEmpty(clean) ? fallback : clean;
    }

    private string BuildIdempotencyKey(string rawKey)
    {
        StringBuilder sb = new(96);
        sb.Append("sp-");
        sb.Append(ssgBootNonce);
        sb.Append('-');
        foreach (char c in rawKey ?? "")
        {
            if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
                c == '.' || c == '_' || c == ':' || c == '-')
            {
                sb.Append(c);
            }
            else
            {
                sb.Append('_');
            }
            if (sb.Length >= 120) break;
        }
        while (sb.Length < 12) sb.Append('0');
        return sb.ToString();
    }

    private static (string Code, string Message, int RetryAfterSeconds) ParseSsgError(string body)
    {
        if (string.IsNullOrWhiteSpace(body)) return ("", "", 0);
        try
        {
            using JsonDocument doc = JsonDocument.Parse(body);
            if (doc.RootElement.TryGetProperty("error", out JsonElement errEl) && errEl.ValueKind == JsonValueKind.Object)
            {
                string code = errEl.TryGetProperty("code", out var cEl) ? (cEl.GetString() ?? "") : "";
                string msg = errEl.TryGetProperty("message", out var mEl) ? (mEl.GetString() ?? "") : "";
                int retry = errEl.TryGetProperty("retry_after_seconds", out var rEl) && rEl.TryGetInt32(out int rs) ? rs : 0;
                return (code, msg, retry);
            }
        }
        catch { }
        return ("", "", 0);
    }

    private void InitSsgForConnectingPlayer(CCSPlayerController player)
    {
        if (!player.IsValid || player.IsBot || player.SteamID == 0) return;
        ulong steamId = player.SteamID;
        SsgLinkUiState st = GetSsgLinkState(steamId);
        if (!ssgBalances.ContainsKey(steamId))
            ssgBalances[steamId] = 0;

        if (!IsSsgLiveConfigured)
        {
            ConfigureMissingSsgAuthState(st);
            st.IsLiveLinked = false;
            st.IsLocalOnboarded = false;
            st.ModalOpen = true;
            return;
        }

        if (TryGetBoundAppUserId(steamId, out _))
        {
            if (!st.IsLiveLinked)
            {
                st.CheckingBalance = true;
                st.ModalOpen = true;
                st.StatusText = "CHECKING ACCOUNT...";
                st.Subtitle = "Verifying your linked SSG Wallet...";
                st.VerificationUri = DefaultSsgVerificationUri;
                st.UserCode = "PLEASE WAIT...";
                st.FootNote = "Loading your live SSG Wallet balance.";
            }
            RefreshSsgBalanceForPlayer(player, autoStartLinkIfUnlinked: true);
        }
        else
        {
            st.IsLiveLinked = false;
            st.CheckingBalance = false;
            st.ModalOpen = true;
            st.VerificationUri = DefaultSsgVerificationUri;
            bool hasActiveCode = !string.IsNullOrEmpty(st.LinkRequestId) &&
                                 !string.IsNullOrEmpty(st.DeviceToken) &&
                                 !string.IsNullOrEmpty(st.UserCode) &&
                                 (st.ExpiresAtUtc == DateTime.MinValue || DateTime.UtcNow < st.ExpiresAtUtc.AddSeconds(-15));
            if (!hasActiveCode)
            {
                st.StatusText = "REQUESTING CODE...";
                st.Subtitle = "Generating your 4-word SSG link code...";
                st.UserCode = "GENERATING...";
                st.FootNote = $"Open {DefaultSsgVerificationUri} in your browser once the code appears.";
                BeginSsgLink(player, poll: false, silentChat: true);
            }
        }
    }

    private static void ConfigureMissingSsgAuthState(SsgLinkUiState st)
    {
        st.StatusText = "SSG AUTH REQUIRED";
        st.Subtitle = "Local wallet mode is disabled. Live SSG authentication is required to play.";
        st.VerificationUri = "Server missing SSG_API_ORIGIN / SSG_CLIENT_ID / SSG_APP_SECRET";
        st.UserCode = "AUTH OFFLINE";
        st.FootNote = "Contact server admin to configure live SSG API credentials.";
    }

    private void OpenSsgLinkGuiForPlayer(CCSPlayerController player, bool forceNewCode = false)
    {
        if (!player.IsValid || player.IsBot || player.SteamID == 0) return;
        ulong steamId = player.SteamID;
        SsgLinkUiState st = GetSsgLinkState(steamId);
        st.ModalOpen = true;

        if (IsSsgLiveConfigured)
        {
            bool expired = st.ExpiresAtUtc != DateTime.MinValue && DateTime.UtcNow >= st.ExpiresAtUtc.AddSeconds(-10);
            if (forceNewCode || expired || string.IsNullOrEmpty(st.LinkRequestId) || string.IsNullOrEmpty(st.DeviceToken) || string.IsNullOrEmpty(st.UserCode))
            {
                st.StatusText = "REQUESTING CODE...";
                st.Subtitle = "Generating your 4-word SSG link code...";
                st.VerificationUri = DefaultSsgVerificationUri;
                st.UserCode = "GENERATING...";
                st.FootNote = $"Open {DefaultSsgVerificationUri} in your browser and enter the 4 words.";
                BeginSsgLink(player, poll: false, silentChat: false);
            }
        }
        else
        {
            ConfigureMissingSsgAuthState(st);
        }

        RefreshOpenLobbyAndShopForSteam(steamId);
    }

    private void CompleteLocalSsgOnboarding(CCSPlayerController player)
    {
        // Local SSG fallback is permanently disabled — real live SSG auth is required.
        if (!player.IsValid || player.IsBot || player.SteamID == 0) return;
        OpenSsgLinkGuiForPlayer(player, forceNewCode: false);
    }

    private void TickSsgAutoPoll()
    {
        if (!IsSsgLiveConfigured) return;
        float now = Server.CurrentTime;
        foreach (CCSPlayerController p in GetHumanPlayers())
        {
            ulong sid = p.SteamID;
            if (!ssgLinkStates.TryGetValue(sid, out SsgLinkUiState? st)) continue;
            if (!st.ModalOpen || st.IsLiveLinked || st.CheckingBalance) continue;
            if (string.IsNullOrEmpty(st.LinkRequestId) || string.IsNullOrEmpty(st.DeviceToken)) continue;
            if (ssgLinkInFlight.Contains(sid)) continue;
            if (now < st.NextAutoPollAt) continue;

            if (st.ExpiresAtUtc != DateTime.MinValue && DateTime.UtcNow >= st.ExpiresAtUtc)
            {
                st.LinkRequestId = "";
                st.DeviceToken = "";
                st.StatusText = "CODE EXPIRED";
                st.FootNote = "Code expired — click NEW CODE to generate a fresh 4-word code.";
                RefreshOpenLobbyAndShopForSteam(sid);
                continue;
            }

            st.NextAutoPollAt = now + Math.Max(5.0f, st.PollIntervalSeconds);
            BeginSsgLink(p, poll: true, silentChat: true);
        }
    }

    private int GetSsgBalance(ulong steamId)
    {
        if (!IsPlayerSsgLinked(steamId)) return 0;
        return ssgBalances.TryGetValue(steamId, out int bal) ? bal : 0;
    }

    private void SetSsgBalance(ulong steamId, int amount)
    {
        ssgBalances[steamId] = Math.Max(0, amount);
    }

    private HttpRequestMessage CreateSsgRequest(HttpMethod method, string path, string? idempotencyKey = null)
    {
        HttpRequestMessage req = new(method, $"{SsgApiOrigin}{path}");
        req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", SsgAppSecret);
        req.Headers.TryAddWithoutValidation("X-Client-Id", SsgClientId);
        req.Headers.Accept.Add(new MediaTypeWithQualityHeaderValue("application/json"));
        if (!string.IsNullOrEmpty(idempotencyKey))
        {
            req.Headers.TryAddWithoutValidation("Idempotency-Key", idempotencyKey);
        }
        return req;
    }

    private void RefreshSsgBalanceForPlayer(CCSPlayerController player, bool autoStartLinkIfUnlinked = false)
    {
        if (!player.IsValid || player.IsBot || player.SteamID == 0) return;
        ulong steamId = player.SteamID;
        int userId = player.UserId ?? -1;
        if (!ssgBalances.ContainsKey(steamId))
            ssgBalances[steamId] = 0;

        if (!IsSsgLiveConfigured) return;

        if (!TryGetBoundAppUserId(steamId, out string appUserId))
        {
            SsgLinkUiState st = GetSsgLinkState(steamId);
            st.CheckingBalance = false;
            st.IsLiveLinked = false;
            if (autoStartLinkIfUnlinked)
            {
                st.ModalOpen = true;
                BeginSsgLink(player, poll: false, silentChat: true);
            }
            RefreshOpenLobbyAndShopForSteam(steamId);
            return;
        }

        _ = Task.Run(async () =>
        {
            try
            {
                using HttpRequestMessage req = CreateSsgRequest(HttpMethod.Get, $"/api/v1/users/{Uri.EscapeDataString(appUserId)}/balance");
                using HttpResponseMessage resp = await ssgHttp.SendAsync(req);
                string body = await resp.Content.ReadAsStringAsync();
                if (resp.IsSuccessStatusCode)
                {
                    using JsonDocument doc = JsonDocument.Parse(body);
                    int dollars = 0;
                    if (doc.RootElement.TryGetProperty("available_cents", out JsonElement centsEl) &&
                        centsEl.TryGetInt64(out long cents))
                    {
                        dollars = (int)Math.Clamp(cents / 100L, 0, int.MaxValue);
                    }
                    Server.NextFrame(() =>
                    {
                        ssgBalances[steamId] = dollars;
                        SsgLinkUiState st = GetSsgLinkState(steamId);
                        st.CheckingBalance = false;
                        st.IsLiveLinked = true;
                        st.ModalOpen = false;
                        st.StatusText = "SSG LINKED";
                        Log($"SSG_BALANCE_SYNC steam={steamId} appUser={appUserId} dollars={dollars}");
                        RefreshOpenLobbyAndShopForSteam(steamId);
                    });
                }
                else
                {
                    int code = (int)resp.StatusCode;
                    var err = ParseSsgError(body);
                    Server.NextFrame(() =>
                    {
                        SsgLinkUiState st = GetSsgLinkState(steamId);
                        st.CheckingBalance = false;
                        if (code == 404 || code == 403)
                        {
                            // Grant revoked, expired, or missing balance:read scope — require re-link
                            ssgBindings.Remove(steamId);
                            SaveSsgBindings();
                            st.IsLiveLinked = false;
                            if (autoStartLinkIfUnlinked)
                            {
                                st.ModalOpen = true;
                                st.StatusText = "LINK REQUIRED";
                                st.Subtitle = "Your SSG Wallet grant expired or was revoked — please re-link to play.";
                                CCSPlayerController? p = userId >= 0 ? Utilities.GetPlayerFromUserid(userId) : null;
                                if (p != null && p.IsValid && p.SteamID == steamId)
                                {
                                    BeginSsgLink(p, poll: false, silentChat: true);
                                }
                            }
                        }
                        Log($"SSG_BALANCE_STATUS steam={steamId} appUser={appUserId} http={code} code={err.Code}");
                        RefreshOpenLobbyAndShopForSteam(steamId);
                    });
                }
            }
            catch (Exception ex)
            {
                Server.NextFrame(() =>
                {
                    SsgLinkUiState st = GetSsgLinkState(steamId);
                    st.CheckingBalance = false;
                    Log($"SSG_BALANCE_ERR steam={steamId} {ex.Message}");
                    RefreshOpenLobbyAndShopForSteam(steamId);
                });
            }
        });
    }

    private static bool IsRetryableSsgStatus(int statusCode) =>
        statusCode is 408 or 429 or 500 or 502 or 503 or 504;

    private async Task SendSsgMoneyWithRetryAsync(
        bool isDebit,
        ulong steamId,
        string appUserId,
        long amountCents,
        string safeKey,
        string safeDesc,
        string safeRef)
    {
        string kind = isDebit ? "DEBIT" : "CREDIT";
        string path = isDebit
            ? $"/api/v1/users/{Uri.EscapeDataString(appUserId)}/debits"
            : $"/api/v1/users/{Uri.EscapeDataString(appUserId)}/credits";

        int[] backoffMs = { 1000, 2000, 4000, 6000, 8000, 10000 };
        int maxAttempts = backoffMs.Length + 1;

        for (int attempt = 1; attempt <= maxAttempts; attempt++)
        {
            if (pluginUnloaded) return;

            bool shouldRetry = false;
            int delayMs = attempt <= backoffMs.Length ? backoffMs[attempt - 1] : 5000;

            await ssgMoneyGate.WaitAsync();
            try
            {
                using HttpRequestMessage req = CreateSsgRequest(HttpMethod.Post, path, safeKey);
                if (isDebit)
                {
                    req.Content = JsonContent.Create(new
                    {
                        amount_cents = amountCents,
                        description = safeDesc,
                        external_reference = safeRef,
                    });
                }
                else
                {
                    req.Content = JsonContent.Create(new
                    {
                        amount_cents = amountCents,
                        description = safeDesc,
                        external_reference = safeRef,
                        credit_reason = "mint",
                    });
                }

                using HttpResponseMessage resp = await ssgHttp.SendAsync(req);
                string body = await resp.Content.ReadAsStringAsync();

                if (resp.IsSuccessStatusCode)
                {
                    long? updatedCents = null;
                    try
                    {
                        using JsonDocument doc = JsonDocument.Parse(body);
                        if (doc.RootElement.TryGetProperty("available_cents", out var acEl) && acEl.TryGetInt64(out long ac))
                            updatedCents = ac;
                    }
                    catch { }

                    Server.NextFrame(() =>
                    {
                        if (updatedCents.HasValue)
                        {
                            ssgBalances[steamId] = (int)Math.Clamp(updatedCents.Value / 100L, 0, int.MaxValue);
                            RefreshOpenLobbyAndShopForSteam(steamId);
                        }
                        Log($"SSG_{kind}_OK steam={steamId} cents={amountCents} key={safeKey} attempt={attempt}");
                    });
                    return;
                }

                int status = (int)resp.StatusCode;
                var err = ParseSsgError(body);
                if (IsRetryableSsgStatus(status) && attempt < maxAttempts)
                {
                    if (err.RetryAfterSeconds > 0)
                        delayMs = Math.Max(delayMs, err.RetryAfterSeconds * 1000);
                    shouldRetry = true;
                    Log($"SSG_{kind}_RETRY steam={steamId} attempt={attempt}/{maxAttempts} status={status} code={err.Code} waitMs={delayMs} key={safeKey}");
                }
                else
                {
                    Server.NextFrame(() =>
                    {
                        Log($"SSG_{kind}_FAIL steam={steamId} status={status} code={err.Code} msg={err.Message} key={safeKey}");
                        CCSPlayerController? p = GetHumanPlayers().FirstOrDefault(x => x.SteamID == steamId);
                        if (p != null) RefreshSsgBalanceForPlayer(p, autoStartLinkIfUnlinked: false);
                    });
                    return;
                }
            }
            catch (Exception ex)
            {
                if (attempt < maxAttempts)
                {
                    shouldRetry = true;
                    Log($"SSG_{kind}_RETRY_EX steam={steamId} attempt={attempt}/{maxAttempts} waitMs={delayMs} key={safeKey} err={ex.Message}");
                }
                else
                {
                    Server.NextFrame(() =>
                    {
                        Log($"SSG_{kind}_ERR steam={steamId} key={safeKey} {ex.Message}");
                        CCSPlayerController? p = GetHumanPlayers().FirstOrDefault(x => x.SteamID == steamId);
                        if (p != null) RefreshSsgBalanceForPlayer(p, autoStartLinkIfUnlinked: false);
                    });
                    return;
                }
            }
            finally
            {
                ssgMoneyGate.Release();
            }

            if (shouldRetry)
            {
                await Task.Delay(delayMs);
            }
        }
    }

    /// <summary>
    /// Direct SSG debit (no deposit/cash-in step). Updates local cache immediately and
    /// posts serialized idempotent debit to SSG App API v1 with automatic retry on 503/timeout.
    /// </summary>
    private bool TryDebitSsgDirect(ulong steamId, int dollars, string reason, string idempotencyKey)
    {
        if (dollars <= 0) return true;
        if (!IsSsgLiveConfigured || !IsPlayerSsgLinked(steamId) || !TryGetBoundAppUserId(steamId, out string appUserId))
        {
            Log($"SSG_DEBIT_BLOCKED live={IsSsgLiveConfigured} linked={IsPlayerSsgLinked(steamId)} steam={steamId} dollars={dollars}");
            return false;
        }
        int current = GetSsgBalance(steamId);
        if (current < dollars) return false;

        string safeKey = BuildIdempotencyKey(idempotencyKey);
        string safeDesc = SanitizePlainText(reason, 160, "Spaceport Armory purchase");
        string safeRef = SanitizePlainText(safeKey, 160, safeKey);

        SetSsgBalance(steamId, current - dollars);
        Log($"SSG_DEBIT mode=live steam={steamId} appUser={appUserId} dollars={dollars} bal={current - dollars} key={safeKey}");

        long amountCents = (long)dollars * 100L;
        _ = Task.Run(() => SendSsgMoneyWithRetryAsync(true, steamId, appUserId, amountCents, safeKey, safeDesc, safeRef));
        return true;
    }

    /// <summary>
    /// Direct SSG credit (extraction / Safe Box payout straight into total SSG balance).
    /// Serialized + auto-retried with identical Idempotency-Key on 503/timeout.
    /// </summary>
    private void CreditSsgDirect(ulong steamId, int dollars, string reason, string idempotencyKey)
    {
        if (dollars <= 0) return;
        if (!IsSsgLiveConfigured || !IsPlayerSsgLinked(steamId) || !TryGetBoundAppUserId(steamId, out string appUserId))
        {
            Log($"SSG_CREDIT_BLOCKED live={IsSsgLiveConfigured} linked={IsPlayerSsgLinked(steamId)} steam={steamId} dollars={dollars}");
            return;
        }

        string safeKey = BuildIdempotencyKey(idempotencyKey);
        string safeDesc = SanitizePlainText(reason, 160, "Spaceport extraction payout");
        string safeRef = SanitizePlainText(safeKey, 160, safeKey);

        int current = GetSsgBalance(steamId);
        int next = current + dollars;
        SetSsgBalance(steamId, next);
        Log($"SSG_CREDIT mode=live steam={steamId} appUser={appUserId} dollars={dollars} bal={next} key={safeKey}");

        long amountCents = (long)dollars * 100L;
        _ = Task.Run(() => SendSsgMoneyWithRetryAsync(false, steamId, appUserId, amountCents, safeKey, safeDesc, safeRef));
    }

    private void RegisterSsgWalletCommands()
    {
        LoadSsgBindings();
        AddCommand("css_bal", "Show your direct SSG balance", CmdShowBalance);
        AddCommand("css_balance", "Show your direct SSG balance", CmdShowBalance);
        AddCommand("css_wallet", "Show your direct SSG balance", CmdShowBalance);
        AddCommand("css_link", "Open the SSG Account Link GUI", (p, _) =>
        {
            if (p != null && p.IsValid && !p.IsBot)
            {
                OpenSsgLinkGuiForPlayer(p, forceNewCode: true);
                if (raidPhase == RaidPhase.Lobby && !lobbyOpenSlots.Contains(p.Slot))
                    OpenLobbyUi(p);
            }
        });
        AddCommand("css_linkpoll", "Poll SSG account link status", (p, _) => BeginSsgLink(p, poll: true, silentChat: false));
    }

    private void CmdShowBalance(CCSPlayerController? player, CommandInfo cmd)
    {
        if (player == null || !player.IsValid || player.IsBot)
        {
            cmd.ReplyToCommand("Human player required.");
            return;
        }
        RefreshSsgBalanceForPlayer(player);
        int bal = GetSsgBalance(player.SteamID);
        string mode = IsPlayerSsgLinked(player.SteamID) ? "SSG Live" : (IsSsgLiveConfigured ? "SSG Unlinked" : "SSG Auth Offline");
        player.PrintToChat($"\x04[SSG Wallet]\x01 Balance: \x10${bal:N0}\x01 ({mode})");
    }

    private void BeginSsgLink(CCSPlayerController? player, bool poll, bool silentChat = false)
    {
        if (player == null || !player.IsValid || player.IsBot || player.SteamID == 0) return;
        ulong steamId = player.SteamID;
        SsgLinkUiState st = GetSsgLinkState(steamId);

        if (!IsSsgLiveConfigured)
        {
            ConfigureMissingSsgAuthState(st);
            st.ModalOpen = true;
            RefreshOpenLobbyAndShopForSteam(steamId);
            if (!silentChat)
                player.PrintToChat("\x02[SSG Auth]\x01 Live SSG credentials (SSG_API_ORIGIN, SSG_CLIENT_ID, SSG_APP_SECRET) are not configured on this server.");
            return;
        }

        int userId = player.UserId ?? -1;
        if (!ssgLinkInFlight.Add(steamId))
        {
            if (!silentChat)
                player.PrintToChat("\x04[SSG]\x01 Link request already in progress...");
            return;
        }

        string existingReqId = st.LinkRequestId;
        string existingDeviceToken = st.DeviceToken;

        _ = Task.Run(async () =>
        {
            string? chatMsg = null;
            string? newReqId = null;
            string? newDeviceToken = null;
            string? newCode = null;
            string? newUri = null;
            float newInterval = 5.0f;
            DateTime newExpiresAt = DateTime.MinValue;

            string? pollState = null;
            string? approvedAppUserId = null;
            string? approvedGrantId = null;
            string? approvedDisplayName = null;
            string[]? approvedScopes = null;

            string? errText = null;
            int retryAfterSec = 0;

            try
            {
                if (!poll)
                {
                    using HttpRequestMessage req = CreateSsgRequest(HttpMethod.Post, "/api/v1/link-requests");
                    req.Content = JsonContent.Create(new
                    {
                        scopes = SsgRequestedScopes,
                        external_subject = $"cs2:spaceport:{steamId}",
                    });
                    using HttpResponseMessage resp = await ssgHttp.SendAsync(req);
                    string body = await resp.Content.ReadAsStringAsync();
                    if (!resp.IsSuccessStatusCode)
                    {
                        var err = ParseSsgError(body);
                        retryAfterSec = err.RetryAfterSeconds;
                        string detail = !string.IsNullOrEmpty(err.Code) ? err.Code : $"HTTP {(int)resp.StatusCode}";
                        errText = $"Link request failed ({detail}). Click NEW CODE to retry.";
                        chatMsg = $"\x02[SSG]\x01 Link request failed ({detail}).";
                        Log($"SSG_LINK_CREATE_FAIL steam={steamId} http={(int)resp.StatusCode} code={err.Code} msg={err.Message}");
                    }
                    else
                    {
                        using JsonDocument doc = JsonDocument.Parse(body);
                        JsonElement root = doc.RootElement;
                        if (root.TryGetProperty("request_id", out var rEl))
                            newReqId = rEl.GetString() ?? "";
                        else if (root.TryGetProperty("link_request_id", out var lrEl))
                            newReqId = lrEl.GetString() ?? "";

                        newDeviceToken = root.TryGetProperty("device_token", out var dtEl) ? (dtEl.GetString() ?? "") : "";
                        newCode = root.TryGetProperty("user_code", out var ucEl) ? (ucEl.GetString() ?? "") : "";
                        newUri = root.TryGetProperty("verification_uri", out var uEl) ? (uEl.GetString() ?? "") : "";
                        if (string.IsNullOrWhiteSpace(newUri)) newUri = DefaultSsgVerificationUri;

                        if (root.TryGetProperty("interval_seconds", out var ivEl) && ivEl.TryGetInt32(out int iv) && iv >= 5)
                            newInterval = iv;

                        if (root.TryGetProperty("expires_at", out var exEl) &&
                            DateTime.TryParse(exEl.GetString(), null, System.Globalization.DateTimeStyles.RoundtripKind, out DateTime parsedExp))
                            newExpiresAt = parsedExp.ToUniversalTime();

                        chatMsg = $"\x04[SSG Link]\x01 Open \x10{newUri}\x01 and enter: \x04{newCode}";
                        Log($"SSG_LINK_CREATED steam={steamId} reqId={newReqId} uri={newUri} interval={newInterval}s");
                    }
                }
                else
                {
                    if (string.IsNullOrEmpty(existingReqId) || string.IsNullOrEmpty(existingDeviceToken))
                    {
                        errText = "No active link code. Click NEW CODE to generate one.";
                        chatMsg = "\x04[SSG]\x01 Click NEW CODE in the Lobby Link GUI to generate your 4-word code.";
                    }
                    else
                    {
                        using HttpRequestMessage req = CreateSsgRequest(HttpMethod.Post, $"/api/v1/link-requests/{Uri.EscapeDataString(existingReqId)}/poll");
                        req.Content = JsonContent.Create(new { device_token = existingDeviceToken });
                        using HttpResponseMessage resp = await ssgHttp.SendAsync(req);
                        string body = await resp.Content.ReadAsStringAsync();
                        if (!resp.IsSuccessStatusCode)
                        {
                            var err = ParseSsgError(body);
                            retryAfterSec = err.RetryAfterSeconds;
                            if (resp.Headers.RetryAfter?.Delta is TimeSpan ra)
                                retryAfterSec = Math.Max(retryAfterSec, (int)Math.Ceiling(ra.TotalSeconds));

                            if ((int)resp.StatusCode == 429 || string.Equals(err.Code, "slow_down", StringComparison.OrdinalIgnoreCase))
                            {
                                errText = "Waiting on SSG approval — polling...";
                            }
                            else
                            {
                                string detail = !string.IsNullOrEmpty(err.Code) ? err.Code : $"HTTP {(int)resp.StatusCode}";
                                errText = $"Poll check ({detail}) — retrying automatically...";
                                Log($"SSG_LINK_POLL_HTTP steam={steamId} http={(int)resp.StatusCode} code={err.Code}");
                            }
                        }
                        else
                        {
                            using JsonDocument doc = JsonDocument.Parse(body);
                            JsonElement root = doc.RootElement;
                            if (root.TryGetProperty("state", out var stEl))
                                pollState = stEl.GetString() ?? "authorization_pending";
                            else if (root.TryGetProperty("status", out var sEl))
                                pollState = sEl.GetString() ?? "authorization_pending";
                            else
                                pollState = "authorization_pending";

                            if (string.Equals(pollState, "approved", StringComparison.OrdinalIgnoreCase))
                            {
                                approvedAppUserId = root.TryGetProperty("app_user_id", out var aEl) ? (aEl.GetString() ?? "") : "";
                                approvedGrantId = root.TryGetProperty("grant_id", out var gEl) ? (gEl.GetString() ?? "") : "";
                                approvedDisplayName = root.TryGetProperty("display_name", out var dnEl) ? (dnEl.GetString() ?? "") : "";
                                if (root.TryGetProperty("granted_scopes", out var gsEl) && gsEl.ValueKind == JsonValueKind.Array)
                                {
                                    approvedScopes = gsEl.EnumerateArray()
                                        .Select(x => x.GetString() ?? "")
                                        .Where(x => !string.IsNullOrEmpty(x))
                                        .ToArray();
                                }
                            }

                            chatMsg = $"\x04[SSG]\x01 Link status: \x10{pollState}\x01";
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                errText = "SSG connection error: " + ex.Message;
                chatMsg = $"\x02[SSG]\x01 Error: {ex.Message}";
                Log($"SSG_LINK_EX steam={steamId} poll={poll} {ex.Message}");
            }

            Server.NextFrame(() =>
            {
                ssgLinkInFlight.Remove(steamId);
                SsgLinkUiState ui = GetSsgLinkState(steamId);

                if (!poll && !string.IsNullOrEmpty(newReqId) && !string.IsNullOrEmpty(newDeviceToken))
                {
                    ui.LinkRequestId = newReqId;
                    ui.DeviceToken = newDeviceToken;
                    ui.UserCode = newCode ?? "";
                    ui.VerificationUri = !string.IsNullOrEmpty(newUri) ? newUri : DefaultSsgVerificationUri;
                    ui.PollIntervalSeconds = Math.Max(5.0f, newInterval);
                    ui.ExpiresAtUtc = newExpiresAt;
                    ui.StatusText = "WAITING FOR APPROVAL";
                    ui.Subtitle = "Open the URL below in your browser, sign in to SSG, and approve your 4-word code.";
                    ui.FootNote = $"Auto-checking approval every {(int)ui.PollIntervalSeconds}s — Lobby unlocks automatically!";
                    ui.NextAutoPollAt = Server.CurrentTime + ui.PollIntervalSeconds;
                    ui.ModalOpen = true;

                    // Always send privately to this player's chat so they can also read/copy the link & words easily
                    CCSPlayerController? createdP = userId >= 0 ? Utilities.GetPlayerFromUserid(userId) : null;
                    if (createdP != null && createdP.IsValid && createdP.SteamID == steamId && !string.IsNullOrEmpty(chatMsg))
                    {
                        createdP.PrintToChat(chatMsg);
                    }
                }
                else if (poll && !string.IsNullOrEmpty(pollState))
                {
                    if (string.Equals(pollState, "approved", StringComparison.OrdinalIgnoreCase))
                    {
                        string[] scopes = approvedScopes ?? Array.Empty<string>();
                        bool hasDebit = scopes.Any(s => string.Equals(s, "balance:debit", StringComparison.OrdinalIgnoreCase));
                        bool hasRead = scopes.Any(s => string.Equals(s, "balance:read", StringComparison.OrdinalIgnoreCase));

                        if (string.IsNullOrWhiteSpace(approvedAppUserId) || !hasDebit || !hasRead)
                        {
                            ui.LinkRequestId = "";
                            ui.DeviceToken = "";
                            ui.StatusText = "MISSING SCOPES";
                            ui.FootNote = "Please approve balance:read and balance:debit scopes — click NEW CODE to retry.";
                            Log($"SSG_LINK_MISSING_SCOPES steam={steamId} appUser={approvedAppUserId} scopes={string.Join(",", scopes)}");
                        }
                        else
                        {
                            ssgBindings[steamId] = new SsgUserBinding
                            {
                                AppUserId = approvedAppUserId,
                                GrantId = approvedGrantId ?? "",
                                DisplayName = approvedDisplayName ?? "",
                                GrantedScopes = scopes,
                                LinkedAtUtc = DateTime.UtcNow.ToString("O"),
                            };
                            SaveSsgBindings();

                            ui.LinkRequestId = "";
                            ui.DeviceToken = "";
                            ui.IsLiveLinked = true;
                            ui.ModalOpen = false;
                            ui.StatusText = "SSG LINKED";
                            ui.FootNote = "Account linked! Loading your live SSG balance...";
                            Log($"SSG_LINK_APPROVED steam={steamId} appUser={approvedAppUserId} grant={approvedGrantId} scopes={string.Join(",", scopes)}");

                            CCSPlayerController? linkedP = userId >= 0 ? Utilities.GetPlayerFromUserid(userId) : null;
                            if (linkedP != null && linkedP.IsValid && linkedP.SteamID == steamId)
                            {
                                string who = !string.IsNullOrWhiteSpace(approvedDisplayName) ? $" ({approvedDisplayName})" : "";
                                linkedP.PrintToChat($"\x04[SSG Wallet]\x01 Linked{who}! Loading your live SSG balance...");
                                RefreshSsgBalanceForPlayer(linkedP, autoStartLinkIfUnlinked: false);
                            }
                        }
                    }
                    else if (string.Equals(pollState, "expired", StringComparison.OrdinalIgnoreCase) ||
                             string.Equals(pollState, "denied", StringComparison.OrdinalIgnoreCase))
                    {
                        ui.LinkRequestId = "";
                        ui.DeviceToken = "";
                        ui.StatusText = pollState.ToUpperInvariant();
                        ui.FootNote = "Code expired or denied — click NEW CODE to generate a fresh 4-word code.";
                    }
                    else
                    {
                        ui.StatusText = "WAITING FOR APPROVAL";
                        ui.FootNote = $"Open {ui.VerificationUri} and approve your code — checking every {(int)ui.PollIntervalSeconds}s...";
                        ui.NextAutoPollAt = Server.CurrentTime + Math.Max(5.0f, ui.PollIntervalSeconds);
                    }
                }
                else if (!string.IsNullOrEmpty(errText))
                {
                    ui.FootNote = errText;
                    float delay = Math.Max(Math.Max(5.0f, ui.PollIntervalSeconds), retryAfterSec > 0 ? retryAfterSec + 1.0f : 8.0f);
                    ui.NextAutoPollAt = Server.CurrentTime + delay;
                }

                if (poll && !silentChat && !string.IsNullOrEmpty(chatMsg))
                {
                    CCSPlayerController? p = userId >= 0 ? Utilities.GetPlayerFromUserid(userId) : null;
                    if (p != null && p.IsValid && p.SteamID == steamId)
                        p.PrintToChat(chatMsg);
                }

                RefreshOpenLobbyAndShopForSteam(steamId);
            });
        });
    }

    private void RefreshOpenLobbyAndShopForSteam(ulong steamId)
    {
        foreach (CCSPlayerController p in Utilities.GetPlayers())
        {
            if (!p.IsValid || p.IsBot || p.SteamID != steamId) continue;
            if (shopHud != null && shopHud.IsValid && shopSessions.TryGetValue(p.Slot, out ArmoryUiSession? ss))
                RenderArmoryUi(shopHud, p, ss);
            if (lobbyHud != null && lobbyHud.IsValid && lobbyOpenSlots.Contains(p.Slot))
                RenderLobbyForPlayer(p);
        }
    }
}
