using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text.Json;
using System.Threading.Tasks;
using CounterStrikeSharp.API;
using CounterStrikeSharp.API.Core;
using CounterStrikeSharp.API.Modules.Commands;

public sealed partial class ItemSpawner
{
    private const string SsgKnownPlayersPath = "/debugtest/itemspawner/ssg_known_players.json";

    private sealed class SsgLinkUiState
    {
        public bool ModalOpen;
        public bool CheckingBalance;
        public bool IsLiveLinked;
        public bool IsLocalOnboarded;
        public string LinkRequestId = "";
        public string UserCode = "";
        public string VerificationUri = "";
        public string StatusText = "LINK REQUIRED";
        public string Subtitle = "Link your Steam account to your SSG Wallet to buy Armory gear and cash out extracted loot.";
        public string FootNote = "";
        public float NextAutoPollAt;
    }

    private readonly Dictionary<ulong, int> ssgBalances = new();
    private readonly Dictionary<ulong, string> ssgPendingLinkIds = new();
    private readonly Dictionary<ulong, SsgLinkUiState> ssgLinkStates = new();
    private readonly HashSet<ulong> ssgLinkInFlight = new();
    private readonly HashSet<ulong> knownLocalPlayers = new();
    private readonly HttpClient ssgHttp = new() { Timeout = TimeSpan.FromSeconds(12) };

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

    private bool IsPlayerSsgLinked(ulong steamId)
    {
        if (IsSsgLiveConfigured)
            return ssgLinkStates.TryGetValue(steamId, out var st) && st.IsLiveLinked;
        return knownLocalPlayers.Contains(steamId) ||
               (ssgLinkStates.TryGetValue(steamId, out var lst) && lst.IsLocalOnboarded);
    }

    private bool IsPlayerLinkGateOpen(ulong steamId)
    {
        return ssgLinkStates.TryGetValue(steamId, out var st) && st.ModalOpen;
    }

    private void LoadKnownSsgPlayers()
    {
        knownLocalPlayers.Clear();
        try
        {
            if (!File.Exists(SsgKnownPlayersPath)) return;
            string txt = File.ReadAllText(SsgKnownPlayersPath);
            using JsonDocument doc = JsonDocument.Parse(txt);
            if (doc.RootElement.ValueKind == JsonValueKind.Array)
            {
                foreach (JsonElement el in doc.RootElement.EnumerateArray())
                {
                    if (el.ValueKind == JsonValueKind.String && ulong.TryParse(el.GetString(), out ulong sid))
                        knownLocalPlayers.Add(sid);
                    else if (el.ValueKind == JsonValueKind.Number && el.TryGetUInt64(out ulong sid2))
                        knownLocalPlayers.Add(sid2);
                }
            }
            Log($"SSG_KNOWN_PLAYERS loaded count={knownLocalPlayers.Count}");
        }
        catch (Exception ex)
        {
            Log("SSG_KNOWN_PLAYERS load err: " + ex.Message);
        }
    }

    private void SaveKnownSsgPlayers()
    {
        // Non-blocking async write so clicking ENTER LOBBY never stalls CS2 main thread!
        string json = JsonSerializer.Serialize(knownLocalPlayers.Select(x => x.ToString()).OrderBy(x => x).ToArray());
        _ = Task.Run(() =>
        {
            try
            {
                string? dir = Path.GetDirectoryName(SsgKnownPlayersPath);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                File.WriteAllText(SsgKnownPlayersPath, json);
            }
            catch (Exception ex)
            {
                Log("SSG_KNOWN_PLAYERS save err: " + ex.Message);
            }
        });
    }

