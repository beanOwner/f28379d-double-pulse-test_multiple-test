"""Tkinter interface for configuring, building, and running the DPT firmware.

The GUI validates all six test parameters before a run, checks the combined
timing (pulse lengths, counter limits, peak current) against the firmware's
rules, and writes accepted values into the firmware configuration header. CCS operations run in worker
threads; a thread-safe queue carries their status and output back to Tkinter.
"""

from __future__ import annotations

import importlib.util


def _check_python_modules() -> None:
    """Check that the Python standard-library modules used by this script exist.

    These are not third-party packages and should not be installed with pip.
    In particular, Tkinter must be included with the Python installation; if it
    is missing, the user needs a Python distribution installed with Tcl/Tk.
    """
    required_modules = (
        "dataclasses",
        "math",
        "os",
        "queue",
        "subprocess",
        "tempfile",
        "threading",
        "tkinter",
        "struct",
        "typing",
        "xml",
    )
    missing_modules = [
        module
        for module in required_modules
        if importlib.util.find_spec(module) is None
    ]
    if missing_modules:
        missing_list = ", ".join(missing_modules)
        raise SystemExit(
            "This Python installation is missing required standard-library "
            f"modules: {missing_list}. Install a complete Python distribution."
            " On Windows, make sure Tcl/Tk support is selected so Tkinter is "
            "available. These modules cannot be reliably installed with pip."
        )


_check_python_modules()

import math
import os
import queue
import struct
import subprocess
import tempfile
import threading
import tkinter as tk
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from tkinter import filedialog, messagebox, ttk
from typing import cast


SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SESSION_SCRIPT_NAME = "DPT_CCS_Session.mjs"

# Must match DPT_main.c (EPWM_COUNTS_PER_US, TBPRD_MAX). EPWM_COUNTS_PER_US is
# TBCLK in MHz: the firmware assumes EPWMCLK = 50 MHz with CLKDIV = HSPCLKDIV = 1,
# so 1 count = 20 ns. TBPRD is a 16-bit register.
EPWM_COUNTS_PER_US = 50.0
TBPRD_MAX = 65535

# Parameter order used everywhere: the tuple layout passed between methods.
#   0 voltage (V), 1 delta current (A), 2 inductance (uH),
#   3 second pulse ON-time t3 (us), 4 pulse gap t2 (us), 5 max peak current (A)
Parameters = tuple[float, float, float, float, float, float]


def _f32(value: float) -> float:
    """Round a value to C float32_t, the precision the firmware calculates in.

    Without this, values that land on x.5 counts (for example t3 = 5.1 us)
    can round one count differently in Python (float64) and in the firmware.
    """
    return struct.unpack("f", struct.pack("f", value))[0]


@dataclass(frozen=True)
class DerivedTiming:
    """Timing and register values the firmware will produce for a parameter set."""

    t1_us: float
    t4_us: float
    idle_us: float
    peak_current: float
    cmpa: int
    cmpb: int
    tbprd: int


def compute_timing(parameters: Parameters) -> DerivedTiming:
    """Reproduce the firmware calculation and enforce every cross-parameter rule.

    Mirrors computeDPTTiming() in DPT_main.c: t1 = L * dI / V, each segment
    converted to counts; the limits are checked on the unrounded counts (as the
    firmware does), then each segment is rounded on its own and summed into
    CMPA, CMPB and TBPRD. Raises
    ValueError with a readable reason when the firmware would reject the
    values or when the expected peak current exceeds the configured limit.
    """
    voltage, delta_current, inductance, t_on, t_off, peak_limit = parameters

    if t_off <= t_on:
        raise ValueError(
            f"Pulse gap t2 ({t_off:g} us) must be longer than the second pulse "
            f"ON-time t3 ({t_on:g} us); otherwise the inductor current cannot "
            "reach zero before the next counter period (idle = t2 - t3)."
        )

    # Same operations, in the same order and float32 precision, as the firmware.
    voltage_f, current_f, inductance_f = (
        _f32(voltage), _f32(delta_current), _f32(inductance)
    )
    t_on_f, t_off_f = _f32(t_on), _f32(t_off)
    t1_us = _f32(_f32(inductance_f * current_f) / voltage_f)
    cmpa_f = _f32(t1_us * EPWM_COUNTS_PER_US)
    off_f = _f32(t_off_f * EPWM_COUNTS_PER_US)
    half_on_f = _f32(_f32(t_on_f * EPWM_COUNTS_PER_US) / 2.0)
    tbprd_f = _f32(_f32(cmpa_f + off_f) + half_on_f)

    # Same checks, on the same unrounded values, as the firmware.
    if cmpa_f < 1.0:
        raise ValueError(
            f"First pulse t1 = L*dI/V = {t1_us * 1000:.3g} ns is shorter than one "
            f"EPWM count ({1000 / EPWM_COUNTS_PER_US:g} ns). Increase the "
            "current or inductance, or lower the voltage."
        )
    if half_on_f < 1.0:
        raise ValueError("Second pulse ON-time is shorter than two EPWM counts.")

    # Round each segment, then add (same as the firmware).
    cmpa = int(_f32(cmpa_f + 0.5))
    cmpb = cmpa + int(_f32(off_f + 0.5))
    tbprd = cmpb + int(_f32(half_on_f + 0.5))

    # The firmware checks tbprd_f; the rounded sum is also checked here because
    # it could exceed 16 bits and wrap in the firmware's uint16_t.
    if tbprd_f > TBPRD_MAX or tbprd > TBPRD_MAX:
        raise ValueError(
            f"Total up-count time t1 + t2 + t3/2 = "
            f"{tbprd / EPWM_COUNTS_PER_US:.1f} us gives TBPRD = {tbprd}, above "
            f"the 16-bit limit {TBPRD_MAX}. Reduce current, inductance or times."
        )

    # Current keeps rising during the second pulse; droop during t2 is ignored,
    # so this is the worst-case (highest) estimate.
    peak_current = delta_current + voltage * t_on / inductance
    if peak_current > peak_limit:
        raise ValueError(
            f"Expected peak current {peak_current:.1f} A (dI + V*t3/L) exceeds "
            f"the max peak current limit of {peak_limit:g} A. Shorten t3, "
            "increase L, or lower the voltage or current."
        )

    return DerivedTiming(
        t1_us=t1_us,
        t4_us=inductance * peak_current / voltage,
        idle_us=t_off - t_on,
        peak_current=peak_current,
        cmpa=cmpa,
        cmpb=cmpb,
        tbprd=tbprd,
    )


