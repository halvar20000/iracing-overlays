using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace CASCommunity.Core
{
    /// <summary>
    /// Formation lap + rolling start in four zones (league rulebook, one class). The same rules as iCASControl's
    /// racecontrol/backend/formation.py - change both. The zones count back in metres to the start/finish line,
    /// every car by its OWN distance (0.12.0); zone 1 is one moment for all. Speed and place count in zones 2 + 1 only,
    /// closing up a gap and following cars that are too fast is allowed:
    ///   4 free, single file (left out when shorter than FreeM)   3 form double file from Zone3M
    ///   2 hold place and speed from Zone2M                       1 the pace car is off the track, until the green
    /// Places: rows of the standing grid. Who is passed by two others (or stands and is passed) has lost his place:
    /// it stays empty, he may take it back until zone 1 begins, then he belongs to the end of the field.
    /// </summary>
    public class StartZones
    {
        public const double Zone3M = 1500, Zone2M = 750, FreeM = 800;
        public const double TolKmh = 10, StartTolKmh = 10;
        private const double GridAtLineM = 500, GroupM = 100, LevelM = 5, GoneS = 0.5, SlowS = 1, Slow = 0.25;
        private const double RefS = 8, RefLeaveS = 15, LowS = 20, CloseS = 2, CloseUpM = 25, CloseUpS = 2, LagMaxS = 60, HeldUpM = 40, OvertakeS = 1;
        private const int LastRow = 10000;

        public int Zone { get; private set; }               // the leader's zone, 0 = no formation lap
        public double ToGo { get; private set; }            // the leader's metres to the line
        public bool NoFree { get; private set; }
        public bool GridOk { get; private set; }
        public double? PaceMax { get; private set; }        // km/h that count now (zone 1: the speed it left with)
        public double? PaceMin { get; private set; }

        private bool _lastLap;
        private readonly Dictionary<int, double> _gapT = new Dictionary<int, double>(), _v = new Dictionary<int, double>();
        private bool _started, _otgSeen, _paceSeen, _onTrack;
        private double _t;
        private double? _gone, _ref, _low;
        private readonly PathSpeed _pace = new PathSpeed();
        private readonly Dictionary<int, PathSpeed> _speeds = new Dictionary<int, PathSpeed>();
        private readonly List<KeyValuePair<double, double>> _paceLog = new List<KeyValuePair<double, double>>();
        private readonly Dictionary<int, int> _rows = new Dictionary<int, int>();
        private readonly Dictionary<int, double> _m = new Dictionary<int, double>(), _pct = new Dictionary<int, double>(), _slow = new Dictionary<int, double>();
        private readonly HashSet<int> _lost = new HashSet<int>();
        private readonly HashSet<long> _exempt = new HashSet<long>();
        private readonly Dictionary<long, double> _since = new Dictionary<long, double>();
        private Dictionary<int, double> _cars = new Dictionary<int, double>();

        public void Reset()
        {
            Zone = 0; ToGo = 0; NoFree = GridOk = _started = _otgSeen = _paceSeen = _onTrack = false;
            PaceMax = PaceMin = _gone = _ref = _low = null;
            _pace.Clear(); _speeds.Clear(); _paceLog.Clear(); _rows.Clear(); _m.Clear(); _pct.Clear(); _slow.Clear();
            _gapT.Clear(); _v.Clear(); _lost.Clear(); _exempt.Clear(); _since.Clear(); _cars = new Dictionary<int, double>();
        }

        /// <param name="parade">SessionState is "parade laps" in a race session</param>
        /// <param name="cars">car -> lap pct, racing cars on the track only (no pits)</param>
        /// <param name="pace">lap pct of the pace car, null = not on the track</param>
        public void Update(bool parade, double t, double length, Dictionary<int, double> cars, double? pace, bool oneToGreen)
        {
            if (!parade) { if (_started) Reset(); return; }
            if (length <= 0 || cars.Count == 0) return;
            if (_started && t <= _t) return;
            bool begins = !_started;
            if (begins) { Reset(); _started = true; Zone = 4; Capture(cars, length); }
            _t = t;
            _cars = cars;
            Move(cars, length);

            _onTrack = pace.HasValue;
            if (_onTrack)
            {
                double? v = _pace.Add(t, pace.Value, length);
                if (v.HasValue) _paceLog.Add(new KeyValuePair<double, double>(t, v.Value));
                _paceLog.RemoveAll(x => t - x.Key > LowS + LagMaxS);
                _paceSeen = true; _gone = null;
            }
            else if (_gone == null) _gone = t;
            bool isIn = _paceSeen && !_onTrack && t - _gone.Value >= GoneS;

            if (oneToGreen) _otgSeen = true;
            bool lastLap = oneToGreen || !_otgSeen;
            _lastLap = lastLap;
            Distance(length, lastLap, begins);
            if (begins) NoFree = ToGo - Zone3M < FreeM;
            int want = !lastLap ? 4 : ToGo <= Zone2M ? 2 : NoFree || ToGo <= Zone3M ? 3 : 4;
            if (Zone != 1 && want < Zone) Zone = want;
            if ((Zone == 3 || Zone == 2) && isIn)
            {
                Zone = 1;
                var s = _paceLog.Where(x => t - x.Key <= RefLeaveS).Select(x => x.Value).OrderBy(x => x).ToList();
                _ref = s.Count > 0 ? s[(int)(0.9 * (s.Count - 1))] : (double?)null;
                _low = Slowest(t);
            }
            var last = _paceLog.Where(x => t - x.Key <= RefS).Select(x => x.Value).ToList();
            PaceMax = Zone == 1 ? _ref : last.Count > 0 ? last.Max() : (double?)null;
            PaceMin = Zone == 1 ? _low : Slowest(t);      // the end of the field is up to 20 s behind

            foreach (int i in cars.Keys)
                if (Gap(i) > CloseUpM) _gapT[i] = t;
            Lost(cars, t, length);
        }

        // ---- one car ----

        /// <summary>This car's metres to the start line.</summary>
        public double ToGoOf(int me) => _cars.ContainsKey(me) && _m.ContainsKey(me) ? ToGo + Ahead(Front(), me) : ToGo;

        /// <summary>This car's own zone; 1 = checked and the pace car is in.</summary>
        public int ZoneOf(int me)
        {
            if (Zone == 0 || !_lastLap) return Zone;
            double m = ToGoOf(me);
            return m <= Zone2M ? (Zone == 1 ? 1 : 2) : NoFree || m <= Zone3M ? 3 : 4;
        }

        /// <summary>Metres to the next car ahead, 0 = nobody.</summary>
        private double Gap(int me) => _cars.Keys.Where(x => !_lost.Contains(x)).Select(x => Ahead(x, me)).Where(d => d > LevelM).DefaultIfEmpty(0).Min();

        /// <summary>He was here that much later than the leader (and the pace car).</summary>
        private double Lag(int me) => PaceMax > 0 && _cars.ContainsKey(me) ? Math.Min(LagMaxS, Math.Max(0, Ahead(Front(), me)) / (PaceMax.Value / 3.6)) : 0;

        /// <summary>There is a gap to close, or he had one a moment ago.</summary>
        public bool ClosingUp(int me) => _gapT.TryGetValue(me, out double g) && _t - g <= CloseUpS;

        /// <summary>A car just ahead is too fast itself.</summary>
        public bool Follows(int me) => LimitOf(me) is double most && _cars.ContainsKey(me)
            && _cars.Keys.Any(x => x != me && _v.TryGetValue(x, out double v) && v > most && Ahead(x, me) > LevelM && Ahead(x, me) <= HeldUpM);

        private bool HeldUp(int me) => LeastOf(me) is double least && _cars.ContainsKey(me)
            && _cars.Keys.Any(x => x != me && _v.TryGetValue(x, out double v) && v < least && Ahead(x, me) > LevelM && Ahead(x, me) <= HeldUpM);


        private double? Slowest(double t)
        {
            var v = _paceLog.Where(x => t - x.Key <= LowS).Select(x => x.Value).ToList();
            return v.Count > 0 ? v.Min() : (double?)null;
        }

        // ---- the zones ----

        private void Distance(double length, bool lastLap, bool begins)
        {
            double rem = Mod(1 - _pct[Front()]) * length;
            if (begins) ToGo = rem + (rem < GridAtLineM ? length : 0);
            else ToGo = rem + Math.Round((ToGo - rem) / length) * length;
            if (Zone != 1 && _onTrack && ToGo < (lastLap ? -300 : 0)) { ToGo += length; Zone = 4; NoFree = false; }   // one more pace lap
        }

        /// <summary>The next zone (0 = the green) and the metres until it begins; -1 = it is not a matter of metres.</summary>
        public void Next(int me, out int zone, out double metres)
        {
            int z = ZoneOf(me);
            double m = ToGoOf(me);
            zone = z == 4 ? 3 : z == 3 ? (Zone == 1 ? 1 : 2) : z == 2 ? 1 : 0;
            metres = z == 4 ? m - Zone3M : z == 3 ? m - Zone2M : z >= 1 ? Math.Max(0, m) : -1;
        }

        // ---- places ----

        private void Capture(Dictionary<int, double> cars, double length)
        {
            var s = cars.Select(c => new KeyValuePair<double, int>(Mod(c.Value), c.Key)).OrderBy(c => c.Key).ThenBy(c => c.Value).ToList();
            int n = s.Count;
            // the grid = the biggest group without a hole; its front car has the hole ahead of it
            var ends = Enumerable.Range(0, n).Where(k => Mod(s[(k + 1) % n].Key - s[k].Key) * length > GroupM).ToList();
            if (ends.Count == 0) ends.Add(n - 1);
            int front = 0, size = 0;
            for (int j = 0; j < ends.Count; j++)
            {
                int z = ((ends[j] - ends[(j + ends.Count - 1) % ends.Count] - 1) % n + n) % n + 1;
                if (z > size) { size = z; front = ends[j]; }
            }
            var line = s.Select(c => new KeyValuePair<double, int>(Mod(s[front].Key - c.Key) * length, c.Value)).OrderBy(c => c.Key).ThenBy(c => c.Value).ToList();
            foreach (var c in line) { _m[c.Value] = -c.Key; _pct[c.Value] = cars[c.Value]; _rows[c.Value] = LastRow; }
            var grid = line.Take(size).ToList();
            var steps = grid.Skip(1).Select((c, k) => c.Key - grid[k].Key).ToList();
            var rows = steps.Where(d => d > 4 && d < 30).OrderBy(d => d).ToList();
            double pitch = rows.Count > 0 ? rows[rows.Count / 2] : 9;
            foreach (var c in grid) _rows[c.Value] = (int)Math.Round(c.Key / pitch);
            int fits = steps.Count(d => Math.Abs(d - Math.Round(d / pitch) * pitch) < 1.5);
            GridOk = grid.Count >= 2 && fits >= 0.8 * steps.Count && grid.GroupBy(c => _rows[c.Value]).Count(g => g.Count() > 2) <= 1;
        }

        private void Move(Dictionary<int, double> cars, double length)
        {
            int top = _m.OrderByDescending(x => x.Value).First().Key;
            foreach (var c in cars)
            {
                if (_m.ContainsKey(c.Key)) _m[c.Key] += (Mod(c.Value - _pct[c.Key] + 0.5) - 0.5) * length;
                else { _m[c.Key] = _m[top] - Mod(_pct[top] - c.Value) * length; _rows[c.Key] = LastRow; }
                _pct[c.Key] = c.Value;
            }
        }

        private double Ahead(int a, int b) => _m[a] - _m[b];

        private int Front()
        {
            var c = _cars.Keys.Where(i => !_lost.Contains(i)).ToList();
            if (c.Count == 0) c = _cars.Keys.ToList();
            int top = c.Min(i => _rows[i]);
            return c.Where(i => _rows[i] == top).OrderByDescending(i => _m[i]).First();
        }

        private void Lost(Dictionary<int, double> cars, double t, double length)
        {
            foreach (int i in _rows.Keys.ToList())
            {
                bool lost; int passed = 0;
                if (!cars.ContainsKey(i)) { lost = true; _v.Remove(i); }
                else
                {
                    passed = cars.Keys.Count(x => _rows[x] > _rows[i] && Ahead(x, i) > LevelM);
                    if (!_speeds.TryGetValue(i, out var sp)) _speeds[i] = sp = new PathSpeed();
                    double? v = sp.Add(t, cars[i], length);
                    if (v.HasValue) _v[i] = v.Value; else _v.Remove(i);
                    bool slow = Zone <= 2 && PaceMax.HasValue && v.HasValue && v.Value < Slow * PaceMax.Value;
                    if (slow) { if (!_slow.ContainsKey(i)) _slow[i] = t; }
                    else if (v.HasValue) _slow.Remove(i);
                    lost = passed >= 2 || (slow && t - _slow[i] >= SlowS && passed > 0);
                }
                if (lost) _lost.Add(i);
                else if (passed == 0 && Zone != 1) _lost.Remove(i);
            }
            if (Zone != 1) return;
            foreach (int i in _lost.Where(i => _rows[i] < LastRow).ToList())
            {
                _rows[i] = LastRow;
                if (cars.ContainsKey(i))
                    foreach (int x in cars.Keys) if (x != i && Ahead(i, x) > -LevelM) _exempt.Add(Pair(i, x));
            }
        }

        private static long Pair(int a, int b) => a * 100000L + b;

        /// <summary>My place: Row 1 .. (0 = the end of the field / unknown); State 0 = nothing to say, 1 = fine,
        /// 2 = wrong (Other = the car concerned), 3 = lost.</summary>
        public Place PlaceOf(int me)
        {
            var p = new Place { Me = me };
            if (!GridOk || !_cars.ContainsKey(me) || !_rows.ContainsKey(me)) return p;
            int row = _rows[me];
            p.Row = row >= LastRow ? 0 : row + 1;
            if (p.Row > 0)
                p.Before = _cars.Keys.Where(i => !_lost.Contains(i) && _rows[i] == row - 1).OrderBy(i => i).ToList();
            if (_lost.Contains(me)) { p.State = 3; p.Kind = "lost"; }
            string kind = ""; int other = -1; double best = double.MinValue;      // the last car I have to fall back behind
            foreach (int b in _cars.Keys)
            {
                if (_rows[b] >= row || _lost.Contains(b) || _exempt.Contains(Pair(me, b))) continue;
                double d = Ahead(me, b);
                string k = d > LevelM ? "overtake"
                    : Math.Abs(d) <= LevelM && _cars.Keys.Count(i => !_lost.Contains(i) && _rows[i] == _rows[b]) < 2 ? "close" : "";
                if (k == "" || (k == "close" && kind == "overtake")) continue;
                double rank = _rows[b] * 1000.0 + d;
                if (k != kind || rank > best) { kind = k; other = b; best = rank; }
            }
            if (p.State != 3 || kind == "overtake")
            {
                if (kind != "") { p.State = 2; p.Kind = kind; p.Other = other; }
                else if (p.State == 0)
                {
                    // one car from further back is in front of me
                    int x = _cars.Keys.Where(i => _rows[i] > row && !_lost.Contains(i) && Ahead(i, me) > LevelM).DefaultIfEmpty(-1).First();
                    if (x >= 0) { p.State = 2; p.Kind = "passed"; p.Other = x; }
                    else p.State = 1;
                }
            }
            // as long as iCAS waits before it writes a case down
            if (p.State == 2)
            {
                long key = Pair(p.Other, p.Kind.Length);
                foreach (long old in _since.Keys.Where(k => k != key).ToList()) _since.Remove(old);
                if (!_since.ContainsKey(key)) _since[key] = _t;
                p.Seconds = _t - _since[key];
                p.Counts = p.Kind != "passed" && p.Seconds > (p.Kind == "close" ? CloseS : OvertakeS);
            }
            else _since.Clear();
            return p;
        }

        public class Place
        {
            public int Me = -1, Row, State, Other = -1;
            public string Kind = "";
            public List<int> Before = new List<int>();
            public double Seconds;
            public bool Counts;
        }

        // ---- speed ----

        /// <summary>km/h allowed for this car now, null = free or the pace car is unknown.</summary>
        public double? LimitOf(int me)
        {
            int z = ZoneOf(me);
            if ((z != 2 && z != 1) || PaceMax == null) return null;
            double lag = Lag(me);
            return _paceLog.Where(x => _t - x.Key <= RefS + lag).Select(x => x.Value).Append(PaceMax.Value).Max() + (z == 2 ? TolKmh : StartTolKmh);
        }

        /// <summary>The least km/h, null = nothing to check.</summary>
        public double? LeastOf(int me)
        {
            if (LimitOf(me) == null || PaceMin == null) return null;
            double lag = Lag(me);
            return _paceLog.Where(x => _t - x.Key <= LowS + lag).Select(x => x.Value).Append(PaceMin.Value).Min() - (ZoneOf(me) == 2 ? TolKmh : StartTolKmh);
        }

        /// <summary>0 = nothing to check, 1 = fine, 2 = too fast, 3 = too slow.</summary>
        public int SpeedState(int me, double kmh)
        {
            double? limit = LimitOf(me), least = LeastOf(me);
            if (limit == null) return 0;
            if (kmh > limit.Value) return ClosingUp(me) || Follows(me) ? 1 : 2;
            return least.HasValue && kmh < least.Value && !HeldUp(me) ? 3 : 1;
        }

        public static string Color(int zone) => zone == 4 ? "#FF2F80ED" : zone == 3 ? "#FFF2C037" : zone == 2 ? "#FFFF7A2F" : "#FFE5383B";

        private static double Mod(double x) => x - Math.Floor(x);
    }

    /// <summary>Speed along the track from (time, lap pct) over 0.6 s; a network jump = nothing for 1.5 s.</summary>
    public class PathSpeed
    {
        private const double Window = 0.6, JumpMs = 12, BlindS = 1.5;
        private readonly List<KeyValuePair<double, double>> _h = new List<KeyValuePair<double, double>>();
        private double _blind = double.MinValue;

        public void Clear() { _h.Clear(); _blind = double.MinValue; }

        public double? Add(double t, double pct, double length)
        {
            if (_h.Count > 0)
            {
                double t0 = _h[_h.Count - 1].Key, d0 = _h[_h.Count - 1].Value;
                if (t <= t0) return null;
                double x = pct - d0 + 0.5, step = x - Math.Floor(x) - 0.5, v = step * length / (t - t0);
                double? old = Now(length);
                if (t - t0 > 1 || Math.Abs(v) > 120 || (old.HasValue && Math.Abs(v - old.Value / 3.6) > JumpMs))
                {
                    _h.Clear();
                    _h.Add(new KeyValuePair<double, double>(t, pct));
                    _blind = t + BlindS;
                    return null;
                }
                _h.Add(new KeyValuePair<double, double>(t, d0 + step));
                _h.RemoveAll(k => t - k.Key > 3);
            }
            else _h.Add(new KeyValuePair<double, double>(t, pct));
            return t < _blind ? null : Now(length);
        }

        private double? Now(double length)
        {
            var b = _h[_h.Count - 1];
            foreach (var a in _h)
                if (b.Key - a.Key <= Window + 0.05)
                    return b.Key - a.Key < Window * 0.6 ? (double?)null : (b.Value - a.Value) * length / (b.Key - a.Key) * 3.6;
            return null;
        }
    }

    /// <summary>What the overlay says, German or English.</summary>
    public class ZoneText
    {
        public string Title = "", Next = "", Rule = "", Place = "", Speed = "";
        public int SpeedState;          // as StartZones.SpeedState; not "too slow" while I am in the wrong place
        public int PlaceState;          // colour of the place box: 0 no box, 1 fine, 2 wrong, 3 lost

        public static ZoneText Make(StartZones z, StartZones.Place p, double kmh, Func<int, string> num, bool de)
        {
            var x = new ZoneText();
            string T(string d, string e) => de ? d : e;
            string N(double v) => Math.Round(v).ToString(CultureInfo.InvariantCulture);
            int zone = z.ZoneOf(p.Me);
            if (zone == 0) return x;
            x.Title = zone == 4 ? T("Reifen anwärmen", "Warm your tyres") : zone == 3 ? T("Formation bilden", "Form up")
                : zone == 2 ? T("Formation halten", "Hold formation") : T("Start – warte auf Grün", "Start – wait for green");
            z.Next(p.Me, out int next, out double m);
            string far = m >= 1000 ? (Math.Floor(m / 50) * 50 / 1000).ToString("0.00", CultureInfo.InvariantCulture).Replace('.', de ? ',' : '.') + " km" : N(Math.Floor(m / 10) * 10) + " m";
            x.Next = zone >= 3 ? T($"Zone {next} in {far}", $"Zone {next} in {far}") : T($"Startlinie in {far}", $"Start line in {far}");
            bool lost = p.State == 3;
            x.Rule = zone == 4 ? T("Einzeln hintereinander, Tempo frei.\nNicht überholen, nicht nebeneinander.", "Single file, speed is free.\nNo overtaking, not side by side.")
                : lost && zone != 1 ? T("Platz verloren: Du darfst zurück, bis das Pace Car abbiegt.\nDanach ans Ende des Feldes.", "Place lost: you may take it back until the pace car goes in.\nAfter that: end of the field.")
                : zone == 3 ? T("Zweierreihe: nimm deinen Startplatz ein.\nAb Zone 2 werden Platz und Tempo geprüft.", "Double file: take your grid place.\nFrom zone 2 on place and speed are checked.")
                : zone == 2 ? T("Platz und Tempo halten, leere Plätze bleiben leer.\nZum Vordermann darfst du aufschließen.", "Hold place and speed, empty places stay empty.\nYou may close up to the car ahead.")
                : T("Pace Car ist weg: Tempo halten bis Grün.\nNicht beschleunigen, nicht überholen.", "Pace car is in: hold the speed until green.\nDo not accelerate, no overtaking.");
            if (zone < 4 && p.State > 0)
            {
                string o = p.Other >= 0 ? "#" + num(p.Other) : "";
                string row = p.Row > 0 ? T("Reihe ", "Row ") + p.Row + (p.Before.Count > 0 ? T(" hinter ", " behind ") + string.Join(" + ", p.Before.Select(i => "#" + num(i))) : p.Row == 1 ? T(" ganz vorn", " at the front") : "") : T("Ende des Feldes", "End of the field");
                x.Place = p.State == 1 || zone == 3 && p.State != 3 ? row
                    : p.State == 3 ? (zone == 1 || p.Row == 0 ? T("Ans Ende des Feldes", "Go to the end of the field") : T("Zurück in Reihe ", "Back to row ") + p.Row)
                    : p.Kind == "overtake" ? T($"Vor {o} – zurückfallen", $"Ahead of {o} – drop back")
                    : p.Kind == "close" ? T($"Neben {o} – Platz bleibt leer", $"Level with {o} – leave it empty")
                    : zone == 1 ? row : T($"{o} ist vor dir – {(p.Row > 0 ? "Reihe " + p.Row : "")}", $"{o} is ahead of you – {(p.Row > 0 ? "row " + p.Row : "")}");
            }
            // zone 3: everybody is still sorting himself, only the place to go to; zone 1: being passed is not my fault
            x.PlaceState = x.Place == "" ? 0 : p.State == 2 && (zone == 3 || zone == 1 && p.Kind == "passed") ? 1 : p.State;
            if (z.LimitOf(p.Me) is double most)
            {
                int s = z.SpeedState(p.Me, kmh);
                if (s == 3 && p.State >= 2) s = 1;
                x.SpeedState = s;
                x.Speed = N(kmh) + " km/h" + (s == 1 && kmh > most ? (z.ClosingUp(p.Me) ? T(" – aufschließen erlaubt", " – you may close up") : T(" – mit dem Feld", " – with the field"))
                    : s == 3 ? T(" – zu langsam, min ", " – too slow, min ") + N(Math.Ceiling(z.LeastOf(p.Me) ?? 0))
                    : (s == 2 ? T(" – zu schnell, max ", " – too fast, max ") : T(" – max ", " – max ")) + N(Math.Floor(most)));
            }
            return x;
        }
    }
}
