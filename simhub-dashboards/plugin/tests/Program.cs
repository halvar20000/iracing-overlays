using Newtonsoft.Json.Linq;
using System; using System.Collections.Generic; using CASCommunity.Core;
int pass = 0, fail = 0;
void Ok(bool c, string n) { if (c) pass++; else { fail++; Console.WriteLine("FAIL " + n); } }
var now = new DateTime(2026, 12, 22, 19, 0, 0, DateTimeKind.Utc);
string Iso(DateTime t) => t.ToString("yyyy-MM-ddTHH:mm:ss.fffZ");
string Msg(long id, DateTime t, string kind, string text, string car = "", bool priv = false) =>
  "{\"id\":" + id + ",\"receivedAt\":\"" + Iso(t) + "\",\"kind\":\"" + kind + "\",\"text\":\"" + text + "\",\"carNumber\":\"" + car + "\",\"private\":" + (priv ? "true" : "false") + ",\"sender\":\"Thomas\"}";
string Body(DateTime serverNow, params string[] m) => "{\"now\":\"" + Iso(serverNow) + "\",\"messages\":[" + string.Join(",", m) + "]}";

// --- RcFeed ---
var f = new RcFeed();
Ok(f.SetSession(111, "07"), "R1 new session");
Ok(!f.SetSession(111, "07"), "R1b same session");
// first answer: one old line (history), one fresh
int n = f.Merge(Body(now, Msg(1, now.AddMinutes(-5), "message", "OLD"), Msg(2, now.AddSeconds(-3), "message", "GREEN SOON")), now);
Ok(n == 2 && f.LastId == 2 && f.Seq == 2, "R2 merge");
var cur = f.Current(now, 12, 20);
Ok(cur != null && cur.Text == "GREEN SOON", "R3 newest fresh line on screen");
Ok(Math.Abs((now - f.Messages[1].SentLocalUtc).TotalSeconds - 3) < 0.01, "R4 age from server clock");
Ok(f.Current(now.AddSeconds(20), 12, 20) == null, "R5 gone after show time");
// PC clock 2 min off: age still from server difference
var pcNow = now.AddMinutes(2);
f.Merge(Body(now, Msg(3, now.AddSeconds(-1), "private", "LET THE FASTER CAR PASS", "07", true)), pcNow);
cur = f.Current(pcNow, 12, 20);
Ok(cur != null && cur.Id == 3 && cur.ForMe, "R6 private on screen despite clock skew");
// a general line newer than my private one: mine still wins
f.Merge(Body(now.AddSeconds(5), Msg(4, now.AddSeconds(5), "message", "PIT OPEN")), pcNow.AddSeconds(5));
cur = f.Current(pcNow.AddSeconds(6), 12, 20);
Ok(cur.Id == 3, "R7 FOR ME beats a newer general line");
cur = f.Current(pcNow.AddSeconds(15), 12, 20);
Ok(cur.Id == 3, "R8 private stays 20 s");
cur = f.Current(pcNow.AddSeconds(22), 12, 20);
Ok(cur == null && f.Latest(5)[0].Id == 4, "R9 both expired, general line still in the list");
// duplicate ids ignored
Ok(f.Merge(Body(now, Msg(4, now, "message", "PIT OPEN")), pcNow) == 0, "R10 old id ignored");
// penalty about my car = for me, about another car = not
f.Merge(Body(now, Msg(5, now, "penalty", "#07 DRIVE THROUGH", "07"), Msg(6, now, "penalty", "#7 DRIVE THROUGH", "7")), now);
Ok(f.Messages[f.Messages.Count - 2].ForMe && !f.Messages[f.Messages.Count - 1].ForMe, "R11 07 vs 7");
Ok(f.Latest(2)[0].Id == 6, "R12 latest newest first");
Ok(RcFeed.Header(f.Messages[f.Messages.Count - 2]) == "PENALTY" && RcFeed.Color(null) == "#00000000", "R13 header/color");
// session change clears
Ok(f.SetSession(222, "07") && f.Messages.Count == 0 && f.LastId == 0, "R14 new race clears");
// keep at most Keep
var many = new List<string>(); for (int i = 1; i <= 40; i++) many.Add(Msg(i, now, "message", "M" + i));
f.Merge(Body(now, many.ToArray()), now);
Ok(f.Messages.Count == RcFeed.Keep && f.LastId == 40, "R15 capped");
Ok(f.Merge("{\"now\":\"" + Iso(now) + "\",\"messages\":[]}", now) == 0, "R16 empty answer");

// --- ProAmRoster ---
string leagues = "{\"leagues\":[{\"slug\":\"cas-gt3-wct\",\"seasons\":[{\"id\":\"s15\",\"status\":\"OPEN_REGISTRATION\",\"proAmEnabled\":true},{\"id\":\"s14\",\"status\":\"ACTIVE\",\"proAmEnabled\":true}]},"
  + "{\"slug\":\"cas-pccd\",\"seasons\":[{\"id\":\"p6\",\"status\":\"ACTIVE\",\"proAmEnabled\":false}]},"
  + "{\"slug\":\"x\",\"seasons\":[{\"id\":\"x1\",\"status\":\"OPEN_REGISTRATION\",\"proAmEnabled\":true}]}]}";
