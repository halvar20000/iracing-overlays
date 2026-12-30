using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using CASCommunity.Core;
using GameReaderCommon;

namespace CASCommunity
{
    /// <summary>
    /// Pedal arrow for the driver ("CAS Pedal Arrow" overlay): green = throttle (light .. dark = a little ..
    /// full), white = no throttle, red = brake (light .. deep = a little .. full); the arrow points where the
    /// next bend goes. Logic in Core/CornerCoach.cs.
    ///
    /// Properties (CAS.Pedal.*):
    ///   Show       bool    driving on the circuit, green, and a plan for this track
    ///   Color      #AARRGGBB   Angle  degrees (0 up, + right)   Value  -100 .. 100
    ///   Foot       -100 .. 100, FootColor #AARRGGBB   my real pedals, same scale and colours as the arrow (circle in it)
    ///   Circle     bool    show the circle (setting)
    ///   BrakeInM   m to the braking point at my speed (-1 = none near)
    ///   Bend / BendDir / BendM / BendKmh   next (or current) bend
    ///   Source     "own lap 1:47.312" | "track map" | ""      Hint  why there is no arrow yet, or what became of the last lap (6 s)
    ///   LapInfo    what my stored lap was driven with (setup, fuel, track temperature, wetness, date)
    ///   Cloud      state of the copy in CLS
    ///   Template   whose lap the arrow follows ("" = mine)
    /// CAS.Delta.*   live delta to the same reference lap ("CAS Live Delta", Core/LapDelta.cs): Show, Value (s, - = ahead),
    ///   Text, Color, Bar (-1 .. 1, + = behind), Trend (1 gaining, -1 losing), Ref (line below), Predicted (s, lap time)
    /// CAS.Engineer.Text   the race engineer's report of the last lap
    /// CAS.Engineer.Tip    short tip while a corner is coming up ("10 m later braking"), else ""
    /// Coaching (tips, voice, beeps) is quiet on the lap out of the pits and after the chequered flag (Core/CoachGate.cs);
    /// the arrow and the delta stay.
    /// </summary>
    public class PedalModule : IProModule
    {
        public string Name => "Pedal";

        private readonly CornerCoach _coach = new CornerCoach();
        private readonly LapRecorder _rec = new LapRecorder();
        private SpeedPlan _map, _own, _tpl;     // _tpl = a team mate's lap chosen in CLS (/simhub/team)
        private string _tplId = "", _tplName = "";
        private readonly EngineerVoice _voice = new EngineerVoice();
        private string _engineer = "";
        private readonly CornerTips _tips = new CornerTips();
        private readonly PedalFoot _foot = new PedalFoot();
        private readonly PedalBeeps _beeps = new PedalBeeps();
        private readonly BeepPlayer _sound = new BeepPlayer();
        private readonly LapDelta _delta = new LapDelta();
        private readonly CoachGate _gate = new CoachGate();
        private bool _race;
        private string _key = "", _track = "", _mapNote = "";
        private double _length, _est;
        private bool _wet;
        private volatile bool _forget;
        private string _file;            // own lap of this track + car
        private string _lastLap = "";
        private string _msg = "";        // a few seconds on the overlay: what became of the lap
        private DateTime _msgUntil;
        private LapMeta _now = new LapMeta(), _start;       // conditions now / when the lap being recorded began
        // the copy in CLS: one request at a time; _ver counts every change of the own lap or its slot
        private LapSlot _slot;
        private int _ver, _synced = -1;
        private volatile bool _busy;
        private DateTime _retryAt;
        private volatile string _cloud = "";
        private readonly List<LapSlot> _delete = new List<LapSlot>();
        private volatile Tuple<int, LapCloud.Result> _incoming;      // (_ver it was asked for, answer)
        private DateTime _pollAt;                            // the template may be chosen while I am driving

        private void Say(string text) { _msg = text; _msgUntil = DateTime.UtcNow.AddSeconds(6); }

