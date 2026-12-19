using System;
using System.Collections.Generic;
using System.Linq;
using CASCommunity.Core;
using GameReaderCommon;

namespace CASCommunity
{
    /// <summary>
    /// Who is around me - with PRO / AM from CLS in a GT3 WCT field.
    ///
    ///   CAS.Behind.* / CAS.Ahead.*      nearest car behind / ahead ON TRACK (any class)
    ///   CAS.RaceBehind.* / CAS.RaceAhead.*   the car one class position behind / ahead
    /// each with: Valid / Name / Number / ProAm ("PRO" / "AM" / "NR" / "") / ProAmColor /
    ///   ClassName / ClassColor / Gap (s, always positive) / GapText / IRating / InPit /
    ///   Faster (a faster class) / Lapping (on track behind but a lap+ ahead in the race) /
    ///   Lapped (I am a lap+ ahead of him) / Position (class position)
    ///   CAS.Me.ProAm / .ProAmColor / .ClassPosition / CAS.ProAm.Active (WCT field)
    /// </summary>
    public class RivalsModule : IProModule
    {
        public string Name => "Rivals";
        private static readonly string[] Slots = { "Behind", "Ahead", "RaceBehind", "RaceAhead" };

        private bool _paActive;
        private readonly Dictionary<int, string> _pa = new Dictionary<int, string>();

        public void Init(CASPlugin p)
        {
            foreach (var s in Slots)
            {
                string b = "CAS." + s + ".";
                p.AddProp(b + "Valid", false);
                p.AddProp(b + "Name", "");
                p.AddProp(b + "Number", "");
                p.AddProp(b + "ProAm", "");
                p.AddProp(b + "ProAmColor", "#00000000");
                p.AddProp(b + "ClassName", "");
                p.AddProp(b + "ClassColor", "#00000000");
                p.AddProp(b + "Gap", 0.0);
                p.AddProp(b + "GapText", "");
                p.AddProp(b + "IRating", 0);
                p.AddProp(b + "InPit", false);
                p.AddProp(b + "Faster", false);
                p.AddProp(b + "Lapping", false);
                p.AddProp(b + "Lapped", false);
                p.AddProp(b + "Position", 0);
            }
            p.AddProp("CAS.Me.ProAm", "");
            p.AddProp("CAS.Me.ProAmColor", "#00000000");
            p.AddProp("CAS.Me.ClassPosition", 0);
            p.AddProp("CAS.ProAm.Active", false);
        }

        public void Reset()
        {
            _pa.Clear();
            _paActive = false;
        }

        public void Update(CASPlugin p, GameData data, IRacingRaw raw, int frame)
        {
            var f = p.Field;
            var rc = p.RaceControl;

            // PRO / AM once a second (roster lookups take a lock)
            if (frame % 30 == 0 && rc != null)
            {
                var ids = f.Racers.Select(c => c.UserId).ToList();
                _paActive = rc.RosterFieldActive(ids);
                _pa.Clear();
                foreach (var c in f.Racers) _pa[c.CarIdx] = rc.RosterLookup(c.UserId, _paActive);
            }

            if (frame % 3 != 0) return;   // 20 Hz
            int me = f.PlayerIdx;
            float[] pct = raw.TelFloatArray("CarIdxLapDistPct");
            int[] lap = raw.TelIntArray("CarIdxLap");
            int[] surf = raw.TelIntArray("CarIdxTrackSurface");
            int[] classPos = raw.TelIntArray("CarIdxClassPosition");
            float[] f2 = raw.TelFloatArray("CarIdxF2Time");
            bool[] onPit = raw.TelBoolArray("CarIdxOnPitRoad");

            p.SetProp("CAS.ProAm.Active", _paActive);
            p.SetProp("CAS.Me.ProAm", PaOf(me));
            p.SetProp("CAS.Me.ProAmColor", ProAmRoster.Color(PaOf(me)));
            p.SetProp("CAS.Me.ClassPosition", At(classPos, me));

            var myCar = f.Me;
            if (myCar == null || me < 0 || me >= pct.Length || At(surf, me) < 0 || myCar.IsSpectator)
            {
                foreach (var s in Slots) Clear(p, "CAS." + s + ".");
                return;
            }

            double myLapS = myCar.ClassEstLap > 20 ? myCar.ClassEstLap
                : (data.NewData.BestLapTime.TotalSeconds > 20 ? data.NewData.BestLapTime.TotalSeconds : 100);
            double myProg = At(lap, me) + pct[me];

            // ---- on track ----
            int behind = -1, ahead = -1;
            double dBehind = -1, dAhead = 1;
            foreach (var c in f.Racers)
            {
                int i = c.CarIdx;
                if (i == me || i >= pct.Length || At(surf, i) < 0) continue;
                double d = RaceLogic.TrackDelta(pct[me], pct[i]);
                if (d < 0 && d > dBehind) { dBehind = d; behind = i; }
                if (d >= 0 && d < dAhead) { dAhead = d; ahead = i; }
            }
            Publish(p, "CAS.Behind.", f, behind, behind < 0 ? 0 : -dBehind * myLapS, myProg, lap, pct, classPos, onPit, myCar);
            Publish(p, "CAS.Ahead.", f, ahead, ahead < 0 ? 0 : dAhead * myLapS, myProg, lap, pct, classPos, onPit, myCar);

            // ---- in the race, same class ----
            int myPos = At(classPos, me);
            int rb = -1, ra = -1;
            if (myPos > 0)
            {
                foreach (var c in f.Racers)
                {
                    if (c.CarIdx == me || c.ClassId != myCar.ClassId) continue;
                    int cp = At(classPos, c.CarIdx);
                    if (cp == myPos + 1) rb = c.CarIdx;
                    if (cp == myPos - 1) ra = c.CarIdx;
                }
            }
            Publish(p, "CAS.RaceBehind.", f, rb, F2Gap(f2, me, rb), myProg, lap, pct, classPos, onPit, myCar);
            Publish(p, "CAS.RaceAhead.", f, ra, F2Gap(f2, me, ra), myProg, lap, pct, classPos, onPit, myCar);
        }

