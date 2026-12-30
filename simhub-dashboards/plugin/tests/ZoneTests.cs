using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using CASCommunity.Core;

/// <summary>Start zones: a field in pairs behind the pace car, 15 Hz (as in racecontrol/test_formation.py).</summary>
static class ZoneTests
{
    class Lap
    {
        public StartZones Z = new StartZones();
        public double L = 4239, V = 80, InM = 300, T = 100, Pc;
        public Dictionary<int, double> Pos = new();
        public Dictionary<int, double> X = new();
        public List<(int zone, double togo)> Zones = new();
        public bool PaceIn;
        public Lap(int n = 10, double start = -0.003, double length = 4239)
        {
            L = length;
            for (int i = 0; i < n; i++) { Pos[i] = start - 10.0 * (i / 2) / L; X[i] = 0; }
            Pc = start + 30 / L;
        }
        public double Togo => (1 - Pos[0]) * L;
        public void Frame()
        {
            Z.Update(true, T, L, Pos.ToDictionary(p => p.Key, p => (double)(float)(p.Value - Math.Floor(p.Value))), PaceIn ? null : (float)(Pc - Math.Floor(Pc)), true);
            if (Zones.Count == 0 || Zones[^1].zone != Z.Zone) Zones.Add((Z.Zone, Z.ToGo));
        }
        public Lap Drive(double until, Func<int, double, double> extra = null)
        {
            if (Zones.Count == 0) Frame();
            while (Togo > until)
            {
                double dt = 4 / 60.0, d = 8 * 3.6 * dt, m = Togo;
                T += dt;
                if (m <= InM) PaceIn = true;
                foreach (int i in Pos.Keys.ToList())
                {
                    double want = Math.Max(extra?.Invoke(i, m) ?? 0, -V);
                    X[i] += Math.Max(-d, Math.Min(d, want - X[i]));
                    Pos[i] += (V + X[i]) / 3.6 * dt / L;
                }
                Pc += V / 3.6 * dt / L;
                Frame();
            }
            return this;
        }
        public string Seq => string.Join(" ", Zones.Select(z => z.zone + ":" + Math.Round(z.togo / 10) * 10));
    }

    static string Num(int i) => (i + 1).ToString();

