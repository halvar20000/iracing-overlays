using System;
using System.Collections.Generic;

namespace CASCommunity.Core
{
    /// <summary>Live delta: how much time I have lost (+) or gained (-) in this lap against a reference lap
    /// (a team mate's or my own best, the one the pedal arrow follows). Pure logic, no SimHub types.
    /// Counts only a lap that began at the start / finish line and was driven through without the pits.</summary>
    public class LapDelta
    {
        private const double TrendSeconds = 1.0, TrendMin = 0.015;
        private SpeedPlan _plan;
        private SpeedPlan _drive;
        private double[] _cum;                               // reference: seconds from the line to every cell
        private double _t0 = double.NaN, _pct = double.NaN, _t = double.NaN;
        private readonly Queue<double[]> _hist = new Queue<double[]>();

        /// <summary>The lap began at the line: Value counts.</summary>
        public bool Valid { get; private set; }
        public double Value { get; private set; }
        /// <summary>+1 gaining right now, -1 losing, 0 steady.</summary>
        public int Trend { get; private set; }
        /// <summary>The lap just finished, against the reference of that moment; NaN = none.</summary>
        public double Last { get; private set; } = double.NaN;
        public double LastAt { get; private set; } = double.NegativeInfinity;

        public void Reset()
        {
            _t0 = _pct = _t = double.NaN; Valid = false; Value = 0; Trend = 0; _hist.Clear();
            Last = double.NaN; LastAt = double.NegativeInfinity;
        }

        /// <summary>My latest clean lap with its times: tells how much longer or shorter than the middle of the
        /// track the driven line is in every place, for a reference that has only its speeds.</summary>
        public SpeedPlan Drive { get => _drive; set { if (value == _drive) return; _drive = value; if (_plan?.T == null) _plan = null; } }

        /// <summary>Seconds of the reference from the line to every cell. Its own times when it has them, else from
        /// its speeds (drive = see Drive).</summary>
        public static double[] Times(SpeedPlan p, SpeedPlan drive = null)
        {
            int n = p.N;
            var c = new double[n + 1];
            if (p.T != null) { Array.Copy(p.T, c, n); c[n] = p.LapTime; return c; }
            var f = drive?.T == null ? null : Line(drive);
            for (int i = 0; i < n; i++)
                c[i + 1] = c[i] + 2 * p.Ds / (p.V[i] + p.V[(i + 1) % n]) * (f == null ? 1 : f[(int)((long)i * f.Length / n)]);
            double k = p.LapTime / c[n];                     // the sum of the speeds is not quite the lap time
            for (int i = 0; i <= n; i++) c[i] *= k;
            return c;
        }

        /// <summary>Length of the driven line / length of the track, in every cell.</summary>
        private static double[] Line(SpeedPlan d)
        {
            int n = d.N;
            var f = new double[n];
            for (int i = 0; i < n; i++)
            {
                double dt = (i + 1 < n ? d.T[i + 1] : d.LapTime) - d.T[i];
                f[i] = Math.Max(0.7, Math.Min(1.4, dt * (d.V[i] + d.V[(i + 1) % n]) / (2 * d.Ds)));
            }
            return SpeedPlan.Smooth(f, 3);
        }

        private double At(double pct)
        {
            double x = Math.Max(0, Math.Min(1, pct)) * (_cum.Length - 1);
            int i = Math.Min(_cum.Length - 2, (int)x);
            return _cum[i] + (_cum[i + 1] - _cum[i]) * (x - i);
        }

        /// <summary>ok = driving on the circuit (no pit road, no replay). plan null = no reference yet.</summary>
        public void Add(SpeedPlan plan, double pct, double t, bool ok)
        {
            if (!ok || pct < 0 || pct > 1) { Reset(); return; }
            if (plan != _plan) { _plan = plan; _cum = plan == null ? null : Times(plan, _drive); _hist.Clear(); }
            if (!double.IsNaN(_t))
            {
                double d = pct - _pct, dt = t - _t;
                if (dt == 0) return;
                if (dt < 0 || dt > 1) Reset();
                else if (d < -0.5)                           // over the line, the moment between two samples
                {
                    double before = 1 - _pct, line = _t + dt * before / Math.Max(1e-9, before + pct);
                    if (before + pct > 0.02) Reset();
                    else
                    {
                        if (!double.IsNaN(_t0) && _plan != null) { Last = line - _t0 - _plan.LapTime; LastAt = t; }
                        _t0 = line; _hist.Clear();
                    }
                }
                else if (Math.Abs(d) > 0.02) Reset();        // towed, or put somewhere else
            }
            _pct = pct; _t = t;
            Valid = !double.IsNaN(_t0) && _plan != null;
            if (!Valid) { Value = 0; Trend = 0; return; }
            Value = t - _t0 - At(pct);
            _hist.Enqueue(new[] { t, Value });
            while (_hist.Count > 2 && t - _hist.Peek()[0] > TrendSeconds) _hist.Dequeue();
            double ch = Value - _hist.Peek()[1];
            Trend = t - _hist.Peek()[0] < 0.4 * TrendSeconds || Math.Abs(ch) < TrendMin ? 0 : ch < 0 ? 1 : -1;
        }

        /// <summary>"+0.21" / "-1.05"; a minute and more = "+60".</summary>
        public static string Text(double d)
        {
            double a = Math.Abs(d);
            string s = a >= 60 ? "60" : a.ToString(a >= 10 ? "0.0" : "0.00", System.Globalization.CultureInfo.InvariantCulture);
            return (d < 0 && s != "0.00" ? "-" : s == "0.00" ? "" : "+") + s;
        }
    }
}
