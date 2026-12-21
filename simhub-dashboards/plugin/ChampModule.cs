using System;
using System.Collections.Generic;
using System.Linq;
using CASCommunity.Core;
using GameReaderCommon;

namespace CASCommunity
{
    /// <summary>
    /// My CAS championship and my CAS Rating "if the race ended now".
    ///
    /// Championship (no login needed): the league is found from the field (CLS rosters, same
    /// rule as the stream overlays); points before the round from CLS + earlier races of this
    /// hosted session (iRacing's results, e.g. race 1 during race 2) + the live race.
    ///   CAS.Champ.Show / .League / .Group ("PRO" / "AM" / class / "") / .Pos / .ProjPos / .Move
    ///   / .Points / .ProjPoints / .RoundPoints / .Text / .Line2 / .MoveColor
    /// CAS Rating (only when connected to CLS - the plugin page):
    ///   CAS.CR.Show / .Now / .Est / .Change / .Text / .IncText / .Color / .Position / .FieldSize
    /// </summary>
    public class ChampModule : IProModule
    {
        public string Name => "Champ";

        private ChampSeason _season;
        private long _seasonFor;           // subsession the detection belongs to
        private DateTime _detectAt = DateTime.MinValue;
        private string _lapKey = "";
        private int _myLaps, _lastLapDone = -1;

        public void Init(CASPlugin p)
        {
            p.AddProp("CAS.Champ.Show", false);
            p.AddProp("CAS.Champ.League", "");
            p.AddProp("CAS.Champ.Group", "");
            p.AddProp("CAS.Champ.Pos", 0);
            p.AddProp("CAS.Champ.ProjPos", 0);
            p.AddProp("CAS.Champ.Move", 0);
            p.AddProp("CAS.Champ.Points", 0.0);
            p.AddProp("CAS.Champ.ProjPoints", 0.0);
            p.AddProp("CAS.Champ.RoundPoints", 0.0);
            p.AddProp("CAS.Champ.Text", "");
            p.AddProp("CAS.Champ.Line2", "");
            p.AddProp("CAS.Champ.MoveColor", "#FFFFFFFF");
            p.AddProp("CAS.CR.Show", false);
            p.AddProp("CAS.CR.Now", "");
            p.AddProp("CAS.CR.Est", "");
            p.AddProp("CAS.CR.Change", 0.0);
            p.AddProp("CAS.CR.Text", "");
            p.AddProp("CAS.CR.IncText", "");
            p.AddProp("CAS.CR.Color", "#FFFFFFFF");
            p.AddProp("CAS.CR.Position", 0);
            p.AddProp("CAS.CR.FieldSize", 0);
        }

        public void Reset() { _season = null; _seasonFor = 0; _lapKey = ""; }

