using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using CASCommunity.Core;
using GameReaderCommon;
using Newtonsoft.Json;

namespace CASCommunity
{
    /// <summary>
    /// After each of MY pit stops: the tread readings iRacing shows only me go to CLS
    /// (POST /api/race-log/live, same as the Race Logger) for the stream overlay
    /// 5005/pittires. Only when the plugin is connected to CLS (ClsLink) and only for
    /// the iRacing id it was connected for, only in hosted sessions.
    ///
    ///   CAS.Link.Connected (bool), CAS.Link.Name, CAS.Pit.Sent (count), CAS.Pit.Status
    /// </summary>
    public class PitDataModule : IProModule
    {
        public string Name => "PitData";
        private readonly PitTireTracker _tracker = new PitTireTracker();
        private volatile int _sent;
        private volatile string _text = "";
        public string LastStatus { get; private set; } = "no stop yet";

        public void Init(CASPlugin p)
        {
            p.AddProp("CAS.Link.Connected", false);
            p.AddProp("CAS.Link.Name", "");
            p.AddProp("CAS.Pit.Sent", 0);
            p.AddProp("CAS.Pit.Status", "");
        }

        public void Reset() { _tracker.Reset(); }

        public void Update(CASPlugin p, GameData data, IRacingRaw raw, int frame)
        {
            if (frame % 3 != 0) return;      // ~20 Hz is plenty for the pit box
            var s = p.Settings;
            p.SetProp("CAS.Link.Connected", p.Link.Linked);
            p.SetProp("CAS.Link.Name", s.LinkedName ?? "");
            p.SetProp("CAS.Pit.Status", _text);
            p.SetProp("CAS.Pit.Sent", _sent);

            int me = p.Field.PlayerIdx;
            if (me < 0) return;
            bool[] pitArr = raw.TelBoolArray("CarIdxOnPitRoad");
            bool onPit = me < pitArr.Length ? pitArr[me] : raw.TelBool("OnPitRoad");
            int[] laps = raw.TelIntArray("CarIdxLap");
            int lap = me < laps.Length ? laps[me] : raw.TelInt("Lap");

            var wear = new Dictionary<string, double[]>();
            string[] pre = { "LF", "RF", "LR", "RR" };
            for (int i = 0; i < 4; i++)
            {
                float l = raw.TelFloat(pre[i] + "wearL", -1f), m = raw.TelFloat(pre[i] + "wearM", -1f), r = raw.TelFloat(pre[i] + "wearR", -1f);
                if (l < 0 || m < 0 || r < 0) continue;
                wear[PitTireTracker.Corners[i]] = new[] { PitTireTracker.Pct(l), PitTireTracker.Pct(m), PitTireTracker.Pct(r) };
            }
            float fuel = raw.TelFloat("PitSvFuel", -1f);
            var ev = _tracker.Feed(onPit, wear, raw.TelInt("PitSvFlags", 0), fuel >= 0 ? (double?)fuel : null,
                                   raw.TelDouble("SessionTime", 0), lap, p.Field.Me?.Number ?? "");
            if (ev == null) return;

            var myId = p.Field.Me?.UserId ?? 0;
            if (!s.SendPitData) { Status(p, "stop " + _tracker.StopCount + ": not sent (off in settings)"); return; }
            if (!p.Link.Linked) { Status(p, "stop " + _tracker.StopCount + ": not sent (not connected to CLS)"); return; }
            if (myId != s.LinkedIracingId) { Status(p, "stop " + _tracker.StopCount + ": not sent (this is not " + s.LinkedName + "'s iRacing account)"); return; }
            if (p.Field.SubsessionId <= 0) { Status(p, "stop " + _tracker.StopCount + ": not sent (no hosted session)"); return; }

            long.TryParse(raw.WeekendString("SessionID"), out long sessionId);
            var payload = PitTireTracker.Payload(ev, p.Field.SubsessionId, sessionId, p.Field.SessionNum, "",
                                                 raw.WeekendString("TrackDisplayName"), myId, me);
            string json = payload.ToString(Formatting.None);
            string token = s.ClsToken;
            int stop = _tracker.StopCount;
            var cls = new ClsClient { BaseUrl = s.ClsUrl };
            Status(p, "stop " + stop + ": sending ...");
            Task.Run(async () =>
            {
                for (int attempt = 1; attempt <= 2; attempt++)
                {
                    try
                    {
                        using (var cts = new CancellationTokenSource(TimeSpan.FromSeconds(10)))
                        {
                            var (st, body) = await cls.SendPit(json, token, cts.Token).ConfigureAwait(false);
                            if (st == 200) { _sent++; Status(p, "stop " + stop + ": sent to CLS"); return; }
                            if (st == 401) { Status(p, "stop " + stop + ": CLS refused the key - connect again"); return; }
                            if (st >= 400 && st < 500) { Status(p, "stop " + stop + ": CLS refused (" + st + ")"); return; }
                        }
                    }
                    catch (Exception e) { Status(p, "stop " + stop + ": CLS not reachable (" + e.Message + ")"); }
                    await Task.Delay(3000).ConfigureAwait(false);
                }
            });
        }

        private void Status(CASPlugin p, string text)
        {
            // may run on a worker thread: only fields here, Update() publishes them
            _text = text;
            LastStatus = DateTime.Now.ToString("HH:mm:ss") + "  " + text;
        }
    }
}
