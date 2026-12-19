using System;
using CASCommunity.Core;
using GameReaderCommon;

namespace CASCommunity
{
    /// <summary>
    /// My incidents vs the league's limit, my flags, fast repairs.
    ///
    ///   CAS.Inc.Count / .NextPenaltyAt / .ToNextPenalty / .Text ("12x · 3x TO PENALTY")
    ///   CAS.Flag.Text / .Color / .Show / .Black / .Blue / .Repair / .Caution / .Furled
    ///   CAS.FastRepair.Left (-1 = unknown) / .Used
    /// The incident rule (first penalty at 15x, then every 6x = GT3 WCT) is a setting.
    /// </summary>
    public class RaceInfoModule : IProModule
    {
        public string Name => "RaceInfo";
        private bool _cautionSeen;

        public void Init(CASPlugin p)
        {
            p.AddProp("CAS.Inc.Count", 0);
            p.AddProp("CAS.Inc.NextPenaltyAt", 0);
            p.AddProp("CAS.Inc.ToNextPenalty", 0);
            p.AddProp("CAS.Inc.Text", "");
            p.AddProp("CAS.Flag.Text", "");
            p.AddProp("CAS.Flag.Color", "#00000000");
            p.AddProp("CAS.Flag.Show", false);
            p.AddProp("CAS.Flag.Black", false);
            p.AddProp("CAS.Flag.Blue", false);
            p.AddProp("CAS.Flag.Repair", false);
            p.AddProp("CAS.Flag.Caution", false);
            p.AddProp("CAS.Flag.Furled", false);
            p.AddProp("CAS.FastRepair.Left", -1);
            p.AddProp("CAS.FastRepair.Used", 0);
        }

        public void Reset() { _cautionSeen = false; }

        public void Update(CASPlugin p, GameData data, IRacingRaw raw, int frame)
        {
            if (frame % 6 != 0) return;
            var s = p.Settings;
            int me = p.Field.PlayerIdx;

            // team events: the CAR's count is what a limit is judged on
            int inc = p.Field.TeamRacing ? raw.TelInt("PlayerCarTeamIncidentCount", 0)
                                         : raw.TelInt("PlayerCarMyIncidentCount", 0);
            if (inc < 0) inc = 0;
            int next = RaceLogic.NextPenaltyAt(inc, s.IncFirstPenalty, s.IncEveryPenalty);
            p.SetProp("CAS.Inc.Count", inc);
            p.SetProp("CAS.Inc.NextPenaltyAt", next);
            p.SetProp("CAS.Inc.ToNextPenalty", next > 0 ? next - inc : 0);
            p.SetProp("CAS.Inc.Text", next > 0 ? inc + "x · " + (next - inc) + "x TO PENALTY" : inc + "x");

            int sf = raw.TelInt("SessionFlags", 0);
            int[] carFlags = raw.TelIntArray("CarIdxSessionFlags");
            int cf = me >= 0 && me < carFlags.Length ? carFlags[me] : 0;
            bool caution = (sf & (RaceLogic.FlagCaution | RaceLogic.FlagCautionWaving)) != 0;
            if (caution) _cautionSeen = true;
            string text = RaceLogic.FlagText(sf, cf, _cautionSeen, out string color);
            if (!caution && (sf & RaceLogic.FlagOneToGreen) == 0) _cautionSeen = false;
            p.SetProp("CAS.Flag.Text", text);
            p.SetProp("CAS.Flag.Color", color);
            p.SetProp("CAS.Flag.Show", text != "");
            p.SetProp("CAS.Flag.Black", (cf & RaceLogic.FlagBlack) != 0);
            p.SetProp("CAS.Flag.Blue", (cf & RaceLogic.FlagBlue) != 0);
            p.SetProp("CAS.Flag.Repair", (cf & RaceLogic.FlagRepair) != 0);
            p.SetProp("CAS.Flag.Caution", caution);
            p.SetProp("CAS.Flag.Furled", (cf & RaceLogic.FlagFurled) != 0);

            int frAvail = raw.TelInt("FastRepairAvailable", -1);
            int frUsed = raw.TelInt("FastRepairUsed", 0);
            p.SetProp("CAS.FastRepair.Left", frAvail);
            p.SetProp("CAS.FastRepair.Used", frUsed);
        }
    }
}
