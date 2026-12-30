using System; using System.Collections.Generic; using System.IO; using System.IO.Compression; using System.Linq;
using CASCommunity.Core;

/// <summary>Pedal arrow: a simulated driver who sees nothing but the arrow has to get round real tracks.</summary>
static class PedalTests
{
    static string Root()
    {
        var d = new DirectoryInfo(AppContext.BaseDirectory);
        while (d != null && !Directory.Exists(Path.Combine(d.FullName, "tracks"))) d = d.Parent;
        return d?.FullName;
    }

    static MemoryStream Zip(string root)
    {
        var m = new MemoryStream();
        using (var z = new ZipArchive(m, ZipArchiveMode.Create, true))
        {
            foreach (var f in new[] { "monza_full", "spa_2024_up", "zolder_gp", "stpete", "zolder_grandprix", "nurburgring_gp", "spielberg_gp", "lemans_full" })
                z.CreateEntryFromFile(Path.Combine(root, "tracks", f + ".json"), f + ".json");
            z.CreateEntryFromFile(Path.Combine(root, "simhub-dashboards/plugin/Assets/track_sync.json"), "track_sync.json");
        }
        m.Position = 0; return m;
    }

    class Run { public double Time, Over, OverAt; public int Flips; public double RedShare, WhiteBefore; public SpeedPlan Lap; public string Note; public double AngleErr; }

    /// <summary>Two laps with the arrow only (reaction 0.15 s); the second one counts.</summary>
    static Run Drive(SpeedPlan plan, SpeedPlan limit, double hz, double startV)
    {
        var c = new CornerCoach(); var rec = new LapRecorder(); var r = new Run();
        double L = plan.Length, s = 0, v = startV, t = 100, foot = 0; int lap = 0; double t0 = 0;
        var delay = new Queue<double>(); int late = (int)Math.Round(0.15 * hz); double dt = 1 / hz; int red = 0, all = 0; string last = "";
        for (int i = 0; i < 600 * hz * 2; i++)
        {
            double pct = s / L;
            var a = c.Advise(plan, pct, v, t);
            var got = rec.Add(pct, t, v, Math.Max(0, foot), Math.Max(0, -foot), 0, true, false, L); if (got != null) r.Lap = got;
            delay.Enqueue(a.Pedal); double see = delay.Count > late ? delay.Dequeue() : 0;
            foot += (see - foot) * (1 - Math.Exp(-dt / 0.05));
            int cell = (int)(pct * plan.N) % plan.N;
            double eng = Math.Min(7.8, 290 / Math.Max(v, 5)), acc = foot > 0 ? foot * eng : foot * 0.65 * (13 + 0.002 * v * v) - 0.7;
            v = Math.Max(3, v + (acc - 290.0 / (72.0 * 72 * 72) * v * v) * dt);
            if (lap == 2)
            {
                double lim = limit.V[(int)(pct * limit.N) % limit.N];
                if (Math.Abs(limit.Curv[(int)(pct * limit.N) % limit.N]) > 1.0 / 250 && v / lim > r.Over) { r.Over = v / lim; r.OverAt = s; }
                string col = a.Pedal > 0.05 ? "G" : a.Pedal < -0.05 ? "R" : "W"; all++; if (col == "R") red++;
                if (col != "W" && last != "" && col != last) r.Flips++;
                if (col != "W") last = col;
            }
            s += v * dt; t += dt;
            if (s >= L) { s -= L; lap++; if (lap == 2) t0 = t; if (lap == 3) { r.Time = t - t0; break; } }
        }
        r.RedShare = (double)red / Math.Max(1, all); r.Note = rec.Note;
        return r;
    }

