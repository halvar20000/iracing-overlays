using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using CASCommunity.Core;
using GameReaderCommon;

namespace CASCommunity
{
    /// <summary>
    /// Is there a newer plugin? Asked 10 s after the start of SimHub and then every 6 h. Told three ways:
    /// a window once per SimHub start (never while iRacing runs), a bar on the plugin page, a line on the
    /// CAS overlays while the driver is not on track. "Update now" downloads the package, checks it and starts
    /// the installer, which waits until SimHub is closed and starts it again.
    ///   CAS.Update.Available (bool)  CAS.Update.Show (bool, not while driving)  CAS.Update.Version
    /// </summary>
    public class UpdateModule : IProModule
    {
        public string Name => "Update";
        private static readonly HttpClient Http = new HttpClient { Timeout = TimeSpan.FromSeconds(90) };
        private CASPlugin _p;
        private Timer _timer;
        private bool _asked;
        private int _busy;

        /// <summary>The newer version, else null.</summary>
        public UpdateInfo New { get; private set; }
        public string Status { get; private set; } = "";
        private static bool German => EngineerVoice.Lang("auto") == "de";

        public void Init(CASPlugin p)
        {
            _p = p;
            p.AddProp("CAS.Update.Available", false);
            p.AddProp("CAS.Update.Show", false);
            p.AddProp("CAS.Update.Version", "");
            try { Http.DefaultRequestHeaders.UserAgent.ParseAdd("CAS-SimHub-Plugin/" + PluginVersion.Value); } catch { }
            _timer = new Timer(_ => { var t = Check(); }, null, TimeSpan.FromSeconds(10), TimeSpan.FromHours(6));
        }

        public void Stop() { _timer?.Dispose(); _timer = null; }

        public void Reset() { _p?.SetProp("CAS.Update.Show", New != null); }

        public void Update(CASPlugin p, GameData data, IRacingRaw raw, int frame)
        {
            if (frame % 30 == 0) p.SetProp("CAS.Update.Show", New != null && !raw.TelBool("IsOnTrack"));
        }

        public async Task Check()
        {
            try
            {
                var i = UpdateInfo.Parse(await Http.GetStringAsync(UpdateInfo.InfoUrl).ConfigureAwait(false));
                if (i == null) { Status = "could not read the version on GitHub"; return; }
                New = i.NewerThan(PluginVersion.Value) ? i : null;
                Status = New == null ? "up to date (checked " + DateTime.Now.ToString("HH:mm") + ")" : "";
                _p.SetProp("CAS.Update.Available", New != null);
                _p.SetProp("CAS.Update.Version", New?.Version ?? "");
                _p.SetProp("CAS.Update.Show", New != null);
                if (New != null && !_asked && !IRacingRuns()) { _asked = true; Application.Current?.Dispatcher.BeginInvoke(new Action(Ask)); }
            }
            catch (Exception e) { Status = "update check failed (" + e.Message + ")"; }
        }

        private static bool IRacingRuns()
        {
            try { return Process.GetProcesses().Any(x => x.ProcessName.StartsWith("iRacingSim", StringComparison.OrdinalIgnoreCase)); }
            catch { return false; }
        }

        public string Headline() => New == null ? "" : German
            ? "Neue Version " + New.Version + " vom CAS Community Plugin (du hast " + PluginVersion.Value + ") - bitte aktualisieren!"
            : "New version " + New.Version + " of the CAS Community plugin (you have " + PluginVersion.Value + ") - please update!";
        public string News() => New == null ? "" : German ? New.De : New.En;
        public static string NowText => German ? "Jetzt aktualisieren" : "Update now";

        /// <summary>The window: once per SimHub start, does not take the focus.</summary>
        private void Ask()
        {
            try
            {
                if (New == null) return;
                var w = new Window { Title = "CAS Community", Width = 480, SizeToContent = SizeToContent.Height, ResizeMode = ResizeMode.NoResize, ShowActivated = false, WindowStartupLocation = WindowStartupLocation.CenterScreen };
                var box = new StackPanel { Margin = new Thickness(18) };
                box.Children.Add(new TextBlock { Text = Headline(), FontSize = 16, FontWeight = FontWeights.Bold, TextWrapping = TextWrapping.Wrap });
                box.Children.Add(new TextBlock { Text = News(), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 10, 0, 14) });
                var state = new TextBlock { TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 8) };
                box.Children.Add(state);
                var row = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
                var now = CASPlugin.FlatButton(NowText, true);
                var later = CASPlugin.FlatButton(German ? "Später" : "Later", false);
                now.Click += async (s, e) => { now.IsEnabled = false; state.Text = German ? "Lade ..." : "Downloading ..."; await Install(); state.Text = Status; now.IsEnabled = true; };
                later.Click += (s, e) => w.Close();
                row.Children.Add(now); row.Children.Add(later);
                box.Children.Add(row);
                w.Content = box;
                w.Show();
            }
            catch (Exception e) { Trace.WriteLine("[CAS] update window: " + e.Message); }
        }

        /// <summary>Download, check, start the installer (Windows asks for admin rights).</summary>
        public async Task Install()
        {
            if (Interlocked.Exchange(ref _busy, 1) == 1) return;
            try
            {
                Status = German ? "Lade die neue Version ..." : "downloading the new version ...";
                // ask again: a newer one may be out since the last check
                var i = UpdateInfo.Parse(await Http.GetStringAsync(UpdateInfo.InfoUrl).ConfigureAwait(false)) ?? New;
                byte[] zip = await Http.GetByteArrayAsync(UpdateInfo.ZipUrl).ConfigureAwait(false);
                if (i == null || !i.Matches(zip)) { Status = German ? "Der Download ist unvollständig - bitte in einer Minute nochmal." : "The download is not complete - please try again in a minute."; return; }
                string script = UpdateInfo.Unpack(zip, Path.Combine(Path.GetTempPath(), "CAS-SimHub-Plugin-" + i.Version + "-" + Guid.NewGuid().ToString("N").Substring(0, 8)));
                string simhub = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
                Process.Start(new ProcessStartInfo("powershell.exe",
                    "-NoProfile -ExecutionPolicy Bypass -File \"" + script + "\" -Update -SimHubDir \"" + simhub + "\"") { UseShellExecute = true, Verb = "runas" });
                Status = German ? "Jetzt SimHub schließen (auch unten rechts im Tray). Der Installer wartet darauf und startet SimHub danach wieder."
                                : "Now close SimHub (also from the tray). The installer waits for it and starts SimHub again.";
            }
            catch (Win32Exception) { Status = German ? "Abgebrochen - ohne Admin-Rechte geht es nicht." : "Cancelled - it needs admin rights."; }
            catch (Exception e) { Status = (German ? "Update hat nicht geklappt: " : "Update failed: ") + e.Message; }
            finally { Interlocked.Exchange(ref _busy, 0); }
        }
    }
}