        private string PaOf(int idx) => _pa.TryGetValue(idx, out var s) ? s : "";

        private static double F2Gap(float[] f2, int a, int b)
        {
            if (b < 0 || a < 0 || a >= f2.Length || b >= f2.Length) return double.NaN;
            if (f2[a] <= 0 && f2[b] <= 0) return double.NaN;   // before the first line
            return Math.Abs(f2[a] - f2[b]);
        }

        private void Publish(CASPlugin p, string b, FieldInfo f, int idx, double gap, double myProg,
            int[] lap, float[] pct, int[] classPos, bool[] onPit, CarInfo myCar)
        {
            if (idx < 0 || !f.Cars.TryGetValue(idx, out var c)) { Clear(p, b); return; }
            double prog = At(lap, idx) + (idx < pct.Length ? pct[idx] : 0);
            string pa = PaOf(idx);
            bool faster = c.ClassId != myCar.ClassId && c.ClassEstLap > 20 && myCar.ClassEstLap > 20
                          && c.ClassEstLap < myCar.ClassEstLap * 0.99;
            p.SetProp(b + "Valid", true);
            p.SetProp(b + "Name", f.TeamRacing && c.Team != "" ? c.Team : c.Name);
            p.SetProp(b + "Number", c.Number);
            p.SetProp(b + "ProAm", pa);
            p.SetProp(b + "ProAmColor", ProAmRoster.Color(pa));
            p.SetProp(b + "ClassName", c.ClassName);
            p.SetProp(b + "ClassColor", c.ClassColor == "" ? "#00000000" : c.ClassColor);
            p.SetProp(b + "Gap", double.IsNaN(gap) ? 0.0 : Math.Round(gap, 1));
            p.SetProp(b + "GapText", double.IsNaN(gap) ? "" : RaceLogic.GapText(gap));
            p.SetProp(b + "IRating", c.IRating);
            p.SetProp(b + "InPit", idx < onPit.Length && onPit[idx]);
            p.SetProp(b + "Faster", faster);
            p.SetProp(b + "Lapping", prog - myProg >= 0.5);
            p.SetProp(b + "Lapped", myProg - prog >= 0.5);
            p.SetProp(b + "Position", At(classPos, idx));
        }

        private static void Clear(CASPlugin p, string b)
        {
            p.SetProp(b + "Valid", false);
            p.SetProp(b + "Name", "");
            p.SetProp(b + "Number", "");
            p.SetProp(b + "ProAm", "");
            p.SetProp(b + "ProAmColor", "#00000000");
            p.SetProp(b + "ClassName", "");
            p.SetProp(b + "ClassColor", "#00000000");
            p.SetProp(b + "Gap", 0.0);
            p.SetProp(b + "GapText", "");
            p.SetProp(b + "IRating", 0);
            p.SetProp(b + "InPit", false);
            p.SetProp(b + "Faster", false);
            p.SetProp(b + "Lapping", false);
            p.SetProp(b + "Lapped", false);
            p.SetProp(b + "Position", 0);
        }

        private static int At(int[] a, int i) => i >= 0 && i < a.Length ? a[i] : 0;
    }
}
