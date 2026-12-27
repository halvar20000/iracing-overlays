using System;
using System.Collections.Generic;
using System.Linq;

namespace CASCommunity.Core
{
    /// <summary>
    /// The race engineer while driving. After a clean lap the places that cost most time get a tip; it is said
    /// on the way to that place ("Here brake 10 metres later"), finished before the braking point, and right
    /// after the place comes the result against the last time through it. The target is always a lap that was
    /// really driven (my best or a team mate's), never later on the brakes than that.
    /// Pure logic: Learn() after each clean lap, Tick() with every sample, Break() when a passage does not count.
    /// </summary>
    public class CornerTips
    {
        public const int Max = 3;                    // places at a time
        private const double Tell = 0.05;            // s, less is noise
        private const double Spare = 0.4;            // s of silence before the braking point
        private const double Early = 1.5;            // s: how much earlier than necessary a tip may start

        private class Tip
        {
            public SpeedPlan Ref;
            public BendReport B;
            public bool Good;                        // solved: praise once, then gone
            public double SpokenAt = double.NegativeInfinity;
            public double[] V, Ped;                  // the passage being driven, cells A..Z
            public int Last = -1;
        }

        private List<Tip> _tips = new List<Tip>();
        private double _t = double.NaN, _pct, _v, _ped, _busy;
        private string _low = "";                    // result / lap time: waits for a gap, for 4 s
        private double _lowUntil;

        /// <summary>Short text for the overlay while a place with a tip is coming up, else "".</summary>
        public string Text { get; private set; } = "";
        public int Count => _tips.Count(x => !x.Good);

        public void Clear() { _tips.Clear(); _low = ""; Break(); }

        /// <summary>In the pits, off track, caution: the passages being driven do not count.</summary>
        public void Break() { foreach (var x in _tips) x.Last = -1; _t = double.NaN; Text = ""; _busy = 0; _low = ""; }

        /// <summary>A clean lap is done. line = what to say about the whole lap.</summary>
        public void Learn(SpeedPlan reference, SpeedPlan lap, string line, double t)
        {
            _low = line ?? ""; _lowUntil = t + 4;
            if (lap.LapTime > reference.LapTime * LapEngineer.MaxOff) return;       // traffic, a mistake: the old tips stay
            var now = LapEngineer.Compare(reference, lap).Select(b => new Tip { Ref = reference, B = b }).ToList();
            var all = now.Where(x => x.B.Delta >= Tell).ToList();
            foreach (var o in _tips)
            {
                // a tip stays until that place is as fast as in ITS lap, also when a new best lap is the reference now
                var b = LapEngineer.Compare(o.Ref, lap).FirstOrDefault(x => Same(x, o.B));
                if (b == null) continue;
                var same = all.FirstOrDefault(x => Same(x.B, o.B));
                if (b.Delta < Tell) { if (same == null) all.Add(Keep(new Tip { Ref = o.Ref, B = b, Good = true }, o)); else Keep(same, o); }
                else if (same == null || b.Delta > same.B.Delta) { if (same != null) all.Remove(same); all.Add(Keep(new Tip { Ref = o.Ref, B = b }, o)); }
                else Keep(same, o);
            }
            _tips = all.Where(x => !x.Good).OrderByDescending(x => x.B.Delta).Take(Max).Concat(all.Where(x => x.Good)).ToList();
        }

        private static bool Same(BendReport a, BendReport b) { double d = Frac(a.Entry - b.Entry); return Math.Min(d, 1 - d) < 0.008; }

        /// <summary>The start/finish line may lie in the middle of a passage: go on with it.</summary>
        private static Tip Keep(Tip to, Tip from)
        {
            to.SpokenAt = from.SpokenAt;
            if (to.Good && from.Good && from.B.Why == "said") to.B.Why = "said";
            if (from.Last >= 0 && to.Ref.N == from.Ref.N && to.B.A == from.B.A && to.B.Z == from.B.Z) { to.V = from.V; to.Ped = from.Ped; to.Last = from.Last; }
            return to;
        }

