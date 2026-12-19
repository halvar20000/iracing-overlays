using System.Globalization;
using Newtonsoft.Json.Linq;

namespace CASCommunity.Core
{
    /// <summary>The driver's CAS Rating as CLS /api/simhub/me sends it, plus the lines the
    /// plugin page shows. Pure - tested in plugin/tests.</summary>
    public class CrInfo
    {
        public bool Rated;
        public double Rating;
        public double? Delta;
        public int? Place;
        public int RankedCount;
        public int Races;

        static readonly CultureInfo Inv = CultureInfo.InvariantCulture;

        /// <summary>null when the answer carries no rating.</summary>
        public static CrInfo Parse(string body)
        {
            try
            {
                var cr = JObject.Parse(body)["cr"] as JObject;
                if (cr == null) return null;
                return new CrInfo
                {
                    Rated = (bool?)cr["rated"] ?? false,
                    Rating = (double?)cr["rating"] ?? 0,
                    Delta = (double?)cr["delta"],
                    Place = (int?)cr["place"],
                    RankedCount = (int?)cr["rankedCount"] ?? 0,
                    Races = (int?)cr["races"] ?? 0,
                };
            }
            catch { return null; }
        }

        /// <summary>"63.4"</summary>
        public string RatingText => Rating.ToString("0.0", Inv);

        /// <summary>"P12 of 140 · +1.2 since your last race" / "not ranked yet - drive a CAS race"</summary>
        public string Line
        {
            get
            {
                if (!Rated) return "not ranked yet - drive a CAS league race";
                string s = Place.HasValue ? "P" + Place.Value + " of " + RankedCount : "";
                if (Delta.HasValue && System.Math.Abs(Delta.Value) >= 0.05)
                    s += (s == "" ? "" : "  ·  ") + (Delta.Value > 0 ? "+" : "") + Delta.Value.ToString("0.0", Inv) + " since your last race";
                if (Races > 0) s += (s == "" ? "" : "  ·  ") + Races + (Races == 1 ? " race" : " races");
                return s;
            }
        }
    }
}
