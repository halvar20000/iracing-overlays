using System;
using CASCommunity.Core;
using GameReaderCommon;

namespace CASCommunity
{
    /// <summary>
    /// My OPEN penalty as a box that stays until it is served: Race Control lines about my
    /// car (iCAS via CLS) + iRacing's black / DQ flag on my car.
    ///   CAS.Pen.Show / .Kind (DT / SG / BLACK / TIME / DQ) / .Text / .Sub / .Color
    /// </summary>
    public class PenaltyModule : IProModule
    {
        public string Name => "Penalty";
        private readonly PenaltyTracker _t = new PenaltyTracker();
        private string _key = "";
        private DateTime _sessionStartUtc = DateTime.MinValue;

        public void Init(CASPlugin p)
        {
            p.AddProp("CAS.Pen.Show", false);
            p.AddProp("CAS.Pen.Kind", "");
            p.AddProp("CAS.Pen.Text", "");
            p.AddProp("CAS.Pen.Sub", "");
            p.AddProp("CAS.Pen.Color", "#00000000");
        }

        public void Reset() { _key = ""; _t.SetSession(""); }

        public void Update(CASPlugin p, GameData data, IRacingRaw raw, int frame)
        {
            if (frame % 6 != 0) return;
            var f = p.Field;
            var me = f.Me;
            var now = DateTime.UtcNow;
            string key = f.SubsessionId + ":" + f.SessionNum + ":" + (me?.Number ?? "");
            if (key != _key)
            {
                _key = key;
                _t.SetSession(key);
                // lines of an earlier session of the same race (practice ...) are not open
                _sessionStartUtc = now.AddSeconds(-5);
            }
            if (me != null && !me.IsSpectator)
            {
                foreach (var m in p.RaceControl.ForMe())
                    if (m.SentLocalUtc >= _sessionStartUtc)
                        _t.OnMessage(m.Id, m.Kind, m.Text, m.SentLocalUtc);
                int[] flags = raw.TelIntArray("CarIdxSessionFlags");
                int idx = f.PlayerIdx;
                _t.OnFlags(idx >= 0 && idx < flags.Length ? flags[idx] : 0, now);
            }
            var d = _t.Display();
            p.SetProp("CAS.Pen.Show", d.kind != "");
            p.SetProp("CAS.Pen.Kind", d.kind);
            p.SetProp("CAS.Pen.Text", d.text);
            p.SetProp("CAS.Pen.Sub", d.sub);
            p.SetProp("CAS.Pen.Color", d.color);
        }
    }
}
