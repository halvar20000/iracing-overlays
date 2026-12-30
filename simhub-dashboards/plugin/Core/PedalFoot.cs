using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace CASCommunity.Core
{
    // What the driver's own feet do (circle inside the pedal arrow) and the beeps before the braking and
    // throttle points. Pure logic, no SimHub types. Idea: Johann Solowej + Thomas.

    /// <summary>The circle: my real pedals in the colours of the arrow. Same colour = the circle disappears.</summary>
    public class PedalFoot
    {
        private const double Same = 0.10;                    // this close to the arrow = exactly its colour
        private readonly List<double> _peaks = new List<double>();
        private double _peak;

        /// <summary>Deepest red = the hardest this driver brakes (as in the plan), not 100 % pedal travel.
        /// Known from the own lap, else measured: the second highest of the last 12 brakings.</summary>
        public double Top(double ownTop) => ownTop > 0 ? ownTop
            : _peaks.Count < 3 ? 1 : Math.Max(0.2, _peaks.OrderByDescending(x => x).ElementAt(1));

        /// <summary>-1 full brake .. +1 full throttle. The brake wins (blips, left foot braking).</summary>
        public double Pedal(double throttle, double brake, double ownTop)
        {
            if (brake > 0.05) _peak = Math.Max(_peak, brake);
            else if (_peak > 0)
            {
                if (_peak > 0.2) { _peaks.Add(_peak); if (_peaks.Count > 12) _peaks.RemoveAt(0); }
                _peak = 0;
            }
            return brake > 0.03 ? -Math.Min(1, brake / Top(ownTop)) : Math.Max(0, Math.Min(1, throttle));
        }

        public static string Color(double foot, double arrow)
            => CornerCoach.Color(Math.Abs(foot - arrow) <= Same ? arrow : foot);
    }

    public enum Beep { None, BrakeReady, BrakeNow, GasReady, GasNow }

    /// <summary>Countdown by ear: two short beeps (1.0 s and 0.5 s before), the long one ON the point.
    /// High = brake, low = throttle. The rhythm lets the foot move in time instead of reacting.</summary>
    public class PedalBeeps
    {
        public const double Depth = 0.2;                     // a dab on the brakes gets no countdown
        private static readonly double[] Before = { 1.0, 0.5, 0.0 };
        private const double Latency = 0.05;                 // Windows until the sound is out (estimate)
        private const double Late = 0.2;                     // later than this: not at all

        private class Count
        {
            public double At = double.NaN, Done = double.NegativeInfinity;
            public int Stage = 3;

            /// <summary>The point is reached at time at (it moves a little with the speed).</summary>
            public void Aim(double at, double t)
            {
                bool fresh = double.IsNaN(At) || Math.Abs(at - At) > 0.7;
                if (fresh && at - Done < 0.6) return;        // the point just announced
                At = at;
                if (!fresh) return;
                double left = at - Latency - t;
                Stage = left >= 0.9 ? 0 : left >= 0.4 ? 1 : left >= -Late ? 2 : 3;
            }

            public void Drop() { At = double.NaN; Stage = 3; }

            /// <summary>-1 nothing, 0 / 1 short beep, 2 the long one.</summary>
            public int Due(double t, double dt)
            {
                if (double.IsNaN(At) || Stage > 2) return -1;
                int s = -1;
                while (Stage <= 2 && t + dt / 2 >= At - Before[Stage] - Latency) s = Stage++;
                if (s == 2) { bool late = t > At + Late; Done = At; Drop(); return late ? -1 : 2; }
                return s;
            }
        }

        private readonly Count _brake = new Count(), _gas = new Count();
        private SpeedPlan _plan;
        private int[] _points = new int[0];
        private double _t = double.NaN, _dt = 1 / 60.0, _last = double.NegativeInfinity;

        public void Reset()
        {
            _brake.Drop(); _gas.Drop(); _t = double.NaN;
            _brake.Done = _gas.Done = _last = double.NegativeInfinity;
        }

        /// <summary>Cells where the throttle comes back after a real braking zone and stays for a while
        /// (a stab of throttle between two braking points needs no sound).</summary>
        public static int[] GasPoints(SpeedPlan p)
        {
            int n = p.N, w = Math.Max(2, (int)(30 / p.Ds)), s = Array.FindIndex(p.Pedal, x => x > 0.2);
            var r = new List<int>();
            if (s < 0) return new int[0];
            bool armed = false;
            for (int o = 0; o < n + w; o++)
            {
                int i = (s + o) % n;
                if (p.Pedal[i] < -Depth) { armed = true; continue; }
                if (!armed || p.Pedal[i] <= 0.2) continue;
                double sum = 0;                              // not the blip of a downshift
                for (int k = 0; k < w; k++) sum += p.Pedal[(i + k) % n];
                if (sum / w <= 0.2) continue;
                armed = false;
                double sec = 0;
                for (int k = 0; k < n && sec < 1.2 && p.Pedal[(i + k) % n] >= -Depth; k++) sec += p.Ds / p.V[(i + k) % n];
                if (sec < 1.2) continue;
                if (!r.Contains(i)) r.Add(i);
            }
            return r.ToArray();
        }

        public Beep Tick(SpeedPlan p, PedalAdvice a, double pct, double v, double t, bool brake, bool gas)
        {
            if (p != _plan) { _plan = p; _points = GasPoints(p); Reset(); }
            if (!double.IsNaN(_t))
            {
                double d = t - _t;
                if (d < 0 || d > 1) Reset();
                else if (d == 0) return Beep.None;
                else _dt = Math.Min(0.2, d);
            }
            _t = t;
            if (v < 8) { _brake.Drop(); _gas.Drop(); return Beep.None; }

            // braking point; over the last metres by the clock
            if (a.BrakeDist > 0.5 * p.Ds)
            {
                if (a.BrakeDepth >= Depth) _brake.Aim(t + a.BrakeDist / v, t);
                else _brake.Drop();
            }
            else if (a.BrakeDist < 0) _brake.Drop();         // slower than the plan: no braking here

            // throttle point: the next one, at my speed instead of the plan's
            int n = p.N, i = Math.Min(n - 1, (int)((pct - Math.Floor(pct)) * n));
            double left = -1;
            foreach (int g in _points)
            {
                double x = ((double)g / n - pct + 2) % 1 * p.Length;
                if (x < 250 && (left < 0 || x < left)) left = x;
            }
            if (left >= 0)
            {
                double sec = 0, k = Math.Max(0.6, Math.Min(1.6, v / p.V[i]));
                for (double x = 0; x < left && sec < 2; x += p.Ds)
                    sec += Math.Min(p.Ds, left - x) / (p.V[(i + (int)(x / p.Ds)) % n] * k);
                if (sec < 1.2) _gas.Aim(t + sec, t);
            }

            int b = _brake.Due(t, _dt), q = _gas.Due(t, _dt);
            bool busy = t - _last < 0.28;                    // never two sounds at once
            Beep r = Beep.None;
            // a sound never contradicts the arrow
            if (b == 2) r = brake && a.Pedal < 0.1 ? Beep.BrakeNow : Beep.None;
            else if (b >= 0) r = brake && !busy ? Beep.BrakeReady : Beep.None;
            else if (q == 2) r = gas && !busy && a.Pedal > -0.1 ? Beep.GasNow : Beep.None;
            else if (q >= 0) r = gas && !busy && double.IsNaN(_brake.At) ? Beep.GasReady : Beep.None;
            if (r != Beep.None) _last = t;
            return r;
        }

        /// <summary>The sound as a WAV file (16 bit, mono). volume 0..100.</summary>
        public static byte[] Wav(Beep b, double volume)
        {
            const int rate = 44100;
            bool now = b == Beep.BrakeNow || b == Beep.GasNow, brake = b == Beep.BrakeReady || b == Beep.BrakeNow;
            double hz = brake ? (now ? 1568 : 1047) : (now ? 659 : 440), sec = now ? 0.20 : 0.07;
            int n = (int)(rate * sec);
            double amp = 0.8 * Math.Pow(Math.Max(0, Math.Min(100, volume)) / 100, 2) * short.MaxValue;
            var m = new MemoryStream();
            var w = new BinaryWriter(m);
            w.Write(0x46464952); w.Write(36 + 2 * n); w.Write(0x45564157);                       // RIFF, WAVE
            w.Write(0x20746D66); w.Write(16); w.Write((short)1); w.Write((short)1); w.Write(rate); w.Write(2 * rate); w.Write((short)2); w.Write((short)16);
            w.Write(0x61746164); w.Write(2 * n);
            for (int i = 0; i < n; i++)
            {
                double edge = Math.Min(1, Math.Min(i, n - 1 - i) / (0.006 * rate));               // no click
                double x = 2 * Math.PI * hz * i / rate;
                w.Write((short)(amp * edge * (0.8 * Math.Sin(x) + 0.2 * Math.Sin(3 * x))));       // a little edge, audible over the engine
            }
            w.Flush();
            return m.ToArray();
        }
    }
}
