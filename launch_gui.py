"""
iRacing Overlay Launcher — GUI
------------------------------
A small desktop app to start, stop, and monitor the iRacing overlay
scripts from a single window.

!!! MAINTENANCE RULE !!!
When you add a new iracing_*.py overlay to this folder, you MUST also:
  1. Add it to the OVERLAYS list below
  2. Add it to the SCRIPTS list in launch_all.py
  3. Add a `start "..." cmd /k python ...` line to launch_all.bat
See CLAUDE.md in this folder for details.

Usage:
    python launch_gui.py

Features:
  - Status dot per overlay (green = running, grey = stopped, red = crashed)
  - Start / Stop / Open-in-browser per overlay
  - Start All / Stop All buttons
  - Collapsible log pane showing each script's stdout, tagged by overlay
  - Clean shutdown of all child processes when you close the window
  - No pip dependencies beyond Python itself (uses stdlib tkinter)

Place this next to your iracing_*.py scripts and run it.
"""

import os
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk

try:
    import updater  # stdlib only; missing in very old folders -> no banner
except Exception:  # pragma: no cover
    updater = None
try:
    import settings_page  # the config files as one page (stdlib only)
except Exception:  # pragma: no cover
    settings_page = None
try:
    import stream_wizard  # "what is on today?" - league / mode for everything
except Exception:  # pragma: no cover
    stream_wizard = None

# ---------------------------------------------------------------------------
# Overlay definitions — (tag, friendly name, script filename, port, tag color)
# ---------------------------------------------------------------------------
OVERLAYS = [
    ("dashboard", "Live Telemetry Dashboard", "iracing_dashboard.py",      5000, "#9146FF"),  # twitch purple
    ("grid",      "Qualifying Grid",          "iracing_grid.py",           5001, "#22c9e0"),  # cyan
    ("results",   "Race Results (full)",      "iracing_results.py",        5002, "#ffd166"),  # yellow
    ("lite",      "Race Results (lite)",      "iracing_results_lite.py",   5003, "#4ade80"),  # green
    ("live",      "LIVE / REPLAY Indicator",  "iracing_live_indicator.py", 5004, "#DC0028"),  # cas red
    ("standings", "Live Standings",           "iracing_standings.py",      5005, "#ff6b35"),  # orange
    ("livery",    "Livery (On Camera)",       "iracing_livery.py",         5006, "#a371f7"),  # violet
    ("trackmap",  "Track Map",                "iracing_trackmap.py",       5007, "#4ade80"),  # green
    ("flag",      "Flag Overlay",             "flag_overlay.py",           5008, "#61b4ff"),  # bright blue
    ("logger",    "Race Logger",              "iracing_race_logger.py",    5009, "#ffb347"),  # amber
    ("champ",     "Championship Overlay",     "iracing_championship.py",   5010, "#22c9e0"),  # cyan
    ("sess",      "Session Info (time left)", "iracing_session_info.py",   5011, "#e0e0e8"),  # white/grey
    ("line",      "Corner Cues (drive line)", "iracing_drivingline.py",    5012, "#7bd964"),  # leaf green
    ("dotd",      "Driver of the Day",        "iracing_dotd_overlay.py",   5013, "#a371f7"),  # violet
    ("delta",     "Quali Delta",              "iracing_qualidelta.py",     5014, "#19d36b"),  # delta green
    ("catch",     "Catch-Up Battle",          "iracing_catchup.py",        5015, "#f43f8e"),  # battle pink
    ("weather",   "Weather (conditions)",     "iracing_weather.py",        5016, "#61b4ff"),  # sky blue
    ("driver",    "Driver Card",              "iracing_drivercard.py",     5017, "#ffd166"),  # card amber
    ("leader",    "New Race Leader",          "iracing_race_leader.py",    5018, "#ffd700"),  # gold
    ("rcmsg",     "Race Control",             "iracing_rc_banner.py",      5019, "#7b2ff7"),  # violet
    ("racectrl",  "Race Control (iCAS)",      "iracing_racecontrol.py",    8080, "#3b82f6"),  # blue steward
]

HERE = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
# Overlays that belong together — starting one starts the other.
#
# The race logger reads its incident feed from the dashboard's /incidents
# endpoint on 127.0.0.1:5000. Without the dashboard the log still gets laps,
# pit stops, flags and penalties, but NOT A SINGLE incident — which is exactly
# what happened at IEC Sebring on 2026-09-05, where the incident timeline was
# the one thing needed to review the drive-through penalties afterwards.
# (The `inc` events added the same evening read incident POINTS straight from
# iRacing and do not need the dashboard; the dashboard's detected spins and
# contacts remain the second, independent trace.)
#
# Deliberately start-only: several overlays share the dashboard, so stopping
# the logger must never pull it out from under them.
# ---------------------------------------------------------------------------
START_TOGETHER = {
    "logger":    ("dashboard",),
    "dashboard": ("logger",),
}

