# Property reference — CAS Community SimHub plugin

All properties are published under `CAS.*`. In Dash Studio / NCalc / JavaScript they appear as
`CASPlugin.CAS.<...>` (e.g. `$prop('CASPlugin.CAS.RC.Text')`). Values refresh every frame during a live iRacing session and
hold their last value otherwise.

## Global

| Property | Type | Meaning |
|----------|------|---------|
| `CAS.Active` | bool | True when a live iRacing session is feeding data |
| `CAS.Version` | string | Plugin version |

## Race Control (`CAS.RC.*`) — messages from iCASControl

iCASControl (steward PC) → CLS → this plugin, polled every 3 s while you are in a hosted
session (by SubSessionID; your car number / iRacing ID pick your private lines). No login.

| Property | Type | Meaning |
|----------|------|---------|
| `RC.Show` | bool | A message is on screen now (general 12 s, for me 20 s — settings) |
| `RC.Text` / `RC.Header` | string | The message / "RACE CONTROL", "RACE CONTROL - PRIVATE", "PENALTY", "WARNING", "PENALTY CLEARED", "FULL COURSE YELLOW" |
| `RC.Kind` | string | message / private / penalty / warning / clear / caution / test |
| `RC.Color` | #AARRGGBB | Banner colour (private violet, penalty red, warning amber, caution yellow …) |
| `RC.Private` / `RC.ForMe` | bool | Sent only to me / private or a penalty / warning about my car (wins over general lines) |
| `RC.Age` | s | Seconds since iCAS sent it |
| `RC.Seq` | int | +1 for every new message (trigger a flash / sound on change) |
| `RC.Count` | int | Messages kept this session (max 30) |
| `RC.Connected` / `RC.Status` | bool / string | CLS answered / "OK", "no hosted session", "CLS not reachable (…)", "off (settings)" |
| `RC.Line{1..5}.Text` / `.Header` / `.Color` / `.Time` / `.ForMe` | | History, newest first; Time = "19:42" local |

A driver who joins late sees older lines in the history only (no pop-up for lines older
than 20 s at the first answer).

## Rivals (`CAS.Behind.*`, `CAS.Ahead.*`, `CAS.RaceBehind.*`, `CAS.RaceAhead.*`)

