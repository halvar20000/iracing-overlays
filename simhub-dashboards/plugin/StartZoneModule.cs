using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using CASCommunity.Core;
using GameReaderCommon;

namespace CASCommunity
{
    /// <summary>
    /// Start zones of the formation lap ("CAS Start Zones" overlay). Logic in Core/StartZones.cs, the same rules as
    /// iCASControl. Only on the formation lap of a race with one car class that is not an official iRacing race.
    ///
    /// Properties (CAS.Zone.*):
    ///   Show        bool      Zone  4 .. 1 (my own)     Color  #AARRGGBB of the zone
    ///   Title / Next / Rule   texts (language as the race engineer's)      NextM  metres (-1 = unknown)
    ///   PlaceState  0 nothing to say, 1 fine, 2 wrong, 3 lost              PlaceText   Row
    ///   SpeedState  0 nothing to say, 1 fine, 2 too fast, 3 too slow       SpeedText   PaceKmh  LimitKmh
    /// </summary>
    public class StartZoneModule : IProModule
    {
        public string Name => "StartZones";

        private readonly StartZones _z = new StartZones();
        private bool _race, _noGreen;
        private string _why = "no race yet";

        public void Init(CASPlugin p)
        {
            p.AddProp("CAS.Zone.Show", false);
            p.AddProp("CAS.Zone.Zone", 0);
            p.AddProp("CAS.Zone.Color", "#FF6B7280");
            p.AddProp("CAS.Zone.Title", "");
            p.AddProp("CAS.Zone.Next", "");
            p.AddProp("CAS.Zone.NextM", -1);
            p.AddProp("CAS.Zone.Rule", "");
            p.AddProp("CAS.Zone.PlaceState", 0);
            p.AddProp("CAS.Zone.PlaceText", "");
            p.AddProp("CAS.Zone.Row", 0);
            p.AddProp("CAS.Zone.SpeedState", 0);
            p.AddProp("CAS.Zone.SpeedText", "");
            p.AddProp("CAS.Zone.PaceKmh", 0);
            p.AddProp("CAS.Zone.LimitKmh", 0);
        }

        public void Reset() => _z.Reset();

        public string StatusLine() => _z.Zone > 0 ? "leader in zone " + _z.Zone + ", " + Math.Round(_z.ToGo) + " m before the start line" + (_z.GridOk ? "" : " (grid not seen: places are not shown)")
                                                  : "off the screen: " + _why;

        public void Update(CASPlugin p, GameData data, IRacingRaw raw, int frame)
        {
            if (frame % 4 != 0) return;                      // 15 Hz
            if (frame % 20 == 0) _race = Counts(p, raw);
            double t = raw.TelDouble("SessionTime", -1);
            bool parade = _race && t >= 0 && raw.TelInt("SessionState", 0) == 3 && !raw.TelBool("IsReplayPlaying");
            // the green FLAG ends it, ~0.5 s before SessionState says racing
            bool green = (raw.TelInt("SessionFlags", 0) & 0x4) != 0;
            _noGreen = parade && (_noGreen || !green);
            if (green && _noGreen) parade = false;
            if (!parade)
            {
                if (_z.Zone > 0) _z.Reset();
                p.SetProp("CAS.Zone.Show", false);
                return;
            }
            float[] pct = raw.TelFloatArray("CarIdxLapDistPct");
            int[] surf = raw.TelIntArray("CarIdxTrackSurface");
            bool[] pit = raw.TelBoolArray("CarIdxOnPitRoad");
            bool On(int i) => i >= 0 && i < pct.Length && pct[i] >= 0 && (i >= surf.Length || surf[i] != -1) && !(i < pit.Length && pit[i]);
            var cars = new Dictionary<int, double>();
            double? pace = null;
            foreach (var c in p.Field.Cars.Values)
            {
                if (!On(c.CarIdx)) continue;
                if (c.IsPace) pace = pct[c.CarIdx];
                else if (!c.IsSpectator) cars[c.CarIdx] = pct[c.CarIdx];
            }
            _z.Update(true, t, FieldInfo.ParseLength(raw.WeekendString("TrackLength")), cars, pace, (raw.TelInt("SessionFlags", 0) & 0x200) != 0);

            int me = raw.PlayerCarIdx();
            double kmh = raw.TelDouble("Speed", 0) * 3.6;
            var place = _z.PlaceOf(me);
            var x = ZoneText.Make(_z, place, kmh, i => p.Field.Cars.TryGetValue(i, out var c) ? c.Number : "?", EngineerVoice.Lang(p.Settings.EngineerLang) == "de");
            _z.Next(me, out _, out double next);
            int zone = _z.ZoneOf(me);
            p.SetProp("CAS.Zone.Show", zone > 0 && p.Settings.StartZones && raw.TelBool("IsOnTrack") && cars.ContainsKey(me));
            p.SetProp("CAS.Zone.Zone", zone);
            p.SetProp("CAS.Zone.Color", StartZones.Color(zone));
            p.SetProp("CAS.Zone.Title", x.Title);
            p.SetProp("CAS.Zone.Next", x.Next);
            p.SetProp("CAS.Zone.NextM", (int)Math.Round(next));
            p.SetProp("CAS.Zone.Rule", x.Rule);
            p.SetProp("CAS.Zone.PlaceState", x.PlaceState);
            p.SetProp("CAS.Zone.PlaceText", x.Place);
            p.SetProp("CAS.Zone.Row", place.Row);
            p.SetProp("CAS.Zone.SpeedState", x.SpeedState);
            p.SetProp("CAS.Zone.SpeedText", x.Speed);
            p.SetProp("CAS.Zone.PaceKmh", (int)Math.Round(_z.PaceMax ?? 0));
            p.SetProp("CAS.Zone.LimitKmh", (int)Math.Floor(_z.LimitOf(me) ?? 0));
        }

        private bool Counts(CASPlugin p, IRacingRaw raw)
        {
            string num = raw.TelInt("SessionNum", -1).ToString(CultureInfo.InvariantCulture);
            var s = raw.Sessions().FirstOrDefault(o => FieldInfo.Str(raw.Get(o, "SessionNum")) == num);
            _why = s == null || FieldInfo.Str(raw.Get(s, "SessionType")).IndexOf("race", StringComparison.OrdinalIgnoreCase) < 0 ? "not a race"
                : FieldInfo.Str(raw.WeekendString("Official")) == "1" ? "official iRacing race (the rules are the league's)"
                : p.Field.Racers.Select(c => c.ClassId).Distinct().Count() > 1 ? "more than one car class (the rules are for one)"
                : "";
            if (_why != "") return false;
            _why = "waiting for the formation lap";
            return true;
        }
    }
}
