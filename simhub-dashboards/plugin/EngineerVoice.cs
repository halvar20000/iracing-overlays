using System;
using System.Globalization;
using System.Linq;
using System.Speech.Synthesis;
using System.Threading.Tasks;

namespace CASCommunity
{
    /// <summary>Windows' own voice (System.Speech): offline and free. A new line cuts off the old one.</summary>
    public class EngineerVoice : IDisposable
    {
        private readonly object _lock = new object();
        private SpeechSynthesizer _s;
        public string Status { get; private set; } = "";

        /// <summary>Is there a voice of this language ("de" / "en")?</summary>
        public bool Has(string lang)
        {
            try { lock (_lock) return Voice(lang) != null; } catch { return false; }
        }

        public void Speak(string text, string lang, int volume)
        {
            if (string.IsNullOrWhiteSpace(text)) return;
            Task.Run(() =>
            {
                try
                {
                    lock (_lock)
                    {
                        string v = Voice(lang);
                        if (v == null) { Status = "no Windows voice for \"" + lang + "\" - Windows settings, Time & language, Speech: add one"; return; }
                        _s.SpeakAsyncCancelAll();
                        _s.SelectVoice(v);
                        _s.Volume = Math.Max(0, Math.Min(100, volume));
                        _s.Rate = 1;
                        _s.SpeakAsync(text);
                        Status = "voice: " + v;
                    }
                }
                catch (Exception e) { Status = "voice not working (" + e.Message + ")"; }
            });
        }

        private string Voice(string lang)
        {
            if (_s == null) { var s = new SpeechSynthesizer(); s.SetOutputToDefaultAudioDevice(); _s = s; }
            return _s.GetInstalledVoices().Where(x => x.Enabled && string.Equals(x.VoiceInfo.Culture?.TwoLetterISOLanguageName, lang, StringComparison.OrdinalIgnoreCase))
                     .Select(x => x.VoiceInfo.Name).FirstOrDefault();
        }

        /// <summary>"auto" = the language of Windows, German or else English.</summary>
        public static string Lang(string setting)
        {
            if (setting == "de" || setting == "en") return setting;
            return CultureInfo.InstalledUICulture.TwoLetterISOLanguageName == "de" || CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "de" ? "de" : "en";
        }

        public void Dispose() { lock (_lock) { try { _s?.Dispose(); } catch { } _s = null; } }
    }
}