    /// <summary>The copy in CLS. PEDAL_CLS=http://127.0.0.1:5999 = against a local CLS
    /// (token cls_rl_test = the driver, seeded), else a small stand-in.</summary>
    static void Cloud(Action<bool, string> ok, SpeedPlan good)
    {
        var m = new LapMeta { Setup = "Sprint_v3", Modified = true, FuelL = 34.24, TrackC = 28.4, Wetness = 4, CustId = 7, At = "2026-12-27T10:00:00.0000000Z" };
        good.Meta = m;
        var back = SpeedPlan.FromJson(good.ToJson(), 4000);
        ok(back.Meta.Text() == m.Text() && m.Text().StartsWith("setup Sprint_v3 (modified), 34.2 l, track 28 °C, lightly wet, 27.12.2026"), "PH1 details kept: " + back.Meta?.Text());
        ok(back.Meta.CustId == 7 && double.IsNaN(back.Meta.AirC), "PH2 owner, unknown temperature stays unknown");
        var old = Newtonsoft.Json.Linq.JObject.Parse(good.ToJson()); old.Remove("meta");
        ok(SpeedPlan.FromJson(old.ToString(), 4000)?.Meta == null, "PH3 a lap of 0.6 still loads");

        var db = new Dictionary<string, string>(); var gone = new List<double>(); int posts = 0; string url = Environment.GetEnvironmentVariable("PEDAL_CLS");
        LapCloud C(string token) => new LapCloud { Send = (method, path, body) => {
            if (method == "POST") posts++;
            if (!string.IsNullOrEmpty(url)) return new ClsClient { BaseUrl = url }.SendAuthAsync(method, path, body, token, default);
            if (token != "cls_rl_test") return System.Threading.Tasks.Task.FromResult((401, "{}"));
            string key = path.Split(new[] { "&mine=", "&have=" }, StringSplitOptions.None)[0];
            if (method == "POST") { var o = Newtonsoft.Json.Linq.JObject.Parse(body); key = LapCloud.Path + new LapSlot { Track = (string)o["track"], Car = (string)o["car"], Wet = (bool)o["wet"] }.Query; db[key] = o["lap"].ToString(); }
            if (method == "DELETE" && db.TryGetValue(key, out var dl)) { gone.Add((double)Newtonsoft.Json.Linq.JObject.Parse(dl)["lapTime"]); db.Remove(key); }
            return System.Threading.Tasks.Task.FromResult((200, "{\"ok\":true,\"lap\":" + (db.TryGetValue(key, out var l) ? l : "null") + ",\"deleted\":" + Newtonsoft.Json.JsonConvert.SerializeObject(gone) + "}"));
        } };
        var c = C("cls_rl_test"); var dry = new LapSlot { Track = "spa_2024_up", Car = "porsche992cup" }; var wet = dry; wet.Wet = true;
        LapCloud.Result Sync(LapSlot s, SpeedPlan p, bool may = true) => c.Sync(s, p, may, 4000).GetAwaiter().GetResult();
        var r = Sync(dry, null); ok(r.Ok && r.Faster == null && posts == 0, "PI1 nothing in CLS, nothing here: " + r.Note);
        r = Sync(dry, good, false); ok(r.Ok && posts == 0, "PI2 somebody else's lap is not sent");
        r = Sync(dry, good); ok(r.Ok && posts == 1 && r.Note == "saved in CLS", "PI3 my lap is sent: " + r.Note);
        r = Sync(dry, good); ok(r.Ok && posts == 1 && r.Faster == null, "PI4 the same lap is not sent again");
        r = Sync(dry, null); var got = r.Faster == null ? null : SpeedPlan.FromJson(r.Faster, 4000);
        ok(got != null && Math.Abs(got.LapTime - good.LapTime) < 1e-6 && got.N == good.N && got.Meta.Text() == m.Text(), "PI5 another PC loads it with its details: " + got?.Meta?.Text());
        r = Sync(wet, null); ok(r.Ok && r.Faster == null, "PI6 rain is separate");
        var slow = SpeedPlan.FromJson(good.ToJson(), 4000); slow.LapTime += 1; var fast = SpeedPlan.FromJson(good.ToJson(), 4000); fast.LapTime -= 1;
        r = Sync(dry, slow); ok(r.Faster != null && posts == 1, "PI7 CLS has the faster lap: loaded, not overwritten");
        r = Sync(dry, fast); ok(r.Ok && r.Faster == null && posts == 2 && SpeedPlan.FromJson(Sync(dry, null).Faster, 4000).LapTime == fast.LapTime, "PI8 mine is faster: replaces it");
        ok(c.Delete(dry).GetAwaiter().GetResult().Ok && Sync(dry, null).Faster == null, "PI9 forget deletes it in CLS too");
        r = Sync(dry, fast); ok(r.Ok && r.DropMine && posts == 2, "PI11 a deleted lap does not come back from this PC: " + r.Note);
        var newer = SpeedPlan.FromJson(good.ToJson(), 4000); newer.LapTime -= 0.5;
        r = Sync(dry, newer); ok(r.Ok && !r.DropMine && posts == 3 && Sync(dry, newer).Note == "saved in CLS", "PI12 a new lap after deleting is taken: " + r.Note);
        if (!string.IsNullOrEmpty(url))       // the seed gives this driver a team mate's lap as template on "tpl_track"
        {
            var ts = new LapSlot { Track = "tpl_track", Car = "porsche992cup" };
            var mate = C("cls_rl_mate"); mate.Sync(ts, good, true, 4000).GetAwaiter().GetResult();
            r = Sync(ts, null); var tp = r.Template == null ? null : SpeedPlan.FromJson(r.Template, 4000);
            ok(r.TemplateName == "Mia Mate" && tp != null && Math.Abs(tp.LapTime - good.LapTime) < 1e-6 && r.Faster == null, "PJ1 the team mate's lap is the template, not my lap: " + r.TemplateName);
            var again = c.Sync(ts, null, true, 4000, r.TemplateId).GetAwaiter().GetResult();
            ok(again.TemplateId == r.TemplateId && again.Template == null, "PJ2 not sent twice");
            mate.Sync(ts, fast, true, 4000).GetAwaiter().GetResult();
            again = c.Sync(ts, null, true, 4000, r.TemplateId).GetAwaiter().GetResult();
            ok(again.Template != null && again.TemplateId != r.TemplateId, "PJ3 the mate got faster: new template");
            ok(C("cls_rl_out").Sync(ts, null, true, 4000).GetAwaiter().GetResult().TemplateId == "", "PJ4 a driver outside the team gets none");
        }
        c = C("wrong"); r = Sync(dry, good); ok(!r.Ok && r.Note.Contains("connect again"), "PI10 unknown key: " + r.Note);
    }