# Theme
COLOR_BG        = "#0a0a0f"
COLOR_PANEL     = "#14141c"
COLOR_PANEL_ALT = "#1b1b26"
COLOR_TEXT      = "#e6e6ef"
COLOR_MUTED     = "#8a8aa0"
COLOR_ACCENT    = "#e63946"
COLOR_ACCENT2   = "#ff6b35"
COLOR_OK        = "#4ade80"
COLOR_WARN      = "#ffd166"
COLOR_BAD       = "#ff4d6d"
COLOR_IDLE      = "#3a3a4a"

BANNER_LINE_MAX = 110   # update banner: a longer commit subject is cut with "…"


# ---------------------------------------------------------------------------
# OverlayController — wraps one subprocess and exposes start/stop/status
# ---------------------------------------------------------------------------
def _port_in_use(port, host="127.0.0.1", timeout=0.4):
    """True when something already ANSWERS on the port.

    Needed because on Windows a second Flask/werkzeug server can bind a port
    that an old one still holds (SO_REUSEADDR semantics) without any error —
    the browser then keeps talking to the OLD process, so "restart" seems to
    do nothing (2026-10-08: tower kept the old code after every restart).
    """
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _port_owner(port):
    """(pid, image name) of the process LISTENING on the port, Windows only
    (netstat -ano + tasklist); None when unknown."""
    if os.name != "nt":
        return None
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True,
                             text=True, errors="replace", timeout=5,
                             creationflags=flags).stdout
    except Exception:
        return None
    pid = None
    for line in out.splitlines():
        parts = line.split()
        if (len(parts) >= 5 and parts[1].endswith(":%d" % port)
                and parts[2] in ("0.0.0.0:0", "[::]:0", "*:*")):   # listening
            # (the state word is localised: LISTENING / ABHÖREN …)
            pid = parts[4]
            break
    if not pid or not pid.isdigit() or pid == "0":
        return None
    name = ""
    try:
        out = subprocess.run(["tasklist", "/FI", "PID eq %s" % pid, "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, errors="replace",
                             timeout=5, creationflags=flags).stdout
        name = out.strip().split(",")[0].strip('"') if out.strip() else ""
    except Exception:
        pass
    return int(pid), name


def _kill_tree(pid):
    """End a process and its children (Windows taskkill /T /F)."""
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass


class OverlayController:
    def __init__(self, tag, script, log_queue, port=None):
        self.tag = tag
        self.script = script
        self.port = port
        self.log_queue = log_queue
        self.proc = None
        self._reader_thread = None

    @property
    def is_running(self):
        return self.proc is not None and self.proc.poll() is None

    @property
    def exit_code(self):
        return self.proc.poll() if self.proc else None

    def start(self):
        if self.is_running:
            return
        script_path = HERE / self.script
        if not script_path.exists():
            self.log_queue.put((self.tag, f"ERROR: {self.script} not found next to launcher."))
            return
        if self.port and _port_in_use(self.port):
            self._free_port()
        if self.port and _port_in_use(self.port):
            self.log_queue.put((self.tag,
                f"ERROR: port {self.port} is already in use — an old copy of "
                f"{self.script} is probably still running and would keep serving "
                f"the OLD code. Close it first (Task Manager -> python.exe, or "
                f"'netstat -ano | findstr :{self.port}' then 'taskkill /PID <pid> /F')."))
            return

        popen_kwargs = dict(
            args=[sys.executable, "-u", str(script_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=str(HERE),
            bufsize=0,
        )
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP

        try:
            self.proc = subprocess.Popen(**popen_kwargs)
        except Exception as e:
            self.log_queue.put((self.tag, f"ERROR starting: {e}"))
            self.proc = None
            return

        self.log_queue.put((self.tag, f"started (pid {self.proc.pid})"))
        self._reader_thread = threading.Thread(
            target=self._read_output,
            daemon=True,
        )
        self._reader_thread.start()

    def _free_port(self):
        """An old copy of OUR script still holds the port (launcher closed
        while it ran, or it ignored the stop) - the dot stays grey and Start
        did nothing (2026-10-27, Andre: iCAS after the first demo run). End
        it when it is a Python process; anything else is left alone."""
        owner = _port_owner(self.port)
        if not owner:
            return
        pid, name = owner
        if not name.lower().startswith("python"):
            self.log_queue.put((self.tag, f"port {self.port} is held by {name or '?'} "
                                f"(pid {pid}) - not ours, left alone"))
            return
        self.log_queue.put((self.tag, f"an old copy still runs on port {self.port} "
                            f"({name}, pid {pid}) - ending it"))
        _kill_tree(pid)
        deadline = time.time() + 5
        while _port_in_use(self.port) and time.time() < deadline:
            time.sleep(0.2)

    def _read_output(self):
        assert self.proc is not None
        try:
            for raw in iter(self.proc.stdout.readline, b""):
                line = raw.decode("utf-8", errors="replace").rstrip()
                if line:
                    self.log_queue.put((self.tag, line))
        except Exception:
            pass
        finally:
            try:
                self.proc.stdout.close()
            except Exception:
                pass
            rc = self.proc.poll()
            self.log_queue.put((self.tag, f"exited (code {rc})"))

    def stop(self, grace=3.0):
        if not self.is_running:
            return
        try:
            if os.name == "nt":
                self.proc.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                self.proc.terminate()
        except Exception:
            pass

        deadline = time.time() + grace
        while self.is_running and time.time() < deadline:
            time.sleep(0.1)

        if self.is_running:
            if os.name == "nt":
                _kill_tree(self.proc.pid)   # children too (iCAS: cloudflared)
            try:
                self.proc.kill()
            except Exception:
                pass
            try:
                self.proc.wait(timeout=3)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Main app
# ---------------------------------------------------------------------------
class LauncherApp(tk.Tk):
    def __init__(self, autostart=()):
        super().__init__()
        self.title("iRacing Overlay Launcher")
        self._update_info = None
        self._updating = False
        self.minsize(760, 520)
        self.configure(bg=COLOR_BG)

        self.log_queue = queue.Queue()
        self.controllers = {
            o[0]: OverlayController(o[0], o[2], self.log_queue, port=o[3])
            for o in OVERLAYS
        }

        self._settings_srv = None
        if settings_page is not None:
            self._settings_srv = settings_page.start_in_thread(
                running_cb=self._running_names, restart_cb=self._restart_tags)

        self._build_ui()
        self._size_to_contents()
        self._poll_status()
        self._poll_log_queue()

        self.protocol("WM_DELETE_WINDOW", self._on_close)

        if autostart:
            # Restarted by the updater: bring back what was running before.
            self.after(800, lambda: threading.Thread(
                target=self._autostart, args=(list(autostart),), daemon=True).start())
        if updater is not None:
            self.after(1200, self._check_updates)
        # Stream wizard on EVERY start (Thomas 2026-12-23) - not after an
        # "Update & restart" (that brings back what ran before) or --no-wizard
        if stream_wizard is not None and not autostart and "--no-wizard" not in sys.argv:
            self.after(600, self._open_wizard)

    def _size_to_contents(self):
        """Open tall enough to show every overlay row without manual resizing.
        Sizes to the requested height of all widgets (so all 19+ overlays fit),
        capped to the screen height so the window never opens off-screen. Grows
        automatically as new overlays are added to OVERLAYS."""
        self.update_idletasks()
        req_h = self.winfo_reqheight()
        req_w = max(780, self.winfo_reqwidth())
        screen_h = self.winfo_screenheight()
        h = min(req_h, screen_h - 80)
        self.geometry(f"{req_w}x{h}")

    # ----- UI construction -------------------------------------------------
    def _build_ui(self):
        self._setup_styles()

        # --- header ---
        header = tk.Frame(self, bg=COLOR_BG)
        header.pack(fill="x", padx=16, pady=(14, 6))

        # Buttons first: pack hands out the width in packing order, so the
        # labels on the left are cut off at a narrow window, not the buttons.
        btn_start_all = tk.Button(
            header, text="Start All", command=self._start_all,
            bg=COLOR_ACCENT, fg="white", activebackground=COLOR_ACCENT2,
            activeforeground="white", relief="flat", padx=14, pady=6,
            font=("Segoe UI", 9, "bold"), cursor="hand2",
        )
        btn_start_all.pack(side="right", padx=(6, 0))

        btn_stop_all = tk.Button(
            header, text="Stop All", command=self._stop_all,
            bg=COLOR_PANEL_ALT, fg=COLOR_TEXT, activebackground="#2a2a38",
            activeforeground=COLOR_TEXT, relief="flat", padx=14, pady=6,
            font=("Segoe UI", 9, "bold"), cursor="hand2",
        )
        btn_stop_all.pack(side="right")

        if stream_wizard is not None:
            tk.Button(
                header, text="🧭 Assistent", command=self._open_wizard,
                bg=COLOR_PANEL_ALT, fg=COLOR_TEXT, activebackground="#2a2a38",
                activeforeground=COLOR_TEXT, relief="flat", padx=14, pady=6,
                font=("Segoe UI", 9, "bold"), cursor="hand2",
            ).pack(side="right", padx=(0, 6))
        if settings_page is not None:
            btn_settings = tk.Button(
                header, text="⚙ Einstellungen", command=self._open_settings,
                bg=COLOR_PANEL_ALT, fg=COLOR_TEXT, activebackground="#2a2a38",
                activeforeground=COLOR_TEXT, relief="flat", padx=14, pady=6,
                font=("Segoe UI", 9, "bold"), cursor="hand2",
            )
            btn_settings.pack(side="right", padx=(0, 6))
            btn_menu = tk.Button(
                header, text="☰ Seiten", command=self._open_menu,
                bg=COLOR_PANEL_ALT, fg=COLOR_TEXT, activebackground="#2a2a38",
                activeforeground=COLOR_TEXT, relief="flat", padx=14, pady=6,
                font=("Segoe UI", 9, "bold"), cursor="hand2",
            )
            btn_menu.pack(side="right", padx=(0, 6))

        # HALVAR TV Overlay logo (img/launcher_logo.png, on the launcher's own
        # background colour); the plain text title if it is missing / unreadable
        self._logo = None
        try:
            self._logo = tk.PhotoImage(file=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                         "img", "launcher_logo.png"))
        except Exception:
            self._logo = None
        if self._logo is not None:
            title = tk.Label(header, image=self._logo, bg=COLOR_BG, bd=0)
        else:
            title = tk.Label(
                header,
                text="iRacing Overlays",
                bg=COLOR_BG, fg=COLOR_TEXT,
                font=("Segoe UI", 17, "bold"),
            )
        title.pack(side="left")

        self._version_lbl = tk.Label(
            header, text="", bg=COLOR_BG, fg=COLOR_MUTED,
            font=("Segoe UI", 8), cursor="hand2",
        )
        self._version_lbl.pack(side="left", padx=(12, 0), pady=(6, 0))
        self._version_lbl.bind("<Button-1>", lambda e: self._check_updates(manual=True))

        subtitle = tk.Label(
            header,
            text="Start, stop, and monitor all your OBS overlays",
            bg=COLOR_BG, fg=COLOR_MUTED,
            font=("Segoe UI", 9),
        )
        subtitle.pack(side="left", padx=(10, 0), pady=(6, 0))

        # --- update banner (hidden until a check finds something) ---
        self._banner = tk.Frame(self, bg="#1f2a1f", highlightthickness=1,
                                highlightbackground=COLOR_OK)
        # The buttons are packed FIRST: pack hands out space in packing order,
        # and the commit list (long subjects) used to take the whole width and
        # push "Update & restart" out of a normal-sized window (2026-10-21).
        self._banner_later = tk.Button(
            self._banner, text="Later", command=self._hide_banner,
            bg="#1f2a1f", fg=COLOR_MUTED, activebackground="#1f2a1f",
            activeforeground=COLOR_TEXT, relief="flat", cursor="hand2",
            font=("Segoe UI", 9), padx=10, pady=4,
        )
        self._banner_later.pack(side="right", anchor="n", padx=(4, 10), pady=8)
        self._banner_btn = tk.Button(
            self._banner, text="Update & restart", command=self._do_update,
            bg=COLOR_OK, fg="#0a0a0f", activebackground="#6be898",
            activeforeground="#0a0a0f", relief="flat", cursor="hand2",
            font=("Segoe UI", 9, "bold"), padx=14, pady=4,
        )
        self._banner_btn.pack(side="right", anchor="n", padx=(4, 0), pady=8)
        self._banner_text = tk.Label(
            self._banner, text="", bg="#1f2a1f", fg=COLOR_TEXT, justify="left",
            anchor="w", font=("Segoe UI", 9), wraplength=420,
        )
        self._banner_text.pack(side="left", fill="x", expand=True, padx=12, pady=8)
        # the text wraps in whatever room the buttons leave
        self._banner.bind("<Configure>", self._wrap_banner)
        self._banner_anchor = tk.Frame(self, bg=COLOR_BG, height=0)
        self._banner_anchor.pack(fill="x")

        # --- overlay rows ---
        rows_container = tk.Frame(self, bg=COLOR_BG)
        rows_container.pack(fill="x", padx=16, pady=(6, 10))

        self._row_widgets = {}
        for i, (tag, name, script, port, color) in enumerate(OVERLAYS):
            self._row_widgets[tag] = self._build_row(rows_container, tag, name, script, port, color, i)

        # --- log pane (collapsible) ---
        log_header = tk.Frame(self, bg=COLOR_BG)
        log_header.pack(fill="x", padx=16, pady=(4, 0))

        self._log_visible = tk.BooleanVar(value=True)
        self._log_toggle_btn = tk.Button(
            log_header,
            text="▼  Hide log",
            command=self._toggle_log,
            bg=COLOR_BG, fg=COLOR_MUTED,
            activebackground=COLOR_BG, activeforeground=COLOR_TEXT,
            relief="flat", cursor="hand2",
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        self._log_toggle_btn.pack(side="left")

        clear_btn = tk.Button(
            log_header, text="Clear", command=self._clear_log,
            bg=COLOR_BG, fg=COLOR_MUTED,
            activebackground=COLOR_BG, activeforeground=COLOR_TEXT,
            relief="flat", cursor="hand2",
            font=("Segoe UI", 9),
        )
        clear_btn.pack(side="right")

        # --- footer: link to the overview of every overlay (OVERLAYS.html,
        # generated by make_streamdeck_icons.py). Packed side=bottom BEFORE
        # the log so it stays at the very bottom when the log is shown. ---
        footer = tk.Frame(self, bg=COLOR_BG)
        footer.pack(side="bottom", fill="x", padx=16, pady=(0, 10))
        link = tk.Label(
            footer, text="📋  Overlay-Übersicht: Größen · OBS-Loader · Symbole · Optionen",
            bg=COLOR_BG, fg="#7cc4ff", cursor="hand2",
            font=("Segoe UI", 10, "underline"))
        link.pack(side="left")
        link.bind("<Button-1>", lambda _e: self._open_overview())

        self._log_frame = tk.Frame(self, bg=COLOR_PANEL)
        self._log_frame.pack(fill="both", expand=True, padx=16, pady=(2, 14))

        self._log_text = tk.Text(
            self._log_frame, bg=COLOR_PANEL, fg=COLOR_TEXT,
            insertbackground=COLOR_TEXT, relief="flat",
            font=("Consolas", 9), wrap="none", height=10,
        )
        self._log_text.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)
        self._log_text.configure(state="disabled")

        log_scroll = ttk.Scrollbar(self._log_frame, orient="vertical", command=self._log_text.yview)
        log_scroll.pack(side="right", fill="y", pady=8, padx=(0, 4))
        self._log_text.configure(yscrollcommand=log_scroll.set)

        # Color tags for log output
        for tag, _, _, _, color in OVERLAYS:
            self._log_text.tag_configure(f"tag_{tag}", foreground=color)
        self._log_text.tag_configure("muted", foreground=COLOR_MUTED)
        self._log_text.tag_configure("tag_update", foreground=COLOR_OK)

    def _build_row(self, parent, tag, name, script, port, color, index):
        row = tk.Frame(parent, bg=COLOR_PANEL if index % 2 == 0 else COLOR_PANEL_ALT)
        row.pack(fill="x", pady=1)

        status = tk.Canvas(row, width=14, height=14, bg=row["bg"], highlightthickness=0)
        status.create_oval(2, 2, 12, 12, fill=COLOR_IDLE, outline="")
        status.pack(side="left", padx=(14, 10), pady=10)

        info = tk.Frame(row, bg=row["bg"])
        info.pack(side="left", fill="x", expand=True)

        name_lbl = tk.Label(
            info, text=name, bg=row["bg"], fg=COLOR_TEXT,
            font=("Segoe UI", 10, "bold"), anchor="w",
        )
        name_lbl.pack(anchor="w")

        meta_lbl = tk.Label(
            info,
            text=f"{script}   ·   http://localhost:{port}",
            bg=row["bg"], fg=COLOR_MUTED,
            font=("Segoe UI", 8), anchor="w",
        )
        meta_lbl.pack(anchor="w")

        btn_open = tk.Button(
            row, text="Open",
            command=lambda p=port: webbrowser.open(f"http://localhost:{p}"),
            bg=row["bg"], fg=COLOR_MUTED,
            activebackground=row["bg"], activeforeground=COLOR_TEXT,
            relief="flat", cursor="hand2", font=("Segoe UI", 9),
            padx=8, pady=4,
        )
        btn_open.pack(side="right", padx=(4, 14))

        btn_stop = tk.Button(
            row, text="Stop",
            command=lambda t=tag: self._stop_one(t),
            bg=COLOR_PANEL_ALT if index % 2 == 0 else COLOR_PANEL,
            fg=COLOR_TEXT, activebackground="#2a2a38",
            activeforeground=COLOR_TEXT, relief="flat",
            cursor="hand2", font=("Segoe UI", 9, "bold"),
            padx=12, pady=4, state="disabled",
        )
        btn_stop.pack(side="right", padx=(4, 0))

        btn_start = tk.Button(
            row, text="Start",
            command=lambda t=tag: self._start_one(t),
            bg=color, fg="white",
            activebackground=color, activeforeground="white",
            relief="flat", cursor="hand2", font=("Segoe UI", 9, "bold"),
            padx=12, pady=4,
        )
        btn_start.pack(side="right", padx=(4, 0))

        return {
            "row": row,
            "status_canvas": status,
            "btn_start": btn_start,
            "btn_stop": btn_stop,
            "btn_open": btn_open,
        }

    def _setup_styles(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Vertical.TScrollbar",
                        background=COLOR_PANEL_ALT,
                        troughcolor=COLOR_PANEL,
                        bordercolor=COLOR_PANEL,
                        arrowcolor=COLOR_MUTED)

    # ----- actions ---------------------------------------------------------
    def _start_one(self, tag, _seen=None):
        """Start one overlay — plus anything paired with it in
        START_TOGETHER that isn't already running."""
        seen = _seen if _seen is not None else set()
        if tag in seen:
            return
        seen.add(tag)
        self.controllers[tag].start()
        self._update_row_state(tag)
        for partner in START_TOGETHER.get(tag, ()):
            ctl = self.controllers.get(partner)
            if ctl is None or ctl.is_running or partner in seen:
                continue
            self.log_queue.put(
                (tag, f"also starting '{partner}' — the two belong together")
            )
            # Same stagger as Start All, so they don't race for iRacing.
            time.sleep(0.15)
            self._start_one(partner, seen)

    def _stop_one(self, tag):
        threading.Thread(target=self.controllers[tag].stop, daemon=True).start()

    def _start_all(self):
        for tag in self.controllers:
            self.controllers[tag].start()
            # small stagger so scripts don't race to grab the iRacing handle
            time.sleep(0.15)
        for tag in self.controllers:
            self._update_row_state(tag)

    def _stop_all(self):
        for tag in self.controllers:
            threading.Thread(target=self.controllers[tag].stop, daemon=True).start()

    def _open_overview(self):
        page = HERE / "OVERLAYS.html"
        if page.is_file():
            webbrowser.open(page.as_uri())
        else:
            self._append_log("launcher", "OVERLAYS.html not found - update the "
                             "launcher (or run make_streamdeck_icons.py --table)")

    def _open_settings(self, page=""):
        bg = self._settings_srv
        if bg is None or bg.srv is None:
            self._append_log("launcher", "settings page not running"
                             + (f" ({bg.error})" if bg is not None and bg.error else ""))
            return
        webbrowser.open(settings_page.url(page=page))

    # ----- stream wizard ---------------------------------------------------
    def _wizard_colors(self):
        return {"bg": COLOR_BG, "panel": COLOR_PANEL_ALT, "text": COLOR_TEXT, "muted": COLOR_MUTED,
                "accent": COLOR_ACCENT, "accent2": COLOR_ACCENT2, "ok": COLOR_OK,
                "warn": COLOR_WARN, "bad": COLOR_BAD}

    def _open_wizard(self):
        if getattr(self, "_wizard", None) is not None:
            try:
                if self._wizard.win.winfo_exists():
                    self._wizard.win.lift()
                    return
            except Exception:
                pass
        self._wizard = stream_wizard.WizardDialog(self, self._wizard_colors(), self._wizard_done)

    def _wizard_done(self, ans, changes, ctx):
        """Files first (overlays read the league at start-up), then restart
        the running overlays that use a changed file, start the rest, and let
        the dashboard set OBS / the KI-Show (/stream/apply)."""
        try:
            changed = stream_wizard.apply(changes, ans)
        except Exception as e:
            messagebox.showerror("Stream-Assistent", f"Konnte die Einstellungen nicht speichern:\n{e}")
            return
        for c in changes:
            self._append_log("launcher", "Assistent: " + c["label"])
        all_tags = [o[0] for o in OVERLAYS]
        want = stream_wizard.start_tags(ans["mode"], all_tags, ans.get("icas")) if ans.get("start") else []
        restart = [t for t in changed if self.controllers[t].is_running]

        def work():
            for t in restart:
                self.log_queue.put((t, "restarting (stream wizard)"))
                self.controllers[t].stop()
                time.sleep(0.3)
                self.controllers[t].start()
            for t in want:
                if not self.controllers[t].is_running:
                    self.controllers[t].start()
                    time.sleep(0.15)
            if ans["mode"] in stream_wizard.STREAM_MODES and self.controllers["dashboard"].is_running:
                self.log_queue.put(("launcher", "Assistent: Dashboard stellt OBS / KI-Show um …"))
                res = stream_wizard.stream_apply(ans["mode"], ans, ctx)
                if res is not None:
                    self.after(0, lambda: stream_wizard.show_result(self, self._wizard_colors(), res))
        threading.Thread(target=work, daemon=True).start()

    def _open_menu(self):
        """☰ Seiten: every operator / config page as one menu (5090/menu)."""
        self._open_settings("menu")

    def _close_settings(self):
        if self._settings_srv is not None:
            try:
                self._settings_srv.close()       # free port 5090 for the next launcher
            except Exception:
                pass

    def _running_names(self):
        """For the settings page: {tag: name} of the overlays running now."""
        return {o[0]: o[1] for o in OVERLAYS if self.controllers[o[0]].is_running}

    def _restart_tags(self, tags):
        """Settings page: restart these overlays (only the running ones)."""
        todo = [t for t in tags if t in self.controllers and self.controllers[t].is_running]

        def work():
            for t in todo:
                self.log_queue.put((t, "restarting (new settings)"))
                self.controllers[t].stop()
                self.controllers[t].start()
                time.sleep(0.15)
        threading.Thread(target=work, daemon=True).start()
        return todo

    def _toggle_log(self):
        if self._log_visible.get():
            self._log_frame.pack_forget()
            self._log_toggle_btn.configure(text="▶  Show log")
            self._log_visible.set(False)
        else:
            self._log_frame.pack(fill="both", expand=True, padx=16, pady=(2, 14))
            self._log_toggle_btn.configure(text="▼  Hide log")
            self._log_visible.set(True)

    def _clear_log(self):
        self._log_text.configure(state="normal")
        self._log_text.delete("1.0", "end")
        self._log_text.configure(state="disabled")

    # ----- status/log polling ---------------------------------------------
    def _update_row_state(self, tag):
        c = self.controllers[tag]
        widgets = self._row_widgets[tag]
        canvas = widgets["status_canvas"]
        canvas.delete("all")

        if c.is_running:
            color = COLOR_OK
            widgets["btn_start"].configure(state="disabled")
            widgets["btn_stop"].configure(state="normal")
        else:
            rc = c.exit_code
            if rc is None or rc == 0:
                color = COLOR_IDLE
            else:
                color = COLOR_BAD
            widgets["btn_start"].configure(state="normal")
            widgets["btn_stop"].configure(state="disabled")

        canvas.create_oval(2, 2, 12, 12, fill=color, outline="")

    def _poll_status(self):
        for tag in self.controllers:
            self._update_row_state(tag)
        self.after(500, self._poll_status)

    def _poll_log_queue(self):
        try:
            for _ in range(200):  # cap per tick
                tag, line = self.log_queue.get_nowait()
                self._append_log(tag, line)
        except queue.Empty:
            pass
        self.after(100, self._poll_log_queue)

    def _append_log(self, tag, line):
        self._log_text.configure(state="normal")
        ts = time.strftime("%H:%M:%S")
        self._log_text.insert("end", f"{ts} ", ("muted",))
        self._log_text.insert("end", f"[{tag:>9}] ", (f"tag_{tag}",))
        self._log_text.insert("end", line + "\n")
        # keep last ~1000 lines
        lines = int(self._log_text.index("end-1c").split(".")[0])
        if lines > 1000:
            self._log_text.delete("1.0", f"{lines-1000}.0")
        self._log_text.see("end")
        self._log_text.configure(state="disabled")

    # ----- updates ---------------------------------------------------------
    def _check_updates(self, manual=False):
        if self._updating:
            return
        self._version_lbl.configure(text="checking for updates…")

        def work():
            info = updater.check(HERE)
            self.after(0, lambda: self._show_update_info(info, manual))
        threading.Thread(target=work, daemon=True).start()

    def _show_update_info(self, info, manual):
        self._update_info = info
        local = (info.get("local") or "")[:7] or "unknown"
        kind = info.get("kind")
        if info.get("update_available"):
            ver = "version %s · update available" % local
        elif info.get("behind") == 0:
            ver = "version %s · up to date" % local
        else:
            ver = "version %s" % local
        if info.get("error"):
            ver += " · " + info["error"]
            if manual:
                self._append_log("update", "check failed: " + info["error"])
        self._version_lbl.configure(text=ver + "  ↻")

        if kind == "git":
            # Developer clone (Unraid share): report only, git does updates.
            if info.get("behind"):
                self._append_log("update", "%d new commit(s) on GitHub — this is a "
                                 "git checkout, update it with git pull"
                                 % info["behind"])
            return
        if not info.get("update_available"):
            self._hide_banner()
            if manual and not info.get("error"):
                self._append_log("update", "already up to date (%s)" % local)
            return

        n = info.get("behind")
        if info.get("local") is None:
            head = "Update available — installed version unknown (old ZIP download)."
        else:
            head = "Update available: %s new change%s." % (n if n is not None else "some",
                                                           "" if n == 1 else "s")
        msgs = info.get("commits") or []
        lines = ["  • " + (m if len(m) <= BANNER_LINE_MAX else m[:BANNER_LINE_MAX - 1].rstrip() + "…")
                 for m in msgs[:6]]
        if len(msgs) > 6:
            lines.append("  … and %d more" % (len(msgs) - 6))
        self._banner_text.configure(text="\n".join([head] + lines))
        self._banner_btn.configure(state="normal")
        self._banner.pack(fill="x", padx=16, pady=(4, 2), after=self._banner_anchor)
        self._append_log("update", head)

    def _wrap_banner(self, event=None):
        """Wrap the commit list to the room left of the buttons."""
        room = (self._banner.winfo_width() - self._banner_btn.winfo_reqwidth()
                - self._banner_later.winfo_reqwidth() - 60)
        self._banner_text.configure(wraplength=max(200, room))

    def _hide_banner(self):
        self._banner.pack_forget()

    def _do_update(self):
        info = self._update_info or {}
        if self._updating or not info.get("can_update"):
            return
        running = [t for t, c in self.controllers.items() if c.is_running]
        msg = "Download the new version and restart the launcher?"
        if running:
            msg += ("\n\n%d running overlay(s) will be stopped and started again "
                    "afterwards (OBS sources reconnect by themselves)." % len(running))
        if not messagebox.askyesno("Update", msg, parent=self):
            return
        self._updating = True
        self._banner_btn.configure(state="disabled", text="Updating…")
        self._banner_later.configure(state="disabled")
        log = lambda m: self.log_queue.put(("update", m))

        def work():
            for t in running:
                log("stopping %s" % t)
                self.controllers[t].stop()
            try:
                res = updater.apply_update(HERE, sha=info.get("remote"), log=log)
            except Exception as e:
                self.after(0, lambda: self._update_failed(str(e), running))
                return
            if not res.get("pip_ok"):
                log("WARNING: pip install reported an error — see above")
            self.after(0, lambda: self._restart(running))
        threading.Thread(target=work, daemon=True).start()

    def _update_failed(self, err, running):
        self._updating = False
        self._append_log("update", "UPDATE FAILED: " + err)
        self._banner_btn.configure(state="normal", text="Update & restart")
        self._banner_later.configure(state="normal")
        messagebox.showerror("Update failed", err + "\n\nThe launcher keeps "
                             "running the current version; overlays that were "
                             "running are started again.", parent=self)
        threading.Thread(target=self._autostart, args=(running,), daemon=True).start()

    def _restart(self, running):
        self._append_log("update", "restarting the launcher…")
        args = [sys.executable, str(HERE / "launch_gui.py")]
        if running:
            args += ["--autostart", ",".join(running)]
        kw = dict(cwd=str(HERE))
        if os.name == "nt":
            kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        self._close_settings()
        try:
            subprocess.Popen(args, **kw)
        except Exception as e:
            self._update_failed("could not restart the launcher: %s — close it and "
                                "start it again by hand" % e, running)
            return
        self.after(300, self.destroy)

    def _autostart(self, tags):
        """Start overlays once their ports are free (the old processes may
        need a moment to release them after an update restart)."""
        for t in tags:
            c = self.controllers.get(t)
            if c is None or c.is_running:
                continue
            deadline = time.time() + 15
            while c.port and _port_in_use(c.port) and time.time() < deadline:
                time.sleep(0.5)
            c.start()
            time.sleep(0.15)

    # ----- shutdown --------------------------------------------------------
    def _on_close(self):
        self._close_settings()
        running = [c for c in self.controllers.values() if c.is_running]
        if running:
            self._append_log("launcher", f"stopping {len(running)} overlay(s)…")
            threads = [threading.Thread(target=c.stop, daemon=True) for c in running]
            for t in threads:
                t.start()
            # Wait until every stop is DONE (grace + kill): destroying after a
            # fixed 1.5 s ended the stop threads before their kill, and a slow
            # iCAS (uvicorn) lived on with nobody owning it.
            deadline = time.time() + 10

            def wait():
                if any(t.is_alive() for t in threads) and time.time() < deadline:
                    self.after(200, wait)
                else:
                    self.destroy()
            wait()
        else:
            self.destroy()


if __name__ == "__main__":
    _auto = ()
    if "--autostart" in sys.argv:
        i = sys.argv.index("--autostart")
        if i + 1 < len(sys.argv):
            _auto = tuple(t for t in sys.argv[i + 1].split(",") if t)
    app = LauncherApp(autostart=_auto)
    app.mainloop()
