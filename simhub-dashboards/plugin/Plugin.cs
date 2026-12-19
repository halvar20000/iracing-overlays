using System;
using System.Collections.Generic;
using System.Globalization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;
using GameReaderCommon;
using SimHub.Plugins;

namespace CASCommunity
{
    /// <summary>
    /// CAS Community SimHub plugin (formerly "SimHub Pro Dash") - the plugin every CAS
    /// iRacing driver installs. Publishes SimHub properties for Dash Studio dashboards /
    /// overlays (also VR):
    ///   - Race Control messages of iCASControl, via CLS (CAS.RC.*)
    ///   - who is behind / ahead, with PRO / AM in GT3 WCT (CAS.Behind.*, CAS.Ahead.* ...)
    ///   - incidents to the next penalty, my flags, fast repairs (CAS.Inc.*, CAS.Flag.*)
    ///   - the old Pro Dash data: fuel, relative + SoF, pit, proximity, board, sectors
    ///
    /// SimHub prefixes plugin properties with the class name, so in Dash Studio they are
    /// [CASPlugin.CAS.RC.Text] etc.
    /// </summary>
    [PluginDescription("CAS iRacing Community: Race Control messages from iCASControl, rivals with PRO / AM, incidents to the next penalty, flags, fuel, relative.")]
    [PluginAuthor("CAS iRacing Community")]
    [PluginName("CAS Community")]
    public class CASPlugin : IPlugin, IDataPlugin, IWPFSettingsV2
    {
        public PluginManager PluginManager { get; set; }
        public string LeftMenuTitle => "CAS Community";
        public ImageSource PictureIcon => null;

        public PluginSettings Settings;
        public readonly FieldInfo Field = new FieldInfo();
        public RaceControlModule RaceControl { get; private set; }
        public PitDataModule PitData { get; private set; }
        public ClsLink Link { get; private set; }

        private readonly List<IProModule> _modules = new List<IProModule>();
        private readonly IRacingRaw _raw = new IRacingRaw();

        private int _frame;
        private double _lastSessionUid = double.NaN;
        private int _lastSessionNum = int.MinValue;
        private bool _wasRunning;

        // ---- lifecycle ---------------------------------------------------------

        public void Init(PluginManager pluginManager)
        {
            System.Diagnostics.Trace.WriteLine("[CAS] starting " + Core.PluginVersion.Value);

            Settings = this.ReadCommonSettings("GeneralSettings", () => new PluginSettings());

            _modules.Clear();
            Link = new ClsLink(this);
            RaceControl = new RaceControlModule();
            _modules.Add(RaceControl);
            _modules.Add(new RivalsModule());
            _modules.Add(new RaceInfoModule());
            PitData = new PitDataModule();
            _modules.Add(PitData);
            _modules.Add(new FuelModule());
            _modules.Add(new RelativeModule());
            _modules.Add(new PitModule());
            _modules.Add(new ProximityModule());
            _modules.Add(new LeaderboardModule());
            _modules.Add(new SectorModule());

            AddProp("CAS.Active", false);
            AddProp("CAS.Version", PluginSettings.Version);

            foreach (var m in _modules)
            {
                try { m.Init(this); }
                catch (Exception e) { System.Diagnostics.Trace.WriteLine("[CAS] init " + m.Name + ": " + e.Message); }
            }
        }

        public void DataUpdate(PluginManager pluginManager, ref GameData data)
        {
            _frame = (_frame + 1) % 60;

            bool active = data != null && data.GameRunning && data.NewData != null
                          && string.Equals(data.GameName, "IRacing", StringComparison.OrdinalIgnoreCase);

            SetProp("CAS.Active", active);

            if (!active)
            {
                if (_wasRunning) ResetAll();
                _wasRunning = false;
                Field.SubsessionId = 0;    // Race Control stops polling
                return;
            }
            _wasRunning = true;

            _raw.Update(data.NewData.GetRawDataObject());
            if (!_raw.Valid) return;

            // Session-change reset (same lesson as the Python overlays)
            double uid = _raw.TelDouble("SessionUniqueID", double.NaN);
            int snum = _raw.TelInt("SessionNum", int.MinValue);
            if (uid != _lastSessionUid || snum != _lastSessionNum)
            {
                ResetAll();
                _lastSessionUid = uid;
                _lastSessionNum = snum;
                Field.Cars.Clear();
            }

            if (_frame % 30 == 0 || Field.Cars.Count == 0)
            {
                try { Field.Refresh(_raw); }
                catch (Exception e) { if (_frame == 0) System.Diagnostics.Trace.WriteLine("[CAS] field: " + e.Message); }
            }
            else
            {
                Field.PlayerIdx = _raw.PlayerCarIdx();
            }

            foreach (var m in _modules)
            {
                try { m.Update(this, data, _raw, _frame); }
                catch (Exception e)
                {
                    if (_frame == 0) System.Diagnostics.Trace.WriteLine("[CAS] update " + m.Name + ": " + e.Message);
                }
            }
        }