    /// <summary>The race engineer: known changes to one bend have to come back with place, amount and cause.</summary>
    static void Engineer(Action<bool, string> ok, SpeedPlan p)
    {
        SpeedPlan Copy() { var q = SpeedPlan.FromJson(p.ToJson(), p.Length); q.Bends = p.Bends; return q; }
        void Time(SpeedPlan q) => q.LapTime = q.V.Sum(x => q.Ds / x);
        var refLap = Copy(); Time(refLap); int n = p.N;
        ok(LapEngineer.Compare(refLap, refLap).All(b => Math.Abs(b.Delta) < 1e-9 && b.Why == ""), "PK1 same lap: nothing");
        // the hardest braking zone of the lap: brake 40 m earlier (speed curve of the braking pulled forward)
        int slow = 0; double drop = 0;
        for (int i = 60; i < n - 60; i++) if (refLap.V[i - 40] - refLap.V[i] > drop) { drop = refLap.V[i - 40] - refLap.V[i]; slow = i; }
        int start = slow; while (refLap.Pedal[start - 1] < -0.08) start--; int end = slow; while (refLap.Pedal[end + 1] < -0.08) end++;
        var early = Copy(); int sh = (int)Math.Round(40 / p.Ds);
        for (int i = start - sh; i <= end; i++) { int j = Math.Min(end, i + sh); early.V[i] = refLap.V[j]; early.Pedal[i] = refLap.Pedal[j]; }
        Time(early);
        var rep = LapEngineer.Compare(refLap, early); var worst = rep.OrderByDescending(b => b.Delta).First();
        ok(Math.Abs(rep.Sum(b => b.Delta) - (early.LapTime - refLap.LapTime)) < 0.02, $"PK2 the bends add up to the lap: {rep.Sum(b => b.Delta):0.000} / {early.LapTime - refLap.LapTime:0.000}");
        ok(worst.Why == "brake-early" && Math.Abs(worst.Amount - 40) <= 8 && worst.Delta > 0.9 * (early.LapTime - refLap.LapTime), $"PK3 braked 40 m early: {worst.Why} {worst.Amount:0} m, {worst.Delta:0.000} s, bend {worst.From}-{worst.To}");
        string de = LapEngineer.Say(refLap, early, rep, "", true), en = LapEngineer.Say(refLap, early, rep, "Mia Mate", false);
        ok(de.Contains("langsamer als deine Bestzeit") && de.Contains("zu früh gebremst") && de.Contains("Verloren: Kurve"), "PK4 " + de);
        ok(en.Contains("slower than Mia Mate") && en.Contains("too early on the brakes"), "PK5 " + en);
        ok(LapEngineer.Say(early, refLap, LapEngineer.Compare(early, refLap), "", true).Contains("später gebremst"), "PK6 " + LapEngineer.Say(early, refLap, LapEngineer.Compare(early, refLap), "", true));
        // 10 km/h slower through another bend
        var b2 = p.Bends.Where(b => b.Exit > b.Entry && Math.Abs(b.Entry * n - slow) > n / 5).OrderByDescending(b => b.TurnDeg).First();
        var mid = Copy(); for (int i = (int)(b2.Entry * n) - 5; i <= (int)(b2.Exit * n) + 5; i++) mid.V[i] -= 10 / 3.6; Time(mid);
        var r2 = LapEngineer.Compare(refLap, mid).OrderByDescending(b => b.Delta).First();
        ok(r2.Why == "slow-mid" && Math.Abs(r2.Amount - 10) < 2 && r2.From <= b2.Num && r2.To >= b2.Num, $"PK7 10 km/h slower in bend {b2.Num}: {r2.Why} {r2.Amount:0.0}, bend {r2.From}-{r2.To}");
        var cool = Copy(); for (int i = 0; i < n; i++) cool.V[i] *= 0.9; Time(cool);
        ok(LapEngineer.Say(refLap, cool, LapEngineer.Compare(refLap, cool), "", true) == "", "PK8 no word after a slow lap");
        // the other lap sampled differently
        var fine = Copy(); fine.V = Enumerable.Range(0, 2 * n).Select(i => refLap.V[i / 2]).ToArray(); fine.Pedal = Enumerable.Range(0, 2 * n).Select(i => refLap.Pedal[i / 2]).ToArray();
        ok(LapEngineer.Compare(refLap, fine).All(b => Math.Abs(b.Delta) < 0.03), "PK9 another grid");
        var dump = Environment.GetEnvironmentVariable("PEDAL_DUMP");
        if (!string.IsNullOrEmpty(dump)) { File.WriteAllText(Path.Combine(dump, "lapA.json"), early.ToJson()); File.WriteAllText(Path.Combine(dump, "lapB.json"), refLap.ToJson()); }
        Console.WriteLine("  engineer: " + de);
    }

    /// <summary>Drives a stored lap (its speeds and pedals) and collects what the engineer says: (position m, s, words).</summary>
    static List<(double S, double T, string Say)> Feed(CornerTips c, SpeedPlan q, double hz, ref double t, double from = 0, double to = 1, bool de = true, List<string> texts = null)
    {
        var said = new List<(double, double, string)>(); double s = from * q.Length;
        while (s < to * q.Length)
        {
            int i = Math.Min(q.N - 1, (int)(s / q.Ds)); double v = q.V[i], ped = q.Pedal[i];
            var w = c.Tick(s / q.Length, v, Math.Max(0, ped), Math.Max(0, -ped), t, de);
            if (w != "") said.Add((s, t, w));
            if (texts != null && c.Text != "" && (texts.Count == 0 || texts[texts.Count - 1] != c.Text)) texts.Add(c.Text);
            s += v / hz; t += 1 / hz;
        }
        return said;
    }

    /// <summary>The lap with one braking zone (cells start..end) begun m metres early.</summary>
    static SpeedPlan EarlyAt(SpeedPlan p, int start, double m)
    {
        var q = SpeedPlan.FromJson(p.ToJson(), p.Length); q.Bends = p.Bends; int sh = (int)Math.Round(m / p.Ds), end = start; while (p.Pedal[end + 1] < -0.08) end++;
        for (int i = start - sh; i <= end; i++) { int j = Math.Min(end, i + sh); q.V[i] = p.V[j]; q.Pedal[i] = p.Pedal[j]; }
        q.LapTime = q.V.Sum(x => q.Ds / x); return q;
    }