        public void Init(CASPlugin p)
        {
            p.AddProp("CAS.Pedal.Show", false);
            p.AddProp("CAS.Pedal.Color", "#FFFFFFFF");
            p.AddProp("CAS.Pedal.Angle", 0.0);
            p.AddProp("CAS.Pedal.Value", 0);
            p.AddProp("CAS.Pedal.Foot", 0);
            p.AddProp("CAS.Pedal.FootColor", "#FFFFFFFF");
            p.AddProp("CAS.Pedal.Circle", false);
            p.AddProp("CAS.Pedal.BrakeInM", -1);
            p.AddProp("CAS.Pedal.Bend", 0);
            p.AddProp("CAS.Pedal.BendDir", "");
            p.AddProp("CAS.Pedal.BendM", -1);
            p.AddProp("CAS.Pedal.BendKmh", 0);
            p.AddProp("CAS.Pedal.Source", "");
            p.AddProp("CAS.Pedal.Hint", "");
            p.AddProp("CAS.Pedal.LapInfo", "");
            p.AddProp("CAS.Pedal.Cloud", "");
            p.AddProp("CAS.Pedal.Template", "");
            p.AddProp("CAS.Delta.Show", false);
            p.AddProp("CAS.Delta.Value", 0.0);
            p.AddProp("CAS.Delta.Text", "");
            p.AddProp("CAS.Delta.Color", "#FFFFFFFF");
            p.AddProp("CAS.Delta.Bar", 0.0);
            p.AddProp("CAS.Delta.Trend", 0);
            p.AddProp("CAS.Delta.Ref", "");
            p.AddProp("CAS.Delta.Predicted", 0.0);
            p.AddProp("CAS.Engineer.Text", "");
            p.AddProp("CAS.Engineer.Tip", "");
        }

        public void Reset() { _rec.Reset(); _coach.Reset(); _tips.Break(); _beeps.Reset(); _delta.Reset(); }

        /// <summary>Settings page: drop the stored lap of this track + car.</summary>
        public void Forget() => _forget = true;

        public string StatusLine()
        {
            if (_key == "") return "no track yet";
            return _track + ": " + (_own != null ? "own lap " + Fmt(_own.LapTime) + " stored" : "no own lap yet")
                 + " · track map " + (_map != null ? "ok" : "not used (" + _mapNote + ")")
                 + (_own?.Meta != null ? "\n  driven with: " + _own.Meta.Text() + "\n  now:         " + _now.Text() : "")
                 + (_tpl != null ? "\n  TEMPLATE: " + _tplName + " " + Fmt(_tpl.LapTime) + (_tpl.Meta != null ? " (" + _tpl.Meta.Text() + ")" : "") + " - the arrow follows this lap" : "")
                 + (_cloud != "" ? "\n  CLS: " + _cloud : "")
                 + (_sound.Status != "" ? "\n" + _sound.Status : "")
                 + (_lastLap != "" ? "\nlast lap: " + _lastLap : "")
                 + (_gate.Quiet ? "\ncoaching quiet: " + _gate.Why : "")
                 + "\nthis lap: " + (_rec.Recording ? "being recorded"
                     : _rec.Note != "" ? "does not count (" + _rec.Note + "), next one from the start/finish line"
                     : "waiting for the start/finish line");
        }

