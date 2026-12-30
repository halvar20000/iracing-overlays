using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace CASCommunity.Core
{
    // Pedal arrow ("CAS Pedal Arrow" overlay): how much throttle / brake HERE, at this speed.
    // Pure logic, no SimHub types. Two sources for the plan of a lap:
    //   SpeedPlan.FromMap  the bundled track map (tracks/*.json) + a one-parameter car model whose
    //                      grip is fitted until its lap time is iRacing's estimate for THIS car
    //   LapRecorder        the driver's own fastest clean lap (speed, throttle, brake per metre)

    /// <summary>One bend of the lap (positions 0..1 of the lap).</summary>
    public class Bend
    {
        public double Entry, Exit, TurnDeg;
        public int Num;
        public int Dir;          // +1 right, -1 left
    }

    /// <summary>What to do at every point of one lap, on a uniform grid from the S/F line.</summary>
    public class SpeedPlan
    {
        public const double Brk = 0.08;      // pedal below -Brk = a braking point of the plan

        public double Length;                // m
        public double LapTime;               // s
        public bool OwnLap;
        public double BrakeTop;              // own lap: brake pedal (0..1) that is -1 in Pedal, 0 = unknown
        public LapMeta Meta;                 // own lap: setup, fuel, temperature (shown only)
        public double[] V;                   // m/s
        public double[] Pedal;               // -1 full brake .. 0 coast .. +1 full throttle
        public double[] T;                   // own lap: seconds since the line at every cell; null = unknown (map, older laps, CLS copies)
        public double[] Curv;                // 1/m, + = right
        public List<Bend> Bends = new List<Bend>();

        public int N => V.Length;
        public double Ds => Length / N;

        // ---- from the track map -----------------------------------------------------------

        // reference car = a GT3 (grip 1): m/s^2, + per (m/s)^2 downforce; W/kg; top speed m/s
        private const double A0 = 13.0, A1 = 0.0020, Power = 290.0, Top = 72.0;

        private static double LatMax(double v, double g) => g * (A0 + A1 * v * v);
        private static double BrakeMax(double v, double g) => 0.65 * LatMax(v, g);
        private static double Engine(double v, double g) => Math.Min(0.6 * g * A0, Power * g / Math.Max(v, 5));
        private static double Drag(double v) => Power / (Top * Top * Top) * v * v;

        /// <summary>curv: signed curvature on a uniform grid. estLap: iRacing's lap estimate for
        /// this car (0 = unknown, then the GT3 model as it is).</summary>
        public static SpeedPlan FromMap(double[] curv, double length, double estLap)
        {
            double g = 1.0;
            if (estLap >= 20)
            {
                double lo = 0.25, hi = 4.0;
                for (int i = 0; i < 24; i++)
                {
                    g = Math.Sqrt(lo * hi);
                    if (LapTimeOf(Solve(curv, length, g), length) > estLap) lo = g; else hi = g;
                }
            }
            var v = Solve(curv, length, g);
            int n = v.Length;
            double ds = length / n;
            var ped = new double[n];
            for (int i = 0; i < n; i++)
            {
                double a = (v[(i + 1) % n] * v[(i + 1) % n] - v[i] * v[i]) / (2 * ds);
                double need = a + Drag(v[i]);                       // what the pedals must add
                if (need >= 0) ped[i] = Math.Min(1, need / Engine(v[i], g));
                else ped[i] = -Math.Min(1, Math.Max(0, -need - 0.7) / BrakeMax(v[i], g));   // 0.7 = engine braking
            }
            return new SpeedPlan
            {
                Length = length, V = v, Pedal = Smooth(ped, 2), Curv = curv,
                LapTime = LapTimeOf(v, length), Bends = FindBends(curv, length),
            };
        }

        private static double LapTimeOf(double[] v, double length) => v.Sum(x => length / v.Length / x);

        private static double[] Solve(double[] curv, double length, double g)
        {
            int n = curv.Length;
            double ds = length / n, top = Top * Math.Pow(g, 2.0 / 3.0);
            var v = new double[n];
            for (int i = 0; i < n; i++)
            {
                double k = Math.Abs(curv[i]) - g * A1;
                v[i] = k <= 1e-6 ? top : Math.Min(top, Math.Sqrt(g * A0 / k));
            }
            int slow = Array.IndexOf(v, v.Min());
            for (int s = 0; s < n; s++)                            // brakes, backwards from the slowest point
            {
                int i = ((slow - s) % n + n) % n, p = (i - 1 + n) % n;
                double a = BrakeMax(v[i], g) * Rest(v[i], curv[p], g) + Drag(v[i]);
                v[p] = Math.Min(v[p], Math.Sqrt(v[i] * v[i] + 2 * a * ds));
            }
            for (int s = 0; s < n; s++)                            // engine, forwards
            {
                int i = (slow + s) % n, q = (i + 1) % n;
                double a = Math.Min(Engine(v[i], g), 0.6 * LatMax(v[i], g) * Rest(v[i], curv[i], g)) - Drag(v[i]);
                v[q] = Math.Min(v[q], Math.Sqrt(Math.Max(25, v[i] * v[i] + 2 * a * ds)));
            }
            return v;
        }

        /// <summary>Grip left for the pedals while cornering (friction circle), never quite 0.</summary>
        private static double Rest(double v, double k, double g)
        {
            double u = Math.Min(1, v * v * Math.Abs(k) / LatMax(v, g));
            return Math.Max(0.12, Math.Sqrt(1 - u * u));
        }

        public static double[] Smooth(double[] a, int half)
        {
            int n = a.Length;
            var r = new double[n];
            for (int i = 0; i < n; i++)
            {
                double s = 0;
                for (int o = -half; o <= half; o++) s += a[((i + o) % n + n) % n];
                r[i] = s / (2 * half + 1);
            }
            return r;
        }

        // ---- bends (which way the arrow points) ---------------------------------------------

        public static List<Bend> FindBends(double[] k, double length)
        {
            const double limit = 1.0 / 250;
            int n = k.Length;
            double ds = length / n;
            var res = new List<Bend>();
            int start = Array.FindIndex(k, x => Math.Abs(x) < limit);
            if (start < 0) return res;
            int a = -1, sign = 0;
            double deg = 0;
            int gap = 0;
            for (int s = 0; s <= n; s++)
            {
                int i = (start + s) % n;
                int sg = s == n || Math.Abs(k[i]) < limit ? 0 : Math.Sign(k[i]);
                if (a >= 0 && sg == 0 && s < n && ++gap * ds <= 25) continue;     // a short straight inside one bend
                if (a >= 0 && sg != sign)
                {
                    if (deg >= 12)
                        res.Add(new Bend { Entry = (double)a / n, Exit = (double)(((i - gap) % n + n) % n) / n, TurnDeg = deg, Dir = sign });
                    a = -1;
                }
                if (sg == 0) continue;
                if (a < 0) { a = i; sign = sg; deg = 0; }
                gap = 0;
                deg += Math.Abs(k[i]) * ds * 180 / Math.PI;
            }
            res = res.OrderBy(b => b.Entry).ToList();
            for (int i = 0; i < res.Count; i++) res[i].Num = i + 1;
            return res;
        }

        /// <summary>Take the bends (arrow directions) of the track map: cleaner than the car's yaw rate.</summary>
        public void UseBendsOf(SpeedPlan map)
        {
            if (map == null) return;
            var c = new double[N];
            for (int i = 0; i < N; i++) c[i] = map.Curv[(int)((long)i * map.N / N)];
            Curv = c;
            Bends = map.Bends;
        }

        // ---- own lap on disk ------------------------------------------------------------------

        public string ToJson()
        {
            double[] R(double[] a, int d) => a.Select(x => Math.Round(x, d)).ToArray();
            return JsonConvert.SerializeObject(new { v = 1, time = T == null ? null : R(T, 3), length = Length, lapTime = LapTime, speed = R(V, 2), pedal = R(Pedal, 3), curv = R(Curv, 6), brakeTop = Math.Round(BrakeTop, 3), meta = Meta?.ToJson() });
        }

        /// <summary>null when the text is not a usable lap of a track of this length.</summary>
        public static SpeedPlan FromJson(string json, double length)
        {
            try
            {
                var o = JObject.Parse(json);
                var p = new SpeedPlan
                {
                    OwnLap = true, Length = (double)o["length"], LapTime = (double)o["lapTime"],
                    BrakeTop = (double?)o["brakeTop"] ?? 0,        // laps before 0.13 and copies from CLS have none
                    Meta = LapMeta.FromJson(o["meta"]),
                    V = o["speed"].ToObject<double[]>(), Pedal = o["pedal"].ToObject<double[]>(), Curv = o["curv"].ToObject<double[]>(),
                };
                if (p.N < 50 || p.Pedal.Length != p.N || p.Curv.Length != p.N || p.LapTime < 10) return null;
                p.T = (o["time"] as JArray)?.ToObject<double[]>();
                if (p.T != null && (p.T.Length != p.N || p.T.Zip(p.T.Skip(1), (a, b) => b - a).Any(x => !(x >= 0)) || p.T[p.N - 1] > p.LapTime)) p.T = null;
                if (p.V.Any(x => !(x > 0)) || (length > 0 && Math.Abs(p.Length / length - 1) > 0.02)) return null;
                p.Bends = FindBends(p.Curv, p.Length);
                return p;
            }
            catch { return null; }
        }
    }

    /// <summary>The bundled track maps (tracks/*.json as one zip inside the DLL).</summary>
    public static class TrackMaps
    {
        public const double Step = 4.0;

        /// <summary>iRacing's TrackName ("spa 2024 up") -> file name, as in the Python overlays.</summary>
        public static string FileOf(string trackName) => (trackName ?? "").Trim().Replace(" ", "_").ToLowerInvariant();

        /// <summary>The map of a track, ready to use: curvature from iRacing's start/finish line in driving
        /// direction. Hand-made maps often start somewhere else (Zolder 152 m off, St. Petersburg backwards):
        /// track_sync.json holds what our race logs say. A hand-made map without a check is NOT used - a
        /// braking point in the wrong place is worse than none. note = why null.</summary>
        public static double[] Load(Stream zip, string file, double officialLength, out double length, out string note)
        {
            length = officialLength; note = "";
            if (zip == null || string.IsNullOrEmpty(file)) { note = "no track"; return null; }
            string json = null, sync = null;
            using (var z = new ZipArchive(zip, ZipArchiveMode.Read))
            {
                json = Text(z, file + ".json"); sync = Text(z, "track_sync.json");
            }
            if (json == null) { note = "track not bundled"; return null; }
            var o = JObject.Parse(json);
            var s = sync == null ? null : JObject.Parse(sync)[file] as JObject;
            bool official = ((double?)o["finish_line"] ?? 0) != 0;      // SIMRacingApps maps begin at the line
            if (s != null ? (double)s["corr"] < 0.8 : !official) { note = "map not checked against iRacing"; return null; }
            var k = Curvature(json, officialLength, out length);
            if (k == null) { note = "map does not fit the track length"; return null; }
            if (s == null) return k;
            if ((bool)s["reverse"]) k = k.Reverse().Select(q => -q).ToArray();
            int n = k.Length, d = (int)Math.Round((double)s["shift_m"] / length * n);
            var r = new double[n];
            for (int i = 0; i < n; i++) r[i] = k[((i + d) % n + n) % n];
            return r;
        }

        private static string Text(ZipArchive z, string name)
        {
            var e = z.GetEntry(name);
            if (e == null) return null;
            using (var r = new StreamReader(e.Open())) return r.ReadToEnd();
        }

        /// <summary>Signed curvature (1/m, + = right) on a uniform grid from the map's first point; null = no usable map.</summary>
        public static double[] Curvature(string json, double officialLength, out double length)
        {
            length = officialLength;
            var pts = new List<double[]>();
            var o = JObject.Parse(json);
            double lat0 = (double?)o["latitude"] ?? 0, lon0 = (double?)o["longitude"] ?? 0;
            double mpd = 111320.0, c = Math.Cos(lat0 * Math.PI / 180);
            foreach (var p in (JArray)o["ontrack"] ?? new JArray())
            {
                var q = new[] { ((double)p[1] - lon0) * mpd * c, (lat0 - (double)p[0]) * mpd };   // x east, y SOUTH
                if (pts.Count == 0 || Math.Abs(q[0] - pts[pts.Count - 1][0]) + Math.Abs(q[1] - pts[pts.Count - 1][1]) > 0.01) pts.Add(q);
            }
            if (pts.Count < 8) return null;
            pts.Add(pts[0]);
            var arc = new double[pts.Count];
            for (int i = 1; i < pts.Count; i++)
                arc[i] = arc[i - 1] + Hyp(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
            double total = arc[arc.Length - 1];
            if (total < 200) return null;
            if (length < 200) length = total;
            if (Math.Abs(total / length - 1) > 0.15) return null;      // another layout, or a hill climb
            int n = (int)(total / Step);
            var x = new double[n]; var y = new double[n];
            for (int k = 0, j = 0; k < n; k++)
            {
                double t = total * k / n;
                while (j < arc.Length - 2 && arc[j + 1] < t) j++;
                double f = (t - arc[j]) / Math.Max(1e-9, arc[j + 1] - arc[j]);
                x[k] = pts[j][0] + (pts[j + 1][0] - pts[j][0]) * f;
                y[k] = pts[j][1] + (pts[j + 1][1] - pts[j][1]) * f;
            }
            var cu = new double[n];
            for (int i = 0; i < n; i++)
            {
                int a = (i - 1 + n) % n, b = (i + 1) % n;
                double d = Math.Atan2(y[b] - y[i], x[b] - x[i]) - Math.Atan2(y[i] - y[a], x[i] - x[a]);
                while (d > Math.PI) d -= 2 * Math.PI;
                while (d < -Math.PI) d += 2 * Math.PI;
                cu[i] = d / (length / n);
            }
            // two passes = a soft window of about +-40 m: takes the corners of the polyline out and
            // opens the bends the way the racing line does
            return SpeedPlan.Smooth(SpeedPlan.Smooth(cu, 5), 5);
        }

        private static double Hyp(double a, double b) => Math.Sqrt(a * a + b * b);
    }

    /// <summary>Records the driver's laps; a clean one from line to line becomes a SpeedPlan.</summary>
    public class LapRecorder
    {
        private struct S { public double Pct, T, V, Pedal, Curv; }
        private readonly List<S> _s = new List<S>();
        private bool _armed;                    // the lap began at the line
        private double _offSince = double.NaN;
        private const double OffSeconds = 0.3;  // shorter = a kerb hop, the lap still counts

        /// <summary>Why the last finished lap was not taken ("" = it was clean).</summary>
        public string Note { get; private set; } = "";

        /// <summary>A lap is being recorded (it began at the line and is clean so far).</summary>
        public bool Recording => _armed;

        public void Reset() { _s.Clear(); _armed = false; _offSince = double.NaN; }

        private void Drop(string why) { if (_armed) Note = why; _armed = false; }

        /// <summary>ok = driving on the circuit (no pit road, no replay). Returns a finished clean lap or null.</summary>
        public SpeedPlan Add(double pct, double t, double v, double throttle, double brake, double curv,
                             bool ok, bool offTrack, double length)
        {
            if (!ok || pct < 0 || pct > 1) { Drop("pits, replay or out of the car"); Reset(); return null; }
            SpeedPlan done = null;
            var cur = new S { Pct = pct, T = t, V = v, Pedal = brake > 0.03 ? -Math.Min(1, brake) : Math.Min(1, throttle), Curv = curv };
            if (_s.Count > 0)
            {
                var last = _s[_s.Count - 1];
                double d = pct - last.Pct;
                if (d < -0.5)                   // over the line
                {
                    if (_armed) { _s.Add(new S { Pct = pct + 1, T = t, V = v, Pedal = cur.Pedal, Curv = curv }); done = Finish(length); }
                    // the sample before the line starts the new lap, so that the grid begins at 0
                    Reset();
                    last.Pct -= 1;
                    _s.Add(last);
                    _armed = true;
                }
                else if (d < -0.0005 || d > 0.02 || t < last.T || t - last.T > 1.0) { Drop("position jumped"); Reset(); }
                else if (d <= 0) return null;   // standing, or the same sample again
            }
            if (!offTrack) _offSince = double.NaN;
            else if (double.IsNaN(_offSince)) _offSince = t;
            else if (t - _offSince >= OffSeconds) Drop("off track");
            _s.Add(cur);
            return done;
        }

        private SpeedPlan Finish(double length)
        {
            Note = "";
            int n = Math.Max(50, (int)(length / TrackMaps.Step)), j = 0;
            var p = new SpeedPlan { OwnLap = true, Length = length, V = new double[n], Pedal = new double[n], Curv = new double[n], T = new double[n] };
            double At(double x, Func<S, double> f)
            {
                var a = _s[j]; var b = _s[j + 1];
                double w = Math.Max(0, Math.Min(1, (x - a.Pct) / Math.Max(1e-9, b.Pct - a.Pct)));
                return f(a) + (f(b) - f(a)) * w;
            }
            double t0 = At(0, s => s.T);
            for (int i = 0; i < n; i++)
            {
                double x = (double)i / n;
                while (j < _s.Count - 2 && _s[j + 1].Pct < x) j++;
                p.V[i] = Math.Max(1, At(x, s => s.V));
                p.Pedal[i] = At(x, s => s.Pedal);
                p.Curv[i] = At(x, s => s.Curv);
                p.T[i] = At(x, s => s.T) - t0;
            }
            j = _s.Count - 2;
            p.LapTime = At(1, s => s.T) - t0;
            // deepest red = the hardest this driver brakes, not 100 % pedal travel
            var br = p.Pedal.Where(q => q < -0.05).Select(q => -q).OrderBy(q => q).ToArray();
            double top = br.Length == 0 ? 1 : Math.Max(0.2, br[(int)(br.Length * 0.95)]);
            p.BrakeTop = br.Length == 0 ? 0 : top;
            for (int i = 0; i < n; i++) if (p.Pedal[i] < 0) p.Pedal[i] = Math.Max(-1, p.Pedal[i] / top);
            p.Pedal = SpeedPlan.Smooth(p.Pedal, 1);
            p.Curv = SpeedPlan.Smooth(SpeedPlan.Smooth(p.Curv, 5), 5);
            p.Bends = SpeedPlan.FindBends(p.Curv, length);
            return p;
        }
    }

    /// <summary>The advice for one moment.</summary>
    public class PedalAdvice
    {
        public double Pedal;             // -1 .. +1
        public double BrakeInM = -1;     // metres to the braking point (-1 = none near)
        public double BrakeDist = -1;    // the same measured from the car itself (0 = now), for the beeps
        public double BrakeDepth;        // how hard the plan brakes there (0..1)
        public double TargetKmh;         // speed of the plan at the slowest point of the next / current bend
        public Bend Bend;                // current or next bend
        public double BendM;             // metres to it (0 = in it)
        public double Angle;             // arrow: 0 up, + right, - left
    }

    public class CornerCoach
    {
        /// <summary>Seconds before the braking point in which the green fades to white.</summary>
        public double WarnSeconds = 1.5;
        private const double WhiteSeconds = 0.3;     // off the throttle right before the brakes
        private const double LeadSeconds = 0.3;      // look ahead: eye -> foot (tuned with tests/PedalTests.cs)
        private const double LookM = 700;

        private bool _braking;
        private double _pedal, _angle, _t = double.NaN;

        public void Reset() { _braking = false; _pedal = 0; _angle = 0; _t = double.NaN; }

        public PedalAdvice Advise(SpeedPlan p, double pct, double v, double t)
        {
            var a = new PedalAdvice();
            int n = p.N;
            double ds = p.Ds;
            int i0 = Cell(pct, n), i = Cell(pct + v * LeadSeconds / p.Length, n);
            double plan = p.Pedal[i], vPlan = p.V[i];

            // 1) where does braking start at THIS speed? A slower car brakes later than the plan.
            double dist = BrakeDistance(p, i, v, out _);
            // the ear needs the point itself: from the car, not from 0.3 s ahead (while accelerating the plan is
            // faster there, which makes the point look later); half a percent slower is still "as fast as the plan"
            double here = BrakeDistance(p, i0, v * 1.005, out a.BrakeDepth);
            a.BrakeDist = here < 0 ? -1 : Math.Max(0, here - (Frac(pct) * n - i0) * ds);
            a.BrakeInM = dist < 0 ? -1 : dist + v * LeadSeconds;
            double want = Math.Max(0, plan);
            bool zone = plan < -SpeedPlan.Brk;
            bool brakeNow = dist >= 0 && dist < 0.5 * ds;
            if (!brakeNow && zone && _braking && v > 0.94 * vPlan) brakeNow = true;      // no red-white flicker
            if (brakeNow)
            {
                double b = Math.Max(zone ? -plan : 0.5, 0) + 5 * (v / vPlan - 1);
                want = -Math.Max(0, Math.Min(1, b));
            }
            else
            {
                if (v < 0.93 * vPlan || zone) want = Math.Max(want, Math.Min(1, 3 * (1 - v / vPlan) + (zone ? 0.6 : 0)));   // slower than the plan: more
                if (dist >= 0) want = Math.Min(want, Math.Max(0, (dist / Math.Max(v, 5) - WhiteSeconds) / Math.Max(0.1, WarnSeconds)));
                if (v > 1.05 * vPlan && Math.Abs(p.Curv[i]) > 1.0 / 300) want = -Math.Min(1, 4 * (v / vPlan - 1.05));       // too fast in the bend
            }
            _braking = brakeNow;

            // 2) a little inertia, so that the colour glides
            double dt = double.IsNaN(_t) ? 1 : Math.Max(0, t - _t);
            if (dt > 0.5) { _pedal = want; }
            else _pedal += (want - _pedal) * (1 - Math.Exp(-dt / 0.07));
            a.Pedal = _pedal;

            // 3) direction: straight on until the next bend is near
            double angle = 0;
            double pc = (double)i0 / n;
            foreach (var b in p.Bends)
            {
                double inside = Frac(pc - b.Entry), span = Frac(b.Exit - b.Entry);
                double d = inside < span ? 0 : Frac(b.Entry - pc) * p.Length;
                if (a.Bend == null || d < a.BendM) { a.Bend = b; a.BendM = d; }
            }
            if (a.Bend != null)
            {
                if (a.BendM < Math.Max(120, 3.5 * v))
                    angle = a.Bend.Dir * Math.Max(35, Math.Min(90, a.Bend.TurnDeg));
                double min = double.MaxValue;
                int s = Cell(a.Bend.Entry, n), len = (int)(Frac(a.Bend.Exit - a.Bend.Entry) * n);
                for (int o = 0; o <= len; o++) min = Math.Min(min, p.V[(s + o) % n]);
                a.TargetKmh = min * 3.6;
            }
            _angle = dt > 0.5 ? angle : _angle + (angle - _angle) * (1 - Math.Exp(-dt / 0.12));
            a.Angle = _angle;
            _t = t;
            return a;
        }

        /// <summary>Metres from cell i to the braking point at speed v (0 = brake now, -1 = none within LookM).</summary>
        private static double BrakeDistance(SpeedPlan p, int i, double v, out double depth)
        {
            depth = 0;
            int n = p.N, look = Math.Min(n - 1, (int)(LookM / p.Ds));
            double e = v * v;                                  // our v^2 when we arrive there
            for (int o = 0; o < look; o++)
            {
                int j = (i + o) % n, q = (j + 1) % n;
                if (p.Pedal[j] < -SpeedPlan.Brk)
                {
                    if (p.V[j] * p.V[j] > e) continue;          // still slower than the plan in its braking zone
                    double early = 0;
                    if (o > 0 && p.Pedal[(j - 1 + n) % n] >= -SpeedPlan.Brk)
                    {                                           // faster than the plan at its braking point: earlier
                        int w = Math.Max(1, (int)(40 / p.Ds)), z = (j + w) % n;
                        double dec = Math.Max(4, (p.V[j] * p.V[j] - p.V[z] * p.V[z]) / (2 * w * p.Ds));
                        early = (e - p.V[j] * p.V[j]) / (2 * dec);
                    }
                    for (int z = j, k = 0; k < n && p.Pedal[z] < -SpeedPlan.Brk; z = (z + 1) % n, k++) depth = Math.Max(depth, -p.Pedal[z]);
                    return Math.Max(0, o * p.Ds - early);
                }
                e = Math.Max(25, e + p.V[q] * p.V[q] - p.V[j] * p.V[j]);   // gain / lose what the plan does
            }
            return -1;
        }

        private static double Frac(double x) => x - Math.Floor(x);
        private static int Cell(double pct, int n) => Math.Min(n - 1, (int)(Frac(pct) * n));

        // ---- colour ---------------------------------------------------------------------------

        /// <summary>light green (a little throttle) .. dark green (full), white = no throttle,
        /// light red (a little brake) .. deep red (full).</summary>
        public static string Color(double pedal)
        {
            double x = Math.Min(1, Math.Abs(pedal));
            if (x < 0.05) return "#FFFFFFFF";
            return pedal > 0 ? Mix(0xB6, 0xFF, 0xB0, 0x00, 0x7A, 0x1E, x) : Mix(0xFF, 0xA8, 0xA0, 0xC4, 0x00, 0x00, x);
        }

        private static string Mix(int r, int g, int b, int r2, int g2, int b2, double x)
            => "#FF" + ((int)(r + (r2 - r) * x)).ToString("X2") + ((int)(g + (g2 - g) * x)).ToString("X2") + ((int)(b + (b2 - b) * x)).ToString("X2");
    }
}
