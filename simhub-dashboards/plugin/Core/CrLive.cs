using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;

namespace CASCommunity.Core
{
    /// <summary>
    /// The driver's CAS Rating "if the race ended now" - the CLS formula (cas-rating.ts)
    /// with this race added at the front of the 10-race window. Inputs come from CLS
    /// /api/simhub/me ("crLive": the current window, deductions, attendance, constants).
    /// Pure - tested in tests/.
    /// </summary>
    public class CrLive
    {
        public double Rating;
        public readonly List<(double total, DateTime at)> Window = new List<(double, DateTime)>();
        public readonly List<(double points, DateTime at)> Adjustments = new List<(double, DateTime)>();
        public int AttendanceRaces;
        public int W = 10;
        public double Start = 50, PlaceMax = 60, CleanMax = 40, CleanPerIncident = 4;
        public double WPerf = 0.7, WAtt = 0.3, AttFor90 = 20;

        public static CrLive Parse(string body)
        {
            try
            {
                var o = JObject.Parse(body)["crLive"] as JObject;
                if (o == null) return null;
                var c = new CrLive
                {
                    Rating = (double?)o["rating"] ?? 50,
                    AttendanceRaces = (int?)o["attendanceRaces"] ?? 0,
                };
                foreach (var e in (o["window"] as JArray) ?? new JArray())
                    c.Window.Add(((double?)e["total"] ?? 0, (DateTime?)e["at"] ?? DateTime.MinValue));
                foreach (var e in (o["adjustments"] as JArray) ?? new JArray())
                    c.Adjustments.Add(((double?)e["points"] ?? 0, (DateTime?)e["at"] ?? DateTime.MinValue));
                var k = o["k"] as JObject;
                if (k != null)
                {
                    c.W = (int?)k["window"] ?? c.W;
                    c.Start = (double?)k["start"] ?? c.Start;
                    c.PlaceMax = (double?)k["placeMax"] ?? c.PlaceMax;
                    c.CleanMax = (double?)k["cleanMax"] ?? c.CleanMax;
                    c.CleanPerIncident = (double?)k["cleanPerIncident"] ?? c.CleanPerIncident;
                    c.WPerf = (double?)k["wPerformance"] ?? c.WPerf;
                    c.WAtt = (double?)k["wAttendance"] ?? c.WAtt;
                    c.AttFor90 = (double?)k["attRacesFor90"] ?? c.AttFor90;
                }
                return c;
            }
            catch { return null; }
        }

        public double PlacePoints(int position, int fieldSize)
        {
            if (fieldSize <= 1) return PlaceMax;
            int p = Math.Min(Math.Max(position, 1), fieldSize);
            return PlaceMax * (fieldSize - p) / (fieldSize - 1);
        }

        public double CleanPoints(int incidents, int laps)
        {
            double per10 = incidents * 10.0 / Math.Max(laps, 1);
            return Math.Max(0, CleanMax - CleanPerIncident * per10);
        }

        /// <summary>Race points of this race (0..100), classified.</summary>
        public double RaceTotal(int position, int fieldSize, int incidents, int laps)
            => PlacePoints(position, fieldSize) + CleanPoints(incidents, laps);

        /// <summary>The CR with one more race worth <paramref name="raceTotal"/> at <paramref name="at"/>.</summary>
        public double RatingWith(double raceTotal, DateTime at)
        {
            var window = new List<(double total, DateTime at)> { (raceTotal, at) };
            window.AddRange(Window.Take(Math.Max(0, W - 1)));
            DateTime? oldest = window.Count >= W ? window[window.Count - 1].at : (DateTime?)null;
            double adj = Adjustments.Where(a => a.at <= at && (!oldest.HasValue || a.at >= oldest.Value)).Sum(a => a.points);
            double perf = (window.Sum(e => e.total) + Start * (W - window.Count) - adj) / W;
            double att = 100 - 50 * Math.Pow(0.2, Math.Max(0, AttendanceRaces + 1) / AttFor90);
            return Math.Min(100, Math.Max(0, WPerf * perf + WAtt * att));
        }

        /// <summary>CR if the race ended now, its change, and what one more incident costs.</summary>
        public (double rating, double change, double incCost, double raceTotal) Estimate(
            int position, int fieldSize, int incidents, int laps, DateTime at)
        {
            double total = RaceTotal(position, fieldSize, incidents, laps);
            double r = RatingWith(total, at);
            double r1 = RatingWith(RaceTotal(position, fieldSize, incidents + 1, laps), at);
            return (r, r - Rating, r1 - r, total);
        }
    }
}
