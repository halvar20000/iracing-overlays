using System;

namespace CASCommunity.Core
{
    /// <summary>Small pure helpers (tested in tests/).</summary>
    public static class RaceLogic
    {
        // iRacing irsdk_Flags
        public const int FlagCheckered = 0x0001;
        public const int FlagWhite = 0x0002;
        public const int FlagGreen = 0x0004;
        public const int FlagBlue = 0x0020;
        public const int FlagOneToGreen = 0x0200;
        public const int FlagCaution = 0x4000;
        public const int FlagCautionWaving = 0x8000;
        public const int FlagBlack = 0x010000;
        public const int FlagDisqualify = 0x020000;
        public const int FlagFurled = 0x080000;
        public const int FlagRepair = 0x100000;

        /// <summary>Incident count at which the next penalty comes: first at
        /// <paramref name="first"/>, then every <paramref name="every"/> (GT3 WCT: 15, 21,
        /// 27 ...). first &lt;= 0 = no limit (0).</summary>
        public static int NextPenaltyAt(int count, int first, int every)
        {
            if (first <= 0) return 0;
            if (count < first) return first;
            if (every <= 0) return 0;
            return first + ((count - first) / every + 1) * every;
        }

        /// <summary>Signed on-track gap in laps from me to the other car, -0.5..0.5
        /// (+ = he is ahead of me on track).</summary>
        public static double TrackDelta(double myPct, double otherPct)
        {
            double d = otherPct - myPct;
            if (d > 0.5) d -= 1.0;
            else if (d < -0.5) d += 1.0;
            return d;
        }

        /// <summary>The flag line for MY car, most important first; "" = nothing.</summary>
        public static string FlagText(int sessionFlags, int carFlags, bool cautionSeen, out string color)
        {
            color = "#00000000";
            if ((carFlags & FlagDisqualify) != 0) { color = "#FF000000"; return "DISQUALIFIED"; }
            if ((carFlags & FlagBlack) != 0) { color = "#FF000000"; return "BLACK FLAG - SERVE YOUR PENALTY"; }
            if ((carFlags & FlagRepair) != 0) { color = "#FFFF6F00"; return "MEATBALL - PIT FOR REPAIRS"; }
            if ((sessionFlags & (FlagCaution | FlagCautionWaving)) != 0) { color = "#FFFDD835"; return "FULL COURSE YELLOW"; }
            if (cautionSeen && (sessionFlags & FlagOneToGreen) != 0) { color = "#FF43A047"; return "ONE TO GREEN"; }
            if ((carFlags & FlagBlue) != 0) { color = "#FF1E88E5"; return "BLUE FLAG - LET THE FASTER CAR PASS"; }
            if ((carFlags & FlagFurled) != 0) { color = "#FF757575"; return "WARNING - SLOW DOWN"; }
            if ((sessionFlags & FlagCheckered) != 0) { color = "#FFFFFFFF"; return "CHECKERED FLAG"; }
            if ((sessionFlags & FlagWhite) != 0) { color = "#FFFFFFFF"; return "WHITE FLAG - LAST LAP"; }
            return "";
        }

        /// <summary>"1:02.4" / "12.3" style gap text for the dash.</summary>
        public static string GapText(double seconds)
        {
            if (double.IsNaN(seconds) || seconds < 0) return "";
            if (seconds >= 60) return ((int)(seconds / 60)) + ":" + (seconds % 60).ToString("00.0", System.Globalization.CultureInfo.InvariantCulture);
            return seconds.ToString("0.0", System.Globalization.CultureInfo.InvariantCulture);
        }
    }
}