    private void InitSsgForConnectingPlayer(CCSPlayerController player)
    {
        if (!player.IsValid || player.IsBot || player.SteamID == 0) return;
        ulong steamId = player.SteamID;
        SsgLinkUiState st = GetSsgLinkState(steamId);
        if (!ssgBalances.ContainsKey(steamId))
            ssgBalances[steamId] = DefaultSsgStartBalance;

        if (IsSsgLiveConfigured)
        {
            if (!st.IsLiveLinked)
            {
                st.CheckingBalance = true;
                st.ModalOpen = true;
                st.StatusText = "CHECKING ACCOUNT...";
                st.Subtitle = "Checking your SSG Wallet link status...";
                st.VerificationUri = SsgApiOrigin ?? "https://ssg.gg";
                st.UserCode = "PLEASE WAIT...";
                st.FootNote = "Checking whether your Steam account is already linked to SSG.";
            }
            RefreshSsgBalanceForPlayer(player, autoStartLinkIfUnlinked: true);
        }
        else
        {
            if (knownLocalPlayers.Contains(steamId))
            {
                st.IsLocalOnboarded = true;
                st.ModalOpen = false;
            }
            else
            {
                ConfigureLocalLinkState(st, steamId);
                st.ModalOpen = true;
            }
        }
    }

    private static void ConfigureLocalLinkState(SsgLinkUiState st, ulong steamId)
    {
        st.StatusText = "NEW PLAYER // LOCAL WALLET";
        st.Subtitle = "Welcome to Spaceport Extraction! Link your SSG Wallet here once live SSG API credentials are active — for now, claim your local test wallet to enter Squad Lobby.";
        st.VerificationUri = "Live SSG linking activates automatically when SSG_API_ORIGIN is configured";
        st.UserCode = $"LOCAL-{steamId % 1000000:D6}";
        st.FootNote = $"Direct Wallet Mode: $16,000 test balance ready for Armory & Extraction payouts.";
    }

    private void OpenSsgLinkGuiForPlayer(CCSPlayerController player, bool forceNewCode = false)
    {
        if (!player.IsValid || player.IsBot || player.SteamID == 0) return;
        ulong steamId = player.SteamID;
        SsgLinkUiState st = GetSsgLinkState(steamId);
        st.ModalOpen = true;

        if (IsSsgLiveConfigured)
        {
            if (forceNewCode || string.IsNullOrEmpty(st.LinkRequestId) || string.IsNullOrEmpty(st.UserCode))
            {
                st.StatusText = "REQUESTING CODE...";
                st.Subtitle = "Generating your one-time SSG link code...";
                st.UserCode = "GENERATING...";
                st.FootNote = "Once generated, open the URL in your browser and approve the code.";
                BeginSsgLink(player, poll: false, silentChat: true);
            }
        }
        else
        {
            ConfigureLocalLinkState(st, steamId);
        }

        RefreshOpenLobbyAndShopForSteam(steamId);
    }

