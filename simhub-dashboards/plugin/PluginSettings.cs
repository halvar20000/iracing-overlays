namespace CASCommunity
{
    /// <summary>
    /// Persisted, user-tunable settings. Saved by SimHub via SaveCommonSettings and
    /// re-read on startup. All values have sane defaults so the plugin works out of the box.
    /// </summary>
    public class PluginSettings
    {
        public const string Version = Core.PluginVersion.Value;

        // ---- CAS: Race Control (iCASControl -> CLS -> this plugin) ----
        /// <summary>CLS address (the bridge between iCASControl and the drivers).</summary>
        public string ClsUrl { get; set; } = Core.ClsClient.DefaultUrl;

        /// <summary>Fetch Race Control messages at all.</summary>
        public bool RcEnabled { get; set; } = true;

        /// <summary>Seconds between two CLS polls during a session.</summary>
        public double RcPollSeconds { get; set; } = 3.0;

        /// <summary>Seconds a general Race Control line stays on screen.</summary>
        public double RcShowSeconds { get; set; } = 12.0;

        /// <summary>Seconds a line FOR ME (private, my penalty) stays on screen.</summary>
        public double RcForMeSeconds { get; set; } = 20.0;

        // ---- CAS: incident rule (GT3 WCT: penalty at 15x, then every 6x) ----
        public int IncFirstPenalty { get; set; } = 15;
        public int IncEveryPenalty { get; set; } = 6;

        // CLS link (device-code pairing, /simhub/pair): the driver's personal logger token.
        // Pit stop data (tread, fresh / used set) goes to CLS only with it, and only for
        // the iRacing id it was paired with (a shared rig never sends for someone else).
        public string ClsToken { get; set; } = "";
        public long LinkedIracingId { get; set; } = 0;
        public string LinkedName { get; set; } = "";
        public bool SendPitData { get; set; } = true;

        // ---- pedal arrow (CAS.Pedal.*) ----
        /// <summary>Use my own fastest clean lap as soon as there is one (off = track map only).</summary>
        public bool PedalOwnLap { get; set; } = true;
        /// <summary>Seconds before the braking point in which green fades to white.</summary>
        public double PedalWarnSeconds { get; set; } = 1.5;
        /// <summary>Circle inside the arrow: my real pedals.</summary>
        public bool PedalCircle { get; set; } = true;
        /// <summary>Beeps before the braking point (high) / the throttle point (low).</summary>
        public bool PedalBeepBrake { get; set; } = false;
        public bool PedalBeepGas { get; set; } = false;
        public double PedalBeepVolume { get; set; } = 60;
        /// <summary>"CAS Live Delta": seconds at which the bar is full.</summary>
        public double DeltaRange { get; set; } = 1.0;
        /// <summary>Keep my laps in CLS too (needs the CLS connection): same lap on every PC.</summary>
        public bool PedalCloud { get; set; } = true;

        // ---- race engineer (after each lap, spoken) ----
        public bool EngineerVoice { get; set; } = false;
        /// <summary>Tips on the way to the corners: text at the arrow, spoken with EngineerVoice.</summary>
        public bool EngineerTips { get; set; } = true;
        /// <summary>Tips in races too.</summary>
        public bool EngineerTipsRace { get; set; } = false;
        /// <summary>"auto" (Windows' language), "de" or "en".</summary>
        public string EngineerLang { get; set; } = "auto";
        public double EngineerVolume { get; set; } = 100;

        // ---- start zones ----
        /// <summary>"CAS Start Zones" overlay on the formation lap.</summary>
        public bool StartZones { get; set; } = true;

        // ---- fuel ----
        /// <summary>Extra laps of fuel to target beyond the exact finish (safety margin).</summary>
        public double FuelMarginLaps { get; set; } = 0.5;

        /// <summary>Number of recent clean laps averaged for per-lap burn.</summary>
        public int FuelBurnWindow { get; set; } = 5;

        // ---- relative ----
        /// <summary>Cars shown ahead of the player in the relative box.</summary>
        public int RelativeAhead { get; set; } = 3;

        /// <summary>Cars shown behind the player in the relative box.</summary>
        public int RelativeBehind { get; set; } = 3;

        // ---- leaderboard ----
        /// <summary>Rows exposed by the full-field leaderboard (CAS.Board.*).</summary>
        public int BoardRows { get; set; } = 32;

        // ---- pit ----
        /// <summary>iRacing refuel rate in litres/second (approx; used for fuel fill time).</summary>
        public double RefuelLitresPerSecond { get; set; } = 2.6;

        /// <summary>Seconds to change all four tyres (parallel with fuelling in iRacing).</summary>
        public double TyreChangeSeconds { get; set; } = 12.0;

        /// <summary>
        /// Track-dependent pit lane time loss vs. staying on track, in seconds. A rough
        /// default; override per track. Used by the pit-stop predictor.
        /// </summary>
        public double PitLaneLossSeconds { get; set; } = 22.0;
    }
}
