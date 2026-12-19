using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;

namespace CASCommunity.Core
{
    /// <summary>One penalty I still have to serve (or that is added to my result).</summary>
    public class OpenPenalty
    {
        public string Kind = "";   // DT / SG / BLACK / TIME / DQ
        public int Seconds;        // SG hold, TIME seconds
        public DateTime SinceUtc;
        public bool FlagSeen;      // iRacing's black flag showed for it
    }

    /// <summary>
    /// My OPEN penalties for the dash box: from Race Control lines about my car (iCAS ->
    /// CLS) and iRacing's own black / DQ flag on my car. A drive-through / stop &amp; go stays
    /// until it is served (the black flag went away), cleared, or - if iRacing never showed
    /// the flag - after <see cref="NoFlagExpireS"/>. Time penalties stay for the session
    /// (added to the result). Pure - tested in tests/.
    /// </summary>
    public class PenaltyTracker
    {
        public const double NoFlagExpireS = 300;
        public const double SameMessageS = 30;

        private readonly List<OpenPenalty> _open = new List<OpenPenalty>();
        private readonly HashSet<long> _seenIds = new HashSet<long>();
        private bool _blackWas;
        private string _session = "";
        private DateTime _lastMsgUtc = DateTime.MinValue;
        private string _lastMsgKind = "";

        public IReadOnlyList<OpenPenalty> Open => _open;
        public bool Disqualified { get; private set; }

        /// <summary>New session (or other car): forget everything.</summary>
        public void SetSession(string key)
        {
            if (key == _session) return;
            _session = key;
            _open.Clear();
            _seenIds.Clear();
            _blackWas = false;
            Disqualified = false;
        }

        static readonly Regex Dt = new Regex(@"DRIVE[\s-]*TH?R?OUGH", RegexOptions.IgnoreCase);
        static readonly Regex Sg = new Regex(@"STOP\s*(AND|&|\+|-)?\s*GO|S\s*&\s*G\b", RegexOptions.IgnoreCase);
        static readonly Regex Dq = new Regex(@"DISQUALIF|\bDSQ\b|\bDQ\b", RegexOptions.IgnoreCase);
        static readonly Regex Clear = new Regex(@"PENALT(Y|IES)\s+CLEARED|\bCLEARED\b", RegexOptions.IgnoreCase);
        static readonly Regex TimePen = new Regex(@"(\d{1,3})\s*(SECOND|SECONDS|SEC|S)\b[^\n]*TIME\s+PENALTY|TIME\s+PENALTY[^\d\n]*\+?(\d{1,3})\s*(S|SEC|SECONDS?)\b|\+\s*(\d{1,3})\s*S\b", RegexOptions.IgnoreCase);
        static readonly Regex Secs = new Regex(@"(\d{1,3})\s*(S|SEC|SECONDS?)\b", RegexOptions.IgnoreCase);

        /// <summary>What a Race Control line about my car means: DT / SG / TIME / DQ / CLEAR / "".</summary>
        public static string Classify(string kind, string text, out int seconds)
        {
            seconds = 0;
            text = text ?? "";
            if (kind == "clear" || Clear.IsMatch(text)) return "CLEAR";
            if (kind != "penalty") return "";
            if (Dq.IsMatch(text)) return "DQ";
            if (Dt.IsMatch(text)) return "DT";
            if (Sg.IsMatch(text))
            {
                var m = Secs.Match(text);
                if (m.Success) int.TryParse(m.Groups[1].Value, out seconds);
                return "SG";
            }
            var t = TimePen.Match(text);
            if (t.Success)
            {
                string v = t.Groups[1].Success ? t.Groups[1].Value : t.Groups[3].Success ? t.Groups[3].Value : t.Groups[5].Value;
                int.TryParse(v, out seconds);
                return "TIME";
            }
            return "";
        }

