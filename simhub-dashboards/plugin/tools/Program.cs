// Track maps vs reality. Many hand-made maps (OpenStreetMap / gpx.studio) begin up to 220 m away
// from iRacing's start/finish line, St. Petersburg even runs backwards - harmless for a map, but the
// pedal arrow would show the braking point in the wrong place. The race logs hold every car's lap
// position once a second = real speeds; the map's calculated speeds are moved along the lap until
// both fit best.   Writes ../Assets/track_sync.json {file: {shift_m, reverse, corr}}; the build puts
// it into the DLL.   dotnet run -c Release [-- <repo root>]
using CASCommunity.Core;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

var root = args.Length > 0 ? args[0] : Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "../../../../../.."));
var logs = Directory.GetFiles(Path.Combine(root, "logs"), "*_race.jsonl").OrderBy(x => x).ToArray();
var found = new List<(string file, string car, double shift, bool rev, double corr, double corr0, double rms, double len)>();
Parallel.ForEach(logs, new ParallelOptions { MaxDegreeOfParallelism = 6 }, f =>
{
    try { var r = One(f); if (r.HasValue) lock (found) found.Add(r.Value); }
    catch (Exception e) { Console.WriteLine(Path.GetFileName(f) + ": " + e.Message); }
});
var res = new SortedDictionary<string, object>();
foreach (var g in found.GroupBy(x => x.file).OrderBy(x => x.Key))
{
    var b = g.OrderByDescending(x => x.corr).First();
    res[g.Key] = new { shift_m = Math.Round(b.shift), reverse = b.rev, corr = Math.Round(b.corr, 2) };
    Console.WriteLine($"{g.Key,-28} {b.car,-26} as it is {b.corr0,5:0.00}  best {b.corr,5:0.00} at {b.shift,5:0} m{(b.rev ? " REVERSED" : "")}  rms {b.rms,3:0} km/h  races {g.Count()} shifts {string.Join(" ", g.Select(x => x.shift.ToString("0")))}");
}
Console.WriteLine($"mean corr {found.Average(x => x.corr):0.000}  mean rms {found.Average(x => x.rms):0.0} km/h");
if (!args.Contains("--dry"))
    File.WriteAllText(Path.Combine(root, "simhub-dashboards/plugin/Assets/track_sync.json"), JsonConvert.SerializeObject(res, Formatting.Indented) + "\n");

(string, string, double, bool, double, double, double, double)? One(string f)
{
    string track = ""; double official = 0;
    var best = new Dictionary<string, double>(); var cars = new Dictionary<string, string>();
    var pos = new List<(double t, JObject p)>();
    foreach (var l in File.ReadLines(f))
    {
        JObject e; try { e = JObject.Parse(l); } catch { continue; }
        switch ((string)e["type"])
        {
            case "session_start":
                track = (string)e["track_name"] ?? "";
                foreach (var d in e["drivers"] ?? new JArray()) cars[(string)d["car_idx"]] = (string)d["car"];
                break;
            case "lap":
                if ((double?)e["lap_time"] > 30) { var c = (string)e["car_idx"]; var x = (double)e["lap_time"]; if (!best.TryGetValue(c, out var o) || x < o) best[c] = x; }
                break;
            case "pos": pos.Add(((double)e["t"], (JObject)e["p"])); break;
        }
    }
    var file = TrackMaps.FileOf(track); var map = Path.Combine(root, "tracks", file + ".json");
    if (pos.Count < 300 || best.Count == 0 || !File.Exists(map)) return null;
    var k = TrackMaps.Curvature(File.ReadAllText(map), official, out double L);
    if (k == null) return null;
    var fast = best.OrderBy(x => x.Value).First();
    var top = best.Where(x => x.Value < fast.Value * 1.01).OrderBy(x => x.Value).Take(8).Select(x => x.Key).ToList();
    // real speed (70th percentile: traffic and mistakes are slower) per 1 % of the lap
    var bins = Enumerable.Range(0, 100).Select(_ => new List<double>()).ToArray();
    for (int i = 1; i < pos.Count; i++)
    {
        double dt = pos[i].t - pos[i - 1].t; if (dt < 0.5 || dt > 2.1) continue;
        foreach (var c in top)
        {
            var a = pos[i - 1].p[c]; var z = pos[i].p[c]; if (a == null || z == null) continue;
            double d = (double)z - (double)a; if (d <= 0 || d > 0.1) continue;
            bins[(int)Math.Min(99, ((double)a + d / 2) * 100)].Add(d * L / dt);
        }
    }
    var real = bins.Select(b => { if (b.Count < 4) return double.NaN; b.Sort(); return b[(int)(b.Count * 0.7)]; }).ToArray();
    if (real.Count(x => !double.IsNaN(x)) < 80 || real.Where(x => !double.IsNaN(x)).Max() > 105) return null;   // 378 km/h = a map of the wrong length
    var fw = Fit(SpeedPlan.FromMap(k, L, fast.Value * 1.005), real, L);
    var rv = Fit(SpeedPlan.FromMap(k.Reverse().Select(q => -q).ToArray(), L, fast.Value * 1.005), real, L);
    bool rev = rv.corr > fw.corr + 0.15; var r = rev ? rv : fw;
    return (file, cars.GetValueOrDefault(fast.Key, ""), r.shift, rev, r.corr, fw.corr0, r.rms, L);
}

(double shift, double corr, double corr0, double rms) Fit(SpeedPlan p, double[] real, double L)
{
    const int Steps = 500; int n = p.N;
    (double shift, double corr, double corr0, double rms) b = (0, -2, 0, 0);
    for (int s = -Steps / 2; s < Steps / 2; s++)
    {
        double a1 = 0, a2 = 0, a3 = 0, a4 = 0, a5 = 0, se = 0; int c = 0;
        for (int i = 0; i < 100; i++)
        {
            double o = real[i]; if (double.IsNaN(o)) continue;
            double pc = (i + 0.5) / 100 + (double)s / Steps, h = o * 0.5 / L, q = 0;       // mean over the same second
            for (int j = -5; j <= 5; j++) q += 1 / p.V[((int)Math.Floor((pc + h * j / 5) * n) % n + n) % n];
            double m = 11 / q; a1 += o; a2 += m; a3 += o * o; a4 += m * m; a5 += o * m; se += (m - o) * (m - o); c++;
        }
        double cc = (a5 - a1 * a2 / c) / Math.Sqrt((a3 - a1 * a1 / c) * (a4 - a2 * a2 / c));
        if (s == 0) b.corr0 = cc;
        if (cc > b.corr) { b.shift = s * L / Steps; b.corr = cc; b.rms = 3.6 * Math.Sqrt(se / c); }
    }
    return b;
}