        public void Update(CASPlugin p, GameData data, IRacingRaw raw, int frame)
        {
            if (frame % 30 != 0) return;   // 2 Hz
            p.Link?.RefreshCr();           // CAS Rating inputs, at most every 10 min
            var f = p.Field;
            var me = f.Me;
            var now = DateTime.UtcNow;
            if (me == null || me.IsSpectator) { Hide(p); return; }

            // ---- which league is this? (re-checked every 30 s - the field fills up) ----
            if (_seasonFor != f.SubsessionId || now >= _detectAt)
            {
                var ids = f.Racers.Select(c => c.UserId).ToList();
                _season = ChampSeason.Detect(p.RaceControl.ChampSeasons(), ids);
                _seasonFor = f.SubsessionId;
                _detectAt = now.AddSeconds(30);
            }
            var s = _season;
            long myId = me.UserId;

            // ---- the races of this round: earlier races of this hosted session + this one ----
            var sessions = raw.Sessions().ToList();
            object cur = sessions.FirstOrDefault(x => FieldInfo.ParseLong(FieldInfo.Str(raw.Get(x, "SessionNum")), -1) == f.SessionNum);
            bool isRace = IsRace(raw, cur);
            int state = raw.TelInt("SessionState", 0);
            var races = new List<RaceOrder>();
            foreach (var x in sessions)
            {
                long num = FieldInfo.ParseLong(FieldInfo.Str(raw.Get(x, "SessionNum")), -1);
                if (num < 0 || num >= f.SessionNum || !IsRace(raw, x)) continue;
                var o = FromResults(raw, x, f, myId);
                if (o.Cars.Count > 0) races.Add(o);
            }
            RaceOrder live = null;
            if (isRace && state >= 4)
            {
                if (state >= 5) live = FromResults(raw, cur, f, myId);
                if (live == null || live.Cars.Count == 0) live = LiveOrder(raw, f, myId);
                races.Add(live);
            }

            // ---- championship ----
            // a season without a points table (special events) has no championship to show
            // no CAS league field (test / open session) = no championship, the CR still shows
            var res = s != null && s.Table.Count > 0 ? ChampProjection.Project(s, myId, races) : null;
            if (res == null)
            {
                SetChampHidden(p);
            }
            else
            {
                bool counting = races.Count > 0;
                string grp = string.IsNullOrEmpty(res.Group) ? "" : res.Group + "  ";
                string text = counting
                    ? "CHAMP " + grp + "P" + res.Pos + " → P" + res.ProjPos + "  ·  +" + Pts(res.RoundPoints) + " PTS"
                    : "CHAMP " + grp + "P" + res.Pos + "  ·  " + Pts(res.Points) + " PTS";
                var l2 = new List<string>();
                if (res.AheadGap > 0 || res.AheadName != "")
                    l2.Add(Pts(res.AheadGap) + " PTS TO P" + (res.ProjPos - 1) + " " + ChampProjection.Short(res.AheadName));
                else l2.Add("LEADING");
                if (res.BehindName != "")
                    l2.Add("P" + (res.ProjPos + 1) + " IS " + Pts(res.BehindGap) + " BEHIND");
                int move = res.Pos - res.ProjPos;
                p.SetProp("CAS.Champ.Show", true);
                p.SetProp("CAS.Champ.League", s.LeagueName);
                p.SetProp("CAS.Champ.Group", res.Group);
                p.SetProp("CAS.Champ.Pos", res.Pos);
                p.SetProp("CAS.Champ.ProjPos", res.ProjPos);
                p.SetProp("CAS.Champ.Move", move);
                p.SetProp("CAS.Champ.Points", res.Points);
                p.SetProp("CAS.Champ.ProjPoints", res.ProjPoints);
                p.SetProp("CAS.Champ.RoundPoints", res.RoundPoints);
                p.SetProp("CAS.Champ.Text", text);
                p.SetProp("CAS.Champ.Line2", string.Join("  ·  ", l2));
                p.SetProp("CAS.Champ.MoveColor", move > 0 ? "#FF43A047" : move < 0 ? "#FFE53935" : "#FFFFFFFF");
            }

            // ---- CAS Rating if the race ended now (connected drivers only) ----
            var cr = p.Link?.CrLive;
            if (cr == null) { SetCrHidden(p); return; }
            string nowTxt = Math.Round(cr.Rating, 1).ToString("0.0", System.Globalization.CultureInfo.InvariantCulture);
            // the estimate needs a CAS league race (CLS rates only those); else just the CR now
            if (s == null || !isRace || live == null)
            {
                p.SetProp("CAS.CR.Show", true);
                p.SetProp("CAS.CR.Now", nowTxt);
                p.SetProp("CAS.CR.Est", nowTxt);
                p.SetProp("CAS.CR.Change", 0.0);
                p.SetProp("CAS.CR.Text", "CR " + nowTxt);
                p.SetProp("CAS.CR.IncText", "");
                p.SetProp("CAS.CR.Color", "#FFFFFFFF");
                return;
            }
            var group = CrGroup(s, f, myId, live);
            int pos = group.IndexOf(myId) + 1;
            if (pos <= 0) { SetCrHidden(p); return; }
            int inc = Math.Max(0, raw.TelInt("PlayerCarMyIncidentCount", 0));
            int laps = MyLaps(raw, f);
            var e = cr.Estimate(pos, group.Count, inc, laps, now);
            string est = Math.Round(e.rating, 1).ToString("0.0", System.Globalization.CultureInfo.InvariantCulture);
            p.SetProp("CAS.CR.Show", true);
            p.SetProp("CAS.CR.Now", nowTxt);
            p.SetProp("CAS.CR.Est", est);
            p.SetProp("CAS.CR.Change", Math.Round(e.change, 2));
            p.SetProp("CAS.CR.Text", "CR " + nowTxt + " → " + est + " (" + Signed(e.change) + ")");
            p.SetProp("CAS.CR.IncText", laps > 0 ? "NEXT INCIDENT " + Signed(e.incCost) + " CR" : "");
            p.SetProp("CAS.CR.Color", e.change > 0.05 ? "#FF43A047" : e.change < -0.05 ? "#FFE53935" : "#FFFFFFFF");
            p.SetProp("CAS.CR.Position", pos);
            p.SetProp("CAS.CR.FieldSize", group.Count);
        }

        private static bool IsRace(IRacingRaw raw, object session)
        {
            if (session == null) return false;
            string t = FieldInfo.Str(raw.Get(session, "SessionType"));
            return t.IndexOf("race", StringComparison.OrdinalIgnoreCase) >= 0;
        }

        private static long IdOf(FieldInfo f, int carIdx, long myId)
        {
            if (carIdx == f.PlayerIdx) return myId;
            return f.Cars.TryGetValue(carIdx, out var c) && !c.IsPace && !c.IsSpectator ? c.UserId : 0;
        }

