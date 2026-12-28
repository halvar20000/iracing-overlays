using System.Linq;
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

// ---- championship projection ----
{
    string Std(bool proAm, string rows) => "{\"league\":{\"slug\":\"x\",\"name\":\"CAS X\"},\"season\":{\"id\":\"s1\",\"name\":\"S\",\"proAmEnabled\":" + (proAm ? "true" : "false")
        + ",\"isMulticlass\":" + (proAm ? "true" : "false") + ",\"completedRounds\":3},\"scoring\":{\"pointsTable\":{\"1\":25,\"2\":18,\"3\":15,\"4\":12},\"classPointsTable\":{\"1\":35,\"2\":33,\"3\":31,\"4\":29},\"participationPoints\":5},\"standings\":[" + rows + "]}";
    string Row(int rank, long id, string name, double pts, string pa = null, bool excl = false)
        => "{\"rank\":" + rank + ",\"iracingMemberId\":\"" + id + "\",\"name\":\"" + name + "\",\"points\":" + pts + ",\"proAmClass\":" + (pa == null ? "null" : "\"" + pa + "\"") + ",\"excludedAt\":" + (excl ? "\"2026-01-01\"" : "null") + "}";
    var s = ChampSeason.Parse(Std(false, Row(1, 11, "Anna Alpha", 100) + "," + Row(2, 12, "Ben Beta", 90) + "," + Row(3, 13, "Carl Gamma", 70) + "," + Row(4, 14, "Dan Delta", 60, null, true)));
    Ok(s.Rows.Count == 3 && s.Table[1] == 25, "CH1 parse, excluded dropped");
    // live race: Carl wins, Ben 2nd, guest 99 3rd, Anna 4th (guest pushes nobody down)
    var race = new RaceOrder().Add(13, 10).Add(12, 10).Add(99, 10).Add(11, 10);
    var r = ChampProjection.Project(s, 13, new[] { race });
    Ok(r.Pos == 3 && r.ProjPoints == 70 + 25 + 5 && r.ProjPos == 3 && r.AheadName == "Ben Beta" && r.AheadGap == 13, "CH2 Carl wins, 100 pts, still P3, 13 behind Ben: " + r.ProjPoints + " P" + r.ProjPos);
    var a = ChampProjection.Project(s, 11, new[] { race });
    Ok(a.ProjPoints == 100 + 15 + 5 && a.ProjPos == 1 && a.AheadName == "" && a.BehindName == "Ben Beta" && a.BehindGap == 7, "CH3 Anna 3rd of registered -> 15 pts: " + a.ProjPoints + " gap " + a.AheadGap);
    // two races in the round add up; under 50 % of the winner's laps = 0
    var r2 = new RaceOrder().Add(11, 10).Add(12, 10).Add(13, 4);
    var c2 = ChampProjection.Project(s, 13, new[] { race, r2 });
    Ok(c2.RoundPoints == 30 && c2.ProjPoints == 100, "CH4 race 2 at 40 % = 0 pts: " + c2.RoundPoints);
    // Pro/Am: class table, class positions, guest without class scores nothing
    var pa = ChampSeason.Parse(Std(true, Row(1, 21, "Pro One", 80, "PRO") + "," + Row(2, 22, "Am One", 75, "AM") + "," + Row(3, 23, "Pro Two", 70, "PRO") + "," + Row(4, 24, "Am Two", 50, "AM") + "," + Row(5, 25, "Guest", 0)));
    var pr = new RaceOrder().Add(23, 10).Add(25, 10).Add(24, 10).Add(21, 10).Add(22, 10);
    var am = ChampProjection.Project(pa, 24, new[] { pr });
    Ok(am.Group == "AM" && am.Pos == 2 && am.ProjPoints == 50 + 35 + 5 && am.ProjPos == 2 && am.AheadGap == 75 + 33 + 5 - 90 && am.GroupCount == 2, "CH5 AM class win = 35 + 5: " + am.ProjPoints + " P" + am.ProjPos);
    Ok(ChampProjection.Project(pa, 25, new[] { pr }) == null, "CH6 unclassified guest: no championship");
    var det = ChampSeason.Detect(new[] { s, pa }, new List<long> { 21, 22, 23, 24, 5, 6 });
    Ok(det == pa && ChampSeason.Detect(new[] { s, pa }, new List<long> { 21, 22, 5, 6, 7 }) == null, "CH7 detect (>= 3 and half)");
    Ok(ChampProjection.Short("Bastian Andreas Kuebler") == "B. Andreas Kuebler", "CH8 short name");
}

