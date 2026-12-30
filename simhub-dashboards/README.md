# CAS Community SimHub plugin + dashboards (free & open)

The plugin every CAS iRacing Community driver installs (formerly "SimHub Pro Dash").
Besides the dash data below it brings **Race Control onto the driver's screen**:
messages of the stewards' tool iCASControl (to all, private to you, penalties, caution)
arrive through CLS — no tunnel, no login — plus the car behind / ahead with its
**PRO / AM** class in GT3 WCT, incidents to the next penalty and your flags.
Dashboards `CAS Race Control` (overlay, also VR) and `CAS Race Control Screen`
(extra display). Properties: `CASPlugin.CAS.*` — see `PROPERTIES.md`.


On-rig driver dashboards for **iRacing** inside **SimHub** — the tablet / 2nd-monitor /
USB-DDU counterpart to this project's OBS overlays. Same philosophy as the overlays:
**fully open source, free to use, no ads, no subscription, no plugin paywall.**

> **Ambition bar:** genuinely pro-grade — the free equivalent of the paid/plugin tier
> people expect from commercial dash packs. Inspired by that tier, but **not a clone** of
> anyone's UI. All visual designs here are original. See `NOTICE.md`.

## Why there's a plugin, not just dashboards

A `.simhubdash` file is only a visual layout built in SimHub's **Dash Studio**. The layout
is the easy part. The hard part — the "pro" data — is **computed telemetry** that SimHub
does not expose natively for iRacing:

- **Fuel-to-finish** — per-lap burn, laps of fuel left, fuel to add, save target
- **Relative with iRating / SoF** — the cars around you, their iRating, licence, live gap
- **Pit-stop predictor** — service time, pit loss, undercut/overcut window
- **Proximity / spotter** — side awareness + closing car ahead/behind
- **Race Control** — iCASControl messages via CLS, PRO / AM rivals, incident limit, flags

Commercial packs precompute these in a **closed-source** plugin, which is why their dashes
can't run without it. To match that tier while staying free and open, this project ships
its **own small, open-source SimHub plugin** (`plugin/`) that exposes the same kind of
computed properties. The dashboards (`dashboards/`) are built on top of it in Dash Studio
and bind to those properties.

## Layout

```
simhub-dashboards/
├── plugin/                     # C# SimHub plugin — the computed "pro" properties (the engine)
│   ├── CASCommunity.sln
│   ├── CASCommunity.csproj
│   ├── Plugin.cs               # IPlugin / IDataPlugin / IWPFSettingsV2 entry point
│   ├── PluginSettings.cs
│   ├── IRacingRaw.cs           # safe access to the raw iRacing SDK data (Telemetry + SessionData)
│   ├── IProModule.cs           # module interface
│   ├── FuelModule.cs           # fuel-to-finish
│   ├── RelativeModule.cs       # relative + iRating / SoF
│   ├── PitModule.cs            # pit-stop predictor
│   ├── ProximityModule.cs      # spotter / proximity
│   ├── LeaderboardModule.cs    # full-field leaderboard (CAS.Board.*)
│   ├── RaceControlModule.cs    # iCASControl messages via CLS + PRO / AM roster (CAS.RC.*)
│   ├── RivalsModule.cs         # car behind / ahead with PRO / AM (CAS.Behind.* …)
│   ├── RaceInfoModule.cs       # incidents to the next penalty, flags, fast repairs
│   ├── FieldInfo.cs            # session id + field from DriverInfo (shared)
│   ├── Core/                   # pure logic (no SimHub) — tested by tests/
│   ├── tests/                  # dotnet run (offline) / dotnet run -- --live (CLS)
│   ├── refs/                   # (gitignored) copy of the SimHub folder for off-PC builds
│   ├── SectorModule.cs         # live S1/S2/S3 sector timing
│   ├── PedalModule.cs          # pedal arrow (CAS.Pedal.*), logic in Core/CornerCoach.cs; race engineer: Core/LapEngineer.cs + EngineerVoice.cs, quiet on out laps / after the flag: Core/CoachGate.cs
│   ├── StartZoneModule.cs      # start zones of the formation lap (CAS.Zone.*), logic in Core/StartZones.cs = iCAS racecontrol/backend/formation.py
│   ├── tools/                  # TrackSync: track maps vs race logs -> Assets/track_sync.json
│   ├── AssemblyInfo.cs
│   └── BUILD.md                # compile in Visual Studio + install into SimHub
├── release/                    # the installable dashboards (.simhubdash) — SHIP THESE
│   ├── CAS Race Control.simhubdash          # overlay (transparent, VR)
│   ├── CAS Race Control Screen.simhubdash   # extra display
│   ├── CAS Pedal Arrow.simhubdash           # overlay: one arrow, green = throttle, white = lift, red = brake
│   ├── CAS Live Delta.simhubdash            # overlay: live delta to my own best / a team mate's lap
│   ├── CAS Start Zones.simhubdash           # overlay: formation lap, zone 4 .. 1, rules, my place + speed
│   ├── CAS DDU / Round / Pit Wall / Relative / Leaderboard / Standings
├── generators/                 # Python generators that produce the .simhubdash files
│   ├── gen_ddu.py  gen_round.py  gen_pitwall.py
│   ├── gen_relative_ddu.py  gen_leaderboard_ddu.py  gen_race_control.py
│   └── template.zip            # base SimHub export the generators build from
├── install/                    # one-click installer
│   ├── Install CAS Plugin.bat  # double-click (elevates)
│   ├── Install-CAS.ps1         # copies DLL to SimHub, retires User.SimHubProDash.dll, extracts dashboards
│   └── dist/                   # the built User.CASCommunity.dll (the build copies it here)
├── dashboards/                 # layout specs (design notes)
│   ├── tyre-fuel/SPEC.md
│   └── relative-standings/SPEC.md
├── INSTALL.md                  # install guide
├── PROPERTIES.md               # reference: every property the plugin exposes
├── NOTICE.md                   # attribution + "not a clone" statement
└── LICENSE                     # MIT
```

## Status — shipping

The six original dashboards were verified live in iRacing (as "ProDash …"). The Race
Control part (0.2.0, December 2026) is built and unit-tested, NOT yet tried in SimHub /
iRacing.

| Dashboard                | Size      |
|--------------------------|-----------|
| CAS Race Control         | 900×300   |
| CAS Race Control Screen  | 800×480   |
| CAS DDU                  | 800×480   |
| CAS Round                | 800×800   |
| CAS Pit Wall             | 1920×1080 |
| CAS Relative             | 800×480   |
| CAS Leaderboard          | 800×480   |
| CAS Standings            | 1280×720  |

**Install:** see `INSTALL.md` — close SimHub, double-click
`install/Install CAS Plugin.bat`; it copies the plugin into SimHub and extracts the
dashboards into `<SimHub>\DashTemplates\` (SimHub's program folder).

## How it fits the rest of the project

The computed logic mirrors what the Python OBS overlays already work out
(`iracing_standings.py` ordering/gaps, fuel thinking, deltas). The stacks differ
(Flask/browser vs. SimHub WPF + C#), but the **telemetry model is identical**: SimHub hands
the plugin the raw iRacing SDK sample (`CarIdx*` arrays + `DriverInfo.Drivers[]`), the same
data `pyirsdk` exposes. So the analysis ports over rather than being reinvented.

See `../SIMHUB_DASHBOARDS_PLAN.md` for the project plan and decisions.