        public void End(PluginManager pluginManager)
        {
            RaceControl?.Stop();
            Link?.Cancel();
            this.SaveCommonSettings("GeneralSettings", Settings);
        }

        // ---- settings page (code only, no XAML) --------------------------------

        public Control GetWPFSettingsControl(PluginManager pluginManager)
        {
            var root = new StackPanel { Margin = new Thickness(16) };
            root.Children.Add(new TextBlock
            {
                Text = "CAS Community " + PluginSettings.Version,
                FontSize = 20, FontWeight = FontWeights.Bold, Margin = new Thickness(0, 0, 0, 6)
            });
            root.Children.Add(new TextBlock
            {
                Text = "Race Control messages from iCASControl (via CLS), rivals with PRO / AM, "
                     + "incidents to the next penalty, flags. Import the \"CAS Race Control\" dashboard "
                     + "in Dash Studio and use it as a dash or as an overlay (also VR). "
                     + "Properties: [CASPlugin.CAS.*] - see PROPERTIES.md.",
                TextWrapping = TextWrapping.Wrap, Opacity = 0.8, Margin = new Thickness(0, 0, 0, 12)
            });

            var status = new TextBlock { TextWrapping = TextWrapping.Wrap, FontFamily = new FontFamily("Consolas"), Margin = new Thickness(0, 0, 0, 8) };
            root.Children.Add(Section("Status"));
            root.Children.Add(status);
            var history = new TextBlock { TextWrapping = TextWrapping.Wrap, FontFamily = new FontFamily("Consolas"), Opacity = 0.85, Margin = new Thickness(0, 0, 0, 12) };
            root.Children.Add(Section("Last Race Control messages"));
            root.Children.Add(history);

            root.Children.Add(Section("Settings"));
            var rcOn = new CheckBox { Content = "Show Race Control messages", IsChecked = Settings.RcEnabled, Margin = new Thickness(0, 2, 0, 2) };
            rcOn.Checked += (s, e) => { Settings.RcEnabled = true; Save(); };
            rcOn.Unchecked += (s, e) => { Settings.RcEnabled = false; Save(); };
            root.Children.Add(rcOn);
            root.Children.Add(NumberRow("Seconds a message stays on screen", Settings.RcShowSeconds, v => Settings.RcShowSeconds = v));
            root.Children.Add(NumberRow("Seconds a message FOR ME stays on screen", Settings.RcForMeSeconds, v => Settings.RcForMeSeconds = v));
            root.Children.Add(NumberRow("Incidents: first penalty at (0 = no limit)", Settings.IncFirstPenalty, v => Settings.IncFirstPenalty = (int)v));
            root.Children.Add(NumberRow("Incidents: then every", Settings.IncEveryPenalty, v => Settings.IncEveryPenalty = (int)v));
            root.Children.Add(TextRow("CLS address", Settings.ClsUrl, v => Settings.ClsUrl = string.IsNullOrWhiteSpace(v) ? Core.ClsClient.DefaultUrl : v.Trim()));

            // ---- CLS connection: pit stop data (tread, fresh / used) for the stream ----
            root.Children.Add(Section("CLS connection - pit stop data"));
            root.Children.Add(new TextBlock
            {
                Text = "Connected, the plugin sends your tire wear after each pit stop to CLS (for the live "
                     + "stream), like the CAS Race Logger. Click Connect, confirm the code in your browser "
                     + "(signed in to league.simracing-hub.com) - once, nothing to copy.",
                TextWrapping = TextWrapping.Wrap, Opacity = 0.8, Margin = new Thickness(0, 0, 0, 6)
            });
            var linkStatus = new TextBlock { TextWrapping = TextWrapping.Wrap, FontFamily = new FontFamily("Consolas"), Margin = new Thickness(0, 0, 0, 6) };
            var code = new TextBlock { FontSize = 28, FontWeight = FontWeights.Bold, FontFamily = new FontFamily("Consolas"), Margin = new Thickness(0, 0, 0, 6) };
            root.Children.Add(linkStatus);
            root.Children.Add(code);
            var btnRow = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 6) };
            var connect = new Button { Content = "Connect to CLS", Padding = new Thickness(12, 4, 12, 4), Margin = new Thickness(0, 0, 8, 0) };
            var reopen = new Button { Content = "Open the page again", Padding = new Thickness(12, 4, 12, 4), Margin = new Thickness(0, 0, 8, 0) };
            var disconnect = new Button { Content = "Disconnect", Padding = new Thickness(12, 4, 12, 4) };
            connect.Click += (s, e) => Link.Start();
            reopen.Click += (s, e) => ClsLink.OpenBrowser(Link.VerifyUrl);
            disconnect.Click += (s, e) => Link.Disconnect();
            btnRow.Children.Add(connect); btnRow.Children.Add(reopen); btnRow.Children.Add(disconnect);
            root.Children.Add(btnRow);
            var pitOn = new CheckBox { Content = "Send my tire wear after each pit stop", IsChecked = Settings.SendPitData, Margin = new Thickness(0, 2, 0, 2) };
            pitOn.Checked += (s, e) => { Settings.SendPitData = true; Save(); };
            pitOn.Unchecked += (s, e) => { Settings.SendPitData = false; Save(); };
            root.Children.Add(pitOn);

