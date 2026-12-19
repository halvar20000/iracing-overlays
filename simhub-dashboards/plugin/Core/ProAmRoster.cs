using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;

namespace CASCommunity.Core
{
    /// <summary>
    /// PRO / AM classes of the CAS Pro/Am leagues (GT3 WCT) from CLS, by iRacing
    /// customer id. Same rule as the stream overlays (cls_proam.py): the bars only
    /// count when the session IS such a league's field - at least MinMatches drivers
    /// and MinShare of the field on its roster - so a WCT driver in a PCC race gets
    /// none. Pure: parsing + lookup; the HTTP lives in ClsClient.
    /// </summary>
    public class ProAmRoster
    {
        public const int MinMatches = 3;
        public const double MinShare = 0.5;

        private readonly Dictionary<long, string> _cls = new Dictionary<long, string>();
        /// <summary>Everyone registered in a Pro/Am season (with or without a class).</summary>
        private readonly HashSet<long> _roster = new HashSet<long>();
        public int Count => _roster.Count;
        public DateTime LoadedUtc { get; private set; }
        public string Seasons { get; private set; } = "";

        /// <summary>From /api/overlay/leagues: (league slug, season id) of every league
        /// with a Pro/Am season - the ACTIVE one, else the first listed (registration).</summary>
        public static List<Tuple<string, string>> ProAmSeasons(string leaguesJson)
        {
            var res = new List<Tuple<string, string>>();
            var root = JObject.Parse(leaguesJson);
            foreach (var l in (root["leagues"] as JArray) ?? new JArray())
            {
                var seasons = ((l["seasons"] as JArray) ?? new JArray())
                    .Where(s => (bool?)s["proAmEnabled"] == true).ToList();
                if (seasons.Count == 0) continue;
                var pick = seasons.FirstOrDefault(s => (string)s["status"] == "ACTIVE") ?? seasons[0];
                res.Add(Tuple.Create((string)l["slug"], (string)pick["id"]));
            }
            return res;
        }

        /// <summary>From /api/overlay/leagues: (league slug, season id) of EVERY league - the
        /// ACTIVE season, else the first listed (championship + CAS Rating detection).</summary>
        public static List<Tuple<string, string>> AllSeasons(string leaguesJson)
        {
            var res = new List<Tuple<string, string>>();
            var root = JObject.Parse(leaguesJson);
            foreach (var l in (root["leagues"] as JArray) ?? new JArray())
            {
                var seasons = ((l["seasons"] as JArray) ?? new JArray()).ToList();
                if (seasons.Count == 0) continue;
                var pick = seasons.FirstOrDefault(s => (string)s["status"] == "ACTIVE") ?? seasons[0];
                res.Add(Tuple.Create((string)l["slug"], (string)pick["id"]));
            }
            return res;
        }

        /// <summary>Replace the roster with the given /api/overlay/standings bodies.</summary>
        public void Load(IEnumerable<string> standingsJsons, DateTime nowUtc)
        {
            var cls = new Dictionary<long, string>();
            var roster = new HashSet<long>();
            var names = new List<string>();
            foreach (var body in standingsJsons)
            {
                var root = JObject.Parse(body);
                var sn = (string)root["season"]?["name"];
                if (!string.IsNullOrEmpty(sn)) names.Add(sn);
                foreach (var r in (root["standings"] as JArray) ?? new JArray())
                {
                    if (!long.TryParse((string)r["iracingMemberId"] ?? "", out long id) || id <= 0) continue;
                    if (r["excludedAt"] != null && r["excludedAt"].Type != JTokenType.Null) continue;
                    roster.Add(id);
                    var pa = ((string)r["proAmClass"] ?? "").Trim().ToUpperInvariant();
                    if (pa == "PRO" || pa == "AM") cls[id] = pa;
                }
            }
            _cls.Clear(); foreach (var kv in cls) _cls[kv.Key] = kv.Value;
            _roster.Clear(); foreach (var id in roster) _roster.Add(id);
            LoadedUtc = nowUtc;
            Seasons = string.Join(", ", names);
        }

        /// <summary>Is this session a Pro/Am league's field?</summary>
        public bool FieldActive(ICollection<long> fieldIds)
        {
            var ids = fieldIds.Where(i => i > 0).ToList();
            if (ids.Count == 0) return false;
            int hit = ids.Count(i => _roster.Contains(i));
            return hit >= MinMatches && hit >= MinShare * ids.Count;
        }

        /// <summary>"PRO" / "AM" / "NR" (in the field but not rated yet) / "" (no Pro/Am field).</summary>
        public string Lookup(long userId, bool fieldActive)
        {
            if (!fieldActive || userId <= 0) return "";
            return _cls.TryGetValue(userId, out var c) ? c : "NR";
        }

        /// <summary>Same colours as the tower / trackmap: PRO red, AM green, NR black.</summary>
        public static string Color(string proAm)
        {
            switch (proAm)
            {
                case "PRO": return "#FFE53935";
                case "AM": return "#FF43A047";
                case "NR": return "#FF000000";
                default: return "#00000000";
            }
        }
    }
}
