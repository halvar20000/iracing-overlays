using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace CASCommunity.Core
{
    /// <summary>One bend (with half of the straights around it) of a lap against the reference.</summary>
    public class BendReport
    {
        public int From, To;             // bend numbers (a chicane is one place)
        public int Dir;                  // +1 right, -1 left, 0 = more than one bend
        public double Delta;             // s, + = slower than the reference
        public string Why = "";          // cause code, see LapEngineer.Say
        public double Amount;            // m or km/h
        public double Entry;             // position 0..1 of the first bend
        public int A, Z;                 // cells of the reference this place covers (A may be < 0, Z may be > N)
        public int Brake;                // cell where braking begins in the earlier of the two laps, else the entry
    }

    /// <summary>The race engineer: after a lap, where was it slower / faster than the reference and why.
    /// Calculated from the two laps, no internet; the spoken text is German or English.</summary>
    public static class LapEngineer
    {
        public const double MaxOff = 1.05;       // slower than this: traffic, a mistake, a cool-down lap - no word
        private const double Tell = 0.05;        // s: less than this is noise

        public static List<BendReport> Compare(SpeedPlan reference, SpeedPlan lap)
        {
            var res = new List<BendReport>();
            int n = reference.N;
            var bends = reference.Bends;
            if (bends.Count == 0 || n < 50) return res;
            double ds = reference.Length / n;
            double[] v = Grid(lap.V, n), ped = Grid(lap.Pedal, n), v0 = reference.V, ped0 = reference.Pedal;
            // the speeds are samples: scale so that each lap adds up to its measured time
            double k = lap.LapTime / v.Sum(x => ds / x), k0 = reference.LapTime / v0.Sum(x => ds / x);

            // bends closer together than 60 m = one place; so is a flat-out kink in which (or right after which)
            // the braking for the next bend begins - cut there, nobody would see where the driver brakes
            int near = (int)(60 / ds);
            bool Kink(Bend b)
            {
                int i0 = (int)(b.Entry * n), i1 = (int)(b.Exit * n);
                if (ped0[M(i0, n)] < 0.5) return false;
                for (int j = i1; j <= i1 + near; j++) if (ped0[M(j, n)] < -0.08) return true;
                return false;
            }
            var g = new List<List<Bend>>();
            foreach (var b in bends)
            {
                if (g.Count > 0 && b.Entry >= g[g.Count - 1].Last().Exit && ((b.Entry - g[g.Count - 1].Last().Exit) * reference.Length < 60 || (g[g.Count - 1].Count == 1 && Kink(g[g.Count - 1][0])))) g[g.Count - 1].Add(b);
                else g.Add(new List<Bend> { b });
            }
            for (int i = 0; i < g.Count; i++)
            {
                double prevExit = g[(i + g.Count - 1) % g.Count].Last().Exit, nextEntry = g[(i + 1) % g.Count][0].Entry;
                double entry = g[i][0].Entry, exit = g[i].Last().Exit;
                if (exit < entry) exit += 1;
                // braking for a bend belongs to it: 80 % of the straight before it, 20 % of the one after
                double before = ((entry - prevExit) % 1 + 1) % 1, after = ((nextEntry - exit) % 1 + 1) % 1;
                if (g.Count == 1) after = before = 1 - (exit - entry);
                int a = (int)Math.Round((entry - 0.8 * before) * n), z = (int)Math.Round((exit + 0.2 * after) * n);
                int e = (int)Math.Round(entry * n), x = (int)Math.Round(exit * n);
                if (z - a < 5) continue;

                double Sum(double[] s, double f, int p, int q) { double t = 0; for (int j = p; j < q; j++) t += f * ds / s[M(j, n)]; return t; }
                int Slowest(double[] s) { int m = e; for (int j = e; j <= x; j++) if (s[M(j, n)] < s[M(m, n)]) m = j; return m; }
                int apex0 = Slowest(v0), apex = Slowest(v);
                var r = new BendReport { From = g[i][0].Num, To = g[i].Last().Num, Dir = g[i].Count == 1 ? g[i][0].Dir : 0, Delta = Sum(v, k, a, z) - Sum(v0, k0, a, z) };

                // why: the half (up to the slowest point / after it) that costs or wins more
                double first = Sum(v, k, a, apex0) - Sum(v0, k0, a, apex0), second = r.Delta - first;
                double sign = Math.Sign(r.Delta);
                double dMin = (v[M(apex, n)] - v0[M(apex0, n)]) * 3.6;
                int Brake(double[] q, int top) { for (int j = a; j <= top; j++) if (q[M(j, n)] < -0.15) return j; return -1; }
                int Gas(double[] q, int from) { for (int j = from; j < z; j++) if (q[M(j, n)] > 0.5) return j; return z; }
                int b0 = Brake(ped0, apex0), b1 = Brake(ped, apex);
                r.Entry = g[i][0].Entry; r.A = a; r.Z = z;
                r.Brake = b0 >= 0 && b1 >= 0 ? Math.Min(b0, b1) : b0 >= 0 ? b0 : b1 >= 0 ? b1 : e;
                double brakeM = b0 >= 0 && b1 >= 0 ? (b1 - b0) * ds : 0, gasM = (Gas(ped, apex) - Gas(ped0, apex0)) * ds;
                bool entryHalf = first * sign >= second * sign;
                if (r.Delta > 0)
                {
                    if (entryHalf && brakeM <= -8) Set(r, "brake-early", -brakeM);
                    else if (dMin <= -3) Set(r, brakeM >= 8 ? "brake-late" : "slow-mid", brakeM >= 8 ? brakeM : -dMin);
                    else if (gasM >= 10) Set(r, "gas-late", gasM);
                    else if (brakeM <= -8) Set(r, "brake-early", -brakeM);
                }
                else
                {
                    if (entryHalf && brakeM >= 8) Set(r, "braked-later", brakeM);
                    else if (dMin >= 3) Set(r, "fast-mid", dMin);
                    else if (gasM <= -10) Set(r, "gas-early", -gasM);
                    else if (brakeM >= 8) Set(r, "braked-later", brakeM);
                }
                res.Add(r);
            }
            return res;
        }

        private static void Set(BendReport r, string why, double amount) { r.Why = why; r.Amount = amount; }
        private static int M(int i, int n) => ((i % n) + n) % n;

        private static double[] Grid(double[] a, int n)
        {
            if (a.Length == n) return a;
            var r = new double[n];
            for (int i = 0; i < n; i++)
            {
                double x = (double)i * a.Length / n; int j = (int)x; double w = x - j;
                r[i] = a[j] + (a[(j + 1) % a.Length] - a[j]) * w;
            }
            return r;
        }

        /// <summary>The spoken words; "" = nothing to say. name: "" = my own best lap, else whose lap it is.</summary>
        public static string Say(SpeedPlan reference, SpeedPlan lap, List<BendReport> bends, string name, bool de)
        {
            double d = lap.LapTime - reference.LapTime;
            if (lap.LapTime > reference.LapTime * MaxOff) return "";
            string who = name != "" ? name : de ? "deine Bestzeit" : "your best";
            var s = new List<string>
            {
                Math.Abs(d) < 0.01 ? (de ? "Gleich schnell wie " + who : "Same time as " + who)
                : de ? T(Math.Abs(d), de) + (d < 0 ? " schneller als " : " langsamer als ") + who
                     : T(Math.Abs(d), de) + (d < 0 ? " faster than " : " slower than ") + who
            };
            var lost = bends.Where(b => b.Delta >= Tell).OrderByDescending(b => b.Delta).Take(2).ToList();
            var won = bends.Where(b => b.Delta <= -Tell).OrderBy(b => b.Delta).Take(lost.Count == 0 ? 2 : 1).ToList();
            if (lost.Count > 0) s.Add((de ? "Verloren: " : "Lost: ") + string.Join(". ", lost.Select(b => One(b, de))));
            if (won.Count > 0) s.Add((de ? "Gewonnen: " : "Gained: ") + string.Join(". ", won.Select(b => One(b, de))));
            return string.Join(". ", s.Select(Upper)) + ".";
        }

        /// <summary>The lap in one short sentence (the corners are told on the way to them).</summary>
        public static string SayLap(SpeedPlan reference, SpeedPlan lap, string name, bool newBest, bool de)
        {
            double d = lap.LapTime - reference.LapTime;
            if (lap.LapTime > reference.LapTime * MaxOff) return "";
            string t = Math.Abs(d) < 0.01 ? (de ? "gleich schnell" : "same time") : T(Math.Abs(d), de) + (de ? d < 0 ? " schneller" : " langsamer" : d < 0 ? " faster" : " slower");
            if (name != "") t += Math.Abs(d) < 0.01 ? (de ? " wie " : " as ") + name : (de ? " als " : " than ") + name;
            return Upper(t) + (newBest ? (de ? ", neue Bestzeit." : ", new best lap.") : ".");
        }

        private static string Upper(string s) => s.Length == 0 ? s : char.ToUpperInvariant(s[0]) + s.Substring(1);

        private static string One(BendReport b, bool de)
        {
            string place = b.From == b.To ? (de ? "Kurve " : "turn ") + b.From + (b.Dir > 0 ? (de ? " rechts" : " right") : b.Dir < 0 ? (de ? " links" : " left") : "")
                                          : (de ? "Kurven " : "turns ") + b.From + (de ? " bis " : " to ") + b.To;
            string why = Reason(b, de);
            return place + ", " + T(Math.Abs(b.Delta), de) + (why == "" ? "" : ", " + why);
        }

        public static string Reason(BendReport b, bool de)
        {
            string m = Math.Max(5, Math.Round(b.Amount / 5) * 5).ToString("0", CultureInfo.InvariantCulture) + (de ? " Meter " : " metres ");
            string v = Math.Round(b.Amount).ToString("0", CultureInfo.InvariantCulture) + (de ? " Kilometer pro Stunde " : " kilometres per hour ");
            switch (b.Why)
            {
                case "brake-early": return m + (de ? "zu früh gebremst" : "too early on the brakes");
                case "brake-late": return m + (de ? "zu spät gebremst, dadurch langsam in der Kurve" : "too late on the brakes, then slow in the corner");
                case "slow-mid": return v + (de ? "langsamer in der Kurve" : "slower in the corner");
                case "gas-late": return m + (de ? "später am Gas" : "later on the throttle");
                case "braked-later": return m + (de ? "später gebremst" : "later on the brakes");
                case "fast-mid": return v + (de ? "schneller in der Kurve" : "faster in the corner");
                case "gas-early": return m + (de ? "früher am Gas" : "earlier on the throttle");
                default: return "";
            }
        }

        /// <summary>"3 Zehntel", "5 Hundertstel", "1,2 Sekunden".</summary>
        public static string T(double s, bool de)
        {
            int h = (int)Math.Round(s * 100), z = (int)Math.Round(s * 10);
            if (h < 10) return Math.Max(1, h) + (de ? " Hundertstel" : h <= 1 ? " hundredth" : " hundredths");
            if (z < 10) return z == 1 ? (de ? "ein Zehntel" : "one tenth") : z + (de ? " Zehntel" : " tenths");
            string t = s.ToString("0.0", CultureInfo.InvariantCulture);
            return (de ? t.Replace('.', ',') : t) + (de ? " Sekunden" : " seconds");
        }
    }
}