// ---- CR if the race ended now ----
{
    string W(int n, double total) => string.Join(",", Enumerable.Range(0, n).Select(i => "{\"total\":" + total + ",\"at\":\"2026-1" + (i % 2) + "-0" + (i % 9 + 1) + "T20:00:00Z\"}"));
    // 10 races of 70 each, 30 races attended: rating = .7*70 + .3*att
    var c = CrLive.Parse("{\"crLive\":{\"rating\":0,\"window\":[" + W(10, 70) + "],\"adjustments\":[],\"attendanceRaces\":30,\"k\":{\"window\":10,\"start\":50,\"placeMax\":60,\"cleanMax\":40,\"cleanPerIncident\":4,\"wPerformance\":0.7,\"wAttendance\":0.3,\"attRacesFor90\":20}}}");
    double att30 = 100 - 50 * Math.Pow(0.2, 30 / 20.0), att31 = 100 - 50 * Math.Pow(0.2, 31 / 20.0);
    c.Rating = 0.7 * 70 + 0.3 * att30;
    Ok(Math.Abs(c.PlacePoints(1, 20) - 60) < 1e-9 && Math.Abs(c.PlacePoints(20, 20)) < 1e-9 && Math.Abs(c.CleanPoints(2, 20) - 36) < 1e-9, "CR6 place / clean points as CLS");
    var e = c.Estimate(1, 20, 0, 20, new DateTime(2026, 12, 20));
    // window: new 100 + nine 70 = 730 / 10 = 73
    Ok(Math.Abs(e.rating - (0.7 * 73 + 0.3 * att31)) < 1e-9 && e.change > 0, "CR7 win clean: " + e.rating.ToString("0.00") + " (" + e.change.ToString("+0.00") + ")");
    Ok(e.incCost < 0 && Math.Abs(e.incCost - (-0.7 * 2 / 10.0)) < 1e-9, "CR8 one more incident costs " + e.incCost.ToString("0.00"));
    // fewer than 10 races: missing ones count 50
    var nw = CrLive.Parse("{\"crLive\":{\"rating\":50,\"window\":[],\"adjustments\":[],\"attendanceRaces\":0}}");
    var en = nw.Estimate(10, 19, 0, 10, DateTime.UtcNow);
    Ok(Math.Abs(en.raceTotal - (60 * 9 / 18.0 + 40)) < 1e-9 && Math.Abs(en.rating - (0.7 * ((70 + 450) / 10.0) + 0.3 * (100 - 50 * Math.Pow(0.2, 1 / 20.0)))) < 1e-9, "CR9 first race, defaults");
    Ok(CrLive.Parse("{\"ok\":true}") == null, "CR10 no crLive");
}

