using System;
using System.Collections.Generic;
using System.IO;
using System.Media;
using CASCommunity.Core;

namespace CASCommunity
{
    /// <summary>Plays the beeps on Windows' default sound device, beside the voice. Loaded ahead, so they come at once.</summary>
    public class BeepPlayer : IDisposable
    {
        private readonly object _lock = new object();
        private readonly Dictionary<Beep, SoundPlayer> _p = new Dictionary<Beep, SoundPlayer>();
        private double _volume = -1;
        public string Status { get; private set; } = "";

        public void Play(Beep b, double volume)
        {
            if (b == Beep.None || volume <= 0) return;
            try
            {
                lock (_lock)
                {
                    if (volume != _volume) Clear();
                    _volume = volume;
                    if (_p.Count == 0)
                        foreach (var x in new[] { Beep.BrakeReady, Beep.BrakeNow, Beep.GasReady, Beep.GasNow })
                        {
                            var s = new SoundPlayer(new MemoryStream(PedalBeeps.Wav(x, volume)));
                            s.Load();
                            _p[x] = s;
                        }
                    _p[b].Play();
                    Status = "";
                }
            }
            catch (Exception e) { Status = "beeps not working (" + e.Message + ")"; }
        }

        private void Clear() { foreach (var s in _p.Values) s.Dispose(); _p.Clear(); }
        public void Dispose() { lock (_lock) Clear(); }
    }
}