`Behind` / `Ahead` = nearest car on TRACK (any class). `RaceBehind` / `RaceAhead` = one
CLASS position behind / ahead in the race (gap from iRacing's F2Time).

| Property | Type | Meaning |
|----------|------|---------|
| `Valid` | bool | Slot has a car |
| `Name` / `Number` | string | Driver (team in team events) / car number |
| `ProAm` / `ProAmColor` | string | "PRO" / "AM" / "NR" (not rated yet) / "" (not a Pro/Am field) — red / green / black |
| `ClassName` / `ClassColor` | string | Car class |
| `Gap` / `GapText` | s / string | Gap (always positive), "0.6" / "1:02.4" |
| `IRating` | int | iRating |
| `InPit` | bool | On pit road |
| `Faster` | bool | A faster class (≥ 1 % by iRacing's class lap estimate) |
| `Lapping` | bool | Behind me on track but a lap+ ahead in the race (let him by) |
| `Lapped` | bool | I am a lap+ ahead of him |
| `Position` | int | His class position |

`CAS.Me.ProAm` / `.ProAmColor` / `.ClassPosition`, `CAS.ProAm.Active` (this session is a
Pro/Am league field). PRO / AM come from CLS: every league with a Pro/Am season (GT3 WCT),
its ACTIVE season, else the one in registration; reloaded every 10 min. A field counts as
Pro/Am when at least 3 drivers and half the field are on that roster (same rule as the
stream overlays).

## Incidents, flags, fast repairs

| Property | Type | Meaning |
|----------|------|---------|
| `Inc.Count` | int | My incidents (team events: the car's) |
| `Inc.NextPenaltyAt` / `Inc.ToNextPenalty` | int | Next penalty threshold / incidents left (rule in settings: 15, then every 6 = GT3 WCT; 0 = no limit) |
| `Inc.Text` | string | "12x · 3x TO PENALTY" |
| `Flag.Text` / `Flag.Color` / `Flag.Show` | | Most important flag for me: DQ, black, meatball, full course yellow, one to green, blue, furled (slow down), checkered, white |
| `Flag.Black` / `.Blue` / `.Repair` / `.Caution` / `.Furled` | bool | The single flags |
| `FastRepair.Left` / `.Used` | int | Fast repairs available (−1 = unknown) / used |

## CLS connection + pit stop data (`CAS.Link.*`, `CAS.Pit.*`) — 0.3.0

Plugin page → **Connect to CLS**: the plugin shows a code, the browser opens
league.simracing-hub.com/simhub/pair, the driver (signed in) confirms it; the plugin gets
his personal Race Logger token once (device-code pairing, no copying). Connected, after
each of HIS pit stops the plugin sends the tread readings (left on each strip, fresh or
used set, fuel ordered) to `POST /api/race-log/live` — the same event the Race Logger
sends, shown by the stream overlay `5005/pittires`. Only for the iRacing ID it was
connected for, only in hosted sessions.

| Property | Type | Meaning |
|----------|------|---------|
| `Link.Connected` / `Link.Name` | bool / string | Connected to CLS / as whom |
| `Pit.Sent` | int | Stops sent this SimHub run |
| `Pit.Status` | string | "stop 2: sent to CLS", "… not sent (not connected to CLS)" … |

## Open penalty (`CAS.Pen.*`) — 0.5.0

A box that stays until the penalty is served: Race Control lines about my car (iCAS → CLS)
plus iRacing's black / DQ flag on my car. A drive-through / stop & go goes away when the
black flag goes away (served) or Race Control clears it; one iRacing never flagged expires
after 5 min. Time penalties stay for the session (added to the result).

| Property | Type | Meaning |
|---|---|---|
| `CAS.Pen.Show` | bool | an open penalty |
| `CAS.Pen.Kind` | string | `DT` / `SG` / `BLACK` / `TIME` / `DQ` |
| `CAS.Pen.Text` | string | "DRIVE THROUGH", "STOP & GO 10 S", "+15 S TIME PENALTY" … |
| `CAS.Pen.Sub` | string | "serve it now - pit lane", "added to your result" … |
| `CAS.Pen.Color` | string | red (serve) / amber (time) |

## Championship + CAS Rating if the race ended now (`CAS.Champ.*`, `CAS.CR.*`) — 0.5.0

Championship: no login. The league is found from the field (CLS rosters, ≥ 3 and half the
field, same rule as the stream overlays). Points before the round from CLS + earlier races
of this hosted session (iRacing's results — race 1 while race 2 runs) + the live race.
Pro/Am seasons: PRO / AM table and class points; multiclass: the car class; guests push
nobody down; under 50 % of the winner's laps = 0, participation points at 75 %.
Not modelled: drop weeks, bonus points, a race 2 in a SEPARATE hosted session.

| Property | Type | Meaning |
|---|---|---|
| `CAS.Champ.Show` | bool | I am in this league's championship |
| `CAS.Champ.League` / `.Group` | string | league name / "PRO", "AM", class or "" |
| `CAS.Champ.Pos` / `.ProjPos` / `.Move` | int | place now / if the race ended now / places won (+) |
| `CAS.Champ.Points` / `.ProjPoints` / `.RoundPoints` | double | before the round / projected / this round |
| `CAS.Champ.Text` | string | "CHAMP AM  P5 → P3  ·  +38 PTS" |
| `CAS.Champ.Line2` | string | "6 PTS TO P2 M. Becker  ·  P4 IS 3 BEHIND" |
| `CAS.Champ.MoveColor` | string | green up / red down / white |

CAS Rating (only when the plugin is connected to CLS): the CLS formula with this race added
to the last 10 — place in my field (PRO / AM, car class or everybody) and my incidents per
10 laps.

| Property | Type | Meaning |
|---|---|---|
| `CAS.CR.Show` | bool | connected + a CAS league session |
| `CAS.CR.Now` / `.Est` | string | CR now / if the race ended now ("63.4") |
| `CAS.CR.Change` | double | Est − Now |
| `CAS.CR.Text` | string | "CR 63.4 → 64.1 (+0.7)" (outside a race: "CR 63.4") |
| `CAS.CR.IncText` | string | "NEXT INCIDENT −0.3 CR" |
| `CAS.CR.Color` | string | green / red / white |
| `CAS.CR.Position` / `.FieldSize` | int | my place / field the CR counts |

## Fuel (`CAS.Fuel.*`)

| Property | Type | Meaning |
|----------|------|---------|
| `Remaining` | L | Fuel in the tank now |
| `PerLap` | L | Learned average burn per clean (non-pit) lap |
| `LapsLeftOnFuel` | laps | How many laps the current fuel lasts at `PerLap` |
| `LapsToFinish` | laps | Laps left in the race (lap- or time-limited) |
| `ToFinish` | L | Fuel needed to reach the flag |
| `ToAdd` | L | Fuel to add now (incl. margin), 0 if already enough |
| `SaveTarget` | L | Litres/lap you must average to finish on current fuel |
| `MarginLaps` | laps | `LapsLeftOnFuel − LapsToFinish` (+ spare / − short) |
| `Status` | string | `OK` / `TIGHT` / `SAVE` / `PIT` / `--` |

## Relative + field (`CAS.Rel.*`, `CAS.Field.*`)

Rows `n = 1..Rows` (default 7: 3 ahead, player centred, 3 behind — set by
`RelativeAhead` / `RelativeBehind`). Top row is furthest ahead.

| Property | Type | Meaning |
|----------|------|---------|
| `Rel.{n}.Valid` | bool | Row has a car |
| `Rel.{n}.IsPlayer` | bool | This is the player's row |
| `Rel.{n}.CarIdx` | int | iRacing CarIdx |
| `Rel.{n}.Position` | int | Class position (falls back to overall) |
| `Rel.{n}.CarNumber` | string | Car number |
| `Rel.{n}.Name` | string | Driver name |
| `Rel.{n}.IRating` | int | Driver iRating |
| `Rel.{n}.License` | string | Licence + SR (e.g. `A 4.99`) |
| `Rel.{n}.ClassColor` | string | Car-class colour from iRacing |
| `Rel.{n}.Gap` | s | Time gap to player (+ ahead / − behind) |
| `Rel.{n}.LapsDiff` | int | Whole laps vs player (lapped/lapping) |
| `Rel.{n}.InPit` | bool | Car on pit road |
| `Field.SoF` | int | Strength of Field (iRacing formula) |
| `Field.AvgIRating` | int | Mean iRating of the field |
| `Field.CarCount` | int | Cars in session (excl. pace car) |

## Pit predictor (`CAS.Pit.*`) — estimates

| Property | Type | Meaning |
|----------|------|---------|
| `FuelToAdd` | L | From the fuel calc |
| `FuelFillTime` | s | `FuelToAdd / RefuelLitresPerSecond` |
| `TyreChangeTime` | s | Configured tyre-change time |
| `StationaryTime` | s | Time stopped in the box (max of fuel/tyres — parallel) |
| `PitLaneLoss` | s | Per-track pit-lane time loss (configurable) |
| `TotalLoss` | s | `StationaryTime + PitLaneLoss` |
| `GapAhead` | s | Nearest car ahead on track |
| `GapBehind` | s | Nearest car behind on track |
| `ExitGapBehind` | s | `GapBehind − TotalLoss` (+ = rejoin ahead of them) |
| `Window` | string | `CLEAR` / `RISK` / `--` |

## Proximity / spotter (`CAS.Prox.*`)

iRacing exposes no per-car lateral position, so side awareness uses iRacing's own
`CarLeftRight` spotter channel; a dot-radar isn't possible from iRacing telemetry.

| Property | Type | Meaning |
|----------|------|---------|
| `State` | string | `CLEAR` / `CAR LEFT` / `CAR RIGHT` / `3 WIDE` / `2 LEFT` / `2 RIGHT` |
| `CarLeft` / `CarRight` | bool | Car alongside on that side |
| `CarsLeft` / `CarsRight` | int | 0/1/2 on that side |
| `AheadGap` / `BehindGap` | s | Nearest car ahead/behind, seconds |
| `AheadDist` / `BehindDist` | m | Nearest car ahead/behind, metres (needs track length) |

## Pedal arrow (`CAS.Pedal.*`) — overlay "CAS Pedal Arrow"

| Property | Type | Meaning |
|----------|------|---------|
| `Show` | bool | On the circuit, under green, and there is a plan for this track |
| `Color` | #AARRGGBB | Light → dark green = a little → full throttle, white = no throttle, light → deep red = a little → full brake |
| `Value` | -100..100 | The same as a number (brake negative) |
| `Angle` | degrees | 0 = straight on, + = right (35..90 near / in a bend) |
| `BrakeInM` | m | Distance to the braking point at MY speed (-1 = none near) |
| `Bend` / `BendDir` / `BendM` / `BendKmh` | | Next or current bend: number, L / R, metres to it, slowest planned speed |
| `Source` | string | `track map` or `own lap 1:47.312` |
| `Hint` | string | Why there is no arrow yet; for 6 s what became of a lap (`new reference 1:47.312`, `lap not learned: off track`) |
| `LapInfo` | string | What the stored lap was driven with: setup, fuel, track temperature, wetness, date |
| `Cloud` | string | State of the copy in CLS |
| `Template` | string | Whose lap the arrow follows (a team mate's, chosen on CLS /simhub/team); empty = mine |
| `CAS.Engineer.Text` | string | Race engineer: what was better / worse in the last clean lap than in the lap the arrow follows |
| `CAS.Engineer.Tip` | string | Short tip from 7 s before the braking point of a corner that has one ("10 m später bremsen"), else empty |
| `CAS.Update.Available` / `.Version` | bool / string | A newer plugin is on the release |
| `CAS.Update.Show` | bool | Same, but off while the driver is on track |

Plan = the bundled track map with a car model fitted to iRacing's lap estimate for your car;
from your first clean lap (no pit, no off track, within 7 % of the estimate, 15 % without a map) your own fastest
lap. Laps are kept per track + car (rain separately) in `PluginsData\Common\CASPedalLaps` and, when connected, in CLS (`/api/simhub/lap`, the faster lap wins).
Setup, fuel and temperature are stored for display only.
Hand-made maps are only used after `plugin/tools` (TrackSync) checked them against race logs.

## Start zones (`CAS.Zone.*`) — overlay "CAS Start Zones"

Only on the formation lap (SessionState 3) of a race with one car class that is not an official iRacing race.

| Property | Type | Meaning |
|----------|------|---------|
| `Show` | bool | On the formation lap, in the car, switched on |
| `Zone` / `Color` | 4..1 / #AARRGGBB | 4 free, 3 (1500 m before the line) form up, 2 (750 m) hold, 1 pace car in until green; counted from your own position |
| `Title` / `Next` / `Rule` | string | Texts, German or English (language of the race engineer) |
| `NextM` | m | To the next zone; in zones 2 and 1 to the start line |
| `PlaceState` / `PlaceText` / `Row` | 0..3 | 0 no check, 1 fine, 2 wrong, 3 place lost; row of the grid (0 = end of the field) |
| `SpeedState` / `SpeedText` | 0..3 | 0 no check, 1 fine, 2 too fast, 3 too slow; closing up a gap or following a field that is too fast = 1 |
| `PaceKmh` / `LimitKmh` | km/h | Pace car (its best of the last 8 s) and what is allowed for you |

The distances are iCASControl's standard values; a profile with other values is not known to the plugin.

## Settings (SimHub → Pro Dash, persisted)

`FuelMarginLaps`, `FuelBurnWindow`, `RelativeAhead`, `RelativeBehind`,
`RefuelLitresPerSecond`, `TyreChangeSeconds`, `PitLaneLossSeconds`.
Row counts (`RelativeAhead`/`RelativeBehind`) apply on next SimHub start.
