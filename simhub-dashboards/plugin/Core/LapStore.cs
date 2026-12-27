using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace CASCommunity.Core
{
    /// <summary>What a stored lap was driven with. Shown only - a lap is kept per track + car (rain separately),
    /// never per setup, fuel or temperature.</summary>
    public class LapMeta
    {
        public string Setup = "";
        public bool Modified;            // the setup was changed after loading
        public double FuelL = -1;        // at the start of the lap (-1 = unknown)
        public double TrackC = double.NaN, AirC = double.NaN;
        public int Wetness;              // iRacing TrackWetness 0 (unknown) .. 7
        public long CustId;              // who drove it (0 = unknown): a shared rig never sends it for someone else
        public string At = "";           // UTC, ISO

        private static readonly string[] Wet = { "", "dry", "mostly dry", "very lightly wet", "lightly wet", "moderately wet", "very wet", "extremely wet" };

        /// <summary>"setup Sprint_v3 (modified), 34.2 l, track 28 °C, lightly wet, 27.12.2026"; "" = nothing known.</summary>
        public string Text()
        {
            var c = CultureInfo.InvariantCulture; var p = new List<string>();
            if (!string.IsNullOrEmpty(Setup)) p.Add("setup " + Setup + (Modified ? " (modified)" : ""));
            if (FuelL >= 0) p.Add(FuelL.ToString("0.0", c) + " l");
            if (!double.IsNaN(TrackC)) p.Add("track " + TrackC.ToString("0", c) + " °C");
            if (Wetness > 0 && Wetness < Wet.Length) p.Add(Wet[Wetness]);
            if (DateTime.TryParse(At, c, DateTimeStyles.RoundtripKind, out var d)) p.Add(d.ToLocalTime().ToString("dd.MM.yyyy", c));
            return string.Join(", ", p);
        }

        public JObject ToJson() => new JObject
        {
            ["setup"] = Setup ?? "", ["modified"] = Modified,
            ["fuelL"] = FuelL >= 0 ? (JToken)Math.Round(FuelL, 2) : JValue.CreateNull(),
            ["trackC"] = Num(TrackC), ["airC"] = Num(AirC), ["wetness"] = Wetness, ["custId"] = CustId, ["at"] = At ?? "",
        };

        private static JToken Num(double v) => double.IsNaN(v) ? JValue.CreateNull() : (JToken)Math.Round(v, 1);

        /// <summary>null = a lap from before 0.7.0, nothing known.</summary>
        public static LapMeta FromJson(JToken t)
        {
            if (!(t is JObject o)) return null;
            double D(string k, double f) { var x = o[k]; return x != null && (x.Type == JTokenType.Float || x.Type == JTokenType.Integer) ? (double)x : f; }
            string S(string k) { var x = o[k]; return x == null || x.Type == JTokenType.Null ? "" : x.Type == JTokenType.Date ? ((DateTime)x).ToUniversalTime().ToString("o") : x.ToString(); }
            return new LapMeta
            {
                Setup = S("setup"), Modified = o["modified"]?.Type == JTokenType.Boolean && (bool)o["modified"],
                FuelL = D("fuelL", -1), TrackC = D("trackC", double.NaN), AirC = D("airC", double.NaN),
                Wetness = (int)D("wetness", 0), CustId = (long)D("custId", 0), At = S("at"),
            };
        }
    }

    /// <summary>One lap slot: track + car, dry or wet.</summary>
    public struct LapSlot
    {
        public string Track, Car; public bool Wet;
        public string Query => "?track=" + Uri.EscapeDataString(Track) + "&car=" + Uri.EscapeDataString(Car) + "&wet=" + (Wet ? 1 : 0);
        public override string ToString() => Track + "__" + Car + (Wet ? "__wet" : "");
    }

    /// <summary>The driver's laps in CLS (/api/simhub/lap): the faster one wins, on either side.</summary>
    public class LapCloud
    {
        /// <summary>(method, path + query, body) -> (HTTP status, body)</summary>
        public Func<string, string, string, Task<(int status, string body)>> Send;

        public const string Path = "/api/simhub/lap";

        public class Result
        {
            public bool Ok; public string Note = "";
            public string Faster;            // the CLS lap when it is faster than mine
            public bool DropMine;            // the driver deleted this very lap in CLS (or on another PC)
            // a team mate's lap chosen on the CLS team page
            public string TemplateId = "", TemplateName = "";
            public string Template;          // its samples; null = the plugin already has this one
        }

        public async Task<Result> Delete(LapSlot s)
        {
            var (st, _) = await Send("DELETE", Path + s.Query, null).ConfigureAwait(false);
            return new Result { Ok = st == 200, Note = st == 200 ? "deleted" : Why(st) };
        }

        public async Task<Result> Sync(LapSlot s, SpeedPlan mine, bool mayUpload, double length, string haveTemplate = "")
        {
            var (st, body) = await Send("GET", Path + s.Query + (mine == null ? "" : "&mine=" + mine.LapTime.ToString("R", CultureInfo.InvariantCulture)) + (haveTemplate == "" ? "" : "&have=" + Uri.EscapeDataString(haveTemplate)), null).ConfigureAwait(false);
            if (st != 200) return new Result { Note = Why(st) };
            JObject o;
            try { o = JObject.Parse(body); } catch { return new Result { Note = "CLS answered something else" }; }
            var r = new Result { Ok = true };
            if (o["template"] is JObject t)
            {
                r.TemplateId = (string)t["id"] ?? ""; r.TemplateName = (string)t["name"] ?? "";
                if (t["lap"] is JObject tl) r.Template = tl.ToString(Formatting.None);
            }
            if (mine != null && o["deleted"] is JArray gone && gone.Any(x => Same((double)x, mine.LapTime))) { r.DropMine = true; r.Note = "deleted in CLS"; mine = null; }
            var lap = o["lap"];
            var theirs = lap is JObject ? SpeedPlan.FromJson(lap.ToString(Formatting.None), length) : null;
            if (theirs != null && (mine == null || theirs.LapTime < mine.LapTime - 0.0005)) { r.Note = "loaded from CLS"; r.Faster = lap.ToString(Formatting.None); return r; }
            if (mine == null) { if (r.Note == "") r.Note = "no lap in CLS yet"; return r; }
            var time = o["lapTime"];         // the samples are left out when it is this very lap
            if ((theirs != null && Same(theirs.LapTime, mine.LapTime)) || (time?.Type == JTokenType.Float && Same((double)time, mine.LapTime)) || (time?.Type == JTokenType.Integer && Same((double)time, mine.LapTime))) { r.Note = "saved in CLS"; return r; }
            if (!mayUpload) { r.Note = "not saved (driven by another iRacing account)"; return r; }
            var send = new JObject { ["track"] = s.Track, ["car"] = s.Car, ["wet"] = s.Wet, ["lap"] = JObject.Parse(mine.ToJson()) };
            (st, body) = await Send("POST", Path, send.ToString(Formatting.None)).ConfigureAwait(false);
            r.Ok = st == 200; r.Note = st == 200 ? "saved in CLS" : Why(st);
            return r;
        }

        private static bool Same(double a, double b) => Math.Abs(a - b) < 0.0006;

        private static string Why(int st) => st == 401 ? "CLS refused the key - connect again" : st == 404 ? "CLS does not know laps yet" : "CLS error " + st;
    }
}