        /// <summary>Every sample on track. Returns the words to speak now, "" = nothing.</summary>
        public string Tick(double pct, double v, double throttle, double brake, double t, bool de)
        {
            double ped = brake > 0.02 ? -brake : throttle;
            if (!double.IsNaN(_t) && (t <= _t || t - _t > 1 || Frac(pct - _pct) > 0.05)) { bool same = t == _t; if (same) return ""; Break(); }
            string say = "", text = "";
            double next = double.MaxValue;           // s left before a tip has to start
            foreach (var x in _tips.ToList())
            {
                if (x.SpokenAt > t) x.SpokenAt = double.NegativeInfinity;        // the clock was set back (new session)
                if (!double.IsNaN(_t)) { string r = Drive(x, pct, v, ped, de); if (r != "") { _low = r; _lowUntil = t + 4; } }
                double left = TimeTo(x, pct, v);
                bool spoken = t - x.SpokenAt < x.Ref.LapTime * 0.5;
                if (left < 7 && text == "") text = Short(x.B, x.Good, de);
                if (spoken || left > 30) continue;
                string words = Words(x.B, x.Good, Between(x, pct), de);
                double need = Seconds(words) + Spare;
                if (left < need) continue;           // too late for this lap
                if (left <= need + Early && t >= _busy && say == "") { say = words; x.SpokenAt = t; if (x.Good) x.B.Why = "said"; }
                else next = Math.Min(next, left - need);
            }
            _tips.RemoveAll(x => x.Good && x.B.Why == "said" && t - x.SpokenAt > 8);
            if (_low != "" && t > _lowUntil) _low = "";
            if (say == "" && _low != "" && t >= _busy && next > Seconds(_low) + 0.2) { say = _low; _low = ""; }
            if (say != "") _busy = t + Seconds(say) + 0.2;
            Text = text;
            _t = t; _pct = pct; _v = v; _ped = ped;
            return say;
        }

        /// <summary>How long the voice needs, roughly (Windows voice at rate 1).</summary>
        public static double Seconds(string s) => 0.5 + 0.07 * s.Length;

        /// <summary>Seconds from here to the braking point of the place (the earlier one of the two laps).</summary>
        private static double TimeTo(Tip x, double pct, double v)
        {
            int n = x.Ref.N, i = (int)(Frac(pct) * n), o = (((x.B.Brake - i) % n) + n) % n;
            if (o * x.Ref.Ds > 3000) return double.MaxValue;
            double s = 0; for (int j = 0; j < o; j++) s += x.Ref.Ds / x.Ref.V[(i + j) % n];
            // slower or faster than the reference right now
            return s * Math.Max(0.7, Math.Min(1.5, x.Ref.V[i] / Math.Max(5, v)));
        }

        /// <summary>Is there another bend before that place? Then "here" would mean the wrong one.</summary>
        private static bool Between(Tip x, double pct)
        {
            double to = Frac(x.B.Entry - pct);
            foreach (var b in x.Ref.Bends)
            {
                if (b.Num >= x.B.From && b.Num <= x.B.To) continue;
                if (Frac(b.Exit - pct) < to) return true;
            }
            return false;
        }

        /// <summary>Collects the passage; at its end the result in words.</summary>
        private string Drive(Tip x, double pct, double v, double ped, bool de)
        {
            int n = x.Ref.N, len = x.B.Z - x.B.A;
            int o = ((((int)(Frac(pct) * n) - x.B.A) % n) + n) % n, p = ((((int)(Frac(_pct) * n) - x.B.A) % n) + n) % n;
            if (x.Last < 0)
            {
                if (o > len || (p <= len && p <= o)) return "";      // outside, or joined in the middle
                x.V = new double[len + 1]; x.Ped = new double[len + 1]; x.Last = 0; x.V[0] = v; x.Ped[0] = ped;
            }
            int to = o > len ? len : o;
            if (to < x.Last) { x.Last = -1; return ""; }
            for (int j = x.Last + 1; j <= to; j++)
            {
                double w = (double)(j - x.Last) / Math.Max(1, (o > len ? Math.Max(o, to) : to) - x.Last);
                x.V[j] = Math.Max(1, _v + (v - _v) * w); x.Ped[j] = _ped + (ped - _ped) * w;
            }
            x.Last = to;
            if (o <= len) return "";
            x.Last = -1;
            return x.Good ? "" : Result(x, de);
        }