    public static void All(Action<bool, string> Ok)
    {
        var a = new Lap().Drive(20);
        Ok(a.Seq == "4:4250 3:1500 2:750 1:290", "ZN1 zones of a full lap: " + a.Seq);
        Ok(new Lap(start: 1 - 1063 / 4801.0, length: 4801).Drive(20).Seq == "3:1060 2:750 1:290", "ZN2 Motegi: no zone 4, double file at once");
        Ok(new Lap(start: 1 - 2185 / 5793.0, length: 5793).Drive(20).Seq.StartsWith("3:21") && new Lap(start: 1 - 2310 / 5793.0, length: 5793).Drive(20).Seq.StartsWith("4:23"), "ZN2b zone 4 needs 800 m");
        Ok(new Lap(start: 1 - 2849 / 13626.0, length: 13626).Drive(20).Seq == "4:2850 3:1500 2:750 1:290", "ZN3 Le Mans");

        a = new Lap().Drive(2000);
        a.Z.Next(0, out int nz, out double nm);
        Ok(nz == 3 && Math.Abs(nm - 500) < 5, $"ZN4 zone 3 in 500 m: {nz} {nm:0}");
        var t = ZoneText.Make(a.Z, a.Z.PlaceOf(4), 60, Num, true);
        Ok(t.Next == "Zone 3 in 510 m" && t.Title == "Reifen anwärmen" && t.Place == "" && t.Speed == "", "ZN5 zone 4 text: " + t.Next + "|" + t.Place + "|" + t.Speed);
        a.Drive(1200);
        t = ZoneText.Make(a.Z, a.Z.PlaceOf(4), 95, Num, true);
        Ok(t.Place == "Reihe 3 hinter #3 + #4" && t.Speed == "" && a.Z.SpeedState(0, 130) == 0 && a.Z.SpeedState(0, 20) == 0, "ZN6 zone 3: place to take, speed is not checked: " + t.Place + "|" + t.Speed);
        a.Drive(500);
        Ok(a.Z.Zone == 2 && a.Pos.Keys.All(i => a.Z.PlaceOf(i).State == 1), "ZN7 zone 2: everybody in his place");
        Ok(a.Z.SpeedState(0, 88) == 1 && a.Z.SpeedState(0, 92) == 2 && a.Z.SpeedState(0, 65) == 3, "ZN8 zone 2: 88 fine, 92 too fast, 65 close up");
        t = ZoneText.Make(a.Z, a.Z.PlaceOf(0), 92, Num, false);
        Ok(t.Place == "Row 1 at the front" && t.Speed == "92 km/h – too fast, max 90" && t.Next == "Start line in 490 m", "ZN9 English: " + t.Place + "|" + t.Speed + "|" + t.Next);
        a.Drive(100);
        Ok(a.Z.Zone == 1 && a.Z.SpeedState(0, 88) == 1 && a.Z.SpeedState(0, 92) == 2 && a.Z.SpeedState(0, 72) == 1 && a.Z.SpeedState(0, 65) == 3 && ZoneText.Make(a.Z, a.Z.PlaceOf(0), 65, Num, true).Speed == "65 km/h – zu langsam, min 70", "ZN10 zone 1: +- 10 km/h: " + ZoneText.Make(a.Z, a.Z.PlaceOf(0), 65, Num, true).Speed);

        a = new Lap().Drive(520, (i, m) => i == 4 && m > 560 && m < 640 ? 30 : 0);
        a.Z.PlaceOf(4);
        a.Drive(480);
        var p = a.Z.PlaceOf(4);
        t = ZoneText.Make(a.Z, p, 80, Num, true);
        Ok(p.State == 2 && p.Kind == "overtake" && p.Counts && (p.Other == 2 || p.Other == 3) && t.Place == "Vor #" + Num(p.Other) + " – zurückfallen", "ZN11 I overtook: " + t.Place);
        p = a.Z.PlaceOf(p.Other);
        Ok(p.State == 2 && p.Kind == "passed" && !p.Counts, "ZN12 the other one sees who is ahead of him");

        a = new Lap().Drive(420, (i, m) => i == 2 && m < 650 ? -80 : 0);
        p = a.Z.PlaceOf(2);
        t = ZoneText.Make(a.Z, p, 0, Num, true);
        Ok(p.State == 3 && t.Place == "Zurück in Reihe 2" && t.Rule.StartsWith("Platz verloren"), "ZN13 spun in zone 2: may go back: " + t.Place);
        Ok(new[] { 0, 1, 3, 4, 5, 6, 7, 8, 9 }.All(i => a.Z.PlaceOf(i).State == 1), "ZN14 the others did nothing wrong");
        Ok(string.Join(",", a.Z.PlaceOf(4).Before.Select(Num)) == "4", "ZN15 row 3 now has only #4 before it, the place beside it stays empty");
        a.Drive(330, (i, m) => i == 2 ? -80 : i == 4 && m < 415 && m > 330 ? 12 : 0);
        p = a.Z.PlaceOf(4);
        Ok(p.State == 2 && p.Kind == "close" && p.Other == 3, "ZN16 closing up into the empty place: " + p.Kind);
        a.Drive(100, (i, m) => i == 2 ? -80 : 0);
        t = ZoneText.Make(a.Z, a.Z.PlaceOf(2), 0, Num, true);
        Ok(a.Z.PlaceOf(2).Row == 0 && t.Place == "Ans Ende des Feldes", "ZN17 zone 1: end of the field: " + t.Place);
        a.Z.Update(false, a.T + 1, a.L, a.Pos, null, false);
        Ok(a.Z.Zone == 0, "ZN18 green: gone");
        a = new Lap();
        foreach (int i in a.Pos.Keys.ToList()) a.Pos[i] = 0.3 - 0.0067 * i - 0.0013 * (i * i % 7);
        a.Drive(500);
        Ok(!a.Z.GridOk && a.Z.Zone == 2 && a.Z.PlaceOf(4).State == 0, "ZN19 SimHub started in the lap: zones yes, places no");
        Ok(new Lap(1).Drive(20).Seq.EndsWith("1:290"), "ZN20 one car");

        // every car by its own distance, closing up is allowed (0.12.0)
        a = new Lap(9).Drive(730);
        Ok(a.Z.Zone == 2 && a.Z.ZoneOf(0) == 2 && a.Z.ZoneOf(8) == 3 && a.Z.SpeedState(8, 130) == 0 && a.Z.SpeedState(0, 130) == 2, "ZN21 the last car is not in zone 2 yet");
        t = ZoneText.Make(a.Z, a.Z.PlaceOf(8), 130, Num, true);
        Ok(t.Title == "Formation bilden" && t.Next.StartsWith("Zone 2 in ") && t.Speed == "", "ZN22 its overlay says so: " + t.Title + "|" + t.Next);
        a = new Lap(9); a.Pos[8] -= 100 / a.L; a.Drive(500);
        t = ZoneText.Make(a.Z, a.Z.PlaceOf(8), 120, Num, true);
        Ok(a.Z.SpeedState(8, 120) == 1 && t.Speed == "120 km/h – aufschließen erlaubt" && a.Z.SpeedState(6, 120) == 2, "ZN23 closing up a gap: " + t.Speed);
        a = new Lap().Drive(500, (i, m) => i < 2 && m < 600 ? 30 : 0);
        t = ZoneText.Make(a.Z, a.Z.PlaceOf(2), 108, Num, false);
        Ok(a.Z.SpeedState(0, 110) == 2 && a.Z.SpeedState(2, 108) == 1, "ZN24 the front row is too fast, the next only follows: " + t.Speed);
        a = new Lap(9).Drive(200, (i, m) => i == 8 ? 0 : 0);
        Ok(a.Z.ZoneOf(8) == 1 && a.Z.ZoneOf(0) == 1, "ZN25 zone 1 is one moment for all");

        string dump = Environment.GetEnvironmentVariable("ZONE_DUMP");      // states for a preview picture
        if (!string.IsNullOrEmpty(dump))
        {
            var o = new List<string>();
            void Shot(Lap l, int me, double kmh, bool de)
            {
                var pl = l.Z.PlaceOf(me); var x = ZoneText.Make(l.Z, pl, kmh, Num, de); int zn = l.Z.ZoneOf(me);
                o.Add(System.Text.Json.JsonSerializer.Serialize(new Dictionary<string, object> {
                    ["CASPlugin.CAS.Active"] = true, ["CASPlugin.CAS.Zone.Show"] = zn > 0, ["CASPlugin.CAS.Zone.Zone"] = zn,
                    ["CASPlugin.CAS.Zone.Color"] = StartZones.Color(zn), ["CASPlugin.CAS.Zone.Title"] = x.Title, ["CASPlugin.CAS.Zone.Next"] = x.Next,
                    ["CASPlugin.CAS.Zone.Rule"] = x.Rule, ["CASPlugin.CAS.Zone.PlaceState"] = x.PlaceState, ["CASPlugin.CAS.Zone.PlaceText"] = x.Place,
                    ["CASPlugin.CAS.Zone.SpeedState"] = x.SpeedState, ["CASPlugin.CAS.Zone.SpeedText"] = x.Speed }));
            }
            Shot(new Lap().Drive(2700), 4, 90, true); Shot(new Lap().Drive(1100), 4, 91, true);
            Shot(new Lap().Drive(500), 4, 83, true); Shot(new Lap().Drive(500), 0, 88, true);
            Shot(new Lap().Drive(480, (i, m) => i == 4 && m > 560 && m < 640 ? 30 : 0), 4, 72, true); Shot(new Lap().Drive(500), 3, 70, true);
            Shot(new Lap().Drive(420, (i, m) => i == 2 && m < 650 ? -80 : 0), 2, 0, true);
            Shot(new Lap().Drive(100), 5, 82, true); Shot(new Lap().Drive(100, (i, m) => i == 2 && m < 650 ? -80 : 0), 2, 60, true);
            Shot(new Lap().Drive(500), 4, 83, false); Shot(new Lap().Drive(330, (i, m) => i == 2 && m < 650 ? -80 : i == 4 && m < 415 ? 12 : 0), 4, 88, false);
            File.WriteAllText(dump, "[" + string.Join(",", o) + "]");
        }

        // the same frames as iCASControl's own logic (scratch file, see racecontrol/test_formation.py)
        string f = Environment.GetEnvironmentVariable("ZONE_TRACE");
        if (string.IsNullOrEmpty(f)) return;
        foreach (var file in Directory.GetFiles(f, "*.txt").OrderBy(x => x))
        {
            var z = new StartZones(); int n = 0, bad = 0, badPlace = 0, badOwn = 0, badSpeed = 0, speeds = 0; string first = "";
            double L = 0;
            foreach (var l in File.ReadLines(file))
            {
                var c = l.Split(' ');
                if (L == 0) { L = double.Parse(c[0]); continue; }
                // t pace zone togo | idx:pct:offence ...
                var cars = c.Skip(4).Select(s => s.Split(':')).ToDictionary(s => int.Parse(s[0]), s => double.Parse(s[1]));
                double pc = double.Parse(c[1]);
                z.Update(true, double.Parse(c[0]), L, cars, pc >= 0 ? pc : null, true);
                n++;
                if (z.Zone != int.Parse(c[2]) || Math.Abs(z.ToGo - double.Parse(c[3])) > 1) { bad++; if (first == "") first = l.Substring(0, 60) + " / " + z.Zone + " " + z.ToGo; }
                foreach (var s in c.Skip(4).Select(s => s.Split(':')).Where(s => s.Length > 6))
                {
                    int i = int.Parse(s[0]), own = z.ZoneOf(i);
                    if ((own == 4 ? 3 : own) != int.Parse(s[4])) { badOwn++; continue; }
                    if (s[5] == "-") continue;
                    speeds++;
                    if (z.SpeedState(i, double.Parse(s[5])) != int.Parse(s[6])) badSpeed++;
                }
                if (z.Zone <= 2)
                    foreach (var s in c.Skip(4).Select(s => s.Split(':')))
                    {
                        var q = z.PlaceOf(int.Parse(s[0]));
                        string k = q.Kind == "overtake" || q.Kind == "close" ? q.Kind : "-";
                        if (k != s[2] && !(q.Kind == "lost" && s[2] == "close")) badPlace++;     // a lost car: the overlay says where he belongs
                        if ((s[3] == "1") != (q.Kind == "lost") && k == "-") badPlace++;
                    }
            }
            Ok(bad == 0 && badPlace == 0 && badOwn == 0 && badSpeed <= speeds / 500 && n > 100, $"ZT {Path.GetFileNameWithoutExtension(file)}: {n} frames, zone/distance differs {bad}, places differ {badPlace}, own zone {badOwn}, speed {badSpeed} of {speeds} {first}");
        }
    }
}