    private void CompleteLocalSsgOnboarding(CCSPlayerController player)
    {
        if (!player.IsValid || player.IsBot || player.SteamID == 0) return;
        if (IsSsgLiveConfigured) return;

        ulong steamId = player.SteamID;
        SsgLinkUiState st = GetSsgLinkState(steamId);
        st.IsLocalOnboarded = true;
        st.ModalOpen = false;
        if (knownLocalPlayers.Add(steamId))
            SaveKnownSsgPlayers();
        Log($"SSG_LOCAL_ONBOARD steam={steamId} name={player.PlayerName}");
        RefreshOpenLobbyAndShopForSteam(steamId);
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
            if (string.IsNullOrEmpty(st.LinkRequestId)) continue;
            if (ssgLinkInFlight.Contains(sid)) continue;
            if (now < st.NextAutoPollAt) continue;

            st.NextAutoPollAt = now + 5.0f;
            BeginSsgLink(p, poll: true, silentChat: true);
        }
    }

    private int GetSsgBalance(ulong steamId)
    {
        if (!ssgBalances.TryGetValue(steamId, out int bal))
        {
            bal = DefaultSsgStartBalance;
            ssgBalances[steamId] = bal;
        }
        return bal;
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
            ssgBalances[steamId] = DefaultSsgStartBalance;

        if (!IsSsgLiveConfigured) return;

        _ = Task.Run(async () =>
        {
            try
            {
                using HttpRequestMessage req = CreateSsgRequest(HttpMethod.Get, $"/api/v1/users/{steamId}/balance");
                using HttpResponseMessage resp = await ssgHttp.SendAsync(req);
                if (resp.IsSuccessStatusCode)
                {
                    string body = await resp.Content.ReadAsStringAsync();
                    using JsonDocument doc = JsonDocument.Parse(body);
                    int dollars = DefaultSsgStartBalance;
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
                        Log($"SSG_BALANCE_SYNC steam={steamId} dollars={dollars}");
                        RefreshOpenLobbyAndShopForSteam(steamId);
                    });
                }
                else
                {
                    int code = (int)resp.StatusCode;
                    Server.NextFrame(() =>
                    {
                        SsgLinkUiState st = GetSsgLinkState(steamId);
                        st.CheckingBalance = false;
                        if (code == 404 || code == 403 || code == 400)
                        {
                            st.IsLiveLinked = false;
                            if (autoStartLinkIfUnlinked)
                            {
                                st.ModalOpen = true;
                                st.StatusText = "LINK REQUIRED";
                                st.Subtitle = "New player detected — link your Steam account to your SSG Wallet to play.";
                                CCSPlayerController? p = userId >= 0 ? Utilities.GetPlayerFromUserid(userId) : null;
                                if (p != null && p.IsValid && p.SteamID == steamId)
                                {
                                    BeginSsgLink(p, poll: false, silentChat: true);
                                }
                            }
                        }
                        Log($"SSG_BALANCE_STATUS steam={steamId} http={code}");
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

    /// <summary>
    /// Direct SSG debit (no deposit/cash-in step). Updates local cache immediately and
    /// posts idempotent debit to SSG App API v1 when live credentials are configured.
    /// </summary>
    private bool TryDebitSsgDirect(ulong steamId, int dollars, string reason, string idempotencyKey)
    {
        if (dollars <= 0) return true;
        int current = GetSsgBalance(steamId);
        if (current < dollars) return false;

        SetSsgBalance(steamId, current - dollars);
        Log($"SSG_DEBIT mode={(IsSsgLiveConfigured ? "live" : "local")} steam={steamId} dollars={dollars} bal={current - dollars} reason={reason}");

        if (!IsSsgLiveConfigured) return true;

        long amountCents = (long)dollars * 100L;
        _ = Task.Run(async () =>
        {
            try
            {
                using HttpRequestMessage req = CreateSsgRequest(HttpMethod.Post, $"/api/v1/users/{steamId}/debits", idempotencyKey);
                req.Content = JsonContent.Create(new
                {
                    amount_cents = amountCents,
                    description = reason,
                });
                using HttpResponseMessage resp = await ssgHttp.SendAsync(req);
                string body = await resp.Content.ReadAsStringAsync();
                Server.NextFrame(() =>
                {
                    if (resp.IsSuccessStatusCode)
                    {
                        Log($"SSG_DEBIT_OK steam={steamId} cents={amountCents} key={idempotencyKey}");
                    }
                    else
                    {
                        Log($"SSG_DEBIT_FAIL steam={steamId} status={(int)resp.StatusCode} body={body}");
                    }
                });
            }
            catch (Exception ex)
            {
                Server.NextFrame(() => Log($"SSG_DEBIT_ERR steam={steamId} {ex.Message}"));
            }
        });
        return true;
    }

    /// <summary>
    /// Direct SSG credit (extraction / Safe Box payout straight into total SSG balance).
    /// Uses credit_reason="mint" per SSG App API v1 spec.
    /// </summary>
    private void CreditSsgDirect(ulong steamId, int dollars, string reason, string idempotencyKey)
    {
        if (dollars <= 0) return;
        int current = GetSsgBalance(steamId);
        int next = current + dollars;
        SetSsgBalance(steamId, next);
        Log($"SSG_CREDIT mode={(IsSsgLiveConfigured ? "live" : "local")} steam={steamId} dollars={dollars} bal={next} reason={reason}");

        if (!IsSsgLiveConfigured) return;

        long amountCents = (long)dollars * 100L;
        _ = Task.Run(async () =>
        {
            try
            {
                using HttpRequestMessage req = CreateSsgRequest(HttpMethod.Post, $"/api/v1/users/{steamId}/credits", idempotencyKey);
                req.Content = JsonContent.Create(new
                {
                    amount_cents = amountCents,
                    credit_reason = "mint",
                    description = reason,
                });
                using HttpResponseMessage resp = await ssgHttp.SendAsync(req);
                string body = await resp.Content.ReadAsStringAsync();
                Server.NextFrame(() =>
                {
                    if (resp.IsSuccessStatusCode)
                    {
                        Log($"SSG_CREDIT_OK steam={steamId} cents={amountCents} key={idempotencyKey}");
                    }
                    else
                    {
                        Log($"SSG_CREDIT_FAIL steam={steamId} status={(int)resp.StatusCode} body={body}");
                    }
                });
            }
            catch (Exception ex)
            {
                Server.NextFrame(() => Log($"SSG_CREDIT_ERR steam={steamId} {ex.Message}"));
            }
        });
    }

    private void RegisterSsgWalletCommands()
    {
        LoadKnownSsgPlayers();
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
        string mode = IsSsgLiveConfigured ? "SSG Live" : "Local Direct Wallet";
        player.PrintToChat($"\x04[SSG Wallet]\x01 Balance: \x10${bal:N0}\x01 ({mode})");
    }

    private void BeginSsgLink(CCSPlayerController? player, bool poll, bool silentChat = false)
    {
        if (player == null || !player.IsValid || player.IsBot || player.SteamID == 0) return;
        ulong steamId = player.SteamID;
        SsgLinkUiState st = GetSsgLinkState(steamId);

        if (!IsSsgLiveConfigured)
        {
            ConfigureLocalLinkState(st, steamId);
            st.ModalOpen = true;
            RefreshOpenLobbyAndShopForSteam(steamId);
            if (!silentChat)
                player.PrintToChat($"\x04[SSG Wallet]\x01 Local direct balance active (\x10${GetSsgBalance(steamId):N0}\x01). Set SSG_API_ORIGIN, SSG_CLIENT_ID, SSG_APP_SECRET for live SSG linking.");
            return;
        }

        int userId = player.UserId ?? -1;
        if (!ssgLinkInFlight.Add(steamId))
        {
            if (!silentChat)
                player.PrintToChat("\x04[SSG]\x01 Link request already in progress...");
            return;
        }

        string existingReqId = !string.IsNullOrEmpty(st.LinkRequestId)
            ? st.LinkRequestId
            : (ssgPendingLinkIds.TryGetValue(steamId, out string? savedId) ? savedId : "");

        _ = Task.Run(async () =>
        {
            string? chatMsg = null;
            string? newReqId = null;
            string? newCode = null;
            string? newUri = null;
            string? pollStatus = null;
            string? errText = null;

            try
            {
                if (!poll)
                {
                    using HttpRequestMessage req = CreateSsgRequest(HttpMethod.Post, "/api/v1/link-requests");
                    req.Content = JsonContent.Create(new { app_user_id = steamId.ToString() });
                    using HttpResponseMessage resp = await ssgHttp.SendAsync(req);
                    string body = await resp.Content.ReadAsStringAsync();
                    if (!resp.IsSuccessStatusCode)
                    {
                        errText = $"Link request failed (HTTP {(int)resp.StatusCode}). Click NEW CODE to retry.";
                        chatMsg = $"\x02[SSG]\x01 Link request failed (HTTP {(int)resp.StatusCode}).";
                    }
                    else
                    {
                        using JsonDocument doc = JsonDocument.Parse(body);
                        newReqId = doc.RootElement.GetProperty("link_request_id").GetString() ?? "";
                        newCode = doc.RootElement.GetProperty("user_code").GetString() ?? "";
                        newUri = doc.RootElement.TryGetProperty("verification_uri", out var u) ? (u.GetString() ?? "") : "";
                        chatMsg = $"\x04[SSG]\x01 Link Code: \x10{newCode}\x01 | Open {newUri} to approve.";
                    }
                }
                else
                {
                    if (string.IsNullOrEmpty(existingReqId))
                    {
                        errText = "No active link code. Click NEW CODE to generate one.";
                        chatMsg = "\x04[SSG]\x01 Click NEW CODE in the Lobby Link GUI to generate your code.";
                    }
                    else
                    {
                        using HttpRequestMessage req = CreateSsgRequest(HttpMethod.Post, $"/api/v1/link-requests/{existingReqId}/poll");
                        using HttpResponseMessage resp = await ssgHttp.SendAsync(req);
                        string body = await resp.Content.ReadAsStringAsync();
                        if (!resp.IsSuccessStatusCode)
                        {
                            errText = $"Waiting on SSG approval (HTTP {(int)resp.StatusCode}) — retrying automatically...";
                        }
                        else
                        {
                            using JsonDocument doc = JsonDocument.Parse(body);
                            pollStatus = doc.RootElement.TryGetProperty("status", out var sEl) ? (sEl.GetString() ?? "pending") : "pending";
                            chatMsg = $"\x04[SSG]\x01 Link status: \x10{pollStatus}\x01";
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                errText = "SSG connection error: " + ex.Message;
                chatMsg = $"\x02[SSG]\x01 Error: {ex.Message}";
            }

            Server.NextFrame(() =>
            {
                ssgLinkInFlight.Remove(steamId);
                SsgLinkUiState ui = GetSsgLinkState(steamId);

                if (!poll && !string.IsNullOrEmpty(newReqId))
                {
                    ssgPendingLinkIds[steamId] = newReqId;
                    ui.LinkRequestId = newReqId;
                    ui.UserCode = newCode ?? "";
                    ui.VerificationUri = !string.IsNullOrEmpty(newUri) ? newUri : (SsgApiOrigin ?? "");
                    ui.StatusText = "WAITING FOR APPROVAL";
                    ui.Subtitle = "Open the URL below in your browser, sign in to SSG, and approve your code.";
                    ui.FootNote = "Auto-checking approval every 5 seconds — Lobby unlocks automatically when approved!";
                    ui.NextAutoPollAt = Server.CurrentTime + 5.0f;
                    ui.ModalOpen = true;
                }
                else if (poll && !string.IsNullOrEmpty(pollStatus))
                {
                    if (string.Equals(pollStatus, "approved", StringComparison.OrdinalIgnoreCase))
                    {
                        ssgPendingLinkIds.Remove(steamId);
                        ui.LinkRequestId = "";
                        ui.IsLiveLinked = true;
                        ui.ModalOpen = false;
                        ui.StatusText = "SSG LINKED";
                        ui.FootNote = "Account linked! Loading your live SSG balance...";
                        if (knownLocalPlayers.Add(steamId)) SaveKnownSsgPlayers();
                        CCSPlayerController? linkedP = userId >= 0 ? Utilities.GetPlayerFromUserid(userId) : null;
                        if (linkedP != null && linkedP.IsValid && linkedP.SteamID == steamId)
                        {
                            linkedP.PrintToChat("\x04[SSG Wallet]\x01 Account linked! Loading live SSG balance...");
                            RefreshSsgBalanceForPlayer(linkedP);
                        }
                    }
                    else if (string.Equals(pollStatus, "expired", StringComparison.OrdinalIgnoreCase) ||
                             string.Equals(pollStatus, "denied", StringComparison.OrdinalIgnoreCase))
                    {
                        ssgPendingLinkIds.Remove(steamId);
                        ui.LinkRequestId = "";
                        ui.StatusText = pollStatus.ToUpperInvariant();
                        ui.FootNote = "Code expired or denied — click NEW CODE to generate a fresh link code.";
                    }
                    else
                    {
                        ui.StatusText = "WAITING FOR APPROVAL";
                        ui.FootNote = $"Status: {pollStatus} — auto-checking again in 5s...";
                        ui.NextAutoPollAt = Server.CurrentTime + 5.0f;
                    }
                }
                else if (!string.IsNullOrEmpty(errText))
                {
                    ui.FootNote = errText;
                    ui.NextAutoPollAt = Server.CurrentTime + 8.0f;
                }

                CCSPlayerController? p = userId >= 0 ? Utilities.GetPlayerFromUserid(userId) : null;
                if (p != null && p.IsValid && p.SteamID == steamId && !silentChat && !string.IsNullOrEmpty(chatMsg))
                {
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