var ss = ProAmRoster.ProAmSeasons(leagues);
Ok(ss.Count == 2 && ss[0].Item2 == "s14" && ss[1].Item2 == "x1", "P1 ACTIVE first, else first listed, non-Pro/Am skipped");
string st = "{\"season\":{\"name\":\"GT3 WCT 15th Season\"},\"standings\":[{\"iracingMemberId\":100,\"proAmClass\":\"PRO\"},{\"iracingMemberId\":\"101\",\"proAmClass\":\"Am\"},{\"iracingMemberId\":102,\"proAmClass\":null},{\"iracingMemberId\":103,\"proAmClass\":\"AM\",\"excludedAt\":\"2026-01-01\"},{\"iracingMemberId\":null}]}";
var ro = new ProAmRoster(); ro.Load(new[] { st }, now);
Ok(ro.Count == 3 && ro.Seasons == "GT3 WCT 15th Season", "P2 load");
var field = new List<long> { 100, 101, 102, 500, 501 };
Ok(ro.FieldActive(field), "P3 3 of 5 = WCT field");
Ok(!ro.FieldActive(new List<long> { 100, 101, 500, 501 }), "P4 2 matches not enough");
Ok(!ro.FieldActive(new List<long> { 100, 101, 102, 500, 501, 502, 503 }), "P5 below half");
Ok(ro.Lookup(100, true) == "PRO" && ro.Lookup(101, true) == "AM" && ro.Lookup(102, true) == "NR" && ro.Lookup(500, true) == "NR", "P6 lookups");
Ok(ro.Lookup(103, true) == "NR", "P7 excluded driver not rated");
Ok(ro.Lookup(100, false) == "" && ro.Lookup(0, true) == "", "P8 no field / pace car");
Ok(ProAmRoster.Color("PRO") == "#FFE53935" && ProAmRoster.Color("") == "#00000000", "P9 colors");

// --- RaceLogic ---
Ok(RaceLogic.NextPenaltyAt(0, 15, 6) == 15 && RaceLogic.NextPenaltyAt(14, 15, 6) == 15, "L1");
Ok(RaceLogic.NextPenaltyAt(15, 15, 6) == 21 && RaceLogic.NextPenaltyAt(20, 15, 6) == 21 && RaceLogic.NextPenaltyAt(21, 15, 6) == 27, "L2 then every 6");
Ok(RaceLogic.NextPenaltyAt(10, 0, 6) == 0 && RaceLogic.NextPenaltyAt(20, 15, 0) == 0, "L3 no limit");
Ok(Math.Abs(RaceLogic.TrackDelta(0.95, 0.05) - 0.1) < 1e-9 && Math.Abs(RaceLogic.TrackDelta(0.05, 0.95) + 0.1) < 1e-9, "L4 wrap");
string col;
Ok(RaceLogic.FlagText(0, RaceLogic.FlagBlack | RaceLogic.FlagBlue, false, out col).StartsWith("BLACK"), "L5 black beats blue");
Ok(RaceLogic.FlagText(RaceLogic.FlagCaution, RaceLogic.FlagBlue, false, out col) == "FULL COURSE YELLOW", "L6 caution beats blue");
Ok(RaceLogic.FlagText(RaceLogic.FlagOneToGreen, 0, false, out col) == "", "L7 one-to-green before start = nothing");
Ok(RaceLogic.FlagText(RaceLogic.FlagOneToGreen, 0, true, out col) == "ONE TO GREEN", "L8 after caution");
Ok(RaceLogic.FlagText(RaceLogic.FlagGreen, 0, false, out col) == "" && col == "#00000000", "L9 green = nothing");
Ok(RaceLogic.GapText(1.234) == "1.2" && RaceLogic.GapText(75.04) == "1:15.0" && RaceLogic.GapText(double.NaN) == "", "L10 gap text");

