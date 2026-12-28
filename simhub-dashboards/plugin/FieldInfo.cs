using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace CASCommunity
{
    /// <summary>One car of the session (from DriverInfo, refreshed ~1/s).</summary>
    public class CarInfo
    {
        public int CarIdx;
        public long UserId;
        public string Name = "";
        public string Team = "";
        public string Number = "";
        public int ClassId;
        public string ClassName = "";
        public string ClassColor = "";   // #FFRRGGBB or ""
        public double ClassEstLap;       // s, 0 = unknown
        public int IRating;
        public bool IsPace;
        public bool IsSpectator;
    }

    /// <summary>
    /// Session identity + the field, shared by the modules. Parsed from the session
    /// YAML objects about once a second (cheap enough, and DriverInfo changes rarely).
    /// </summary>
    public class FieldInfo
    {
        public long SubsessionId;
        public int SessionNum;
        public bool TeamRacing;
        public int PlayerIdx = -1;
        public readonly Dictionary<int, CarInfo> Cars = new Dictionary<int, CarInfo>();

        public CarInfo Me => Cars.TryGetValue(PlayerIdx, out var c) ? c : null;

        public void Refresh(IRacingRaw raw)
        {
            SubsessionId = ParseLong(raw.WeekendString("SubSessionID"));
            TeamRacing = ParseLong(raw.WeekendString("TeamRacing")) == 1;
            SessionNum = raw.TelInt("SessionNum", 0);
            PlayerIdx = raw.PlayerCarIdx();
            Cars.Clear();
            foreach (var d in raw.Drivers())
            {
                int idx = (int)ParseLong(Str(raw.Driver(d, "CarIdx")), -1);
                if (idx < 0) continue;
                Cars[idx] = new CarInfo
                {
                    CarIdx = idx,
                    UserId = ParseLong(Str(raw.Driver(d, "UserID"))),
                    Name = Str(raw.Driver(d, "UserName")),
                    Team = Str(raw.Driver(d, "TeamName")),
                    Number = Str(raw.Driver(d, "CarNumber")).Trim('"'),
                    ClassId = (int)ParseLong(Str(raw.Driver(d, "CarClassID"))),
                    ClassName = Str(raw.Driver(d, "CarClassShortName")),
                    ClassColor = ArgbColor(raw.Driver(d, "CarClassColor")),
                    ClassEstLap = ParseDouble(Str(raw.Driver(d, "CarClassEstLapTime"))),
                    IRating = (int)ParseLong(Str(raw.Driver(d, "IRating"))),
                    IsPace = Str(raw.Driver(d, "CarIsPaceCar")) == "1"
                             || string.Equals(Str(raw.Driver(d, "CarIsPaceCar")), "true", StringComparison.OrdinalIgnoreCase),
                    IsSpectator = Str(raw.Driver(d, "IsSpectator")) == "1"
                                  || string.Equals(Str(raw.Driver(d, "IsSpectator")), "true", StringComparison.OrdinalIgnoreCase),
                };
            }
        }

        /// <summary>Racing cars only (no pace car, no spectators).</summary>
        public IEnumerable<CarInfo> Racers => Cars.Values.Where(c => !c.IsPace && !c.IsSpectator);

        // ---- parsing helpers ----

        /// <summary>WeekendInfo.TrackLength "4.23 km" -> metres.</summary>
        public static double ParseLength(string s)
        {
            s = (s ?? "").Trim().ToLowerInvariant();
            if (!double.TryParse(s.Split(' ')[0].Replace(',', '.'), NumberStyles.Float, CultureInfo.InvariantCulture, out double v)) return 0;
            return s.Contains("mi") ? v * 1609.344 : s.Contains("km") ? v * 1000 : v;
        }

        public static string Str(object o) => o == null ? "" : o.ToString().Trim();

        public static long ParseLong(string s, long def = 0)
        {
            if (string.IsNullOrEmpty(s)) return def;
            return long.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out long v) ? v : def;
        }

        public static double ParseDouble(string s)
        {
            if (string.IsNullOrEmpty(s)) return 0;
            s = s.Split(' ')[0];
            return double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out double v) ? v : 0;
        }

        /// <summary>iRacing's class colour (int 16767577, "0xffda59", "ffda59") -> "#FFFFDA59".
        /// 0 / missing = "" (iRacing: no class colour).</summary>
        public static string ArgbColor(object o)
        {
            if (o == null) return "";
            long v;
            if (o is int i) v = i;
            else if (o is long l) v = l;
            else
            {
                var s = o.ToString().Trim();
                if (s.StartsWith("0x", StringComparison.OrdinalIgnoreCase)) s = s.Substring(2);
                else if (s.StartsWith("#")) s = s.Substring(1);
                bool hex = s.Any(ch => "abcdefABCDEF".IndexOf(ch) >= 0) || o.ToString().Contains("0x") || o.ToString().StartsWith("#");
                if (!(hex ? long.TryParse(s, NumberStyles.HexNumber, CultureInfo.InvariantCulture, out v)
                          : long.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out v)))
                    return "";
            }
            if (v <= 0) return "";
            return "#FF" + (v & 0xFFFFFF).ToString("X6");
        }
    }
}
