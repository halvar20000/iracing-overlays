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
        public PedalModule Pedal { get; private set; }
        public StartZoneModule Zones { get; private set; }
        public UpdateModule Updates { get; private set; }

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
            _modules.Add(new ChampModule());
            _modules.Add(new PenaltyModule());
            PitData = new PitDataModule();
            _modules.Add(PitData);
            _modules.Add(new FuelModule());
            _modules.Add(new RelativeModule());
            _modules.Add(new PitModule());
            _modules.Add(new ProximityModule());
            _modules.Add(new LeaderboardModule());
            _modules.Add(new SectorModule());
            Pedal = new PedalModule();
            _modules.Add(Pedal);
            Zones = new StartZoneModule();
            _modules.Add(Zones);
            Updates = new UpdateModule();
            _modules.Add(Updates);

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
            Pedal?.Stop();
            Updates?.Stop();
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

            // ---- a newer version: orange bar at the top of the page ----
            var upHead = new TextBlock { FontSize = 16, FontWeight = FontWeights.Bold, TextWrapping = TextWrapping.Wrap };
            var upNews = new TextBlock { TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 4, 0, 8) };
            var upNow = FlatButton(UpdateModule.NowText, true);
            upNow.HorizontalAlignment = HorizontalAlignment.Left;
            upNow.Click += async (s, e) => { if (Updates != null) await Updates.Install(); };
            var upBox = new StackPanel();
            upBox.Children.Add(upHead); upBox.Children.Add(upNews); upBox.Children.Add(upNow);
            var upBar = new Border { BorderBrush = Orange, BorderThickness = new Thickness(2), CornerRadius = new CornerRadius(4), Padding = new Thickness(14, 10, 14, 10), Margin = new Thickness(0, 0, 0, 10), Child = upBox, Visibility = Visibility.Collapsed };
            root.Children.Add(upBar);
            var upStatus = new TextBlock { TextWrapping = TextWrapping.Wrap, Opacity = 0.8, Margin = new Thickness(0, 0, 0, 4) };
            root.Children.Add(upStatus);
            var upCheck = FlatButton("Check for updates", false);
            upCheck.HorizontalAlignment = HorizontalAlignment.Left;
            upCheck.Margin = new Thickness(0, 0, 0, 12);
            upCheck.Click += async (s, e) => { if (Updates != null) await Updates.Check(); };
            root.Children.Add(upCheck);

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

            root.Children.Add(Section("Pedal arrow (overlay \"CAS Pedal Arrow\")"));
            var pedalStatus = new TextBlock { TextWrapping = TextWrapping.Wrap, FontFamily = new FontFamily("Consolas"), Margin = new Thickness(0, 0, 0, 6) };
            root.Children.Add(pedalStatus);
            var ownLap = new CheckBox { Content = "Learn from my fastest clean lap (off = track map only)", IsChecked = Settings.PedalOwnLap, Margin = new Thickness(0, 2, 0, 2) };
            ownLap.Checked += (s, e) => { Settings.PedalOwnLap = true; Save(); };
            ownLap.Unchecked += (s, e) => { Settings.PedalOwnLap = false; Save(); };
            root.Children.Add(ownLap);
            var cloud = new CheckBox { Content = "Keep my laps in CLS too and load them from there (needs the CLS connection below)", IsChecked = Settings.PedalCloud, Margin = new Thickness(0, 2, 0, 2) };
            cloud.Checked += (s, e) => { Settings.PedalCloud = true; Save(); };
            cloud.Unchecked += (s, e) => { Settings.PedalCloud = false; Save(); };
            root.Children.Add(cloud);
            root.Children.Add(NumberRow("Seconds of warning before the braking point", Settings.PedalWarnSeconds, v => Settings.PedalWarnSeconds = v));
            var circle = new CheckBox { Content = "Circle in the arrow: my real pedals (same colour as the arrow = just right)", IsChecked = Settings.PedalCircle, Margin = new Thickness(0, 2, 0, 2) };
            circle.Checked += (s, e) => { Settings.PedalCircle = true; Save(); };
            circle.Unchecked += (s, e) => { Settings.PedalCircle = false; Save(); };
            root.Children.Add(circle);
            var beepB = new CheckBox { Content = "Beeps before the braking point (high: short, short, LONG = brake now)", IsChecked = Settings.PedalBeepBrake, Margin = new Thickness(0, 2, 0, 2) };
            beepB.Checked += (s, e) => { Settings.PedalBeepBrake = true; Save(); };
            beepB.Unchecked += (s, e) => { Settings.PedalBeepBrake = false; Save(); };
            root.Children.Add(beepB);
            var beepG = new CheckBox { Content = "Beeps before the throttle point (low: short, short, LONG = throttle now)", IsChecked = Settings.PedalBeepGas, Margin = new Thickness(0, 2, 0, 2) };
            beepG.Checked += (s, e) => { Settings.PedalBeepGas = true; Save(); };
            beepG.Unchecked += (s, e) => { Settings.PedalBeepGas = false; Save(); };
            root.Children.Add(beepG);
            root.Children.Add(NumberRow("Volume of the beeps (0-100)", Settings.PedalBeepVolume, v => Settings.PedalBeepVolume = v));
            var beepT = FlatButton("Test the beeps", false);
            beepT.HorizontalAlignment = HorizontalAlignment.Left;
            beepT.Margin = new Thickness(0, 4, 0, 4);
            beepT.Click += (s, e) => Pedal?.TestBeeps(Settings);
            root.Children.Add(beepT);
            root.Children.Add(NumberRow("Overlay \"CAS Live Delta\": bar full at (seconds)", Settings.DeltaRange, v => Settings.DeltaRange = v));
            var forget = FlatButton("Forget my lap (this track + car)", false);
            forget.HorizontalAlignment = HorizontalAlignment.Left;
            forget.Margin = new Thickness(0, 4, 0, 4);
            forget.Click += (s, e) => Pedal?.Forget();
            root.Children.Add(forget);
            var pick = FlatButton("Drive by a team mate's lap (opens CLS)", false);
            pick.HorizontalAlignment = HorizontalAlignment.Left;
            pick.Margin = new Thickness(0, 4, 0, 4);
            pick.Click += (s, e) => ClsLink.OpenBrowser((Settings.ClsUrl ?? Core.ClsClient.DefaultUrl).TrimEnd('/') + "/simhub/team");
            root.Children.Add(pick);

            root.Children.Add(Section("Start zones (overlay \"CAS Start Zones\", formation lap of league races with one car class)"));
            var zoneStatus = new TextBlock { TextWrapping = TextWrapping.Wrap, FontFamily = new FontFamily("Consolas"), Margin = new Thickness(0, 0, 0, 6) };
            root.Children.Add(zoneStatus);
            var zonesOn = new CheckBox { Content = "Show the zone, its rules, my place and my speed on the formation lap", IsChecked = Settings.StartZones, Margin = new Thickness(0, 2, 0, 2) };
            zonesOn.Checked += (s, e) => { Settings.StartZones = true; Save(); };
            zonesOn.Unchecked += (s, e) => { Settings.StartZones = false; Save(); };
            root.Children.Add(zonesOn);

            root.Children.Add(Section("Race engineer (a tip before the corners where you lose most, the result right after)"));
            var engStatus = new TextBlock { TextWrapping = TextWrapping.Wrap, FontFamily = new FontFamily("Consolas"), Margin = new Thickness(0, 0, 0, 6) };
            root.Children.Add(engStatus);
            var engOn = new CheckBox { Content = "Speak (Windows voice)", IsChecked = Settings.EngineerVoice, Margin = new Thickness(0, 2, 0, 2) };
            engOn.Checked += (s, e) => { Settings.EngineerVoice = true; Save(); };
            engOn.Unchecked += (s, e) => { Settings.EngineerVoice = false; Save(); };
            root.Children.Add(engOn);
            var engTips = new CheckBox { Content = "Tips before the corners (text at the pedal arrow; spoken too if the voice is on)", IsChecked = Settings.EngineerTips, Margin = new Thickness(0, 2, 0, 2) };
            engTips.Checked += (s, e) => { Settings.EngineerTips = true; Save(); };
            engTips.Unchecked += (s, e) => { Settings.EngineerTips = false; Save(); };
            root.Children.Add(engTips);
            var engRace = new CheckBox { Content = "Tips in races too", IsChecked = Settings.EngineerTipsRace, Margin = new Thickness(0, 2, 0, 2) };
            engRace.Checked += (s, e) => { Settings.EngineerTipsRace = true; Save(); };
            engRace.Unchecked += (s, e) => { Settings.EngineerTipsRace = false; Save(); };
            root.Children.Add(engRace);
            root.Children.Add(TextRow("Language: auto, de or en", Settings.EngineerLang, v => Settings.EngineerLang = (v ?? "").Trim().ToLowerInvariant() == "de" ? "de" : (v ?? "").Trim().ToLowerInvariant() == "en" ? "en" : "auto"));
            root.Children.Add(NumberRow("Volume (0-100)", Settings.EngineerVolume, v => Settings.EngineerVolume = v));
            var engTest = FlatButton("Test the voice", false);
            engTest.HorizontalAlignment = HorizontalAlignment.Left;
            engTest.Margin = new Thickness(0, 4, 0, 4);
            engTest.Click += (s, e) => Pedal?.TestVoice(Settings);
            root.Children.Add(engTest);

            // ---- CLS connection: logo, the driver's CAS Rating, pit stop data ----
            var clsHead = new DockPanel { Margin = new Thickness(0, 14, 0, 6), LastChildFill = true };
            var clsLogo = Logo("cls-logo.png", 54);
            if (clsLogo != null) { clsLogo.Margin = new Thickness(0, 0, 14, 0); DockPanel.SetDock(clsLogo, Dock.Left); clsHead.Children.Add(clsLogo); }
            var clsTitle = Section("CLS connection");
            clsTitle.VerticalAlignment = VerticalAlignment.Center;
            clsTitle.Margin = new Thickness(0);
            clsHead.Children.Add(clsTitle);
            root.Children.Add(clsHead);
            root.Children.Add(new TextBlock
            {
                Text = "Connect once with your CLS account (league.simracing-hub.com): click Connect, confirm "
                     + "the code in your browser - nothing to copy. Then this page shows your CAS Rating, and the "
                     + "plugin can send your tire wear after each pit stop for the live stream (like the CAS Race Logger).",
                TextWrapping = TextWrapping.Wrap, Opacity = 0.8, Margin = new Thickness(0, 0, 0, 8)
            });

            // driver card: CAS Rating logo, rating, place, name (only while connected)
            var crRating = new TextBlock { FontSize = 30, FontWeight = FontWeights.Bold, Foreground = Brushes.White, VerticalAlignment = VerticalAlignment.Center };
            var crName = new TextBlock { FontSize = 14, FontWeight = FontWeights.SemiBold, Foreground = Brushes.White };
            var crLine = new TextBlock { FontSize = 12, Foreground = new SolidColorBrush(Color.FromRgb(0xb4, 0xb4, 0xbe)), TextWrapping = TextWrapping.Wrap };
            var crText = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            var crTop = new StackPanel { Orientation = Orientation.Horizontal };
            crTop.Children.Add(new TextBlock { Text = "CAS Rating  ", FontSize = 13, Foreground = Orange, VerticalAlignment = VerticalAlignment.Center, FontWeight = FontWeights.SemiBold });
            crTop.Children.Add(crRating);
            crText.Children.Add(crName);
            crText.Children.Add(crTop);
            crText.Children.Add(crLine);
            var crRow = new StackPanel { Orientation = Orientation.Horizontal };
            var crLogo = Logo("cas-rating.png", 64);
            if (crLogo != null) { crLogo.Margin = new Thickness(0, 0, 16, 0); crRow.Children.Add(crLogo); }
            crRow.Children.Add(crText);
            var crCard = new Border
            {
                Background = new SolidColorBrush(Color.FromRgb(0x1c, 0x1c, 0x22)),
                BorderBrush = Orange, BorderThickness = new Thickness(3, 0, 0, 0), CornerRadius = new CornerRadius(4),
                Padding = new Thickness(14, 10, 18, 10), Margin = new Thickness(0, 0, 0, 10),
                HorizontalAlignment = HorizontalAlignment.Left, Child = crRow,
            };
            root.Children.Add(crCard);

            var linkStatus = new TextBlock { TextWrapping = TextWrapping.Wrap, FontFamily = new FontFamily("Consolas"), Margin = new Thickness(0, 0, 0, 6) };
            var code = new TextBlock { FontSize = 28, FontWeight = FontWeights.Bold, FontFamily = new FontFamily("Consolas"), Foreground = Orange, Margin = new Thickness(0, 0, 0, 6) };
            root.Children.Add(linkStatus);
            root.Children.Add(code);
            var btnRow = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 2, 0, 8) };
            var connect = FlatButton("Connect to CLS", true);
            var reopen = FlatButton("Open the page again", false);
            var disconnect = FlatButton("Disconnect", false);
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
                upBar.Visibility = Updates?.New != null ? Visibility.Visible : Visibility.Collapsed;
                upHead.Text = Updates?.Headline() ?? ""; upNews.Text = Updates?.News() ?? ""; upStatus.Text = Updates?.Status ?? "";
                pedalStatus.Text = Pedal?.StatusLine() ?? "";
                engStatus.Text = Pedal?.EngineerStatus() ?? "";
                zoneStatus.Text = Zones?.StatusLine() ?? "";
                var lines = new List<string>();
                foreach (var m in RaceControl?.History(10) ?? new List<Core.RcMessage>())
                    lines.Add((m.SentLocalUtc.Year < 2000 ? "--:--" : m.SentLocalUtc.ToLocalTime().ToString("HH:mm:ss"))
                              + (m.ForMe ? "  ME  " : "      ") + Core.RcFeed.Header(m) + ": " + m.Text);
                Link.RefreshCr();
                var cr = Link.Linked ? Link.Cr : null;
                crCard.Visibility = Link.Linked ? Visibility.Visible : Visibility.Collapsed;
                crName.Text = Settings.LinkedName + "  ·  iRacing " + Settings.LinkedIracingId;
                crRating.Text = cr == null ? "–" : cr.RatingText;
                crLine.Text = cr != null ? cr.Line : (Link.CrNote != "" ? Link.CrNote : "loading from CLS …");
                linkStatus.Text = (Link.Linked ? "Connected" : "Not connected")
                    + (string.IsNullOrEmpty(Link.Status) ? "" : "\n" + Link.Status)
                    + "\nLast pit stop: " + (PitData?.LastStatus ?? "-");
                code.Text = Link.UserCode;
                code.Visibility = string.IsNullOrEmpty(Link.UserCode) ? Visibility.Collapsed : Visibility.Visible;
                connect.IsEnabled = !Link.Busy;
                connect.Content = Link.Linked ? "Connect again" : "Connect to CLS";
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

        /// <summary>CLS's accent colour (#ff6b35, --accent-orange on the website).</summary>
        private static readonly SolidColorBrush Orange = Frozen(Color.FromRgb(0xff, 0x6b, 0x35));
        private static readonly SolidColorBrush OrangeHover = Frozen(Color.FromRgb(0xff, 0x8a, 0x5c));

        private static SolidColorBrush Frozen(Color c) { var b = new SolidColorBrush(c); b.Freeze(); return b; }

        /// <summary>A flat button with its own template - SimHub's theme would paint over a plain
        /// Background. primary = CLS orange with dark text, else an outlined grey one.</summary>
        internal static Button FlatButton(string text, bool primary)
        {
            var bd = new FrameworkElementFactory(typeof(Border));
            bd.Name = "bd";
            bd.SetValue(Border.CornerRadiusProperty, new CornerRadius(4));
            bd.SetValue(Border.PaddingProperty, new Thickness(16, 7, 16, 7));
            bd.SetBinding(Border.BackgroundProperty, new System.Windows.Data.Binding("Background") { RelativeSource = System.Windows.Data.RelativeSource.TemplatedParent });
            bd.SetBinding(Border.BorderBrushProperty, new System.Windows.Data.Binding("BorderBrush") { RelativeSource = System.Windows.Data.RelativeSource.TemplatedParent });
            bd.SetValue(Border.BorderThicknessProperty, new Thickness(1));
            var cp = new FrameworkElementFactory(typeof(ContentPresenter));
            cp.SetValue(ContentPresenter.HorizontalAlignmentProperty, HorizontalAlignment.Center);
            cp.SetValue(ContentPresenter.VerticalAlignmentProperty, VerticalAlignment.Center);
            bd.AppendChild(cp);
            var tpl = new ControlTemplate(typeof(Button)) { VisualTree = bd };
            var dis = new Trigger { Property = UIElement.IsEnabledProperty, Value = false };
            dis.Setters.Add(new Setter(UIElement.OpacityProperty, 0.45));
            tpl.Triggers.Add(dis);

            var idle = primary ? (Brush)Orange : Brushes.Transparent;
            var hover = primary ? (Brush)OrangeHover : Frozen(Color.FromArgb(0x30, 0xff, 0xff, 0xff));
            var b = new Button
            {
                Content = text, Template = tpl, Cursor = System.Windows.Input.Cursors.Hand,
                Background = idle,
                BorderBrush = primary ? (Brush)Orange : Frozen(Color.FromRgb(0x70, 0x70, 0x78)),
                Foreground = primary ? Frozen(Color.FromRgb(0x14, 0x14, 0x18)) : Brushes.White,
                FontWeight = FontWeights.SemiBold, FontSize = 13, Margin = new Thickness(0, 0, 10, 0),
            };
            b.MouseEnter += (s, e) => b.Background = hover;
            b.MouseLeave += (s, e) => b.Background = idle;
            return b;
        }

        /// <summary>An embedded logo (Assets/*.png), height in px; null if it cannot be loaded.</summary>
        private static Image Logo(string name, double height)
        {
            try
            {
                var s = typeof(CASPlugin).Assembly.GetManifestResourceStream("CASCommunity." + name);
                if (s == null) return null;
                var bmp = new System.Windows.Media.Imaging.BitmapImage();
                bmp.BeginInit();
                bmp.StreamSource = s;
                bmp.CacheOption = System.Windows.Media.Imaging.BitmapCacheOption.OnLoad;
                bmp.EndInit();
                bmp.Freeze();
                var img = new Image { Source = bmp, Height = height, Stretch = Stretch.Uniform, HorizontalAlignment = HorizontalAlignment.Left };
                RenderOptions.SetBitmapScalingMode(img, BitmapScalingMode.HighQuality);
                return img;
            }
            catch { return null; }
        }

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
