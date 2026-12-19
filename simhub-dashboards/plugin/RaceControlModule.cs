using System;
using System.Diagnostics;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using CASCommunity.Core;
using GameReaderCommon;

namespace CASCommunity
{
    /// <summary>
    /// Race Control messages from iCASControl, via CLS (no tunnel to the steward's PC):
    /// iCAS -> POST CLS /api/race-control/message -> this module polls
    /// GET /api/overlay/race-control?subsession=&amp;car=&amp;cust= every few seconds.
    /// Also loads the PRO / AM roster (CLS standings) for the Rivals module.
    ///
    /// Properties (CAS.RC.*):
    ///   Show (bool, a line is on screen) / Text / Header / Kind / Color / Private / ForMe /
    ///   Age (s) / Seq (+1 per new line) / Count / Status ("OK", "no session", error) / Connected
    ///   Line1..5.Text / .Header / .Color / .Time ("19:42") / .ForMe   (newest first)
    /// </summary>
    public class RaceControlModule : IProModule
    {
        public string Name => "RaceControl";
        public const int Lines = 5;

        private readonly object _lock = new object();
        private readonly RcFeed _feed = new RcFeed();
        public readonly ProAmRoster Roster = new ProAmRoster();
        private readonly ClsClient _cls = new ClsClient();

        // written by the data thread, read by the worker
        private long _wantSub;
        private string _wantCar = "";
        private long _wantCust;

        private CancellationTokenSource _cts;
        private string _status = "waiting for iRacing";
        private bool _connected;
        private DateTime _lastOkUtc = DateTime.MinValue;
        private DateTime _rosterNextUtc = DateTime.MinValue;
        private string _rosterStatus = "not loaded";

        private CASPlugin _plugin;

        public void Init(CASPlugin p)
        {
            _plugin = p;
            p.AddProp("CAS.RC.Show", false);
            p.AddProp("CAS.RC.Text", "");
            p.AddProp("CAS.RC.Header", "");
            p.AddProp("CAS.RC.Kind", "");
            p.AddProp("CAS.RC.Color", "#00000000");
            p.AddProp("CAS.RC.Private", false);
            p.AddProp("CAS.RC.ForMe", false);
            p.AddProp("CAS.RC.Age", 0.0);
            p.AddProp("CAS.RC.Seq", 0);
            p.AddProp("CAS.RC.Count", 0);
            p.AddProp("CAS.RC.Status", _status);
            p.AddProp("CAS.RC.Connected", false);
            for (int n = 1; n <= Lines; n++)
            {
                string b = "CAS.RC.Line" + n + ".";
                p.AddProp(b + "Text", "");
                p.AddProp(b + "Header", "");
                p.AddProp(b + "Color", "#00000000");
                p.AddProp(b + "Time", "");
                p.AddProp(b + "ForMe", false);
            }
            _cts = new CancellationTokenSource();
            var ct = _cts.Token;
            Task.Run(() => Worker(ct));
        }

        public void Stop()
        {
            try { _cts?.Cancel(); } catch { }
        }

        public void Reset() { }

        public void Update(CASPlugin p, GameData data, IRacingRaw raw, int frame)
        {
            var f = p.Field;
            var me = f.Me;
            _wantSub = f.SubsessionId;
            _wantCar = me != null && !me.IsSpectator ? me.Number : "";
            _wantCust = me != null ? me.UserId : 0;

            if (frame % 6 != 0) return;   // 10 Hz is plenty for text
            var s = p.Settings;
            var now = DateTime.UtcNow;
            lock (_lock)
            {
                var cur = _feed.Current(now, s.RcShowSeconds, s.RcForMeSeconds);
                p.SetProp("CAS.RC.Show", cur != null);
                p.SetProp("CAS.RC.Text", cur?.Text ?? "");
                p.SetProp("CAS.RC.Header", RcFeed.Header(cur));
                p.SetProp("CAS.RC.Kind", cur?.Kind ?? "");
                p.SetProp("CAS.RC.Color", RcFeed.Color(cur));
                p.SetProp("CAS.RC.Private", cur?.Private ?? false);
                p.SetProp("CAS.RC.ForMe", cur?.ForMe ?? false);
                p.SetProp("CAS.RC.Age", cur == null ? 0.0 : Math.Round((now - cur.SentLocalUtc).TotalSeconds, 1));
                p.SetProp("CAS.RC.Seq", _feed.Seq);
                p.SetProp("CAS.RC.Count", _feed.Messages.Count);
                var latest = _feed.Latest(Lines);
                for (int n = 1; n <= Lines; n++)
                {
                    string b = "CAS.RC.Line" + n + ".";
                    var m = n <= latest.Count ? latest[n - 1] : null;
                    p.SetProp(b + "Text", m?.Text ?? "");
                    p.SetProp(b + "Header", RcFeed.Header(m));
                    p.SetProp(b + "Color", RcFeed.Color(m));
                    p.SetProp(b + "Time", m == null || m.SentLocalUtc.Year < 2000 ? (m == null ? "" : "--:--")
                                          : m.SentLocalUtc.ToLocalTime().ToString("HH:mm"));
                    p.SetProp(b + "ForMe", m?.ForMe ?? false);
                }
                p.SetProp("CAS.RC.Status", _status);
                p.SetProp("CAS.RC.Connected", _connected);
            }
        }