        public void Update(CASPlugin p, GameData data, IRacingRaw raw, int frame)
        {
            if (frame % 30 == 0 || _key == "") LoadPlans(p, raw);
            if (frame % 30 == 0) _race = IsRace(raw);
            if (frame % 30 == 0) { _now = Conditions(p, raw); Cloud(p); }
            if (_forget && _key != "")
            {
                _forget = false; _own = null; _lastLap = "forgotten"; _ver++; _tips.Clear();
                lock (_delete) _delete.Add(_slot);
                try { if (_file != null && File.Exists(_file)) File.Delete(_file); } catch (Exception e) { Log(e); }
            }

            double t = raw.TelDouble("SessionTime", -1), v = raw.TelDouble("Speed", 0), pct = raw.TelDouble("LapDistPct", -1);
            bool driving = raw.TelBool("IsOnTrack") && !raw.TelBool("OnPitRoad") && !raw.TelBool("IsReplayPlaying") && pct >= 0 && t >= 0;

            int flags = raw.TelInt("SessionFlags", 0), state = raw.TelInt("SessionState", 4);
            // no coaching on the lap out of the pits and after the chequered flag (a replay changes nothing)
            if (!raw.TelBool("IsReplayPlaying") && t >= 0)
                _gate.Add(raw.TelInt("SessionNum", 0), state, flags, raw.TelBool("IsOnTrack"), raw.TelBool("OnPitRoad"), pct, t);

            int me = raw.PlayerCarIdx();
            int[] surf = raw.TelIntArray("CarIdxTrackSurface");
            bool off = me >= 0 && me < surf.Length && surf[me] == 0;
            // iRacing: yaw rate + = to the left
            double curv = v > 5 ? -raw.TelDouble("YawRate", 0) / v : 0;
            _delta.Add(_tpl ?? _own, pct, t, driving && _length > 200);     // before a faster lap becomes the reference
            bool was = _rec.Recording;
            var lap = _rec.Add(pct, t, v, raw.TelDouble("Throttle", 0), raw.TelDouble("Brake", 0), curv, driving && _length > 200, off, _length);
            if (lap != null) { _delta.Drive = lap; lap.Meta = _start; Engineer(p, lap, t); Take(lap); }
            // only until there is an own lap: afterwards a spoiled lap is no news
            else if (was && !_rec.Recording && driving && _own == null) Say("lap not learned: " + _rec.Note);
            if (_rec.Recording && (lap != null || !was)) _start = Conditions(p, raw);     // a new lap begins

            // no advice behind the pace car, on the pace lap or under a full course caution
            bool racing = state >= 4 && (flags & 0xC000) == 0;

            Delta(p, driving && racing && _length > 200, t);

            // the tips for the corners
            var s = p.Settings;
            string tip = "";
            if (TipsOn(s) && driving && racing && !off && !_gate.Quiet)
            {
                string words = _tips.Tick(pct, v, raw.TelDouble("Throttle", 0), raw.TelDouble("Brake", 0), t, EngineerVoice.Lang(s.EngineerLang) == "de");
                if (words != "" && s.EngineerVoice) _voice.Speak(words, EngineerVoice.Lang(s.EngineerLang), (int)s.EngineerVolume);
                tip = _tips.Text;
            }
            else _tips.Break();
            p.SetProp("CAS.Engineer.Tip", tip);

            var plan = _tpl ?? (p.Settings.PedalOwnLap && _own != null ? _own : _map);
            bool show = driving && racing && plan != null;
            p.SetProp("CAS.Pedal.Show", show);
            p.SetProp("CAS.Pedal.Hint", driving && racing && plan == null && _length > 200
                ? (p.Settings.PedalOwnLap ? "one clean lap, then the arrow starts" : "no map of this track")
                : driving && racing && p.Settings.PedalOwnLap && DateTime.UtcNow < _msgUntil ? _msg : "");
            p.SetProp("CAS.Pedal.LapInfo", _own?.Meta?.Text() ?? "");
            p.SetProp("CAS.Pedal.Cloud", _cloud);
            p.SetProp("CAS.Pedal.Source", plan == null ? "" : plan == _tpl ? _tplName + " " + Fmt(plan.LapTime) : plan.OwnLap ? "own lap " + Fmt(plan.LapTime) : "track map");
            p.SetProp("CAS.Pedal.Template", _tpl != null ? _tplName : "");
            double foot = _foot.Pedal(raw.TelDouble("Throttle", 0), raw.TelDouble("Brake", 0), _own?.BrakeTop ?? 0);
            p.SetProp("CAS.Pedal.Circle", s.PedalCircle);
            if (!show) { _coach.Reset(); _beeps.Reset(); return; }

            _coach.WarnSeconds = p.Settings.PedalWarnSeconds;
            var a = _coach.Advise(plan, pct, v, t);
            p.SetProp("CAS.Pedal.Color", CornerCoach.Color(a.Pedal));
            p.SetProp("CAS.Pedal.Foot", (int)Math.Round(foot * 100));
            p.SetProp("CAS.Pedal.FootColor", PedalFoot.Color(foot, a.Pedal));
            if (_gate.Quiet) _beeps.Reset();
            else if (s.PedalBeepBrake || s.PedalBeepGas) _sound.Play(_beeps.Tick(plan, a, pct, v, t, s.PedalBeepBrake, s.PedalBeepGas), s.PedalBeepVolume);
            p.SetProp("CAS.Pedal.Angle", Math.Round(a.Angle, 1));
            p.SetProp("CAS.Pedal.Value", (int)Math.Round(a.Pedal * 100));
            p.SetProp("CAS.Pedal.BrakeInM", (int)Math.Round(a.BrakeInM));
            p.SetProp("CAS.Pedal.Bend", a.Bend?.Num ?? 0);
            p.SetProp("CAS.Pedal.BendDir", a.Bend == null ? "" : a.Bend.Dir > 0 ? "R" : "L");
            p.SetProp("CAS.Pedal.BendM", a.Bend == null ? -1 : (int)Math.Round(a.BendM));
            p.SetProp("CAS.Pedal.BendKmh", (int)Math.Round(a.TargetKmh));
        }

