using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;

namespace CASCommunity.Core
{
    /// <summary>
    /// The local car's pit stop with the tread readings iRacing only shows the driver
    /// himself - same rules as the Race Logger (iracing_race_logger.py
    /// _sample_local_pit_state / _pit_tire_block), so CLS and the stream overlay
    /// 5005/pittires read both the same way.
    ///
    /// Feed() every few frames; it returns the pit event (JSON, "type":"pit") once,
    /// when the car leaves pit road after a stop of at least 2 s that had tread
    /// readings. Tread = percent left (100 = unused), 3 strips per corner, inner to
    /// outer. The most-worn reading of the stop is what came off, the last one what
    /// went out, a corner whose tread JUMPED UP got another set.
    /// </summary>
    public class PitTireTracker
    {
        public static readonly string[] Corners = { "lf", "rf", "lr", "rr" };
        public const double ChangeEps = 1.5;
        public const double FreshMin = 98.0;
        public const double MinDuration = 2.0;
        private const int MaxSamples = 8;

        private static readonly (int bit, string name)[] SvBits =
        {
            (0x01, "lf_tire"), (0x02, "rf_tire"), (0x04, "lr_tire"), (0x08, "rr_tire"),
            (0x10, "fuel"), (0x20, "windshield_tearoff"), (0x40, "fast_repair"),
        };

        private bool _onPit;
        private bool _entrySeen;
        private double _entryT;
        private int _entryLap;
        private readonly List<Dictionary<string, double[]>> _samples = new List<Dictionary<string, double[]>>();
        private int _svSeen;
        private double? _svFuel;
        public int StopCount { get; private set; }

        public void Reset()
        {
            _onPit = false; _entrySeen = false; _samples.Clear(); _svSeen = 0; _svFuel = null; StopCount = 0;
        }

        /// <param name="wear">corner -> [inner, middle, outer] in PERCENT, or null / missing corner</param>
        public JObject Feed(bool onPitRoad, Dictionary<string, double[]> wear, int svFlags, double? svFuel,
                            double sessionTime, int lap, string carNumber)
        {
            if (onPitRoad && !_onPit)
            {
                _onPit = true; _entrySeen = true; _entryT = sessionTime; _entryLap = Math.Max(0, lap);
                _samples.Clear(); _svSeen = 0; _svFuel = null;
            }
            if (onPitRoad)
            {
                if (wear != null && wear.Count > 0)
                {
                    var prev = _samples.Count > 0 ? _samples[_samples.Count - 1] : null;
                    if (prev == null || Corners.Any(c => !Same(prev, wear, c)))
                    {
                        _samples.Add(Corners.Where(wear.ContainsKey).ToDictionary(c => c, c => (double[])wear[c].Clone()));
                        if (_samples.Count > MaxSamples) _samples.RemoveAt(0);
                    }
                }
                if (svFlags != 0) _svSeen = svFlags;
                if (svFuel.HasValue && svFuel.Value >= 0) _svFuel = Math.Round(svFuel.Value, 1);
                return null;
            }
            if (!_onPit) return null;
            _onPit = false;
            if (!_entrySeen) return null;
            _entrySeen = false;
            double duration = sessionTime - _entryT;
            if (duration < MinDuration) return null;
            StopCount++;
            if (_samples.Count == 0) return null;          // no tread readings = nothing to tell

            var ev = new JObject
            {
                ["type"] = "pit",
                ["t_session"] = Math.Round(sessionTime, 2),
                ["car_number"] = carNumber ?? "",
                ["entry_lap"] = _entryLap,
                ["duration"] = Math.Round(duration, 2),
                ["stop_count"] = StopCount,
            };
            var service = new JObject();
            if (_svSeen != 0)
            {
                service["flags"] = _svSeen;
                service["requested"] = new JArray(SvBits.Where(b => (_svSeen & b.bit) != 0).Select(b => b.name));
            }
            if (_svFuel.HasValue) service["fuel_l"] = _svFuel.Value;
            if (service.Count > 0) ev["service"] = service;

            var last = _samples[_samples.Count - 1];
            var worn = _samples.OrderBy(Mean).First();
            bool twoReadings = !ReferenceEquals(worn, last);
            var tires = new JObject();
            var changed = new List<string>();
            foreach (var c in Corners)
            {
                if (!last.TryGetValue(c, out var after)) continue;
                var rec = new JObject
                {
                    ["wear_out"] = new JArray(after),
                    ["fresh"] = after.Min() >= FreshMin,
                };
                if (twoReadings && worn.TryGetValue(c, out var before))
                {
                    bool ch = after.Average() > before.Average() + ChangeEps;
                    rec["wear_in"] = new JArray(before);
                    rec["changed"] = ch;
                    if (ch) changed.Add(c);
                }
                else rec["changed"] = null;
                tires[c] = rec;
            }
            if (tires.Count == 0) return null;
            ev["tires"] = tires;
            if (changed.Count > 0)
            {
                ev["tires_changed"] = new JArray(changed);
                ev["left_on_fresh"] = changed.All(c => (bool)tires[c]["fresh"]);
            }
            return ev;
        }

        private static bool Same(Dictionary<string, double[]> a, Dictionary<string, double[]> b, string c)
        {
            bool ha = a.TryGetValue(c, out var x), hb = b.TryGetValue(c, out var y);
            if (ha != hb) return false;
            return !ha || x.SequenceEqual(y);
        }

        private static double Mean(Dictionary<string, double[]> s)
        {
            var v = s.Values.SelectMany(t => t).ToList();
            return v.Count == 0 ? 0 : v.Average();
        }

        /// <summary>iRacing gives 0..1; a value already in percent passes unchanged.</summary>
        public static double Pct(double v) => Math.Round(v <= 1.0001 ? v * 100.0 : v, 1);

        /// <summary>Body for POST /api/race-log/live (same shape as the Race Logger's).</summary>
        public static JObject Payload(JObject ev, long subsession, long sessionId, int sessionNum,
                                      string sessionName, string track, long custId, int carIdx)
        {
            return new JObject
            {
                ["v"] = 1,
                ["session"] = new JObject
                {
                    ["subsession_id"] = subsession > 0 ? (JToken)subsession : null,
                    ["session_id"] = sessionId > 0 ? (JToken)sessionId : null,
                    ["session_num"] = sessionNum,
                    ["session_name"] = sessionName ?? "",
                    ["track"] = track ?? "",
                },
                ["driver"] = new JObject { ["cust_id"] = custId, ["car_idx"] = carIdx },
                ["event"] = ev,
                ["client_version"] = "simhub-" + PluginVersion.Value,
            };
        }
    }
}