        /// <summary>A Race Control line about my car (each id once).</summary>
        public void OnMessage(long id, string kind, string text, DateTime nowUtc)
        {
            if (id > 0 && !_seenIds.Add(id)) return;
            string c = Classify(kind, text, out int secs);
            if (c == "") return;
            if (c == "CLEAR")
            {
                _open.RemoveAll(p => p.Kind != "DQ");
                Disqualified = false;
                _open.RemoveAll(p => p.Kind == "DQ");
                return;
            }
            // iCAS sends a penalty and then its reason line; the same penalty twice within
            // SameMessageS is one penalty.
            if ((c == "DT" || c == "SG" || c == "DQ") && c == _lastMsgKind && (nowUtc - _lastMsgUtc).TotalSeconds < SameMessageS)
                return;
            _lastMsgKind = c;
            _lastMsgUtc = nowUtc;
            if (c == "DQ") { Disqualified = true; return; }
            if (c == "DT" || c == "SG")
            {
                // a generic black flag seen before the message becomes this penalty
                var black = _open.FirstOrDefault(p => p.Kind == "BLACK");
                if (black != null) { black.Kind = c; black.Seconds = secs; return; }
            }
            _open.Add(new OpenPenalty { Kind = c, Seconds = secs, SinceUtc = nowUtc });
        }

        /// <summary>iRacing's flags on my car, every few ticks.</summary>
        public void OnFlags(int carFlags, DateTime nowUtc)
        {
            bool black = (carFlags & RaceLogic.FlagBlack) != 0;
            if ((carFlags & RaceLogic.FlagDisqualify) != 0) Disqualified = true;
            if (black && !_blackWas)
            {
                var p = _open.FirstOrDefault(x => (x.Kind == "DT" || x.Kind == "SG") && !x.FlagSeen);
                if (p != null) p.FlagSeen = true;
                else if (!_open.Any(x => x.Kind == "BLACK")) _open.Add(new OpenPenalty { Kind = "BLACK", SinceUtc = nowUtc, FlagSeen = true });
            }
            if (!black && _blackWas)
            {
                // served: the oldest one the flag was out for
                var p = _open.FirstOrDefault(x => x.FlagSeen && (x.Kind == "DT" || x.Kind == "SG" || x.Kind == "BLACK"));
                if (p != null) _open.Remove(p);
            }
            _blackWas = black;
            _open.RemoveAll(x => (x.Kind == "DT" || x.Kind == "SG") && !x.FlagSeen
                                 && (nowUtc - x.SinceUtc).TotalSeconds > NoFlagExpireS);
        }

        /// <summary>What the box shows: (kind, headline, sub line, colour); kind "" = nothing.</summary>
        public (string kind, string text, string sub, string color) Display()
        {
            const string Red = "#FFE53935", Amber = "#FFFFA000";
            if (Disqualified) return ("DQ", "DISQUALIFIED", "black flag - leave the track", Red);
            var serve = _open.FirstOrDefault(p => p.Kind == "DT" || p.Kind == "SG" || p.Kind == "BLACK");
            int more = _open.Count(p => p.Kind == "DT" || p.Kind == "SG" || p.Kind == "BLACK") - 1;
            string extra = more > 0 ? "  (+" + more + " more)" : "";
            if (serve != null)
            {
                switch (serve.Kind)
                {
                    case "DT": return ("DT", "DRIVE THROUGH" + extra, serve.FlagSeen ? "serve it now - pit lane" : "black flag follows - serve it in the pit lane", Red);
                    case "SG": return ("SG", "STOP & GO" + (serve.Seconds > 0 ? " " + serve.Seconds + " S" : "") + extra, "stop in your pit box", Red);
                    default: return ("BLACK", "BLACK FLAG" + extra, "penalty to serve - pit lane", Red);
                }
            }
            int time = _open.Where(p => p.Kind == "TIME").Sum(p => p.Seconds);
            if (_open.Any(p => p.Kind == "TIME"))
                return ("TIME", time > 0 ? "+" + time + " S TIME PENALTY" : "TIME PENALTY", "added to your result", Amber);
            return ("", "", "", "#00000000");
        }
    }
}
