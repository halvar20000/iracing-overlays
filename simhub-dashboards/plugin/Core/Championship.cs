using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;

namespace CASCommunity.Core
{
    /// <summary>One championship row from CLS /api/overlay/standings.</summary>
    public class ChampRow
    {
        public long Id;          // iRacing customer id
        public string Name = "";
        public int Rank;         // CLS order (tie-breaks included)
        public double Points;    // CLS total before this round (Pro/Am total in Pro/Am seasons)
        /// <summary>The table the driver is ranked in: "PRO" / "AM" (Pro/Am season), the car
        /// class (multiclass), "" (one table). null = scores nothing (unclassified Pro/Am guest).</summary>
        public string Group = "";
    }

    /// <summary>A league season's championship as CLS sends it. Pure - no HTTP.</summary>
    public class ChampSeason
    {
        public string League = "";
        public string LeagueName = "";
        public string SeasonId = "";
        public string SeasonName = "";
        public bool ProAm;
        public bool Multiclass;
        public int CompletedRounds;
        public Dictionary<int, double> Table = new Dictionary<int, double>();
        public Dictionary<int, double> ClassTable = new Dictionary<int, double>();
        public double Participation;
        public readonly List<ChampRow> Rows = new List<ChampRow>();
        public readonly Dictionary<long, ChampRow> ById = new Dictionary<long, ChampRow>();

        /// <summary>Below this share of the group winner's laps: no race points (CLS default 50 %).</summary>
        public const double MinDistance = 0.5;
        /// <summary>Participation points need this share (CLS 75 %).</summary>
        public const double ParticipationDistance = 0.75;

        public static ChampSeason Parse(string body)
        {
            var root = JObject.Parse(body);
            var season = root["season"] as JObject ?? new JObject();
            var league = root["league"] as JObject ?? new JObject();
            var sc = root["scoring"] as JObject ?? new JObject();
            var s = new ChampSeason
            {
                League = (string)league["slug"] ?? "",
                LeagueName = (string)league["name"] ?? "",
                SeasonId = (string)season["id"] ?? "",
                SeasonName = (string)season["name"] ?? "",
                ProAm = (bool?)season["proAmEnabled"] ?? false,
                Multiclass = (bool?)season["isMulticlass"] ?? false,
                CompletedRounds = (int?)season["completedRounds"] ?? 0,
                Table = ParseTable(sc["pointsTable"]),
                ClassTable = ParseTable(sc["classPointsTable"]),
                Participation = (double?)sc["participationPoints"] ?? 0,
            };
            if (s.ClassTable.Count == 0) s.ClassTable = s.Table;
            int order = 0;
            foreach (var r in (root["standings"] as JArray) ?? new JArray())
            {
                order++;
                if (r["excludedAt"] != null && r["excludedAt"].Type != JTokenType.Null) continue;
                if (!long.TryParse((string)r["iracingMemberId"] ?? "", out long id) || id <= 0) continue;
                string group = "";
                if (s.ProAm)
                {
                    var pa = ((string)r["proAmClass"] ?? "").Trim().ToUpperInvariant();
                    group = pa == "PRO" || pa == "AM" ? pa : null;
                }
                else if (s.Multiclass)
                    group = ((string)r["carClassName"] ?? "").Trim();
                var row = new ChampRow
                {
                    Id = id,
                    Name = (string)r["name"] ?? "",
                    Rank = (int?)r["rank"] ?? order,
                    Points = (double?)r["points"] ?? 0,
                    Group = group,
                };
                if (s.ById.ContainsKey(id)) continue;
                s.Rows.Add(row);
                s.ById[id] = row;
            }
            return s;
        }

        private static Dictionary<int, double> ParseTable(JToken t)
        {
            var d = new Dictionary<int, double>();
            if (t is JObject o)
                foreach (var p in o.Properties())
                    if (int.TryParse(p.Name, out int pos) && p.Value.Type != JTokenType.Null)
                        d[pos] = (double)p.Value;
            return d;
        }

        /// <summary>The season whose roster holds the most drivers of this field (at least
        /// 3 and half of the field) - same rule as the stream overlays; else null.</summary>
        public static ChampSeason Detect(IEnumerable<ChampSeason> seasons, ICollection<long> fieldIds)
        {
            var ids = fieldIds.Where(i => i > 0).Distinct().ToList();
            if (ids.Count == 0) return null;
            ChampSeason best = null;
            int bestHit = 0;
            foreach (var s in seasons)
            {
                int hit = ids.Count(i => s.ById.ContainsKey(i));
                if (hit < ProAmRoster.MinMatches || hit < ProAmRoster.MinShare * ids.Count) continue;
                if (hit > bestHit || (hit == bestHit && best != null && s.CompletedRounds > best.CompletedRounds))
                {
                    best = s;
                    bestHit = hit;
                }
            }
            return best;
        }
    }

