using System;
using System.Collections.Generic;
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
    private readonly Dictionary<ulong, int> ssgBalances = new();
    private readonly Dictionary<ulong, string> ssgPendingLinkIds = new();
    private readonly HashSet<ulong> ssgLinkInFlight = new();
    private readonly HttpClient ssgHttp = new() { Timeout = TimeSpan.FromSeconds(12) };

    private static string? SsgApiOrigin => Environment.GetEnvironmentVariable("SSG_API_ORIGIN")?.Trim().TrimEnd('/');
    private static string? SsgClientId => Environment.GetEnvironmentVariable("SSG_CLIENT_ID")?.Trim();
    private static string? SsgAppSecret => Environment.GetEnvironmentVariable("SSG_APP_SECRET")?.Trim();
    private static bool IsSsgLiveConfigured =>
        !string.IsNullOrEmpty(SsgApiOrigin) &&
        !string.IsNullOrEmpty(SsgClientId) &&
        !string.IsNullOrEmpty(SsgAppSecret);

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

    private void RefreshSsgBalanceForPlayer(CCSPlayerController player)
    {
        if (!player.IsValid || player.IsBot || player.SteamID == 0) return;
        ulong steamId = player.SteamID;
        if (!ssgBalances.ContainsKey(steamId))
            ssgBalances[steamId] = DefaultSsgStartBalance;

        if (!IsSsgLiveConfigured) return;

        _ = Task.Run(async () =>
        {
            try
            {
                using HttpRequestMessage req = CreateSsgRequest(HttpMethod.Get, $"/api/v1/users/{steamId}/balance");
                using HttpResponseMessage resp = await ssgHttp.SendAsync(req);
                if (!resp.IsSuccessStatusCode) return;
                string body = await resp.Content.ReadAsStringAsync();
                using JsonDocument doc = JsonDocument.Parse(body);
                if (doc.RootElement.TryGetProperty("available_cents", out JsonElement centsEl) &&
                    centsEl.TryGetInt64(out long cents))
                {
                    int dollars = (int)Math.Clamp(cents / 100L, 0, int.MaxValue);
                    Server.NextFrame(() =>
                    {
                        ssgBalances[steamId] = dollars;
                        Log($"SSG_BALANCE_SYNC steam={steamId} dollars={dollars}");
                        RefreshOpenLobbyAndShopForSteam(steamId);
                    });
                }
            }
            catch (Exception ex)
            {
                Server.NextFrame(() => Log($"SSG_BALANCE_ERR steam={steamId} {ex.Message}"));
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
        AddCommand("css_bal", "Show your direct SSG balance", CmdShowBalance);
        AddCommand("css_balance", "Show your direct SSG balance", CmdShowBalance);
        AddCommand("css_wallet", "Show your direct SSG balance", CmdShowBalance);
        AddCommand("css_link", "Start SSG account linking", (p, _) => BeginSsgLink(p, poll: false));
        AddCommand("css_linkpoll", "Poll SSG account link status", (p, _) => BeginSsgLink(p, poll: true));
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

    private void BeginSsgLink(CCSPlayerController? player, bool poll)
    {
        if (player == null || !player.IsValid || player.IsBot || player.SteamID == 0) return;
        if (!IsSsgLiveConfigured)
        {
            player.PrintToChat($"\x04[SSG Wallet]\x01 Direct local test balance active (\x10${GetSsgBalance(player.SteamID):N0}\x01). Set SSG_API_ORIGIN, SSG_CLIENT_ID, SSG_APP_SECRET to enable live SSG linking.");
            return;
        }

        ulong steamId = player.SteamID;
        int userId = player.UserId ?? -1;
        if (!ssgLinkInFlight.Add(steamId))
        {
            player.PrintToChat("\x04[SSG]\x01 Link request already in progress...");
            return;
        }

        _ = Task.Run(async () =>
        {
            string msg;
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
                        msg = $"\x02[SSG]\x01 Link request failed (HTTP {(int)resp.StatusCode}).";
                    }
                    else
                    {
                        using JsonDocument doc = JsonDocument.Parse(body);
                        string reqId = doc.RootElement.GetProperty("link_request_id").GetString() ?? "";
                        string code = doc.RootElement.GetProperty("user_code").GetString() ?? "";
                        string uri = doc.RootElement.TryGetProperty("verification_uri", out var u) ? (u.GetString() ?? "") : "";
                        ssgPendingLinkIds[steamId] = reqId;
                        msg = $"\x04[SSG]\x01 Code: \x10{code}\x01 | Approve at {uri} then type \x04!linkpoll\x01";
                    }
                }
                else
                {
                    if (!ssgPendingLinkIds.TryGetValue(steamId, out string? reqId) || string.IsNullOrEmpty(reqId))
                    {
                        msg = "\x04[SSG]\x01 Run \x10!link\x01 first to generate your 4-word code.";
                    }
                    else
                    {
                        using HttpRequestMessage req = CreateSsgRequest(HttpMethod.Post, $"/api/v1/link-requests/{reqId}/poll");
                        using HttpResponseMessage resp = await ssgHttp.SendAsync(req);
                        string body = await resp.Content.ReadAsStringAsync();
                        if (!resp.IsSuccessStatusCode)
                        {
                            msg = $"\x02[SSG]\x01 Poll failed (HTTP {(int)resp.StatusCode}). Wait 5s and retry.";
                        }
                        else
                        {
                            using JsonDocument doc = JsonDocument.Parse(body);
                            string st = doc.RootElement.TryGetProperty("status", out var sEl) ? (sEl.GetString() ?? "pending") : "unknown";
                            msg = $"\x04[SSG]\x01 Link status: \x10{st}\x01";
                            if (string.Equals(st, "approved", StringComparison.OrdinalIgnoreCase))
                            {
                                ssgPendingLinkIds.Remove(steamId);
                            }
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                msg = $"\x02[SSG]\x01 Error: {ex.Message}";
            }

            Server.NextFrame(() =>
            {
                ssgLinkInFlight.Remove(steamId);
                CCSPlayerController? p = userId >= 0 ? Utilities.GetPlayerFromUserid(userId) : null;
                if (p != null && p.IsValid && p.SteamID == steamId)
                {
                    p.PrintToChat(msg);
                    if (poll) RefreshSsgBalanceForPlayer(p);
                }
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