    static void Tips(Action<bool, string> ok, SpeedPlan p, string name)
    {
        var r = SpeedPlan.FromJson(p.ToJson(), p.Length); r.Bends = p.Bends; r.LapTime = r.V.Sum(x => r.Ds / x);
        // braking zones out of a long straight, not at the line
        var zones = Enumerable.Range(60, r.N - 160).Where(i => r.Pedal[i] < -0.3 && r.Pedal[i - 1] >= -0.3 && r.V[i] > 60).Select(i => { while (r.Pedal[i - 1] < -0.08) i--; return i; }).Distinct()
            .Where(i => Enumerable.Range((int)(30 / r.Ds), (int)(120 / r.Ds)).All(o => i - o > 0 && r.Pedal[i - o] > 0.3)).ToList();
        double M = r.Length > 10000 ? 60 : 30;       // metres too early, enough to cost time at Le Mans speeds
        int z = zones[zones.Count / 2]; double zm = z * r.Ds;
        foreach (var hz in new[] { 60.0, 10.0 })
        {
            var slow = EarlyAt(r, z, M); var half = EarlyAt(r, z, M / 2); double t = 100; var c = new CornerTips(); string at = $"{name} {hz} Hz ";
            var none = Feed(c, slow, hz, ref t); ok(none.Count == 0, "TP1 " + at + "silent without a lap to compare");
            c.Learn(r, slow, "Fünf Zehntel langsamer.", t); ok(c.Count == 1, "TP2 " + at + "one place: " + c.Count);
            var tx = new List<string>(); var a = Feed(c, slow, hz, ref t, 0, 1, true, tx);
            var tip = a.FirstOrDefault(x => x.Say.Contains("später bremsen"));
            ok(a.Count > 0 && a[0].Say == "Fünf Zehntel langsamer." && a[0].S < 400, "TP3 " + at + "the lap time right after the line");
            ok(tip.Say != null && tip.Say.EndsWith("20 Meter später bremsen."), "TP4 " + at + string.Join(" | ", a.Select(x => $"{x.S:0}: {x.Say}")));
            // the words are over before the driver brakes (30 m before the reference), and not long before
            double need = CornerTips.Seconds(tip.Say ?? ""), brake = 0; { double s = tip.S; while (s < zm - M) { double v = slow.V[(int)(s / slow.Ds)]; s += v / 100; brake += 0.01; } }
            ok(brake > need && brake < need + 2.5, $"TP5 {at}said {brake:0.0} s before the brakes, takes {need:0.0} s");
            ok(a.Any(x => x.S > zm && x.Say.StartsWith("Noch ") && x.Say.Contains("zu früh gebremst")), "TP6 " + at + "same again: still too early");
            ok(tx.Contains("20 m später bremsen"), "TP7 " + at + "text at the arrow: " + string.Join(",", tx));
            c.Learn(r, slow, "", t); a = Feed(c, half, hz, ref t);
            ok(a.Any(x => x.S > zm && x.Say.StartsWith("Besser, ")), "TP8 " + at + "half way: " + string.Join(" | ", a.Select(x => x.Say)));
            c.Learn(r, half, "", t); a = Feed(c, r, hz, ref t);
            ok(a.Any(x => x.S < zm && x.Say.Contains("Meter später")) && a.Any(x => x.S > zm && x.Say.StartsWith("Sehr gut, ")), "TP9 " + at + "solved: " + string.Join(" | ", a.Select(x => x.Say)));
            // equal to the reference = nothing left but the praise, once
            c.Learn(r, r, "", t); a = Feed(c, r, hz, ref t); ok(a.Count == 1 && a[0].Say.EndsWith("genau so wie letzte Runde.") && a[0].S < zm, "TP10 " + at + "praise: " + string.Join(" | ", a.Select(x => x.Say)));
            c.Learn(r, r, "", t); ok(Feed(c, r, hz, ref t).Count == 0 && c.Count == 0, "TP11 " + at + "then silent");
        }
        {   // a new best lap that is still slow in one place keeps the tip against the older lap
            double t = 100; var c = new CornerTips(); var slow = EarlyAt(r, z, M); c.Learn(r, slow, "", t);
            var best = EarlyAt(r, z, M); int far = (z + r.N / 2) % r.N; for (int i = -40; i < 40; i++) best.V[(far + i + r.N) % r.N] *= 1.2; best.LapTime = best.V.Sum(x => best.Ds / x);
            c.Learn(r, best, "", t); c.Learn(best, best, "", t); ok(c.Count == 1, "TP12 " + name + " the older, faster passage stays the target");
            Feed(c, slow, 60, ref t, 0, (zm - 60) / r.Length); c.Break(); var a = Feed(c, slow, 60, ref t, (zm + 20) / r.Length, 1);
            ok(!a.Any(x => x.Say.StartsWith("Noch ")), "TP13 " + name + " no result for a broken passage");
            c.Clear(); ok(Feed(c, slow, 60, ref t).Count == 0, "TP14 " + name + " cleared");
        }
        {   // three places at most; every tip ends before its braking point, nothing overlaps
            double t = 100; var c = new CornerTips(); var q = r; foreach (var i in zones) q = EarlyAt(q, i, 25);
            c.Learn(r, q, "Eine Sekunde langsamer.", t); int cnt = c.Count; var a = Feed(c, q, 60, ref t, 0, 1, false);
            ok(cnt <= CornerTips.Max && a.Where(x => x.Say.Contains("metres later")).Select(x => x.S > 0.95 * r.Length || x.S < 300 ? 0 : x.S).Distinct().Count() == cnt, $"TP15 {name} {cnt} places of {zones.Count}: " + string.Join(" | ", a.Select(x => $"{x.S:0}: {x.Say}")));
            ok(a.Zip(a.Skip(1), (x, y) => y.T - x.T - CornerTips.Seconds(x.Say)).All(x => x > 0), "TP16 " + name + " no word cut off");
        }
        {   // the first corner after the line: approach before the line, the lap ends in between
            int f = Enumerable.Range(5, r.N - 10).First(i => r.Pedal[i] < -0.3); while (r.Pedal[f - 1] < -0.08) f--;
            double t = 100; var c = new CornerTips(); var q = EarlyAt(r, f, Math.Min(25, (f - 2) * r.Ds)); c.Learn(r, q, "", t); if (c.Count == 0) return;
            Feed(c, q, 60, ref t, 0.3, 1); c.Learn(r, q, "Zwei Zehntel langsamer.", t); var a = Feed(c, r, 60, ref t, 0, 0.3);
            ok(a.Any(x => x.Say.StartsWith("Sehr gut") || x.Say.StartsWith("Besser")), $"TP17 {name} first corner at {f * r.Ds:0} m measured across the line: " + string.Join(" | ", a.Select(x => $"{x.S:0}: {x.Say}")));
        }
    }