def _default_ccs_path() -> str:
    """Return the newest C:\\ti\\ccs* installation, or a sensible fallback."""
    ti_dir = r"C:\ti"
    if os.path.isdir(ti_dir):
        candidates = sorted(
            (
                os.path.join(ti_dir, name)
                for name in os.listdir(ti_dir)
                if name.lower().startswith("ccs")
                and os.path.isdir(os.path.join(ti_dir, name))
            ),
            reverse=True,
        )
        if candidates:
            return candidates[0]
    return r"C:\ti\ccs2050"


def _default_project_path() -> str:
    """Prefer a Double_Pulse_Test folder next to this script."""
    for candidate in (
        os.path.join(SCRIPT_DIR, "Double_Pulse_Test"),
        SCRIPT_DIR,
    ):
        if os.path.isfile(os.path.join(candidate, "DPT_main.c")):
            return candidate
    return os.path.join(SCRIPT_DIR, "Double_Pulse_Test")


def _find_session_script(project_dir: str) -> str:
    """Look for the CCS session script in the usual places.

    Search order: next to this Python file, inside the project folder,
    the project's parent folder, and the current working directory.
    Returns the first match, or the path next to this file if none exists.
    """
    for folder in (
        SCRIPT_DIR,
        project_dir,
        os.path.dirname(project_dir),
        os.getcwd(),
    ):
        if folder:
            candidate = os.path.join(folder, SESSION_SCRIPT_NAME)
            if os.path.isfile(candidate):
                return candidate
    return os.path.join(SCRIPT_DIR, SESSION_SCRIPT_NAME)


# Plot sizes are in "100 % display" pixels and multiplied by the UI scale.
PLOT_HEIGHT = 240          # initial height; resized to keep the aspect ratio
PLOT_ASPECT = 3.2          # width : height of the plot
PLOT_HEIGHT_RANGE = (200, 280)
PLOT_MIN_SEGMENT = 40.0  # px; shorter segments are widened so labels fit


def _enable_windows_dpi_awareness() -> None:
    """Ask Windows to render this app at the real screen resolution.

    Without this, Windows draws Tk at 100 % and stretches the bitmap on
    125 %/150 % displays, which makes text and the plot blurry and blocky.
    """
    if os.name != "nt":
        return
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # per-system DPI aware
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass
PLOT_COLORS = {
    "counter": "#888780",
    "gsa": "#1D9E75",
    "gs2": "#7F77DD",
    "il": "#D85A30",
    "grid": "#D3D1C7",
    "label": "#444441",
    "error": "#A32D2D",
}


def _segment_widths(
    durations: list[float], available: float, minimum: float
) -> tuple[list[float], bool]:
    """Split the plot width in proportion to durations, with a minimum width.

    Returns the widths and whether the drawing is exactly to scale. Segments
    that would be narrower than the minimum are fixed at it and the remaining
    width is shared by the others in proportion; repeated until stable.
    """
    fixed: set[int] = set()
    while True:
        free_width = available - minimum * len(fixed)
        free_time = sum(d for i, d in enumerate(durations) if i not in fixed)
        widths = [
            minimum if i in fixed else free_width * d / free_time
            for i, d in enumerate(durations)
        ]
        too_small = {
            i for i, w in enumerate(widths) if i not in fixed and w < minimum
        }
        if not too_small or len(fixed | too_small) == len(durations):
            return widths, not fixed
        fixed |= too_small


CCS_INSTALLATION_PATH = _default_ccs_path()
PROJECT_PATH = _default_project_path()
CCXML_PATH = os.path.join(PROJECT_PATH, "targetConfigs", "TMS320F28379D.ccxml")
SESSION_SCRIPT_PATH = _find_session_script(PROJECT_PATH)


@dataclass(frozen=True)
class TestPaths:
    """Resolved filesystem paths needed to build and control a DPT session."""

    ccs_root: str
    project_dir: str
    ccxml_path: str
    build_dir: str
    program_path: str
    config_header: str
    gmake_path: str
    node_path: str
    launcher_path: str
    session_script: str


def _stop_owned_session(process: subprocess.Popen[str]) -> None:
    """Signal the GUI-owned CCS script to reset and close, then wait for exit.

    Sending a newline releases the script's wait-for-input stop condition.
    A timeout is reported rather than allowing the GUI to claim the session
    closed when its CCS process is still active.
    """
    if process.poll() is None and process.stdin is not None:
        try:
            process.stdin.write("\n")
            process.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass
        finally:
            try:
                process.stdin.close()
            except (OSError, ValueError):
                pass

    try:
        process.wait(timeout=30)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(
            "The GUI-owned CCS debug session did not close within 30 seconds."
        ) from error