            var timer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(1) };
            timer.Tick += (s, e) =>
            {
                var me = Field.Me;
                status.Text = (me == null ? "iRacing: no car" : "iRacing: #" + me.Number + " " + me.Name
                               + (Field.SubsessionId > 0 ? " · subsession " + Field.SubsessionId : " · no hosted session"))
                              + "\n" + (RaceControl?.StatusLine() ?? "");
                var lines = new List<string>();
                foreach (var m in RaceControl?.History(10) ?? new List<Core.RcMessage>())
                    lines.Add((m.SentLocalUtc.Year < 2000 ? "--:--" : m.SentLocalUtc.ToLocalTime().ToString("HH:mm:ss"))
                              + (m.ForMe ? "  ME  " : "      ") + Core.RcFeed.Header(m) + ": " + m.Text);
                linkStatus.Text = (Link.Linked
                        ? "Connected as " + Settings.LinkedName + " (iRacing " + Settings.LinkedIracingId + ")"
                        : "Not connected")
                    + (string.IsNullOrEmpty(Link.Status) ? "" : "\n" + Link.Status)
                    + "\nLast pit stop: " + (PitData?.LastStatus ?? "-");
                code.Text = Link.UserCode;
                code.Visibility = string.IsNullOrEmpty(Link.UserCode) ? Visibility.Collapsed : Visibility.Visible;
                connect.IsEnabled = !Link.Busy;
                reopen.Visibility = Link.Busy ? Visibility.Visible : Visibility.Collapsed;
                disconnect.Visibility = Link.Linked ? Visibility.Visible : Visibility.Collapsed;
                history.Text = lines.Count == 0 ? "(none in this session yet)" : string.Join("\n", lines);
            };
            timer.Start();
            var uc = new UserControl { Content = new ScrollViewer { Content = root, VerticalScrollBarVisibility = ScrollBarVisibility.Auto } };
            uc.Unloaded += (s, e) => timer.Stop();
            uc.Loaded += (s, e) => timer.Start();
            return uc;
        }

        private void Save() => SaveSettings();
        public void SaveSettings() => this.SaveCommonSettings("GeneralSettings", Settings);

        private static TextBlock Section(string text) => new TextBlock
        {
            Text = text, FontSize = 15, FontWeight = FontWeights.Bold, Margin = new Thickness(0, 8, 0, 4)
        };

        private UIElement NumberRow(string label, double value, Action<double> set)
        {
            var row = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 2, 0, 2) };
            row.Children.Add(new TextBlock { Text = label, Width = 330, VerticalAlignment = VerticalAlignment.Center });
            var box = new TextBox { Text = value.ToString(CultureInfo.InvariantCulture), Width = 70 };
            box.LostFocus += (s, e) =>
            {
                if (double.TryParse(box.Text.Replace(',', '.'), NumberStyles.Float, CultureInfo.InvariantCulture, out double v) && v >= 0)
                { set(v); Save(); }
                else box.Text = value.ToString(CultureInfo.InvariantCulture);
            };
            row.Children.Add(box);
            return row;
        }

        private UIElement TextRow(string label, string value, Action<string> set)
        {
            var row = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 2, 0, 2) };
            row.Children.Add(new TextBlock { Text = label, Width = 330, VerticalAlignment = VerticalAlignment.Center });
            var box = new TextBox { Text = value, Width = 260 };
            box.LostFocus += (s, e) => { set(box.Text); Save(); };
            row.Children.Add(box);
            return row;
        }

        private void ResetAll()
        {
            foreach (var m in _modules)
            {
                try { m.Reset(); } catch { /* ignore */ }
            }
        }

        // ---- property helpers ----------------------------------------------------

        public void AddProp(string name, object defaultValue)
            => PluginManager.AddProperty(name, GetType(), defaultValue);

        public void SetProp(string name, object value)
            => PluginManager.SetPropertyValue(name, GetType(), value);
    }
}