    /// <summary>The countdown: every real braking zone and every throttle point once, the long beep ON it.</summary>
    static void Beeps(Action<bool, string> ok, SpeedPlan p, string name)
    {
        int n = p.N; var gas = PedalBeeps.GasPoints(p);
        var brk = new List<int>();
        for (int i = 0; i < n; i++)
            if (p.Pedal[i] < -SpeedPlan.Brk && p.Pedal[(i - 1 + n) % n] >= -SpeedPlan.Brk)
            { double deep = 0; for (int k = i; p.Pedal[k % n] < -SpeedPlan.Brk; k++) deep = Math.Max(deep, -p.Pedal[k % n]); if (deep >= PedalBeeps.Depth) brk.Add(i); }
        foreach (var (hz, tol) in new[] { (60.0, 0.09), (10.0, 0.16) })
        {
            var c = new CornerCoach(); var b = new PedalBeeps(); var got = new List<(Beep B, double T)>(); var at = new double[2 * n];
            double s = 0, t = 50; int last = -1;
            while (s < 2 * p.Length - 1)
            {
                int cell = (int)(s / p.Ds); double v = p.V[cell % n]; while (last < cell && last < 2 * n - 1) { last++; at[last] = t - (s - last * p.Ds) / v; }
                double pct = s % p.Length / p.Length;
                var x = b.Tick(p, c.Advise(p, pct, v, t), pct, v, t, true, true);
                if (x != Beep.None) got.Add((x, t));
                s += v / hz; t += 1 / hz;
            }
            while (last < 2 * n - 1) at[++last] = t;
            double from = at[n], to = at[2 * n - 1]; string w = $"{name} {hz} Hz ";
            foreach (var (now, ready, pts, what) in new[] { (Beep.BrakeNow, Beep.BrakeReady, brk.ToArray(), "brake"), (Beep.GasNow, Beep.GasReady, gas, "gas") })
            {
                var want = pts.Select(i => at[n + i]).Where(q => q > from + 1.5 && q < to - 0.5).ToArray();
                var have = got.Where(q => q.B == now && q.T > from + 1.2 && q.T < to - 0.3).Select(q => q.T + 0.05).ToArray();
                var miss = want.Where(q => !have.Any(h => Math.Abs(h - q) <= tol)).ToArray(); var extra = have.Where(h => !want.Any(q => Math.Abs(h - q) <= tol)).ToArray();
                ok(want.Length >= 3 && miss.Length == 0, $"PN1 {w}{what}: {want.Length} points, long beep missing at " + string.Join(" ", miss.Select(q => $"{q - from:0.00}")));
                ok(extra.Length == 0, $"PN2 {w}{what}: beep without a point at " + string.Join(" ", extra.Select(q => $"{q - from:0.00}")));
                int two = want.Count(q => got.Count(g => g.B == ready && g.T > q - 1.2 && g.T < q - 0.3) == 2);
                Console.WriteLine($"  beeps {w}{what}: {want.Length} points, {two} with the full countdown");
                if (what == "brake") ok(two >= want.Length * 0.6, $"PN3 {w}full countdown for most: {two} of {want.Length}");
            }
            ok(got.Zip(got.Skip(1), (x, y) => y.T - x.T).All(d => d > 0.25), "PN4 " + w + "never two at once");
        }
        // 8 % slower than the plan: later or no braking point, but no beep while the arrow is green
        {
            var c = new CornerCoach(); var b = new PedalBeeps(); double s = 0, t = 0, v = p.V[0]; int bad = 0, nows = 0; var ahead = new List<double>(); double beep = -9;
            while (s < p.Length)
            {
                double pct = s / p.Length; var a = c.Advise(p, pct, v, t); var x = b.Tick(p, a, pct, v, t, true, false);
                if (beep >= 0 && t > beep + 0.05) { if (a.Pedal > 0.3) bad++; beep = -9; }
                if (x == Beep.BrakeNow) { nows++; beep = t; }
                v = Math.Max(3, v + ((a.Pedal > 0 ? a.Pedal * 6 : a.Pedal * 9) - 0.0007 * v * v) / 60); s += v / 60; t += 1 / 60.0;
            }
            ok(nows >= 3 && bad == 0, $"PN5 {name} weaker car: {nows} long beeps, {bad} while the arrow says throttle");
        }
    }

    /// <summary>Live delta: laps with a known difference to the reference.</summary>
    static void Delta(Action<bool, string> ok, SpeedPlan plan, string name)
    {
        var p = SpeedPlan.FromJson(plan.ToJson(), plan.Length); var cum = LapDelta.Times(p); double T = p.LapTime;
        ok(Math.Abs(cum[p.N] - T) < 1e-9, "PQ1 " + name + " the reference adds up to its lap time");
        // where a car is after s seconds of a lap that is the reference, stretched by k(x) = extra time per second
        foreach (var hz in new[] { 60.0, 10.0 })
        {
            string w = name + " " + hz + " Hz ";
            LapDelta D(Func<double, double> extra, out List<double[]> log, int laps = 2, double start = 0.6)
            {
                var d = new LapDelta(); log = new List<double[]>(); double r = start * T, t = 1000; int lap = 0;
                while (lap < laps)
                {
                    int i = Array.BinarySearch(cum, r); if (i < 0) i = Math.Max(0, ~i - 1); i = Math.Min(i, p.N - 1);
                    double pct = (i + (r - cum[i]) / (cum[i + 1] - cum[i])) / p.N;
                    d.Add(p, pct, t, true); log.Add(new[] { lap, r / T, d.Valid ? 1 : 0, d.Value, d.Trend, d.Last });
                    t += 1 / hz; r += 1 / hz / (1 + extra(r / T)); if (r >= T) { r -= T; lap++; }
                }
                return d;
            }
            D(x => 0, out var same); ok(same.Where(q => q[0] == 0).All(q => q[2] == 0), "PQ2 " + w + "nothing before the line");
            ok(same.Where(q => q[0] == 1).All(q => q[2] == 1 && Math.Abs(q[3]) < 0.02 && q[4] == 0), "PQ3 " + w + "the same lap = 0.00: " + same.Where(q => q[0] == 1).Max(q => Math.Abs(q[3])).ToString("0.000"));
            // half a second lost in the second quarter, two tenths won back in the last
            D(x => x > 0.25 && x < 0.5 ? 0.5 / (0.25 * T) : x > 0.75 ? -0.2 / (0.25 * T) : 0, out var log2, 3);
            double At(double x) => log2.Where(q => q[0] == 1).OrderBy(q => Math.Abs(q[1] - x)).First()[3];
            ok(Math.Abs(At(0.2)) < 0.02 && Math.Abs(At(0.6) - 0.5) < 0.03 && Math.Abs(At(0.99) - 0.3) < 0.04, $"PQ4 {w}{At(0.2):0.00} {At(0.6):0.00} {At(0.99):0.00}");
            // 0.5 s in a quarter of a long lap is less than the threshold per second
            if (0.5 / (0.25 * T) > 0.017) ok(log2.Where(q => q[0] == 1 && q[1] > 0.30 && q[1] < 0.48).All(q => q[4] == -1), "PQ5 " + w + "losing");
            ok(Math.Abs(log2.Last()[5] - 0.3) < 0.04, $"PQ6 {w}finished lap {log2.Last()[5]:0.000}");
        }
        // the real line is longer than the middle of the track in some places, shorter in others (+-8 %)
        {
            SpeedPlan Lap(double slower)
            {
                var r = new LapRecorder(); SpeedPlan got = null; double s = 0.9 * p.Length, t = 0;
                while (got == null && t < 3 * T)
                {
                    int i = (int)(s / p.Ds) % p.N; double v = p.V[i] * (1 - slower), line = 1 + 0.08 * Math.Sin(2 * Math.PI * 7 * s / p.Length);
                    got = r.Add(s / p.Length, t, v, 1, 0, 0, true, false, p.Length); t += 1 / 60.0; s += v / line / 60; if (s >= p.Length) s -= p.Length;
                }
                return got;
            }
            double Worst(SpeedPlan re, SpeedPlan drive, SpeedPlan car)
            {
                var d = new LapDelta { Drive = drive }; double w = 0; var c = LapDelta.Times(car); d.Add(re, 0.999, -0.05, true);
                for (int i = 0; i < car.N; i += 3) { d.Add(re, (double)i / car.N, c[i], true); if (d.Valid) w = Math.Max(w, Math.Abs(d.Value - (car.LapTime - re.LapTime) * c[i] / car.LapTime)); }
                return w;
            }
            var a1 = Lap(0); var a2 = Lap(0.01); var stored = SpeedPlan.FromJson(a1.ToJson(), p.Length); var old = SpeedPlan.FromJson(a1.ToJson(), p.Length); old.T = null;
            double full = Worst(stored, null, a2), blind = Worst(old, null, a2), calib = Worst(old, a2, a2);
            Console.WriteLine($"  delta {name}: error with times {full:0.000} s, old lap {blind:0.000} s, old lap after one clean lap {calib:0.000} s");
            ok(stored.T != null && full < 0.05, $"PQ10 {name} reference with its own times: {full:0.000}");
            ok(calib < 0.06 && calib < blind / 2, $"PQ11 {name} older lap, line taken from my latest lap: {calib:0.000} instead of {blind:0.000}");
        }
        var j = new LapDelta(); double tt = 0;
        void Go(double from, double to, bool good = true) { for (double x = from; x < to; x += 0.0005) j.Add(p, x % 1, tt += 0.05, good); }
        Go(0.9, 1.3); bool a = j.Valid; j.Add(p, 0.7, tt += 0.05, true); bool b = j.Valid; Go(0.7, 0.9); bool c = j.Valid; Go(0.9, 1.1); bool e = j.Valid;
        ok(a && !b && !c && e, "PQ7 " + name + " towed: off until the next line"); Go(0.1, 0.2, false); Go(0.2, 0.5); ok(!j.Valid, "PQ8 " + name + " pits: off until the next line");
        ok(LapDelta.Text(-0.214) == "-0.21" && LapDelta.Text(0.004) == "0.00" && LapDelta.Text(-0.001) == "0.00" && LapDelta.Text(12.34) == "+12.3" && LapDelta.Text(75) == "+60", "PQ9 text");
    }

