using System;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace CASCommunity.Core
{
    /// <summary>The CLS endpoints of the plugin: public reads, pairing, live pit stops.</summary>
    public class ClsClient
    {
        public const string DefaultUrl = "https://league.simracing-hub.com";
        private static readonly HttpClient Http = MakeClient();

        public string BaseUrl { get; set; } = DefaultUrl;

        private static HttpClient MakeClient()
        {
            // .NET Framework 4.8 on an old Windows may still default to TLS 1.0
            try { ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12; } catch { }
            var c = new HttpClient { Timeout = TimeSpan.FromSeconds(8) };
            c.DefaultRequestHeaders.UserAgent.ParseAdd("CAS-SimHub-Plugin/" + PluginVersion.Value);
            return c;
        }

        private string Url(string pathAndQuery)
        {
            var b = (BaseUrl ?? DefaultUrl).Trim().TrimEnd('/');
            if (!b.Contains("://")) b = "https://" + b;
            return b + pathAndQuery;
        }

        public async Task<string> GetAsync(string pathAndQuery, CancellationToken ct)
        {
            using (var r = await Http.GetAsync(Url(pathAndQuery), ct).ConfigureAwait(false))
            {
                var body = await r.Content.ReadAsStringAsync().ConfigureAwait(false);
                if (!r.IsSuccessStatusCode)
                    throw new HttpRequestException("HTTP " + (int)r.StatusCode);
                return body;
            }
        }

        public Task<string> RaceControl(long subsession, string car, long custId, long after, CancellationToken ct)
            => GetAsync("/api/overlay/race-control?subsession=" + subsession
                        + (string.IsNullOrEmpty(car) ? "" : "&car=" + Uri.EscapeDataString(car))
                        + (custId > 0 ? "&cust=" + custId : "")
                        + (after > 0 ? "&after=" + after : ""), ct);

        /// <summary>GET with the driver's token; returns (HTTP status, body) - never throws on 4xx / 5xx.</summary>
        public async Task<(int status, string body)> GetAuthAsync(string path, string bearer, CancellationToken ct)
        {
            using (var req = new HttpRequestMessage(HttpMethod.Get, Url(path)))
            {
                if (!string.IsNullOrEmpty(bearer))
                    req.Headers.Authorization = new System.Net.Http.Headers.AuthenticationHeaderValue("Bearer", bearer);
                using (var r = await Http.SendAsync(req, ct).ConfigureAwait(false))
                    return ((int)r.StatusCode, await r.Content.ReadAsStringAsync().ConfigureAwait(false));
            }
        }

        /// <summary>The connected driver + his CAS Rating (CLS /api/simhub/me).</summary>
        public Task<(int status, string body)> Me(string token, CancellationToken ct)
            => GetAuthAsync("/api/simhub/me", token, ct);

        /// <summary>POST JSON; returns (HTTP status, body) - never throws on 4xx / 5xx.</summary>
        public async Task<(int status, string body)> PostJsonAsync(string path, string json, string bearer, CancellationToken ct)
        {
            using (var req = new HttpRequestMessage(HttpMethod.Post, Url(path)))
            {
                req.Content = new StringContent(json ?? "{}", Encoding.UTF8, "application/json");
                if (!string.IsNullOrEmpty(bearer))
                    req.Headers.Authorization = new System.Net.Http.Headers.AuthenticationHeaderValue("Bearer", bearer);
                using (var r = await Http.SendAsync(req, ct).ConfigureAwait(false))
                    return ((int)r.StatusCode, await r.Content.ReadAsStringAsync().ConfigureAwait(false));
            }
        }

        /// <summary>Any method with the driver's token (the laps of the pedal arrow).</summary>
        public async Task<(int status, string body)> SendAuthAsync(string method, string path, string json, string bearer, CancellationToken ct)
        {
            using (var req = new HttpRequestMessage(new HttpMethod(method), Url(path)))
            {
                if (json != null) req.Content = new StringContent(json, Encoding.UTF8, "application/json");
                req.Headers.Authorization = new System.Net.Http.Headers.AuthenticationHeaderValue("Bearer", bearer);
                using (var r = await Http.SendAsync(req, ct).ConfigureAwait(false))
                    return ((int)r.StatusCode, await r.Content.ReadAsStringAsync().ConfigureAwait(false));
            }
        }

        public Task<(int status, string body)> PairStart(CancellationToken ct)
            => PostJsonAsync("/api/simhub/pair/start", "{\"client\":\"simhub/" + PluginVersion.Value + "\"}", null, ct);

        public Task<(int status, string body)> PairPoll(string deviceCode, CancellationToken ct)
            => PostJsonAsync("/api/simhub/pair/poll",
                             new Newtonsoft.Json.Linq.JObject { ["device_code"] = deviceCode }.ToString(Newtonsoft.Json.Formatting.None), null, ct);

        public Task<(int status, string body)> SendPit(string json, string token, CancellationToken ct)
            => PostJsonAsync("/api/race-log/live", json, token, ct);

        public Task<string> Leagues(CancellationToken ct) => GetAsync("/api/overlay/leagues", ct);

        public Task<string> Standings(string league, string season, CancellationToken ct)
            => GetAsync("/api/overlay/standings?league=" + Uri.EscapeDataString(league)
                        + (string.IsNullOrEmpty(season) ? "" : "&season=" + Uri.EscapeDataString(season)), ct);
    }

    public static class PluginVersion
    {
        public const string Value = "0.10.0";
    }
}
