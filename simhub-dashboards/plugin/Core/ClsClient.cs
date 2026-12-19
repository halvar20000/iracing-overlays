using System;
using System.Net;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;

namespace CASCommunity.Core
{
    /// <summary>The few public CLS endpoints the plugin reads (no login).</summary>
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

        public Task<string> Leagues(CancellationToken ct) => GetAsync("/api/overlay/leagues", ct);

        public Task<string> Standings(string league, string season, CancellationToken ct)
            => GetAsync("/api/overlay/standings?league=" + Uri.EscapeDataString(league)
                        + (string.IsNullOrEmpty(season) ? "" : "&season=" + Uri.EscapeDataString(season)), ct);
    }

    public static class PluginVersion
    {
        public const string Value = "0.2.0";
    }
}