    /// <summary>The circle in the arrow and the sounds.</summary>
    static void Foot(Action<bool, string> ok)
    {
        ok(PedalFoot.Color(1, 1) == CornerCoach.Color(1) && PedalFoot.Color(0.93, 1) == CornerCoach.Color(1), "PM1 full throttle as asked: the circle disappears");
        ok(PedalFoot.Color(0.5, 1) == CornerCoach.Color(0.5) && PedalFoot.Color(0.5, 1) != CornerCoach.Color(1), "PM2 half throttle: lighter than the arrow");
        ok(PedalFoot.Color(-0.6, -1) == CornerCoach.Color(-0.6) && PedalFoot.Color(1, -1) == CornerCoach.Color(1), "PM3 too little brake: lighter; throttle instead of brake: green");
        var f = new PedalFoot();
        ok(f.Pedal(1, 0, 0) == 1 && f.Pedal(0.4, 0.5, 0) == -0.5 && f.Pedal(0, 0, 0) == 0, "PM4 the brake wins over the blip");
        ok(f.Pedal(0, 0.7, 0.7) == -1 && Math.Abs(f.Pedal(0, 0.35, 0.7) + 0.5) < 1e-9, "PM5 the hardest braking of my lap = deepest red");
        var g = new PedalFoot(); foreach (var x in new[] { 0.6, 0.62, 0.95, 0.61 }) { g.Pedal(0, x, 0); g.Pedal(1, 0, 0); }
        ok(Math.Abs(g.Top(0) - 0.62) < 1e-9, "PM6 without an own lap: measured, one stamp on the pedal does not count: " + g.Top(0));
        var r = new LapRecorder(); SpeedPlan lap = null; double L = 4000, s = 3900, t = 0;
        while (lap == null && t < 200) { s += 50 / 60.0; t += 1 / 60.0; if (s >= L) s -= L; bool br = s > 1000 && s < 1200; lap = r.Add(s / L, t, 50, br ? 0 : 1, br ? 0.7 : 0, 0, true, false, L); }
        ok(lap != null && Math.Abs(lap.BrakeTop - 0.7) < 0.01 && lap.Pedal.Min() < -0.99, "PM7 the lap knows its hardest braking: " + lap?.BrakeTop);
        var o = Newtonsoft.Json.Linq.JObject.Parse(lap.ToJson()); ok(Math.Abs(SpeedPlan.FromJson(lap.ToJson(), L).BrakeTop - 0.7) < 0.01, "PM8 stored + read back");
        o.Remove("brakeTop"); ok(SpeedPlan.FromJson(o.ToString(), L)?.BrakeTop == 0, "PM9 a lap of 0.12 still loads");
        var w = PedalBeeps.Wav(Beep.BrakeNow, 60);
        int Peak(byte[] q) => Enumerable.Range(22, (q.Length - 44) / 2).Max(i => Math.Abs((int)BitConverter.ToInt16(q, 2 * i)));
        ok(System.Text.Encoding.ASCII.GetString(w, 0, 4) == "RIFF" && BitConverter.ToInt32(w, 4) == w.Length - 8 && BitConverter.ToInt32(w, 40) == w.Length - 44, "PO1 a proper WAV");
        ok(Peak(w) > 5000 && Peak(PedalBeeps.Wav(Beep.BrakeNow, 100)) < 32767 && Peak(PedalBeeps.Wav(Beep.GasNow, 20)) < Peak(w) / 4, "PO2 volume, no clipping");
        var dump = Environment.GetEnvironmentVariable("PEDAL_WAV"); if (!string.IsNullOrEmpty(dump)) foreach (Beep b in Enum.GetValues(typeof(Beep))) if (b != Beep.None) File.WriteAllBytes(Path.Combine(dump, b + ".wav"), PedalBeeps.Wav(b, 60));
    }