    /// <summary>A finishing / running order of one race: iRacing ids, first = leader, with laps.</summary>
    public class RaceOrder
    {
        public readonly List<(long id, int laps)> Cars = new List<(long, int)>();
        public RaceOrder Add(long id, int laps) { Cars.Add((id, laps)); return this; }
    }

    public class ChampResult
    {
        public string Group = "";
        public int Pos;            // place in the group before this round
        public int ProjPos;        // if the race ended now
        public double Points;
        public double ProjPoints;
        public double RoundPoints; // this round so far (earlier races + the live one)
        public int GroupCount;
        public string AheadName = "";
        public double AheadGap;    // points I need to reach the one above (projected), 0 = none
        public string BehindName = "";
        public double BehindGap;   // my margin to the one below (projected), 0 = none
    }

    public static class ChampProjection
    {
        /// <summary>Points per driver for one race: positions inside each group, counted over
        /// championship drivers only (guests do not push anyone down), CLS distance rules.</summary>
        public static Dictionary<long, double> RacePoints(ChampSeason s, RaceOrder race)
        {
            var pts = new Dictionary<long, double>();
            var pos = new Dictionary<string, int>();
            var leaderLaps = new Dictionary<string, int>();
            var table = s.ProAm ? s.ClassTable : s.Table;
            foreach (var (id, laps) in race.Cars)
            {
                if (!s.ById.TryGetValue(id, out var row) || row.Group == null) continue;
                string g = row.Group;
                pos[g] = pos.TryGetValue(g, out int p) ? p + 1 : 1;
                if (!leaderLaps.ContainsKey(g)) leaderLaps[g] = laps;
                int lead = Math.Max(leaderLaps[g], 1);
                double v = 0;
                if (laps >= MinShare(lead, ChampSeason.MinDistance) && table.TryGetValue(pos[g], out double tp)) v += tp;
                if (s.Participation > 0 && laps >= MinShare(lead, ChampSeason.ParticipationDistance)) v += s.Participation;
                pts[id] = v;
            }
            return pts;
        }

        private static double MinShare(int leaderLaps, double share) => leaderLaps * share - 1e-9;

        /// <summary>My championship now and if the races of this round ended as given.</summary>
        public static ChampResult Project(ChampSeason s, long me, IEnumerable<RaceOrder> races)
        {
            if (s == null || !s.ById.TryGetValue(me, out var mine) || mine.Group == null) return null;
            var round = new Dictionary<long, double>();
            foreach (var r in races)
                foreach (var kv in RacePoints(s, r))
                    round[kv.Key] = (round.TryGetValue(kv.Key, out double v) ? v : 0) + kv.Value;
            var group = s.Rows.Where(r => r.Group == mine.Group).OrderBy(r => r.Rank).ToList();
            double Proj(ChampRow r) => r.Points + (round.TryGetValue(r.Id, out double v) ? v : 0);
            var proj = group.OrderByDescending(Proj).ThenBy(r => r.Rank).ToList();
            int pi = proj.IndexOf(mine);
            var res = new ChampResult
            {
                Group = mine.Group,
                Pos = group.IndexOf(mine) + 1,
                ProjPos = pi + 1,
                Points = mine.Points,
                ProjPoints = Proj(mine),
                RoundPoints = round.TryGetValue(me, out double rp) ? rp : 0,
                GroupCount = group.Count,
            };
            if (pi > 0) { res.AheadName = proj[pi - 1].Name; res.AheadGap = Proj(proj[pi - 1]) - res.ProjPoints; }
            if (pi < proj.Count - 1) { res.BehindName = proj[pi + 1].Name; res.BehindGap = res.ProjPoints - Proj(proj[pi + 1]); }
            return res;
        }

        /// <summary>"J. Smith" - short names for a dash line.</summary>
        public static string Short(string name)
        {
            var parts = (name ?? "").Trim().Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
            if (parts.Length < 2) return name ?? "";
            return parts[0].Substring(0, 1) + ". " + string.Join(" ", parts.Skip(1));
        }
    }
}