        private void Delta(CASPlugin p, bool show, double t)
        {
            p.SetProp("CAS.Delta.Show", show);
            if (!show) return;
            var r = _tpl ?? _own;
            double d = Math.Round(_delta.Value, 2);
            bool on = _delta.Valid;
            p.SetProp("CAS.Delta.Value", on ? Math.Round(_delta.Value, 3) : 0.0);
            p.SetProp("CAS.Delta.Text", on ? LapDelta.Text(_delta.Value) : "-.--");
            p.SetProp("CAS.Delta.Color", !on || d == 0 ? "#FFFFFFFF" : d < 0 ? "#FF3ECF74" : "#FFFF4D4D");
            p.SetProp("CAS.Delta.Bar", on ? Math.Max(-1, Math.Min(1, _delta.Value / Math.Max(0.1, p.Settings.DeltaRange))) : 0.0);
            p.SetProp("CAS.Delta.Trend", on ? _delta.Trend : 0);
            p.SetProp("CAS.Delta.Predicted", on ? Math.Round(r.LapTime + _delta.Value, 3) : 0.0);
            string who = _tpl != null ? "TEAM " + _tplName + " " : "OWN ";
            p.SetProp("CAS.Delta.Ref", t - _delta.LastAt < 6 ? "LAST LAP " + LapDelta.Text(_delta.Last)
                : r == null ? "one clean lap first" : who + Fmt(r.LapTime) + (!on ? " - from the line" : r.T == null && _delta.Drive == null ? " (rough)" : ""));
        }

        /// <summary>New track, car or rain: the plan from the map and the stored own lap.</summary>
        private void LoadPlans(CASPlugin p, IRacingRaw raw)
        {
            string track = TrackMaps.FileOf(raw.WeekendString("TrackName"));
            double len = FieldInfo.ParseLength(raw.WeekendString("TrackLength"));
            if (track == "" || len < 200) return;
            int me = raw.PlayerCarIdx();
            string car = "";
            foreach (var d in raw.Drivers())
                if (me >= 0 && Convert.ToString(raw.Driver(d, "CarIdx"), CultureInfo.InvariantCulture) == me.ToString(CultureInfo.InvariantCulture))
                { car = TrackMaps.FileOf(raw.Driver(d, "CarPath")?.ToString()); break; }
            if (car == "") return;
            bool wet = raw.TelBool("WeatherDeclaredWet");
            double est = 0;
            try { est = Convert.ToDouble(raw.DriverInfo("DriverCarEstLapTime"), CultureInfo.InvariantCulture); } catch { }
            if (est < 20) est = 0;
            string key = track + "|" + car + "|" + wet;
            if (key == _key && (est <= 0 || Math.Abs(est - _est) < 0.5)) return;

            bool sameLap = key == _key;
            _key = key; _track = track; _length = len; _est = est; _wet = wet;
            _map = null;
            try
            {
                using (var s = typeof(PedalModule).Assembly.GetManifestResourceStream("CASCommunity.tracks.zip"))
                {
                    var k = TrackMaps.Load(s, track, len, out double l, out _mapNote);
                    // in the wet the dry estimate says nothing: 12 % slower
                    if (k != null) _map = SpeedPlan.FromMap(k, l, est * (wet ? 1.12 : 1));
                }
            }
            catch (Exception e) { _mapNote = e.Message; Log(e); }
            if (sameLap) return;
            _rec.Reset(); _coach.Reset(); _delta.Reset(); _delta.Drive = null; _own = null; _tpl = null; _tplId = _tplName = ""; _lastLap = ""; _tips.Clear();
            _slot = new LapSlot { Track = Safe(track), Car = Safe(car), Wet = wet }; _ver++; _cloud = "";
            try
            {
                _file = Path.GetFullPath(p.PluginManager.GetCommonStoragePath(true, "CASPedalLaps", _slot + ".json"));
                if (File.Exists(_file)) _own = SpeedPlan.FromJson(File.ReadAllText(_file), len);
                _own?.UseBendsOf(_map);
                if (_own?.T != null) _delta.Drive = _own;
            }
            catch (Exception e) { Log(e); }
        }

        /// <summary>The race engineer: this lap against the lap the arrow follows (a team mate's or my best),
        /// before a faster lap becomes the new reference.</summary>
        private bool TipsOn(PluginSettings s) => s.EngineerTips && (!_race || s.EngineerTipsRace);