// ---- pit stop tread (same rules as the Race Logger) ----
{
    Dictionary<string, double[]> W(double v) => new Dictionary<string, double[]> {
        ["lf"] = new[] { v, v, v }, ["rf"] = new[] { v, v - 1, v }, ["lr"] = new[] { v, v, v }, ["rr"] = new[] { v, v, v } };
    var tr = new PitTireTracker();
    Ok(tr.Feed(false, W(80), 0, null, 100, 11, "7") == null, "P1 on track = nothing");
    tr.Feed(true, W(80), 0x1F, 40.0, 110, 12, "7");
    tr.Feed(true, W(80), 0, null, 120, 12, "7");                 // flags cleared by the crew, kept
    tr.Feed(true, W(100), 0, null, 140, 12, "7");
    var ev = tr.Feed(false, W(100), 0, null, 150, 12, "7");
    Ok(ev != null && (string)ev["type"] == "pit" && (int)ev["entry_lap"] == 12 && (double)ev["duration"] == 40, "P2 stop event");
    Ok(ev != null && (bool)ev["tires"]["lf"]["changed"] && (bool)ev["tires"]["lf"]["fresh"] && ((JArray)ev["tires_changed"]).Count == 4 && (bool)ev["left_on_fresh"], "P3 four new tires");
    Ok(ev != null && (double)ev["tires"]["lf"]["wear_in"][0] == 80 && (int)ev["service"]["flags"] == 0x1F && (double)ev["service"]["fuel_l"] == 40 && ((JArray)ev["service"]["requested"]).Count == 5, "P4 worn set + service kept");
    tr.Feed(true, W(100), 0x10, 20.0, 1000, 30, "7");
    tr.Feed(true, W(100), 0, null, 1020, 30, "7");
    var ev2 = tr.Feed(false, W(100), 0, null, 1025, 30, "7");
    Ok(ev2 != null && ev2["tires"]["lf"]["changed"].Type == JTokenType.Null && ev2["tires_changed"] == null && (int)ev2["stop_count"] == 2, "P5 one reading = changed null, fuel only");
    tr.Feed(true, W(60), 0, null, 2000, 40, "7");
    var ev3 = tr.Feed(false, W(60), 0, null, 2001, 40, "7");
    Ok(ev3 == null && tr.StopCount == 2, "P6 drive-by < 2 s ignored");
    tr.Feed(true, W(60), 0, null, 3000, 50, "7");
    tr.Feed(true, W(92), 0, null, 3010, 50, "7");
    var ev4 = tr.Feed(false, W(92), 0, null, 3030, 50, "7");
    Ok(ev4 != null && (bool)ev4["tires"]["lf"]["changed"] && !(bool)ev4["tires"]["lf"]["fresh"] && !(bool)ev4["left_on_fresh"], "P7 used set fitted = changed, not fresh");
    tr.Feed(true, null, 0, null, 4000, 60, "7");
    Ok(tr.Feed(false, null, 0, null, 4030, 60, "7") == null, "P8 no tread readings = nothing sent");
    Ok(PitTireTracker.Pct(0.943) == 94.3 && PitTireTracker.Pct(94.3) == 94.3, "P9 pct");
    var pay = PitTireTracker.Payload(ev, 777, 55, 2, "", "Spa", 123456, 4);
    System.IO.File.WriteAllText(System.IO.Path.Combine(System.IO.Path.GetTempPath(), "cas_pit_payload.json"), pay.ToString());
    Ok((long)pay["session"]["subsession_id"] == 777 && (long)pay["driver"]["cust_id"] == 123456 && (string)pay["event"]["type"] == "pit", "P10 payload");
}

// ---- CAS Rating (CLS /api/simhub/me) ----
{
    var c = CASCommunity.Core.CrInfo.Parse("{\"ok\":true,\"name\":\"X\",\"cr\":{\"rated\":true,\"rating\":63.44,\"delta\":1.2,\"place\":12,\"rankedCount\":140,\"races\":31}}");
    Ok(c != null && c.RatingText == "63.4", "CR1 rating text");
    Ok(c.Line == "P12 of 140  ·  +1.2 since your last race  ·  31 races", "CR2 line: " + c.Line);
    var un = CASCommunity.Core.CrInfo.Parse("{\"cr\":{\"rated\":false,\"rating\":50,\"delta\":null,\"place\":null,\"rankedCount\":140,\"races\":0}}");
    Ok(un.Line.StartsWith("not ranked yet"), "CR3 unrated");
    var d = CASCommunity.Core.CrInfo.Parse("{\"cr\":{\"rated\":true,\"rating\":48,\"delta\":-0.5,\"place\":90,\"rankedCount\":140,\"races\":1}}");
    Ok(d.Line == "P90 of 140  ·  -0.5 since your last race  ·  1 race", "CR4 negative / 1 race: " + d.Line);
    Ok(CASCommunity.Core.CrInfo.Parse("{\"ok\":true,\"cr\":null}") == null && CASCommunity.Core.CrInfo.Parse("<html>") == null, "CR5 no rating / bad body");
}

if (args.Length > 0 && args[0] == "--live")
{
    var cls = new ClsClient();
    var lj = cls.Leagues(default).Result;
    var seas = ProAmRoster.ProAmSeasons(lj);
    var bodies = new List<string>();
    foreach (var x in seas) { Console.WriteLine("live season " + x.Item1 + " " + x.Item2); bodies.Add(cls.Standings(x.Item1, x.Item2, default).Result); }
    var live = new ProAmRoster(); live.Load(bodies, DateTime.UtcNow);
    Console.WriteLine("live roster " + live.Count + " (" + live.Seasons + ")");
    Ok(live.Count > 10, "LIVE roster loaded");
    try
    {
        var rc = cls.RaceControl(1, "07", 0, 0, default).Result;
        Console.WriteLine("live race-control answer: " + (rc.Length > 120 ? rc.Substring(0, 120) : rc));
    }
    catch (AggregateException e) { Console.WriteLine("live race-control: " + e.InnerException?.Message + " (CLS route not deployed yet?)"); }
}
Console.WriteLine(pass + " passed, " + fail + " failed");
return fail == 0 ? 0 : 1;
