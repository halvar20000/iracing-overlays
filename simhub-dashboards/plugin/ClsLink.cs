using System;
using System.Diagnostics;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;

namespace CASCommunity
{
    /// <summary>
    /// "Connect to CLS" - device-code pairing (src/lib/simhub-pair.ts in CLS): the plugin
    /// gets a code, the browser opens CLS where the driver (signed in via Discord)
    /// confirms it, the plugin polls and receives his personal token once. The proof of
    /// who he is is his CLS login - never an iRacing id the plugin claims.
    /// </summary>
    public class ClsLink
    {
        private readonly CASPlugin _p;
        private CancellationTokenSource _cts;

        public string Status { get; private set; } = "";
        public string UserCode { get; private set; } = "";
        public string VerifyUrl { get; private set; } = "";
        public bool Busy => _cts != null;

        /// <summary>The connected driver's CAS Rating (null = not loaded / none).</summary>
        public Core.CrInfo Cr { get; private set; }
        /// <summary>The inputs for "CR if the race ended now" (null = not connected / not loaded).</summary>
        public Core.CrLive CrLive { get; private set; }
        /// <summary>Why there is no rating ("" = still loading).</summary>
        public string CrNote { get; private set; } = "";
        private DateTime _crAt = DateTime.MinValue;
        private int _crBusy;

        public ClsLink(CASPlugin p) { _p = p; }

        public bool Linked => !string.IsNullOrEmpty(_p.Settings.ClsToken) && _p.Settings.LinkedIracingId > 0;

        public void Start()
        {
            if (Busy) return;
            _cts = new CancellationTokenSource();
            var ct = _cts.Token;
            Status = "asking CLS for a code ...";
            Task.Run(async () =>
            {
                try { await Run(ct).ConfigureAwait(false); }
                catch (OperationCanceledException) { Status = "cancelled"; }
                catch (Exception e) { Status = "CLS not reachable (" + e.Message + ")"; }
                finally { UserCode = ""; _cts = null; }
            });
        }

        public void Cancel() => _cts?.Cancel();

        public void Disconnect()
        {
            Cancel();
            _p.Settings.ClsToken = "";
            _p.Settings.LinkedIracingId = 0;
            _p.Settings.LinkedName = "";
            _p.SaveSettings();
            Cr = null;
            CrLive = null;
            Status = "disconnected";
        }

        private async Task Run(CancellationToken ct)
        {
            var cls = new Core.ClsClient { BaseUrl = _p.Settings.ClsUrl };
            var (st, body) = await cls.PairStart(ct).ConfigureAwait(false);
            var j = JObject.Parse(body);
            if (st != 200 || (string)j["device_code"] == null)
            {
                Status = "CLS refused: " + ((string)j["error"] ?? "HTTP " + st);
                return;
            }
            string device = (string)j["device_code"];
            UserCode = (string)j["user_code"] ?? "";
            VerifyUrl = (string)j["verify_url"] ?? "";
            int interval = Math.Max(2, (int?)j["interval"] ?? 3);
            var until = DateTime.UtcNow.AddSeconds((int?)j["expires_in"] ?? 600);
            Status = "confirm the code " + UserCode + " in your browser";
            OpenBrowser(VerifyUrl);

            while (DateTime.UtcNow < until)
            {
                await Task.Delay(interval * 1000, ct).ConfigureAwait(false);
                (st, body) = await cls.PairPoll(device, ct).ConfigureAwait(false);
                var r = JObject.Parse(body);
                string s = (string)r["status"];
                if (s == "pending") continue;
                if (s == "approved")
                {
                    long id = 0;
                    long.TryParse((string)r["iracing_id"] ?? "", out id);
                    _p.Settings.ClsToken = (string)r["token"] ?? "";
                    _p.Settings.LinkedIracingId = id;
                    _p.Settings.LinkedName = (string)r["name"] ?? "";
                    _p.SaveSettings();
                    Status = "connected";
                    RefreshCr(force: true);
                    return;
                }
                Status = s == "denied" ? "cancelled on the CLS page" : "code expired - click Connect again";
                return;
            }
            Status = "code expired - click Connect again";
        }

        /// <summary>Loads the CAS Rating from CLS - at most every 10 minutes unless forced.
        /// A token CLS no longer knows (401) is shown, not silently dropped.</summary>
        public void RefreshCr(bool force = false)
        {
            if (!Linked) return;
            if (!force && DateTime.UtcNow - _crAt < TimeSpan.FromMinutes(10)) return;
            if (Interlocked.Exchange(ref _crBusy, 1) == 1) return;
            _crAt = DateTime.UtcNow;
            string token = _p.Settings.ClsToken;
            var cls = new Core.ClsClient { BaseUrl = _p.Settings.ClsUrl };
            Task.Run(async () =>
            {
                try
                {
                    var (st, body) = await cls.Me(token, CancellationToken.None).ConfigureAwait(false);
                    if (st == 200) { Cr = Core.CrInfo.Parse(body); CrLive = Core.CrLive.Parse(body); CrNote = Cr == null ? "no CAS Rating in CLS" : ""; }
                    else if (st == 401) { CrNote = "connection no longer valid"; Status = "CLS no longer knows this connection - click Connect to CLS again"; }
                    else CrNote = "CAS Rating not available (HTTP " + st + ")";
                }
                catch (Exception e) { Trace.WriteLine("[CAS] CAS Rating: " + e.Message); CrNote = "CLS not reachable"; _crAt = DateTime.UtcNow.AddMinutes(-9); }
                finally { Interlocked.Exchange(ref _crBusy, 0); }
            });
        }

        public static void OpenBrowser(string url)
        {
            if (string.IsNullOrEmpty(url)) return;
            try { Process.Start(new ProcessStartInfo(url) { UseShellExecute = true }); }
            catch (Exception e) { Trace.WriteLine("[CAS] open browser: " + e.Message); }
        }
    }
}