        /// <summary>One line for the settings page.</summary>
        public string StatusLine()
        {
            lock (_lock)
            {
                var ok = _lastOkUtc == DateTime.MinValue ? "never" : _lastOkUtc.ToLocalTime().ToString("HH:mm:ss");
                return "Race Control: " + _status + " · session " + (_feed.SubsessionId > 0 ? _feed.SubsessionId.ToString() : "-")
                       + " · car " + (_feed.MyCar == "" ? "-" : "#" + _feed.MyCar)
                       + " · " + _feed.Messages.Count + " line(s) · last answer " + ok
                       + "\nPRO / AM: " + _rosterStatus;
            }
        }

        public List<RcMessage> History(int n)
        {
            lock (_lock) return _feed.Latest(n);
        }

        // ---- background ------------------------------------------------------

        private async Task Worker(CancellationToken ct)
        {
            while (!ct.IsCancellationRequested)
            {
                var s = _plugin?.Settings;
                if (s != null) _cls.BaseUrl = s.ClsUrl;
                try
                {
                    if (DateTime.UtcNow >= _rosterNextUtc) await LoadRoster(ct).ConfigureAwait(false);
                }
                catch (Exception e)
                {
                    lock (_lock) _rosterStatus = "CLS not reachable (" + e.Message + ")";
                    _rosterNextUtc = DateTime.UtcNow.AddMinutes(1);
                }

                long sub = _wantSub;
                string car = _wantCar;
                long cust = _wantCust;
                if (s != null && !s.RcEnabled)
                {
                    lock (_lock) { _status = "off (settings)"; _connected = false; }
                }
                else if (sub <= 0)
                {
                    lock (_lock) { _status = "no hosted session"; _connected = false; }
                }
                else
                {
                    long after;
                    lock (_lock)
                    {
                        _feed.SetSession(sub, car);
                        after = _feed.LastId;
                    }
                    try
                    {
                        var body = await _cls.RaceControl(sub, car, cust, after, ct).ConfigureAwait(false);
                        lock (_lock)
                        {
                            // the session may have changed while we waited
                            if (_feed.SubsessionId == sub && _feed.MyCar == car)
                                _feed.Merge(body, DateTime.UtcNow);
                            _status = "OK";
                            _connected = true;
                            _lastOkUtc = DateTime.UtcNow;
                        }
                    }
                    catch (Exception e) when (!(e is OperationCanceledException && ct.IsCancellationRequested))
                    {
                        lock (_lock) { _status = "CLS not reachable (" + e.Message + ")"; _connected = false; }
                    }
                }

                double wait = s != null ? Math.Max(1.5, s.RcPollSeconds) : 3;
                try { await Task.Delay(TimeSpan.FromSeconds(wait), ct).ConfigureAwait(false); }
                catch { break; }
            }
        }

        private async Task LoadRoster(CancellationToken ct)
        {
            var leagues = await _cls.Leagues(ct).ConfigureAwait(false);
            var proAm = ProAmRoster.ProAmSeasons(leagues);
            var all = ProAmRoster.AllSeasons(leagues);
            var bodyOf = new Dictionary<string, string>();
            foreach (var ls in proAm.Concat(all))
            {
                if (bodyOf.ContainsKey(ls.Item2)) continue;
                try { bodyOf[ls.Item2] = await _cls.Standings(ls.Item1, ls.Item2, ct).ConfigureAwait(false); }
                catch (Exception e) when (!(e is OperationCanceledException)) { Trace.WriteLine("[CAS] standings " + ls.Item1 + ": " + e.Message); }
            }
            var bodies = proAm.Where(x => bodyOf.ContainsKey(x.Item2)).Select(x => bodyOf[x.Item2]).ToList();
            var champ = new List<ChampSeason>();
            foreach (var x in all)
                if (bodyOf.TryGetValue(x.Item2, out var b))
                    try { champ.Add(ChampSeason.Parse(b)); } catch { }
            lock (_lock)
            {
                _champ = champ;
                Roster.Load(bodies, DateTime.UtcNow);
                _rosterStatus = Roster.Count + " drivers (" + (Roster.Seasons == "" ? "no Pro/Am season" : Roster.Seasons)
                                + "), loaded " + DateTime.Now.ToString("HH:mm");
            }
            _rosterNextUtc = DateTime.UtcNow.AddMinutes(10);
        }

        private List<ChampSeason> _champ = new List<ChampSeason>();

        /// <summary>Every league's current championship (loaded every 10 min).</summary>
        public List<ChampSeason> ChampSeasons()
        {
            lock (_lock) return _champ;
        }

        /// <summary>Race Control lines about MY car (private / penalty / clear ...), oldest first.</summary>
        public List<RcMessage> ForMe()
        {
            lock (_lock) return _feed.Messages.Where(m => m.ForMe).ToList();
        }

        public bool RosterFieldActive(ICollection<long> ids)
        {
            lock (_lock) return Roster.FieldActive(ids);
        }

        public string RosterLookup(long id, bool active)
        {
            lock (_lock) return Roster.Lookup(id, active);
        }
    }
}