// ---- open penalties ----
{
    var t0 = new DateTime(2026, 12, 20, 20, 0, 0, DateTimeKind.Utc);
    Ok(PenaltyTracker.Classify("penalty", "#14 J. Doe: DRIVE THROUGH PENALTY", out _) == "DT"
       && PenaltyTracker.Classify("penalty", "#14 J. Doe: STOP AND GO PENALTY (10 S)", out int sg) == "SG" && sg == 10
       && PenaltyTracker.Classify("penalty", "#14 J. Doe: 10 SECOND TIME PENALTY", out int tp) == "TIME" && tp == 10
       && PenaltyTracker.Classify("penalty", "#14 J. Doe: DISQUALIFIED - Track Limits", out _) == "DQ"
       && PenaltyTracker.Classify("clear", "#14 J. Doe: PENALTY CLEARED", out _) == "CLEAR"
       && PenaltyTracker.Classify("warning", "#14 J. Doe: WARNING", out _) == "", "PE1 classify iCAS lines");
    var p = new PenaltyTracker(); p.SetSession("a");
    p.OnMessage(1, "penalty", "#14 X: DRIVE THROUGH PENALTY", t0);
    p.OnMessage(2, "penalty", "#14 X: DRIVE THROUGH - Causing a collision", t0.AddSeconds(1));
    Ok(p.Display().kind == "DT" && p.Open.Count == 1, "PE2 DT + its reason line = one penalty");
    p.OnFlags(RaceLogic.FlagBlack, t0.AddSeconds(3));
    Ok(p.Display().sub.StartsWith("serve it now"), "PE3 black flag shown");
    p.OnFlags(0, t0.AddSeconds(60));
    Ok(p.Display().kind == "", "PE4 served when the black flag goes away");
    p.OnFlags(RaceLogic.FlagBlack, t0.AddSeconds(100));
    Ok(p.Display().kind == "BLACK", "PE5 black flag without a message");
    p.OnMessage(3, "penalty", "#14 X: STOP AND GO PENALTY (10 S)", t0.AddSeconds(101));
    Ok(p.Display().kind == "SG" && p.Display().text == "STOP & GO 10 S" && p.Open.Count == 1, "PE6 message names the black flag");
    p.OnMessage(4, "clear", "#14 X: PENALTY CLEARED", t0.AddSeconds(110));
    Ok(p.Display().kind == "", "PE7 cleared");
    p.OnMessage(5, "penalty", "#14 X: DRIVE THROUGH PENALTY", t0.AddSeconds(200));
    p.OnFlags(0, t0.AddSeconds(200 + PenaltyTracker.NoFlagExpireS + 1));
    Ok(p.Display().kind == "", "PE8 DT that iRacing never flagged expires");
    p.OnMessage(6, "penalty", "#14 X: 5 SECOND TIME PENALTY", t0.AddSeconds(900));
    p.OnMessage(7, "penalty", "#14 X: 10 SECOND TIME PENALTY", t0.AddSeconds(950));
    Ok(p.Display().text == "+15 S TIME PENALTY", "PE9 time penalties add up: " + p.Display().text);
    p.OnMessage(7, "penalty", "#14 X: 10 SECOND TIME PENALTY", t0.AddSeconds(951));
    Ok(p.Display().text == "+15 S TIME PENALTY", "PE10 same id once");
    p.OnFlags(RaceLogic.FlagDisqualify, t0.AddSeconds(960));
    Ok(p.Display().kind == "DQ", "PE11 DQ flag");
    p.SetSession("b");
    Ok(p.Display().kind == "", "PE12 new session = clean");
}

PedalTests.All(Ok);
ZoneTests.All(Ok);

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
    var champs = new List<ChampSeason>();
    foreach (var x in ProAmRoster.AllSeasons(lj))
    {
        var cs = ChampSeason.Parse(cls.Standings(x.Item1, x.Item2, default).Result);
        champs.Add(cs);
        var groups = string.Join(" ", cs.Rows.GroupBy(r => r.Group ?? "(guest)").Select(g => (g.Key == "" ? "all" : g.Key) + ":" + g.Count()));
        Console.WriteLine("live champ " + cs.League + " / " + cs.SeasonName + " proAm=" + cs.ProAm + " multi=" + cs.Multiclass + " table=" + cs.Table.Count + " part=" + cs.Participation + " rows " + groups);
    }
    Ok(champs.Count >= 5 && champs.Count(c => c.Table.Count > 0) >= 5, "LIVE championship tables parsed");
    var wct = champs.FirstOrDefault(c => c.League == "cas-gt3-wct");
    if (wct != null && wct.Rows.Count >= 3)
    {
        var ids = wct.Rows.Take(20).Select(r => r.Id).ToList();
        Ok(ChampSeason.Detect(champs, ids) == wct, "LIVE WCT field detected as WCT");
        var order = new RaceOrder(); foreach (var id in ids.AsEnumerable().Reverse()) order.Add(id, 20);
        var pr = ChampProjection.Project(wct, ids.Last(), new[] { order });
        Console.WriteLine("live projection last->first: " + (pr == null ? "none (no class)" : pr.Group + " P" + pr.Pos + " -> P" + pr.ProjPos + " +" + pr.RoundPoints));
    }
    try
    {
        var rc = cls.RaceControl(1, "07", 0, 0, default).Result;
        Console.WriteLine("live race-control answer: " + (rc.Length > 120 ? rc.Substring(0, 120) : rc));
    }
    catch (AggregateException e) { Console.WriteLine("live race-control: " + e.InnerException?.Message + " (CLS route not deployed yet?)"); }
}
Console.WriteLine(pass + " passed, " + fail + " failed");
return fail == 0 ? 0 : 1;
