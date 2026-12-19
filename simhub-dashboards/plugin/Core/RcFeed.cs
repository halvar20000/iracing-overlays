using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Newtonsoft.Json.Linq;

namespace CASCommunity.Core
{
    /// <summary>One Race Control line from CLS (iCASControl -> CLS -> this plugin).</summary>
    public class RcMessage
    {
        public long Id;
        public string Kind = "message";   // message / private / penalty / warning / clear / caution / test
        public string Text = "";
        public string CarNumber = "";      // "" = for everybody
        public bool Private;
        public string Sender = "";
        /// <summary>Local wall clock (UTC) when the line was sent by iCAS, from the
        /// server's own clock difference - never the PC's clock vs the server's.</summary>
        public DateTime SentLocalUtc;
        /// <summary>A private line or a penalty / warning about MY car.</summary>
        public bool ForMe;
    }

    /// <summary>
    /// Pure state of the Race Control feed: merges what CLS returns, decides what is
    /// on screen. No SimHub, no HTTP - tested on its own (tests/).
    /// </summary>
    public class RcFeed
    {
        public const int Keep = 30;

        private readonly List<RcMessage> _msgs = new List<RcMessage>();
        public long LastId { get; private set; }
        public long SubsessionId { get; private set; }
        public string MyCar { get; private set; } = "";
        /// <summary>Goes up by one for every NEW line (dash: flash / sound on change).</summary>
        public int Seq { get; private set; }
        private bool _first = true;

        public IReadOnlyList<RcMessage> Messages => _msgs;

        /// <summary>New race (other SubSessionID) or other car: start over.</summary>
        public bool SetSession(long subsessionId, string myCar)
        {
            myCar = myCar ?? "";
            if (subsessionId == SubsessionId && myCar == MyCar) return false;
            SubsessionId = subsessionId;
            MyCar = myCar;
            _msgs.Clear();
            LastId = 0;
            _first = true;
            return true;
        }

        /// <summary>Merge a CLS answer ({now, messages:[...]}). Returns the number of new
        /// lines. On the FIRST answer of a session, lines older than
        /// <paramref name="freshS"/> are history only (no pop-up for a driver joining late).</summary>
        public int Merge(string json, DateTime nowLocalUtc, double freshS = 20)
        {
            var root = JObject.Parse(json);
            DateTime serverNow = ParseTime((string)root["now"]) ?? nowLocalUtc;
            var arr = root["messages"] as JArray;
            int added = 0;
            if (arr != null)
            {
                foreach (var t in arr)
                {
                    long id = (long?)t["id"] ?? 0;
                    if (id <= LastId) continue;
                    var received = ParseTime((string)t["receivedAt"]) ?? serverNow;
                    double ageS = Math.Max(0, (serverNow - received).TotalSeconds);
                    var m = new RcMessage
                    {
                        Id = id,
                        Kind = (string)t["kind"] ?? "message",
                        Text = (string)t["text"] ?? "",
                        CarNumber = (string)t["carNumber"] ?? "",
                        Private = (bool?)t["private"] ?? false,
                        Sender = (string)t["sender"] ?? "",
                        SentLocalUtc = nowLocalUtc.AddSeconds(-ageS),
                    };
                    m.ForMe = m.Private || (MyCar != "" && m.CarNumber == MyCar
                                            && (m.Kind == "penalty" || m.Kind == "warning" || m.Kind == "clear"));
                    if (_first && ageS > freshS)
                        m.SentLocalUtc = DateTime.MinValue.AddDays(1); // history: never pops up
                    _msgs.Add(m);
                    LastId = Math.Max(LastId, id);
                    added++;
                }
            }
            _first = false;
            if (_msgs.Count > Keep) _msgs.RemoveRange(0, _msgs.Count - Keep);
            if (added > 0) Seq += added;
            return added;
        }

        /// <summary>The line to show now: the newest one younger than showS seconds; a line
        /// FOR ME wins over a general one for its first forMeS seconds.</summary>
        public RcMessage Current(DateTime nowLocalUtc, double showS, double forMeS)
        {
            RcMessage best = null;
            for (int i = _msgs.Count - 1; i >= 0; i--)
            {
                var m = _msgs[i];
                double age = (nowLocalUtc - m.SentLocalUtc).TotalSeconds;
                double limit = m.ForMe ? Math.Max(showS, forMeS) : showS;
                if (age < 0 || age > limit) continue;
                if (best == null) best = m;
                if (m.ForMe) return m;
            }
            return best;
        }

        /// <summary>Newest first, at most n.</summary>
        public List<RcMessage> Latest(int n)
            => Enumerable.Reverse(_msgs).Take(n).ToList();

        public static string Header(RcMessage m)
        {
            if (m == null) return "";
            if (m.Private) return "RACE CONTROL - PRIVATE";
            switch (m.Kind)
            {
                case "penalty": return "PENALTY";
                case "warning": return "WARNING";
                case "clear": return "PENALTY CLEARED";
                case "caution": return "FULL COURSE YELLOW";
                case "test": return "TEST";
                default: return "RACE CONTROL";
            }
        }

        /// <summary>ARGB for Dash Studio (#AARRGGBB).</summary>
        public static string Color(RcMessage m)
        {
            if (m == null) return "#00000000";
            if (m.Private) return "#FF7E57C2";            // violet like iRacing's RC lines
            switch (m.Kind)
            {
                case "penalty": return "#FFE53935";
                case "warning": return "#FFFFA000";
                case "clear": return "#FF43A047";
                case "caution": return "#FFFDD835";
                case "test": return "#FF607D8B";
                default: return "#FF5E35B1";
            }
        }

        private static DateTime? ParseTime(string s)
        {
            if (string.IsNullOrEmpty(s)) return null;
            if (DateTime.TryParse(s, CultureInfo.InvariantCulture,
                    DateTimeStyles.AdjustToUniversal | DateTimeStyles.AssumeUniversal, out var t))
                return t;
            return null;
        }
    }
}