        private static bool IsRace(IRacingRaw raw)
        {
            string num = raw.TelInt("SessionNum", -1).ToString(CultureInfo.InvariantCulture);
            foreach (var x in raw.Sessions())
                if (FieldInfo.Str(raw.Get(x, "SessionNum")) == num) return FieldInfo.Str(raw.Get(x, "SessionType")).IndexOf("race", StringComparison.OrdinalIgnoreCase) >= 0;
            return false;
        }

        private void Engineer(CASPlugin p, SpeedPlan lap, double t)
        {
            var r = _tpl ?? _own;
            if (r == null) { _engineer = ""; return; }
            string lang = EngineerVoice.Lang(p.Settings.EngineerLang);
            string name = r == _tpl ? _tplName : "";
            string text = LapEngineer.Say(r, lap, LapEngineer.Compare(r, lap), name, lang == "de");
            _engineer = text == "" ? "" : Fmt(lap.LapTime) + ": " + text;
            p.SetProp("CAS.Engineer.Text", _engineer);
            // with the tips on: one sentence about the lap, spoken by Tick() when no tip is due
            string line = LapEngineer.SayLap(r, lap, name, _own == null || lap.LapTime < _own.LapTime, lang == "de");
            if (TipsOn(p.Settings)) _tips.Learn(r, lap, _gate.Quiet ? "" : line, t);
            else if (p.Settings.EngineerVoice && !_gate.Quiet) _voice.Speak(_race ? line : text, lang, (int)p.Settings.EngineerVolume);
        }

        /// <summary>Settings page.</summary>
        public void TestVoice(PluginSettings s)
        {
            string lang = EngineerVoice.Lang(s.EngineerLang);
            _voice.Speak(lang == "de" ? "Hallo, hier ist dein Renningenieur. Hier 10 Meter später bremsen."
                                      : "Hello, this is your race engineer. Here brake 10 metres later.", lang, (int)s.EngineerVolume);
        }

        public string EngineerStatus() => (_tips.Count > 0 ? _tips.Count + " corner(s) with a tip\n" : "") + (_engineer != "" ? _engineer : "nothing said yet - needs a stored lap, then every clean lap")
                                          + (_voice.Status != "" ? "\n" + _voice.Status : "");

        /// <summary>Settings page: braking countdown, then the one for the throttle.</summary>
        public void TestBeeps(PluginSettings s) => Task.Run(async () =>
        {
            foreach (var b in new[] { Beep.BrakeReady, Beep.BrakeReady, Beep.BrakeNow, Beep.None, Beep.GasReady, Beep.GasReady, Beep.GasNow })
            { _sound.Play(b, s.PedalBeepVolume); await Task.Delay(500).ConfigureAwait(false); }
        });

        public void Stop() { _voice.Dispose(); _sound.Dispose(); }

        private void Take(SpeedPlan lap)
        {
            string time = Fmt(lap.LapTime);
            // too slow = traffic, a mistake or an easy lap: a bad teacher
            double max = _est <= 0 ? double.MaxValue : _est * (_wet ? 1.35 : _map != null ? 1.07 : 1.15);
            if (lap.LapTime < 15 || (_est > 0 && lap.LapTime < 0.8 * _est)) { _lastLap = time + " not plausible"; return; }
            if (lap.LapTime > max) { _lastLap = time + " too slow to learn from (limit " + Fmt(max) + ")"; if (_own == null) Say("lap not learned: too slow (limit " + Fmt(max) + ")"); return; }
            if (_own != null && lap.LapTime >= _own.LapTime) { _lastLap = time + " (not faster)"; return; }
            lap.UseBendsOf(_map);
            _own = lap; _ver++;
            _lastLap = time + " = new reference";
            Say("new reference " + time);
            WriteOwn();
        }

        private void WriteOwn()
        {
            try { if (_file != null && _own != null) File.WriteAllText(_file, _own.ToJson()); } catch (Exception e) { Log(e); }
        }

