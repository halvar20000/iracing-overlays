namespace CASCommunity.Core
{
    /// <summary>When the coaching (tips, voice, beeps) keeps quiet: on the lap out of the pits and from the
    /// chequered flag to the end of the session. Pure logic.</summary>
    public class CoachGate
    {
        private const int Chequered = 0x0001, CoolDown = 6;      // SessionFlags, SessionState
        private bool _out, _done;
        private double _from, _pct = double.NaN, _t = double.NaN;
        private int _session = int.MinValue;

        /// <summary>"" = coaching allowed, else why not: "out lap" | "chequered flag".</summary>
        public string Why => _done ? "chequered flag" : _out ? "out lap" : "";
        public bool Quiet => _done || _out;

        /// <summary>Every sample. inCar = in the car (no replay), pit = on pit road or in the stall.</summary>
        public void Add(int session, int state, int flags, bool inCar, bool pit, double pct, double t)
        {
            // another session, or the same one started again
            if (session != _session || t < _t - 5) { _done = false; _pct = double.NaN; }
            _session = session; _t = t;
            // not SessionState 5: iRacing sets it when the clock runs out, before the last lap is driven
            if ((flags & Chequered) != 0 || state >= CoolDown) _done = true;

            if (!inCar || pit || pct < 0) { _out = true; _from = 0; _pct = double.NaN; return; }
            if (state > 0 && state < 4) _out = false;            // on the grid or behind the pace car: no lap out of the pits
            if (!double.IsNaN(_pct))
            {
                double d = pct - _pct;
                if (d < -0.5)
                {
                    // pit exits before the line: that crossing begins the out lap, it does not end it
                    if (_from > 0.5) _out = false;
                    d += 1;
                }
                if (d > 0 && d < 0.1) _from += d;
            }
            _pct = pct;
        }
    }
}