class DoublePulseTestGUI:
    """Own the Tkinter widgets and coordinate the firmware/test lifecycle."""

    def __init__(self) -> None:
        """Create GUI state, build the window, and schedule queue processing."""
        _enable_windows_dpi_awareness()
        self.root = tk.Tk()
        # 1.0 at 100 % Windows scaling, 1.5 at 150 %, etc.
        self.ui_scale = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
        self.root.title("Double Pulse Test")
        self.root.minsize(int(720 * self.ui_scale), int(420 * self.ui_scale))
        # Open at a height that fits the screen (leaving room for the taskbar).
        width = min(int(900 * self.ui_scale), self.root.winfo_screenwidth() - 40)
        height = min(
            int(860 * self.ui_scale), self.root.winfo_screenheight() - 100
        )
        self.root.geometry(f"{width}x{height}")
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.session_process: subprocess.Popen[str] | None = None
        self.busy = False

        self.voltage_var = tk.StringVar(value="200")
        self.current_var = tk.StringVar(value="1")
        self.inductance_var = tk.StringVar(value="60")
        self.on_time_var = tk.StringVar(value="1")
        self.off_time_var = tk.StringVar(value="4")
        self.peak_limit_var = tk.StringVar(value="50")
        self.timing_var = tk.StringVar(value="")
        self.ccs_path_var = tk.StringVar(value=CCS_INSTALLATION_PATH)
        self.project_path_var = tk.StringVar(value=PROJECT_PATH)
        self.ccxml_path_var = tk.StringVar(value=CCXML_PATH)
        self.session_script_var = tk.StringVar(value=SESSION_SCRIPT_PATH)
        self.status_var = tk.StringVar(value="Ready")

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self.root.after(100, self._process_events)

    def _build_ui(self) -> None:
        """Create parameter inputs, CCS path controls, test buttons, and log."""
        # Bottom bar (buttons, status, log) is packed first so it always stays
        # visible; the settings above it scroll when the window is too short.
        bottom = ttk.Frame(self.root, padding=(18, 8, 18, 12))
        bottom.pack(side=tk.BOTTOM, fill=tk.X)
        ttk.Separator(self.root, orient=tk.HORIZONTAL).pack(
            side=tk.BOTTOM, fill=tk.X
        )

        scroll_area = ttk.Frame(self.root)
        scroll_area.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        canvas = tk.Canvas(scroll_area, highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(
            scroll_area, orient=tk.VERTICAL, command=canvas.yview
        )
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        content = ttk.Frame(canvas, padding=18)
        content_window = canvas.create_window((0, 0), window=content, anchor="nw")
        content.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(content_window, width=event.width),
        )
        self._enable_mouse_wheel(canvas)
        content.columnconfigure(1, weight=1)

        ttk.Label(
            content, text="Double Pulse Test", font=("Segoe UI", 18, "bold")
        ).grid(row=0, column=0, columnspan=3, sticky=tk.W)
        ttk.Label(
            content,
            text="Configure firmware values, build, connect, and run the DPT.",
        ).grid(row=1, column=0, columnspan=3, sticky=tk.W, pady=(2, 14))

        parameters = ttk.LabelFrame(content, text="Test parameters", padding=12)
        parameters.grid(row=2, column=0, columnspan=3, sticky="ew")
        parameters.columnconfigure(1, weight=1)

        rows = (
            ("Voltage (V)", self.voltage_var, 100, 800, "100 to 800 V"),
            ("Change in current (A)", self.current_var, 1, 100, "1 to 100 A"),
            ("Inductance (uH)", self.inductance_var, 1, 100, "1 to 100 uH"),
            (
                "Second pulse ON-time t3 (us)",
                self.on_time_var,
                1,
                10,
                "1 to 10 us",
            ),
            (
                "Pulse gap t2 (us)",
                self.off_time_var,
                1,
                50,
                "1 to 50 us, must exceed ON-time",
            ),
            (
                "Max peak current (A)",
                self.peak_limit_var,
                1,
                500,
                "DUT / probe rating",
            ),
        )
        # Use the values configured for the Spinboxes as the sole validation
        # limits, so displayed controls and test checks cannot drift apart.
        self.parameter_limits: tuple[tuple[str, float, float], ...] = tuple(
            (
                label.rsplit(" (", maxsplit=1)[0],
                float(minimum),
                float(maximum),
            )
            for label, _, minimum, maximum, _ in rows
        )
        for row, (label, variable, minimum, maximum, hint) in enumerate(rows):
            ttk.Label(parameters, text=label).grid(
                row=row, column=0, sticky=tk.W, padx=(0, 12), pady=5
            )
            if variable is None:
                ttk.Label(parameters, text=hint).grid(
                    row=row, column=1, sticky=tk.W, pady=5
                )
            else:
                # Spinbox arrows use these bounds; typed text is checked again
                # by _read_parameters because Tk permits out-of-range typing.
                ttk.Spinbox(
                    parameters,
                    textvariable=variable,
                    from_=minimum,
                    to=maximum,
                    increment=0.1 if row in (2, 3, 4) else 1,
                    width=16,
                ).grid(row=row, column=1, sticky=tk.W, pady=5)
                ttk.Label(parameters, text=hint).grid(
                    row=row, column=2, sticky=tk.W, padx=(12, 0), pady=5
                )
                variable.trace_add("write", self._update_timing_preview)

        # Live waveform: sits between the inputs and the calculated values.
        self.plot_canvas = tk.Canvas(
            parameters,
            height=int(PLOT_HEIGHT * self.ui_scale),
            background="white",
            highlightthickness=1,
            highlightbackground="#C8C8C8",
        )
        self.plot_canvas.grid(
            row=len(rows), column=0, columnspan=3, sticky="ew", pady=(10, 0)
        )
        self.plot_canvas.bind("<Configure>", self._on_plot_resize)

        ttk.Label(
            parameters,
            textvariable=self.timing_var,
            font=("Consolas", 9),
            justify=tk.LEFT,
            wraplength=int(660 * self.ui_scale),
        ).grid(
            row=len(rows) + 1, column=0, columnspan=3, sticky=tk.W, pady=(8, 0)
        )
        self._update_timing_preview()

        ttk.Label(
            content,
            text=(
                "Start writes the values into the project config header, builds "
                "Double_Pulse_Test.out, then loads and runs it on the selected "
                "target. Verify your bench and power-stage limits before running."
            ),
            wraplength=int(680 * self.ui_scale),
        ).grid(row=3, column=0, columnspan=3, sticky=tk.W, pady=(9, 14))

        paths = ttk.LabelFrame(content, text="CCS and target", padding=12)
        paths.grid(row=4, column=0, columnspan=3, sticky="ew")
        paths.columnconfigure(1, weight=1)

        ttk.Label(paths, text="CCS installation").grid(
            row=0, column=0, sticky=tk.W, padx=(0, 12), pady=5
        )
        ttk.Entry(paths, textvariable=self.ccs_path_var).grid(
            row=0, column=1, sticky="ew", pady=5
        )
        ttk.Button(paths, text="Browse...", command=self._browse_ccs).grid(
            row=0, column=2, padx=(8, 0), pady=5
        )

        ttk.Label(paths, text="DPT project directory").grid(
            row=1, column=0, sticky=tk.W, padx=(0, 12), pady=5
        )
        ttk.Entry(paths, textvariable=self.project_path_var).grid(
            row=1, column=1, sticky="ew", pady=5
        )
        ttk.Button(paths, text="Browse...", command=self._browse_project).grid(
            row=1, column=2, padx=(8, 0), pady=5
        )

        ttk.Label(paths, text="Target configuration (.ccxml)").grid(
            row=2, column=0, sticky=tk.W, padx=(0, 12), pady=5
        )
        ttk.Entry(paths, textvariable=self.ccxml_path_var).grid(
            row=2, column=1, sticky="ew", pady=5
        )
        ttk.Button(paths, text="Browse...", command=self._browse_ccxml).grid(
            row=2, column=2, padx=(8, 0), pady=5
        )

        ttk.Label(paths, text="CCS session script (.mjs)").grid(
            row=3, column=0, sticky=tk.W, padx=(0, 12), pady=5
        )
        ttk.Entry(paths, textvariable=self.session_script_var).grid(
            row=3, column=1, sticky="ew", pady=5
        )
        ttk.Button(
            paths, text="Browse...", command=self._browse_session_script
        ).grid(row=3, column=2, padx=(8, 0), pady=5)

        ttk.Label(
            paths,
            text=r"Build output: CPU1_RAM\Double_Pulse_Test.out",
        ).grid(row=4, column=0, columnspan=3, sticky=tk.W, pady=(5, 0))

        bottom.columnconfigure(0, weight=1)
        controls = ttk.Frame(bottom)
        controls.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        self.start_button = ttk.Button(
            controls, text="Start Test", command=self._start_test
        )
        self.start_button.pack(side=tk.LEFT)
        self.stop_button = ttk.Button(
            controls,
            text="Stop Test",
            command=self._stop_test,
            state=tk.DISABLED,
        )
        self.stop_button.pack(side=tk.LEFT, padx=8)
        self.restart_button = ttk.Button(
            controls, text="Restart Test", command=self._restart_test
        )
        self.restart_button.pack(side=tk.LEFT)
        self.validate_button = ttk.Button(
            controls,
            text="Validate Connection",
            command=self._validate_connection,
        )
        self.validate_button.pack(side=tk.RIGHT)

        ttk.Label(bottom, textvariable=self.status_var).grid(
            row=1, column=0, columnspan=2, sticky=tk.W, pady=(0, 6)
        )
        self.log = tk.Text(bottom, height=6, wrap=tk.WORD, state=tk.DISABLED)
        log_scrollbar = ttk.Scrollbar(
            bottom, orient=tk.VERTICAL, command=self.log.yview
        )
        self.log.configure(yscrollcommand=log_scrollbar.set)
        self.log.grid(row=2, column=0, sticky="ew")
        log_scrollbar.grid(row=2, column=1, sticky="ns")

    def _enable_mouse_wheel(self, canvas: tk.Canvas) -> None:
        """Scroll the settings canvas with the mouse wheel while the pointer is over it.

        The wheel is bound globally only while the pointer is inside the
        canvas, so the log box keeps its own wheel scrolling.
        """

        def on_wheel(event: tk.Event) -> None:
            if event.num == 4:
                step = -1
            elif event.num == 5:
                step = 1
            else:
                step = -1 if event.delta > 0 else 1
            # Only scroll when the content is taller than the visible area.
            if canvas.yview() != (0.0, 1.0):
                canvas.yview_scroll(step * 3, "units")

        def bind_wheel(_event: tk.Event) -> None:
            canvas.bind_all("<MouseWheel>", on_wheel)
            canvas.bind_all("<Button-4>", on_wheel)
            canvas.bind_all("<Button-5>", on_wheel)

        def unbind_wheel(_event: tk.Event) -> None:
            canvas.unbind_all("<MouseWheel>")
            canvas.unbind_all("<Button-4>")
            canvas.unbind_all("<Button-5>")

        canvas.bind("<Enter>", bind_wheel)
        canvas.bind("<Leave>", unbind_wheel)

    def _browse_ccs(self) -> None:
        """Let the user select a CCS installation folder."""
        initialdir = self.ccs_path_var.get()
        if not os.path.isdir(initialdir):
            initialdir = None
        path = filedialog.askdirectory(
            title="Select Code Composer Studio installation",
            initialdir=initialdir,
        )
        if path:
            self.ccs_path_var.set(path)

    def _browse_project(self) -> None:
        """Let the user select the DPT firmware project folder."""
        initialdir = self.project_path_var.get()
        if not os.path.isdir(initialdir):
            initialdir = None
        path = filedialog.askdirectory(
            title="Select the Double_Pulse_Test project directory",
            initialdir=initialdir,
        )
        if path:
            path = os.path.normpath(path)
            self.project_path_var.set(path)
            # Keep dependent paths in step with the newly chosen project.
            ccxml = os.path.join(path, "targetConfigs", "TMS320F28379D.ccxml")
            if os.path.isfile(ccxml):
                self.ccxml_path_var.set(ccxml)
            if not os.path.isfile(self.session_script_var.get()):
                self.session_script_var.set(_find_session_script(path))

    def _browse_session_script(self) -> None:
        """Let the user select the DPT CCS session script."""
        initialdir = os.path.dirname(self.session_script_var.get())
        if not os.path.isdir(initialdir):
            initialdir = None
        path = filedialog.askopenfilename(
            title=f"Select {SESSION_SCRIPT_NAME}",
            filetypes=(("JavaScript module", "*.mjs"), ("All files", "*.*")),
            initialdir=initialdir,
        )
        if path:
            self.session_script_var.set(os.path.normpath(path))

    def _browse_ccxml(self) -> None:
        """Let the user select the target's CCS .ccxml configuration."""
        initialdir = os.path.dirname(self.ccxml_path_var.get())
        if not os.path.isdir(initialdir):
            initialdir = None
        path = filedialog.askopenfilename(
            title="Select target configuration",
            filetypes=(("CCS target configuration", "*.ccxml"), ("All files", "*.*")),
            initialdir=initialdir,
        )
        if path:
            self.ccxml_path_var.set(path)

    def _read_parameters(self) -> Parameters:
        """Parse and validate GUI parameter text before any test can start.

        Each value must be a finite number within its inclusive operating
        range, and the set together must pass compute_timing. Invalid or
        incomplete input raises ValueError, which the Start and Restart
        handlers display and treat as a hard stop.
        """
        fields = (
            self.voltage_var.get(),
            self.current_var.get(),
            self.inductance_var.get(),
            self.on_time_var.get(),
            self.off_time_var.get(),
            self.peak_limit_var.get(),
        )
        values: list[float] = []
        for (label, _, _), text in zip(self.parameter_limits, fields):
            try:
                value = float(text)
            except ValueError as error:
                raise ValueError(f"Enter a number for {label}.") from error
            values.append(value)
        return self._validate_parameter_values(cast(Parameters, tuple(values)))

    def _validate_parameter_values(self, parameters: Parameters) -> Parameters:
        """Reject out-of-range values, then check the combined timing rules."""
        if len(parameters) != len(self.parameter_limits):
            raise ValueError(
                f"Exactly {len(self.parameter_limits)} DPT parameter values "
                "are required."
            )
        for (label, minimum, maximum), value in zip(
            self.parameter_limits, parameters
        ):
            if not math.isfinite(value) or not minimum <= value <= maximum:
                raise ValueError(
                    f"{label} must be between {minimum:g} and {maximum:g}."
                )
        compute_timing(parameters)
        return parameters

    def _update_timing_preview(self, *_: object) -> None:
        """Show the derived timing for the current inputs, or why they fail."""
        self._draw_timing_plot()
        try:
            parameters = self._read_parameters()
        except ValueError as error:
            self.timing_var.set(f"Not runnable: {error}")
            return
        timing = compute_timing(parameters)
        self.timing_var.set(
            f"t1 = {timing.t1_us:.3f} us   t4 = {timing.t4_us:.3f} us   "
            f"idle = {timing.idle_us:.3f} us   "
            f"I_peak = {timing.peak_current:.1f} A\n"
            f"CMPA = {timing.cmpa}   CMPB = {timing.cmpb}   "
            f"TBPRD = {timing.tbprd}   "
            f"({EPWM_COUNTS_PER_US:g} counts/us)"
        )

    def _on_plot_resize(self, event: tk.Event) -> None:
        """Keep the plot at a fixed width:height ratio, then redraw it."""
        low, high = (v * self.ui_scale for v in PLOT_HEIGHT_RANGE)
        wanted = int(min(high, max(low, event.width / PLOT_ASPECT)))
        if abs(int(self.plot_canvas.cget("height")) - wanted) > 2:
            # Triggers another <Configure>, which then draws at the new size.
            self.plot_canvas.configure(height=wanted)
            return
        self._draw_timing_plot()

    def _draw_timing_plot(self) -> None:
        """Draw Counter, u_GSa, u_GS2 and i_L for the current inputs.

        Segments are drawn in proportion to their duration, except that very
        short ones are widened to a minimum width so they stay readable; the
        plot then says "not to scale". All values come from compute_timing,
        so the drawing always matches what the firmware will run.
        """
        canvas = getattr(self, "plot_canvas", None)
        if canvas is None:
            return
        canvas.delete("all")
        width = canvas.winfo_width()
        height = canvas.winfo_height()
        scale = self.ui_scale

        def px(value: float) -> float:
            """Convert a 100 %-display pixel value to real screen pixels."""
            return value * scale

        if width < px(200) or height < px(100):
            return

        try:
            parameters = self._read_parameters()
        except ValueError:
            canvas.create_text(
                width / 2,
                height / 2,
                text="Waveform not shown: the inputs are not runnable (see below).",
                fill=PLOT_COLORS["error"],
                font=("Segoe UI", 9),
            )
            return

        timing = compute_timing(parameters)
        _, delta_current, _, t3, t2, _ = parameters
        segments = (
            ("t1", timing.t1_us),
            ("t2", t2),
            ("t3", t3),
            ("t4", timing.t4_us),
            ("idle", timing.idle_us),
        )

        left, right = px(62), width - px(22)
        seg_widths, to_scale = _segment_widths(
            [duration for _, duration in segments], right - left, px(PLOT_MIN_SEGMENT)
        )
        times = [0.0]
        xs = [left]
        for (_, duration), seg_width in zip(segments, seg_widths):
            times.append(times[-1] + duration)
            xs.append(xs[-1] + seg_width)

        def x_at(t: float) -> float:
            """Map a time in us to x, linearly inside each drawn segment."""
            for index in range(len(segments)):
                t0, t1 = times[index], times[index + 1]
                if t <= t1 or index == len(segments) - 1:
                    fraction = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
                    return xs[index] + fraction * (xs[index + 1] - xs[index])
            return xs[-1]

        font = ("Segoe UI", 8)
        line_width = max(1, round(px(1.5)))
        label_color = PLOT_COLORS["label"]

        # Row geometry (y of the high and low level of each trace).
        # Rows as fractions of the plot height, so the spacing stays even
        # whatever size the plot is drawn at.
        cnt_top, cnt_base = 0.14 * height, 0.34 * height
        gsa_high, gsa_low = 0.42 * height, 0.49 * height
        gs2_high, gs2_low = 0.56 * height, 0.63 * height
        il_top, il_base = 0.72 * height, 0.86 * height
        seg_name_y, seg_time_y = 0.915 * height, 0.965 * height

        for x in xs[1:-1]:
            canvas.create_line(
                x, cnt_top - px(6), x, il_base + px(4), fill=PLOT_COLORS["grid"], dash=(2, 3)
            )

        for name, y in (
            ("Counter", cnt_top + px(8)),
            ("u_GSa", (gsa_high + gsa_low) / 2),
            ("u_GS2", (gs2_high + gs2_low) / 2),
            ("i_L", (il_top + il_base) / 2),
        ):
            canvas.create_text(px(8), y, text=name, anchor="w", fill=label_color, font=font)

        # Counter: up to TBPRD in the middle of t3, then symmetric back to 0.
        up_time = times[2] + t3 / 2.0
        total_time = times[-1]

        def counter_y(t: float) -> float:
            value = t if t <= up_time else max(0.0, 2.0 * up_time - t)
            return cnt_base - (value / up_time) * (cnt_base - cnt_top)

        counter_times = sorted(set(times + [up_time]))
        counter_points: list[float] = []
        for t in counter_times:
            counter_points += [x_at(t), counter_y(t)]
        canvas.create_line(*counter_points, fill=PLOT_COLORS["counter"], width=line_width)
        canvas.create_line(
            left, cnt_base, right, cnt_base, fill=PLOT_COLORS["grid"]
        )
        canvas.create_text(
            x_at(times[1]), counter_y(times[1]) - px(6),
            text=f"CMPA {timing.cmpa}", anchor="s", fill=label_color, font=font,
        )
        canvas.create_text(
            x_at(times[2]) - px(5), counter_y(times[2]) + px(9),
            text=f"CMPB {timing.cmpb}", anchor="ne", fill=label_color, font=font,
        )
        canvas.create_text(
            x_at(up_time), cnt_top - px(3),
            text=f"TBPRD {timing.tbprd}", anchor="s", fill=label_color, font=font,
        )

        # u_GSa: on from 0 until the end of the second pulse (end of t3).
        x_end_t3 = xs[3]
        canvas.create_line(
            left, gsa_low, left, gsa_high, x_end_t3, gsa_high,
            x_end_t3, gsa_low, right, gsa_low,
            fill=PLOT_COLORS["gsa"], width=line_width,
        )

        # u_GS2: first pulse during t1, second pulse during t3.
        canvas.create_line(
            left, gs2_low, left, gs2_high, xs[1], gs2_high, xs[1], gs2_low,
            xs[2], gs2_low, xs[2], gs2_high, xs[3], gs2_high, xs[3], gs2_low,
            right, gs2_low,
            fill=PLOT_COLORS["gs2"], width=line_width,
        )

        # i_L: ramp to dI, hold (droop ignored), ramp to I_peak, decay to 0.
        def il_y(current: float) -> float:
            return il_base - (current / timing.peak_current) * (il_base - il_top)

        canvas.create_line(
            xs[0], il_base,
            xs[1], il_y(delta_current),
            xs[2], il_y(delta_current),
            xs[3], il_y(timing.peak_current),
            xs[4], il_base,
            xs[5], il_base,
            fill=PLOT_COLORS["il"], width=line_width,
        )
        canvas.create_text(
            xs[1] + px(4), il_y(delta_current) - px(2),
            text=f"{delta_current:g} A", anchor="sw", fill=label_color, font=font,
        )
        canvas.create_text(
            xs[3] + px(4), il_y(timing.peak_current) - px(2),
            text=f"{timing.peak_current:.1f} A", anchor="sw",
            fill=label_color, font=font,
        )

        for index, (name, duration) in enumerate(segments):
            centre = (xs[index] + xs[index + 1]) / 2
            canvas.create_text(
                centre, seg_name_y, text=name, fill=label_color, font=font
            )
            canvas.create_text(
                centre, seg_time_y, text=f"{duration:.3g} µs",
                fill=label_color, font=font,
            )

        if not to_scale:
            canvas.create_text(
                right, px(5), text="not to scale (short segments widened)",
                anchor="ne", fill=label_color, font=("Segoe UI", 7),
            )
        canvas.create_text(
            left, px(5), text=f"period {total_time:.3g} µs",
            anchor="nw", fill=label_color, font=("Segoe UI", 7),
        )

    def _validated_paths(self) -> TestPaths:
        """Resolve paths and verify CCS, project, build, script, and target files."""
        install_dir = os.path.expandvars(
            self.ccs_path_var.get().strip().strip('"')
        )
        if os.path.isdir(os.path.join(install_dir, "ccs", "ccs_base")):
            ccs_root = os.path.join(install_dir, "ccs")
        elif os.path.isdir(os.path.join(install_dir, "ccs_base")):
            ccs_root = install_dir
        else:
            raise ValueError(
                "The CCS installation must contain ccs\\ccs_base or "
                "ccs_base. Select the CCS installation folder "
                "(for example C:\\ti\\ccs2050)."
            )

        project_dir = os.path.expandvars(
            self.project_path_var.get().strip().strip('"')
        )
        ccxml_path = os.path.expandvars(
            self.ccxml_path_var.get().strip().strip('"')
        )
        build_dir = os.path.join(project_dir, "CPU1_RAM")
        config_header = os.path.join(project_dir, "DPT_gui_config.h")
        program_path = os.path.join(build_dir, "Double_Pulse_Test.out")
        gmake_path = os.path.join(ccs_root, "utils", "bin", "gmake.exe")
        node_path = os.path.join(
            ccs_root, "ccs_base", "cloudagent", "node.exe"
        )
        launcher_path = os.path.join(ccs_root, "scripting", "launcher.mjs")
        session_script = os.path.expandvars(
            self.session_script_var.get().strip().strip('"')
        )
        if not os.path.isfile(session_script):
            # Fall back to a search before giving up.
            found = _find_session_script(project_dir)
            if os.path.isfile(found):
                session_script = found
                self.session_script_var.set(found)

        for path, description in (
            (project_dir, "DPT project directory"),
            (build_dir, "CPU1_RAM build directory"),
            (ccxml_path, "Target configuration"),
            (gmake_path, "CCS gmake executable"),
            (node_path, "CCS Node.js runtime"),
            (launcher_path, "CCS scripting launcher"),
        ):
            if not os.path.exists(path):
                raise ValueError(f"{description} not found:\n{path}")
        if not os.path.isfile(session_script):
            raise ValueError(
                f"DPT CCS session script not found:\n{session_script}\n\n"
                f"Searched next to this program, in the project folder, and "
                f"in its parent folder. Use Browse... next to "
                f"'CCS session script' to select {SESSION_SCRIPT_NAME}."
            )
        if not os.path.isfile(os.path.join(project_dir, "DPT_main.c")):
            raise ValueError(
                f"DPT_main.c not found in project directory:\n{project_dir}"
            )
        if not os.path.isfile(os.path.join(build_dir, "makefile")):
            raise ValueError(f"CCS build makefile not found:\n{build_dir}")

        try:
            target = ET.parse(ccxml_path).getroot()
        except (ET.ParseError, OSError) as error:
            raise ValueError(
                f"Could not read target configuration:\n{ccxml_path}\n{error}"
            ) from error
        parts = {
            device.get("partnum")
            for device in target.findall(".//device")
            if device.get("partnum")
        }
        if "TMS320F28379D" not in parts:
            raise ValueError(
                "The selected .ccxml does not configure a TMS320F28379D target."
            )

        return TestPaths(
            ccs_root=ccs_root,
            project_dir=project_dir,
            ccxml_path=ccxml_path,
            build_dir=build_dir,
            program_path=program_path,
            config_header=config_header,
            gmake_path=gmake_path,
            node_path=node_path,
            launcher_path=launcher_path,
            session_script=session_script,
        )

    @staticmethod
    def _script_command(paths: TestPaths, mode: str) -> list[str]:
        """Build the argument list for the CCS scripting launcher."""
        return [
            paths.node_path,
            paths.launcher_path,
            paths.session_script,
            "--mode",
            mode,
            "--ccs-root",
            paths.ccs_root,
            "--ccxml",
            paths.ccxml_path,
            *(["--program", paths.program_path] if mode == "run" else []),
        ]

    def _validate_connection(self) -> None:
        """Validate paths and launch target-connection checking off the UI thread."""
        if self.busy:
            return
        try:
            paths = self._validated_paths()
        except ValueError as error:
            messagebox.showerror("Invalid configuration", str(error))
            return
        self._set_busy(True)
        self.status_var.set("Connecting to the configured target...")
        threading.Thread(
            target=self._run_connection_validation,
            args=(paths,),
            daemon=True,
        ).start()

    def _run_connection_validation(self, paths: TestPaths) -> None:
        """Run target validation and report its result through the event queue."""
        try:
            output = self._run_ccs_script(paths, "validate")
            self.events.put(("log", output))
            self.events.put(
                ("status", "CCS connected to the configured TMS320F28379D target.")
            )
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            self.events.put(("operation_error", str(error)))
        finally:
            self.events.put(("operation_finished", None))

    def _run_ccs_script(self, paths: TestPaths, mode: str) -> str:
        """Run CCS scripting and require its expected success marker."""
        result = subprocess.run(
            self._script_command(paths, mode),
            cwd=paths.ccs_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
        )
        output = "\n".join(
            part.strip() for part in (result.stdout, result.stderr) if part.strip()
        )
        expected_marker = (
            "DPT_GUI_VALIDATED" if mode == "validate" else "DPT_GUI_READY"
        )
        if result.returncode != 0 or expected_marker not in result.stdout:
            details = output or "CCS scripting exited without a status message."
            raise RuntimeError(
                f"CCS target {mode} failed (exit code {result.returncode}):\n"
                f"{details}"
            )
        return output

    def _start_test(self) -> None:
        """Handle Start by using the shared validated run workflow."""
        self._begin_test(restart=False)

    def _restart_test(self) -> None:
        """Handle Restart by stopping the GUI-owned session before a new run."""
        self._begin_test(restart=True)

    def _begin_test(self, restart: bool) -> None:
        """Validate inputs, confirm the run, and launch the background workflow.

        Invalid values are rejected before confirmation, so neither firmware
        building nor target execution can proceed with out-of-range settings.
        """
        if self.busy:
            return
        try:
            parameters = self._read_parameters()
            paths = self._validated_paths()
        except ValueError as error:
            messagebox.showerror("Invalid test configuration", str(error))
            return

        old_session = self.session_process if restart else None
        if self.session_process is not None and not restart:
            messagebox.showinfo(
                "DPT test is running",
                "Stop the GUI-owned CCS session or choose Restart Test.",
            )
            return

        (
            voltage,
            delta_current,
            inductance,
            pulse_on_time,
            pulse_off_time,
            peak_limit,
        ) = parameters
        timing = compute_timing(parameters)
        if not messagebox.askyesno(
            "Confirm DPT run",
            "The GUI will connect to the target, rebuild the firmware, and run "
            f"the test with:\n\nVoltage: {voltage:g} V\n"
            f"Change in current: {delta_current:g} A\n"
            f"Inductance: {inductance:g} uH\n"
            f"Second pulse ON-time t3: {pulse_on_time:g} us\n"
            f"Pulse gap t2: {pulse_off_time:g} us\n"
            f"Max peak current: {peak_limit:g} A\n\n"
            f"First pulse t1: {timing.t1_us:.3f} us\n"
            f"Expected peak current: {timing.peak_current:.1f} A\n"
            f"CMPA / CMPB / TBPRD: {timing.cmpa} / {timing.cmpb} / "
            f"{timing.tbprd}\n\n"
            "The entered voltage must match the actual DC-link voltage.\n"
            "Confirm your power-stage, isolation, and bench limits before proceeding.",
        ):
            return

        self._set_busy(True)
        self.status_var.set("Validating target connection...")
        self._append_log(
            f"Requested values: {voltage:g} V, {delta_current:g} A, "
            f"{inductance:g} uH, t3 {pulse_on_time:g} us, "
            f"t2 {pulse_off_time:g} us, limit {peak_limit:g} A -> "
            f"t1 {timing.t1_us:.3f} us, I_peak {timing.peak_current:.1f} A, "
            f"CMPA {timing.cmpa}, CMPB {timing.cmpb}, TBPRD {timing.tbprd}"
        )
        threading.Thread(
            target=self._run_test,
            args=(paths, parameters, old_session),
            daemon=True,
        ).start()

    def _write_config_header(self, paths: TestPaths, parameters: Parameters) -> None:
        """Atomically write validated parameter values as firmware macros.

        A temporary file is written beside the config header and then replaced
        in one operation, preventing a partial header if writing is interrupted.
        """
        (
            voltage,
            delta_current,
            inductance,
            pulse_on_time,
            pulse_off_time,
            peak_limit,
        ) = parameters
        content = (
            "#ifndef DPT_GUI_CONFIG_H\n"
            "#define DPT_GUI_CONFIG_H\n\n"
            f"#define DPT_CONFIG_VOLTAGE {self._format_c_float(voltage)}\n"
            f"#define DPT_CONFIG_DELTA_CURRENT "
            f"{self._format_c_float(delta_current)}\n"
            f"#define DPT_CONFIG_INDUCTANCE {self._format_c_float(inductance)}\n"
            f"#define DPT_CONFIG_PULSE_ON_TIME "
            f"{self._format_c_float(pulse_on_time)}\n"
            f"#define DPT_CONFIG_PULSE_OFF_TIME "
            f"{self._format_c_float(pulse_off_time)}\n"
            f"#define DPT_CONFIG_PEAK_CURRENT_MAX "
            f"{self._format_c_float(peak_limit)}\n\n"
            "#endif\n"
        )
        if os.path.isfile(paths.config_header):
            with open(paths.config_header, encoding="ascii") as header:
                if header.read() == content:
                    return

        temporary_path = ""
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="ascii",
                newline="\n",
                dir=paths.project_dir,
                prefix=".dpt_gui_config_",
                suffix=".tmp",
                delete=False,
            ) as temporary:
                temporary.write(content)
                temporary_path = temporary.name
            os.replace(temporary_path, paths.config_header)
        except OSError:
            if temporary_path and os.path.exists(temporary_path):
                os.remove(temporary_path)
            raise

    @staticmethod
    def _format_c_float(value: float) -> str:
        """Format a Python float as a valid C floating-point literal."""
        text = format(value, ".9g")
        if "." not in text and "e" not in text.lower():
            text += ".0"
        return text + "f"

    def _build_firmware(self, paths: TestPaths) -> str:
        """Force a CCS make build and require the expected .out file."""
        result = subprocess.run(
            [paths.gmake_path, "-B", "-C", paths.build_dir, "all"],
            cwd=paths.project_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            check=False,
        )
        output = "\n".join(
            part.strip() for part in (result.stdout, result.stderr) if part.strip()
        )
        if output:
            self.events.put(("log", output))
        if result.returncode != 0:
            raise RuntimeError(
                f"CCS firmware build failed (exit code {result.returncode}):\n"
                f"{output or 'The build returned no diagnostic output.'}"
            )
        if not os.path.isfile(paths.program_path):
            raise RuntimeError(
                f"Build completed without producing the expected firmware:\n"
                f"{paths.program_path}"
            )
        return output

    def _run_test(
        self,
        paths: TestPaths,
        parameters: Parameters,
        old_session: subprocess.Popen[str] | None,
    ) -> None:
        """Stop any old session, validate the target, build, and start firmware.

        This worker only receives a numeric parameter snapshot validated by
        _begin_test; it communicates progress to Tkinter through the queue.
        """
        try:
            # Recheck at the execution boundary before stopping or building.
            parameters = self._validate_parameter_values(parameters)
            if old_session is not None:
                self.events.put(("status", "Stopping the previous DPT session..."))
                _stop_owned_session(old_session)

            self.events.put(("status", "Validating CCS target connection..."))
            validation_output = self._run_ccs_script(paths, "validate")
            self.events.put(("log", validation_output))

            self.events.put(("status", "Writing parameters and building firmware..."))
            self._write_config_header(paths, parameters)
            self._build_firmware(paths)

            self.events.put(("status", "Loading and starting the DPT firmware..."))
            process = subprocess.Popen(
                self._script_command(paths, "run"),
                cwd=paths.ccs_root,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            self.events.put(("session_started", process))
            threading.Thread(
                target=self._read_session_output,
                args=(process,),
                daemon=True,
            ).start()
        except (
            OSError,
            RuntimeError,
            ValueError,
            subprocess.SubprocessError,
        ) as error:
            self.events.put(
                ("operation_error", f"{type(error).__name__}: {error}")
            )
        finally:
            self.events.put(("operation_finished", None))

    def _read_session_output(self, process: subprocess.Popen[str]) -> None:
        """Forward CCS process output and publish its final exit status."""
        output = process.stdout
        if output is not None:
            for line in output:
                message = line.rstrip()
                if message == "DPT_GUI_READY":
                    self.events.put(("session_ready", None))
                elif message:
                    self.events.put(("log", message))
            output.close()
        return_code = process.wait()
        self.events.put(("session_finished", (process, return_code)))

    def _stop_test(self) -> None:
        """Handle Stop by requesting closure of the currently owned CCS session."""
        if self.busy or self.session_process is None:
            return
        process = self.session_process
        self._set_busy(True)
        self.status_var.set("Resetting the target and ending the CCS session...")
        threading.Thread(
            target=self._stop_session, args=(process,), daemon=True
        ).start()

    def _stop_session(self, process: subprocess.Popen[str]) -> None:
        """Wait for CCS reset and shutdown, then publish completion or failure."""
        try:
            _stop_owned_session(process)
            self.events.put(("status", "DPT stopped and CCS session ended."))
        except RuntimeError as error:
            self.events.put(("operation_error", str(error)))
        finally:
            self.events.put(("operation_finished", None))

    def _process_events(self) -> None:
        """Apply queued worker updates on Tkinter's main thread.

        Tk widgets are not thread-safe, so workers enqueue events instead of
        changing labels, logs, dialogs, or button states directly.
        """
        while True:
            try:
                event, payload = self.events.get_nowait()
            except queue.Empty:
                break

            if event == "status":
                self.status_var.set(str(payload))
            elif event == "log":
                self._append_log(str(payload))
            elif event == "session_started":
                self.session_process = cast(subprocess.Popen[str], payload)
                self.status_var.set("CCS debug session starting...")
            elif event == "session_ready":
                self.status_var.set("DPT test is running.")
            elif event == "session_finished":
                process, return_code = cast(
                    tuple[subprocess.Popen[str], int], payload
                )
                if self.session_process is process:
                    self.session_process = None
                if return_code != 0:
                    self.status_var.set(
                        f"CCS session exited with code {return_code}."
                    )
                    messagebox.showerror(
                        "CCS session ended unexpectedly",
                        "The GUI-owned CCS process exited with code "
                        f"{return_code}. Review the log for details.",
                    )
                self._update_controls()
            elif event == "operation_error":
                self.status_var.set("Operation failed.")
                messagebox.showerror("DPT test error", str(payload))
            elif event == "operation_finished":
                self._set_busy(False)

        self.root.after(100, self._process_events)

    def _set_busy(self, busy: bool) -> None:
        """Record whether an operation is active and refresh button states."""
        self.busy = busy
        self._update_controls()

    def _update_controls(self) -> None:
        """Enable only the controls valid for the current session state."""
        self.start_button.configure(
            state=(
                tk.NORMAL
                if not self.busy and self.session_process is None
                else tk.DISABLED
            )
        )
        self.stop_button.configure(
            state=(
                tk.NORMAL
                if not self.busy and self.session_process is not None
                else tk.DISABLED
            )
        )
        self.restart_button.configure(
            state=tk.DISABLED if self.busy else tk.NORMAL
        )
        self.validate_button.configure(
            state=(
                tk.NORMAL
                if not self.busy and self.session_process is None
                else tk.DISABLED
            )
        )

    def _append_log(self, text: str) -> None:
        """Append one message to the read-only GUI log."""
        self.log.configure(state=tk.NORMAL)
        self.log.insert(tk.END, text + "\n")
        self.log.see(tk.END)
        self.log.configure(state=tk.DISABLED)

    def _close(self) -> None:
        """Prevent closing during active work or while a CCS session is owned."""
        if self.busy:
            messagebox.showinfo(
                "Operation in progress",
                "Wait for the current operation to finish before closing.",
            )
            return
        if self.session_process is not None:
            messagebox.showinfo(
                "CCS session is active",
                "Stop the GUI-owned CCS session before closing this window.",
            )
            return
        self.root.destroy()

    def run(self) -> None:
        """Start Tkinter's event loop and keep the window responsive."""
        self.root.mainloop()


def main() -> None:
    """Create and run the DPT configuration window."""
    DoublePulseTestGUI().run()


if __name__ == "__main__":
    main()