        /// <summary>Letters and digits of the SDK names only: file name and key in CLS.</summary>
        private static string Safe(string s) => new string(s.Select(c => (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '-' ? c : '-').ToArray());

        private static LapMeta Conditions(CASPlugin p, IRacingRaw raw)
        {
            double Tel(string n) { double v = raw.TelDouble(n, double.NaN); return v == 0 ? double.NaN : v; }
            double track = Tel("TrackTempCrew");
            bool mod = false;
            try { mod = Convert.ToInt32(raw.DriverInfo("DriverSetupIsModified"), CultureInfo.InvariantCulture) != 0; } catch { }
            return new LapMeta
            {
                Setup = raw.DriverInfo("DriverSetupName")?.ToString() ?? "", Modified = mod,
                FuelL = raw.TelDouble("FuelLevel", -1), TrackC = double.IsNaN(track) ? Tel("TrackTemp") : track, AirC = Tel("AirTemp"),
                Wetness = raw.TelInt("TrackWetness", 0), CustId = p.Field.Me?.UserId ?? 0, At = DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture),
            };
        }

        /// <summary>Same lap in CLS as here: loads a faster one, sends mine when it is the faster one.
        /// Called twice a second on the data thread; the requests run beside it.</summary>
        private void Cloud(CASPlugin p)
        {
            var got = _incoming;
            if (got != null)
            {
                _incoming = null;
                if (got.Item1 == _ver)           // nothing changed meanwhile (else it is asked again)
                {
                    var r = got.Item2;
                    if (r.DropMine) { _own = null; _tips.Clear(); try { if (_file != null && File.Exists(_file)) File.Delete(_file); } catch (Exception e) { Log(e); } }
                    var lap = r.Faster == null ? null : SpeedPlan.FromJson(r.Faster, _length);
                    if (lap != null) { lap.UseBendsOf(_map); _own = lap; WriteOwn(); }
                    if (r.TemplateId == "") { if (_tpl != null) { Say("your own lap again"); _tips.Clear(); } _tpl = null; _tplId = _tplName = ""; }
                    else if (r.Template != null)
                    {
                        var t = SpeedPlan.FromJson(r.Template, _length);
                        t?.UseBendsOf(_map);
                        _tips.Clear();
                        _tpl = t; _tplId = t == null ? "" : r.TemplateId; _tplName = r.TemplateName;
                        if (t != null) Say("template: " + _tplName + " " + Fmt(t.LapTime));
                    }
                }
            }
            var s = p.Settings;
            long me = p.Field.Me?.UserId ?? 0;
            if (_key == "" || _busy) return;
            if (!s.PedalCloud || !p.Link.Linked || me != s.LinkedIracingId) { _tpl = null; _tplId = _tplName = ""; }
            if (!s.PedalCloud) { _cloud = ""; _synced = -1; return; }
            if (!p.Link.Linked) { _cloud = "not connected - this lap is only on this PC"; _synced = -1; return; }
            if (me != s.LinkedIracingId) { _cloud = "not used (this is not " + s.LinkedName + "'s iRacing account)"; _synced = -1; return; }
            LapSlot? del = null;
            lock (_delete) if (_delete.Count > 0) del = _delete[0];
            if ((_synced == _ver && del == null && DateTime.UtcNow < _pollAt) || DateTime.UtcNow < _retryAt) return;

            _busy = true;
            int ver = _ver; var slot = _slot; var mine = _own; double len = _length; string token = s.ClsToken, have = _tplId;
            bool may = mine?.Meta == null || mine.Meta.CustId == 0 || mine.Meta.CustId == me;
            var cls = new ClsClient { BaseUrl = s.ClsUrl };
            var cloud = new LapCloud { Send = (m, path, body) => cls.SendAuthAsync(m, path, body, token, CancellationToken.None) };
            Task.Run(async () =>
            {
                try
                {
                    LapCloud.Result r;
                    if (del != null)
                    {
                        r = await cloud.Delete(del.Value).ConfigureAwait(false);
                        if (r.Ok) lock (_delete) _delete.RemoveAt(0);
                    }
                    else
                    {
                        r = await cloud.Sync(slot, mine, may, len, have).ConfigureAwait(false);
                        if (r.Ok) { _incoming = Tuple.Create(ver, r); _synced = ver; _pollAt = DateTime.UtcNow.AddSeconds(45); }
                    }
                    _cloud = r.Note;
                    if (!r.Ok) _retryAt = DateTime.UtcNow.AddSeconds(60);
                }
                catch (Exception e) { _cloud = "CLS not reachable, trying again"; _retryAt = DateTime.UtcNow.AddSeconds(60); Log(e); }
                finally { _busy = false; }
            });
        }

        private static string Fmt(double s) => (int)(s / 60) + ":" + (s % 60).ToString("00.000", CultureInfo.InvariantCulture);
        private static void Log(Exception e) => System.Diagnostics.Trace.WriteLine("[CAS] pedal: " + e.Message);
    }
}