        /// <summary>A session's classification (iRacing ResultsPositions, by Position).</summary>
        private static RaceOrder FromResults(IRacingRaw raw, object session, FieldInfo f, long myId)
        {
            var o = new RaceOrder();
            if (session == null) return o;
            var rows = raw.Results(session)
                .Select(r => new
                {
                    pos = FieldInfo.ParseLong(FieldInfo.Str(raw.Get(r, "Position")), 999),
                    idx = (int)FieldInfo.ParseLong(FieldInfo.Str(raw.Get(r, "CarIdx")), -1),
                    laps = (int)FieldInfo.ParseLong(FieldInfo.Str(raw.Get(r, "LapsComplete")), 0),
                })
                .Where(r => r.idx >= 0 && r.pos > 0)
                .OrderBy(r => r.pos);
            foreach (var r in rows)
            {
                long id = IdOf(f, r.idx, myId);
                if (id > 0) o.Add(id, Math.Max(0, r.laps));
            }
            return o;
        }

        /// <summary>The running order now: cars in the world by laps + lap distance.</summary>
        private static RaceOrder LiveOrder(IRacingRaw raw, FieldInfo f, long myId)
        {
            var lap = raw.TelIntArray("CarIdxLap");
            var pct = raw.TelFloatArray("CarIdxLapDistPct");
            var done = raw.TelIntArray("CarIdxLapCompleted");
            var surf = raw.TelIntArray("CarIdxTrackSurface");
            var cars = new List<(long id, int laps, bool inWorld, double prog)>();
            foreach (var c in f.Racers)
            {
                int i = c.CarIdx;
                long id = IdOf(f, i, myId);
                if (id <= 0) continue;
                bool inWorld = i < surf.Length && surf[i] != -1;
                double prog = (i < lap.Length ? lap[i] : 0) + (i < pct.Length ? Math.Max(0, pct[i]) : 0);
                int l = i < done.Length ? Math.Max(0, done[i]) : 0;
                cars.Add((id, l, inWorld, prog));
            }
            var o = new RaceOrder();
            foreach (var c in cars.OrderByDescending(c => c.inWorld).ThenByDescending(c => c.prog))
                o.Add(c.id, c.laps);
            return o;
        }

        /// <summary>The field I am ranked in for the CAS Rating (as CLS ranks results):
        /// my PRO / AM class (Pro/Am season), my car class (multiclass), else everybody -
        /// championship drivers only, in running order.</summary>
        private static List<long> CrGroup(ChampSeason s, FieldInfo f, long myId, RaceOrder live)
        {
            s.ById.TryGetValue(myId, out var mine);
            int myClass = f.Me?.ClassId ?? 0;
            var classOf = f.Cars.Values.Where(c => c.UserId > 0).GroupBy(c => c.UserId).ToDictionary(g => g.Key, g => g.First().ClassId);
            var res = new List<long>();
            foreach (var (id, _) in live.Cars)
            {
                if (id != myId && !s.ById.ContainsKey(id)) continue;
                if (s.ProAm && mine != null && !string.IsNullOrEmpty(mine.Group))
                {
                    if (id != myId && (!s.ById.TryGetValue(id, out var r) || r.Group != mine.Group)) continue;
                }
                else if (s.Multiclass && !s.ProAm)
                {
                    int cls = id == myId ? myClass : (classOf.TryGetValue(id, out int k) ? k : -1);
                    if (cls != myClass) continue;
                }
                if (!res.Contains(id)) res.Add(id);
            }
            return res;
        }

        /// <summary>Laps I drove myself: the car's laps (solo), or the laps completed while I
        /// was in the car (team events).</summary>
        private int MyLaps(IRacingRaw raw, FieldInfo f)
        {
            var done = raw.TelIntArray("CarIdxLapCompleted");
            int me = f.PlayerIdx;
            int carLaps = me >= 0 && me < done.Length ? Math.Max(0, done[me]) : 0;
            if (!f.TeamRacing) return carLaps;
            string key = f.SubsessionId + ":" + f.SessionNum;
            if (key != _lapKey) { _lapKey = key; _myLaps = 0; _lastLapDone = carLaps; }
            if (carLaps > _lastLapDone && raw.TelBool("IsOnTrack")) _myLaps += carLaps - _lastLapDone;
            _lastLapDone = carLaps;
            return _myLaps;
        }

        private static string Pts(double v) => Math.Round(v).ToString("0", System.Globalization.CultureInfo.InvariantCulture);
        private static string Signed(double v)
            => (v >= 0 ? "+" : "−") + Math.Abs(Math.Round(v, 1)).ToString("0.0", System.Globalization.CultureInfo.InvariantCulture);

        private void Hide(CASPlugin p) { SetChampHidden(p); SetCrHidden(p); }

        private static void SetChampHidden(CASPlugin p)
        {
            p.SetProp("CAS.Champ.Show", false);
            p.SetProp("CAS.Champ.Text", "");
            p.SetProp("CAS.Champ.Line2", "");
        }

        private static void SetCrHidden(CASPlugin p)
        {
            p.SetProp("CAS.CR.Show", false);
            p.SetProp("CAS.CR.Text", "");
            p.SetProp("CAS.CR.IncText", "");
        }
    }
}