    static void Update(Action<bool, string> ok)
    {
        string J(string v, string sha) => "{\"version\":\"" + v + "\",\"sha256\":\"" + sha + "\",\"de\":\"neu\"}";
        string h = new string('a', 64);
        ok(UpdateInfo.Parse(J("0.10.0", h)).NewerThan("0.9.1") && !UpdateInfo.Parse(J("0.9.0", h)).NewerThan("0.9.0") && !UpdateInfo.Parse(J("0.8.9", h)).NewerThan("0.9.0"), "UP1 newer / same / older");
        ok(UpdateInfo.Parse("<html>") == null && UpdateInfo.Parse(J("abc", h)) == null && UpdateInfo.Parse(J("1.0.0", "")) == null, "UP2 unusable answers");
        var dist = Path.Combine(Root(), "simhub-dashboards", "dist_driver");
        if (File.Exists(Path.Combine(dist, "version.json")))
        {
            var i = UpdateInfo.Parse(File.ReadAllText(Path.Combine(dist, "version.json"))); var zip = File.ReadAllBytes(Path.Combine(dist, "CAS-SimHub-Plugin.zip"));
            ok(i != null && i.Matches(zip), "UP3 the package matches its version.json"); zip[zip.Length / 2] ^= 1; ok(!i.Matches(zip), "UP4 a damaged download is refused"); zip[zip.Length / 2] ^= 1;
            var tmp = Path.Combine(Path.GetTempPath(), "cas_up_" + Guid.NewGuid().ToString("N")); var script = UpdateInfo.Unpack(zip, tmp);
            ok(File.Exists(script) && File.Exists(Path.Combine(Path.GetDirectoryName(script), "User.CASCommunity.dll")), "UP5 unpacked: installer + DLL"); Directory.Delete(tmp, true);
        }
        var m = new MemoryStream(); using (var z = new ZipArchive(m, ZipArchiveMode.Create, true)) z.CreateEntry("../../evil.txt");
        bool threw = false; try { UpdateInfo.Unpack(m.ToArray(), Path.Combine(Path.GetTempPath(), "cas_up_x")); } catch (InvalidDataException) { threw = true; }
        ok(threw, "UP6 a path out of the folder is refused");
    }

    public static void All(Action<bool, string> ok)
    {
        Update(ok);
        var root = Root();
        double[] Map(string f, double len, out double L, out string n) { using (var z = Zip(root)) return TrackMaps.Load(z, f, len, out L, out n); }

        // colours
        ok(CornerCoach.Color(1) == "#FF007A1E" && CornerCoach.Color(-1) == "#FFC40000" && CornerCoach.Color(0) == "#FFFFFFFF", "PA1 full green / red / white");
        int G(double p) => Convert.ToInt32(CornerCoach.Color(p).Substring(5, 2), 16);
        ok(G(0.2) > G(0.6) && G(0.6) > G(1) && G(-0.2) > G(-0.6) && G(-0.6) > G(-1), "PA2 more pedal = darker");

        // maps: checked, shifted, refused
        ok(Map("stpete", 2900, out _, out var n1) == null && n1.Contains("not checked"), "PA3 backwards map with a weak fit refused");
        ok(Map("zolder_grandprix", 4000, out _, out _) == null, "PA4 hand-made map without a check refused");
        ok(Map("nurburgring_gp", 5148, out _, out var n2) == null && n2.Contains("length"), "PA5 wrong length refused");
        ok(Map("nowhere", 4000, out _, out var n3) == null && n3 == "track not bundled", "PA6 unknown track");

        foreach (var (f, len, est) in new[] { ("monza_full", 5793.0, 107.5), ("spa_2024_up", 7004.0, 137.5), ("zolder_gp", 4011.0, 88.0), ("spielberg_gp", 4318.0, 89.0), ("lemans_full", 13626.0, 235.0) })
        {
            var k = Map(f, len, out var L, out var note);
            ok(k != null, "PB " + f + " loads: " + note); if (k == null) continue;
            var p = SpeedPlan.FromMap(k, L, est);
            Tips(ok, p, f);
            Beeps(ok, p, f);
            Delta(ok, p, f);
            ok(Math.Abs(p.LapTime - est) < 0.3, $"PB {f} plan {p.LapTime:0.0} = estimate {est}");
            foreach (var hz in new[] { 60.0, 10.0 })
            {
                var r = Drive(p, p, hz, 40);
                Console.WriteLine($"  {f,-14} {hz,2} Hz  map: lap {r.Time:0.0} (plan {est:0.0})  worst bend speed {r.Over * 100:0} % at {r.OverAt:0} m  G-R changes {r.Flips} braking {r.RedShare * 100:0} %");
                ok(r.Time > 0 && r.Time < est * 1.10, $"PC {f} {hz} Hz lap time {r.Time:0.0}");
                ok(r.Over < 1.12, $"PC {f} {hz} Hz never much too fast in a bend ({r.Over:0.00})");
                ok(r.Flips <= 2 * p.Bends.Count + 4, $"PC {f} {hz} Hz no flicker ({r.Flips} for {p.Bends.Count} bends)");
                ok(r.Lap != null && Math.Abs(r.Lap.LapTime - r.Time) < 0.05 + 2 / hz, $"PD {f} {hz} Hz recorded lap {r.Lap?.LapTime:0.00} = {r.Time:0.00}");
                if (r.Lap == null) continue;
r.Lap.UseBendsOf(p);
                var back = SpeedPlan.FromJson(r.Lap.ToJson(), L);
                ok(back != null && back.N == r.Lap.N && Math.Abs(back.LapTime - r.Lap.LapTime) < 0.01, "PD " + f + " stored + read back");
                var o = Drive(back, p, hz, 40);
                Console.WriteLine($"  {"",-14} {hz,2} Hz  own: lap {o.Time:0.0}  worst bend speed {o.Over * 100:0} % at {o.OverAt:0} m  G-R changes {o.Flips}");
                ok(o.Time > 0 && o.Time < r.Time * 1.06 && o.Over < 1.12, $"PE {f} {hz} Hz follows its own lap ({o.Time:0.0}, {o.Over:0.00})");
            }
        }

        Foot(ok);
        Gate(ok);
        // the approach to one braking point: full green -> lighter -> white -> red, monotonic
        {
            var p = SpeedPlan.FromMap(Map("monza_full", 5793, out var L, out _), L, 107.5);
            int z = Enumerable.Range(0, p.N).First(i => p.Pedal[i] < -0.3 && p.V[i] > 60);
            var c = new CornerCoach(); var ped = new List<double>(); double v = p.V[z] * 0.999;
            double at = 0;
            for (double d = 300, t = 0; d > -40; d -= v / 60, t += 1 / 60.0) { var a = c.Advise(p, (z * p.Ds - d) / L, v, t); ped.Add(a.Pedal); if (a.Pedal < -0.05 && at == 0) at = d; }
            ok(ped[0] > 0.9 && ped[ped.Count - 1] < -0.4, "PF1 full green far away, red at the end");
            ok(ped.Zip(ped.Skip(1), (a, b) => b - a).Take(ped.Count - 12).All(x => x < 0.03), "PF2 only ever less throttle / more brake");
            ok(at > -10 && at < 60, $"PF3 red {at:0} m before the braking point of the plan");
            var slow = new CornerCoach().Advise(p, (z * p.Ds - 40) / L, v * 0.6, 0);
            ok(slow.Pedal > 0.5, "PF4 a much slower car still gets green there");
            var fast = new CornerCoach().Advise(p, (z * p.Ds - 40) / L, v * 1.12, 0);
            ok(fast.Pedal < -0.3, "PF5 a faster car brakes earlier");
            var straight = new CornerCoach().Advise(p, (z * p.Ds - 400) / L, v, 0);
            ok(Math.Abs(straight.Angle) < 1, "PF6 arrow up on the straight");
            var b0 = p.Bends.First(b => b.Entry * L > z * p.Ds);
            var near = new CornerCoach().Advise(p, b0.Entry - 20 / L, 40, 0);
            ok(b0.Dir == 1 && near.Angle >= 35 && near.Bend.Num == b0.Num, "PF7 Rettifilo first goes RIGHT");
            Engineer(ok, p);
        }

        // recorder: dirty laps are not taken
        {
            SpeedPlan Lap(Action<int, LapRecorder> spoil, int offTicks = 0, double jump = 0)
            {
                var r = new LapRecorder(); SpeedPlan got = null; double L = 4000, s = 3500, t = 0;
                for (int i = 0; i < 8000 && got == null; i++)
                { s += 50 / 60.0; t += 1 / 60.0; if (jump > 0 && i == 3000) s += jump; if (s >= L) s -= L; got = r.Add(s / L, t, 50, 1, 0, 0.001, !(spoil != null && i == 3000), i > 3000 && i <= 3000 + offTicks, L) ?? got; }
                return got;
            }
            var good = Lap(null);
            ok(good != null && Math.Abs(good.LapTime - 80) < 0.02 && good.V.All(x => Math.Abs(x - 50) < 0.01), "PG1 clean lap = 80 s");
            ok(Lap((i, r) => { }) == null, "PG2 pit road spoils it");
            ok(Lap(null, 40) == null, "PG3 off track (0.7 s) spoils it");
            ok(Lap(null, 9) != null, "PG3b a kerb hop (0.15 s) does not");
            ok(Lap(null, 0, 300) == null, "PG4 a jump (reset to the pits) spoils it");
            ok(SpeedPlan.FromJson("{broken", 4000) == null && SpeedPlan.FromJson(good.ToJson(), 5000) == null && SpeedPlan.FromJson(good.ToJson(), 4010) != null, "PG5 broken / other length refused");
            Cloud(ok, good);

        }
    }