        private static string Result(Tip x, bool de)
        {
            var r = x.Ref; int n = r.N;
            var lap = new SpeedPlan { Length = r.Length, V = (double[])r.V.Clone(), Pedal = (double[])r.Pedal.Clone(), Curv = r.Curv };
            for (int j = x.B.A; j < x.B.Z; j++) { int c = ((j % n) + n) % n; lap.V[c] = x.V[j - x.B.A]; lap.Pedal[c] = x.Ped[j - x.B.A]; }
            lap.LapTime = r.LapTime * lap.V.Sum(q => 1 / q) / r.V.Sum(q => 1 / q);
            var b = LapEngineer.Compare(r, lap).FirstOrDefault(q => Same(q, x.B));
            if (b == null || b.Delta > x.B.Delta + 0.6) return "";      // held up or a mistake: he knows
            double won = x.B.Delta - b.Delta;
            string time = LapEngineer.T(Math.Abs(won), de);
            bool done = b.Delta < Tell;
            string s;
            if (done) s = de ? "Sehr gut, " + time + " gewonnen." : "Very good, " + time + " gained.";
            else if (won >= Tell) s = de ? "Besser, " + time + " gewonnen." : "Better, " + time + " gained.";
            else
            {
                string why = LapEngineer.Reason(b, de);
                s = why == "" ? (de ? "Noch nicht besser." : "Not better yet.") : (de ? "Noch " : "Still ") + why + ".";
            }
            if (b.Why == "" && !done) { b.Why = x.B.Why; b.Amount = x.B.Amount; }
            x.B = b; x.Good = done;
            return s;
        }

        /// <summary>Metres to say: never more than the lap that was really driven, at most 20 at a time.</summary>
        private static string Metres(BendReport b) => Math.Max(5, Math.Min(20, Math.Floor(b.Amount / 5) * 5)).ToString("0");

        private static string Words(BendReport b, bool good, bool between, bool de)
        {
            string h = between ? (de ? "Nächste Kurve " : "Next corner ") : (de ? "Hier " : "Here ");
            if (good) return h + (de ? "genau so wie letzte Runde." : "just like last lap.");
            switch (b.Why)
            {
                case "brake-early": return h + (de ? Metres(b) + " Meter später bremsen." : "brake " + Metres(b) + " metres later.");
                case "brake-late": return h + (de ? Metres(b) + " Meter früher bremsen." : "brake " + Metres(b) + " metres earlier.");
                case "slow-mid": return h + (de ? "mehr Tempo mitnehmen." : "carry more speed.");
                case "gas-late": return h + (de ? "früher ans Gas." : "earlier on the throttle.");
                default: return (between ? (de ? "In der nächsten Kurve " : "In the next corner ") : h) + (de ? "hast du " + LapEngineer.T(b.Delta, de) + " verloren." : "you lost " + LapEngineer.T(b.Delta, de) + ".");
            }
        }

        private static string Short(BendReport b, bool good, bool de)
        {
            if (good) return de ? "genau so" : "just like that";
            switch (b.Why)
            {
                case "brake-early": return Metres(b) + (de ? " m später bremsen" : " m later braking");
                case "brake-late": return Metres(b) + (de ? " m früher bremsen" : " m earlier braking");
                case "slow-mid": return de ? "mehr Tempo" : "more speed";
                case "gas-late": return de ? "früher ans Gas" : "earlier throttle";
                default: return "+" + b.Delta.ToString("0.0#", System.Globalization.CultureInfo.InvariantCulture) + " s";
            }
        }

        private static double Frac(double x) => x - Math.Floor(x);
    }
}
