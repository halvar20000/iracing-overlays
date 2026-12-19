# Installing the CAS Community SimHub plugin

Two parts: the **plugin** (`User.CASCommunity.dll` — Race Control messages from
iCASControl, PRO / AM rivals, incidents, flags, fuel, relative …) and the
**dashboards** (`.simhubdash` layouts). The one-click installer does both.

## Quick install (Windows)

1. Download this repository (GitHub → Code → Download ZIP) or update your copy.
   The built plugin is already in `install/dist/User.CASCommunity.dll`.
2. **Close SimHub completely** (also exit it from the system tray — it locks the DLL).
3. Double-click **`install/Install CAS Plugin.bat`** and approve the admin prompt.
   It will:
   - copy `User.CASCommunity.dll` into your SimHub program folder,
   - take the old **SimHub Pro Dash** plugin out (renames `User.SimHubProDash.dll`
     to `.old` — otherwise SimHub loads both), and
   - extract all dashboards into `<SimHub>\DashTemplates\` (SimHub's program folder).
4. Start SimHub. If it asks to enable the **CAS Community** plugin, click **Yes**.
   **Select iRacing as the game** at the top of SimHub — otherwise the overlay says
   "no iRacing data".
   The plugin has its own page in SimHub's left menu ("CAS Community") with status,
   the last Race Control messages and the settings.
5. Dash Studio: the dashboards are named `CAS ...`.

If the installer can't find SimHub, run it pointing at your install folder:

```
powershell -ExecutionPolicy Bypass -File "install\Install-CAS.ps1" -SimHubDir "D:\SimHub"
```

## Race Control on your screen / in VR

| Dashboard                 | Size     | Use |
|---------------------------|----------|-----|
| CAS Race Control          | 900×340  | **Overlay** (transparent): Race Control message, flag bar, your **open penalty** (stays until served), car ahead / behind with PRO / AM, **championship if the race ended now**, your **CAS Rating** estimate (when connected to CLS), incidents to the next penalty. Show it as a SimHub overlay; in VR through SimHub's VR overlay support or a tool such as OpenKneeboard |
| CAS Race Control Screen   | 800×480  | The same for an **extra display** / tablet, plus the last 4 Race Control lines |

**Start the overlay automatically:** SimHub only auto-starts overlays that sit in an
**overlay layout**. Once: Dash Studio → *Overlays* tab → create an overlay layout, add
"CAS Race Control" (listed under Overlays), place it, save, and switch on the layout's
**auto start** (for iRacing). From then on it opens whenever iRacing runs.

Messages come from **iCASControl** (the stewards' tool) through **CLS**
(league.simracing-hub.com) — no connection to the steward's PC, no login. What you see:

- everything Race Control sends to all drivers (`/all`, caution, penalties),
- your **private** messages (blue flag hints, "PRO car behind you", fast repair …) —
  matched by your car number and iRacing ID,
- only in a hosted session (the plugin asks by iRacing's SubSessionID).

The stewards switch it on in iCASControl ("DRIVER DASH" in the chat box, with a CLS
token of a steward / admin account).

## Optional: connect to CLS (0.3.0 / 0.4.0)

On the plugin page click **Connect to CLS**, confirm the code in your browser (signed in
to league.simracing-hub.com) — once, nothing to copy. The page then shows your **CAS
Rating** (rating, place in the ranking, change since your last race), and in a CAS race
the overlay shows your CR **if the race ended now** and what one more incident costs. The plugin sends your tire wear
after each pit stop to CLS, like the CAS Race Logger, for the stream. Only for your own
iRacing account; **Disconnect** on the same page.

## The other dashboards

| Dashboard            | Size      | Use                                                    |
|----------------------|-----------|--------------------------------------------------------|
| CAS DDU              | 800×480   | In-car GT3 DDU (gear, delta, tyres, fuel, controls)    |
| CAS Round            | 800×800   | Round wheel display (RPM/throttle/brake arcs, controls)|
| CAS Pit Wall         | 1920×1080 | Full pit-wall (leaderboard, tyres, charts, status, map)|
| CAS Relative         | 800×480   | Relative — 4 ahead / 4 behind, you centred             |
| CAS Leaderboard      | 800×480   | Full-field leaderboard (POS/#/driver/iR/best/gap)      |
| CAS Standings        | 1280×720  | Session standings overlay                              |

These were "ProDash …" before. Your own dashboards that use `ProDashPlugin.ProDash.*`
properties need the new names: `CASPlugin.CAS.*` (same names after the prefix). See
`PROPERTIES.md`.

## Editing & re-generating

The `.simhubdash` files in `release/` are the shipped versions. They're produced
by the Python generators in `generators/` (`python3 gen_race_control.py` etc., they
write into `release/`). If you tweak a dashboard in Dash Studio, export it and it
becomes the new release copy.