    // coaching keeps quiet on the out lap and after the chequered flag
    static void Gate(Action<bool, string> ok)
    {
        CoachGate g = null; double t = 0, pct = 0; int state = 4, flags = 0, ses = 0;
        void Run(double laps, bool pit = false, bool car = true) { for (double d = 0; d < laps; d += 0.002) { pct = (pct + 0.002) % 1; t += 0.2; g.Add(ses, state, flags, car, pit, pct, t); } }
        void New(double at) { g = new CoachGate(); t = 100; pct = at; state = 4; flags = 0; ses = 0; }
        New(0.95); Run(0.1, true); ok(g.Quiet && g.Why == "out lap", "PR1 quiet in the pits");
        Run(0.9); ok(g.Quiet, "PR2 quiet on the whole out lap (exit behind the line)");
        Run(0.1); ok(!g.Quiet, "PR3 coaching from the first flying lap on");
        Run(3); ok(!g.Quiet, "PR4 and on every lap after it");
        New(0.85); Run(0.05, true); Run(0.2); ok(g.Quiet, "PR5 pit exit before the line: the crossing right after it does not end the out lap");
        Run(0.95); ok(!g.Quiet, "PR6 the next one does");
        Run(0.02, true); ok(g.Quiet, "PR7 quiet again after a stop"); 
        Run(0.4, false, false); Run(0.3); ok(g.Quiet, "PR8 back from the garage = out lap");
        New(0.98); g.Add(0, 1, 0, false, false, -1, t); state = 1; Run(0.004); state = 3; Run(0.99); state = 4; Run(0.03); ok(!g.Quiet, "PR9 the first race lap from the grid is no out lap");
        New(0.5); Run(1); ok(!g.Quiet, "PR10 plugin started in the middle of a lap");
        state = 5; Run(0.4); ok(!g.Quiet, "PR11 clock run out, last lap still to drive: coaching goes on");
        flags = 1; Run(0.01); ok(g.Quiet && g.Why == "chequered flag", "PR12 quiet with the chequered flag");
        flags = 0; Run(1.5); ok(g.Quiet, "PR13 stays quiet when the flag bit goes off");
        ses = 1; t = 10; state = 4; Run(0.01, true); Run(1.1); ok(!g.Quiet, "PR14 the next session begins fresh");
        t = 1; Run(0.1); ok(!g.Quiet, "PR15 clock set back");
        New(0.2); state = 6; Run(0.01); ok(g.Quiet, "PR16 cool-down without a flag bit");
    }
}
