"""Tkinter desktop interface for the Lady Bird Lake vegetation calculator."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import math
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

from aerial import AerialImage, load_aerial
from calculator import AUSTIN, MIN_NIR, Observation, Report, Settings, analyze, write_csv
from map_render import CLASS_COLORS, MAP, clamp_map_center, render_map, sentinel_image
from timeline import Timeline
from video_export import export_video


PAGE = "#edf2f4"
PAPER = "#ffffff"
INK = "#153441"
MUTED = "#4a606b"
LINE = "#d6e1e6"
HEADER = "#123745"
HEADER_MUTED = "#c5dce3"
TEAL = "#006b64"
ERROR = "#933812"
FONT = "Segoe UI"
MAP_ZOOM_STEP = 1.5
MAX_MAP_ZOOM_LEVEL = 6


def label(parent, text="", *, size=10, color=INK, background=PAPER, bold=False, **options):
    return tk.Label(
        parent,
        text=text,
        font=(FONT, size, "bold" if bold else "normal"),
        fg=color,
        bg=background,
        anchor="w",
        justify="left",
        **options,
    )


def wrap_to_width(widget):
    widget.bind("<Configure>", lambda event: widget.configure(wraplength=max(80, event.width)))


def percent(value: float | None, decimals: int = 1) -> str:
    if value is None:
        return "—"
    if 0 < value < 0.5 * 10 ** -decimals:
        return f"<{10 ** -decimals:.{decimals}f}%"
    return f"{value:.{decimals}f}%"


class LakeCalculator:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.settings = Settings()
        self.events: Queue[tuple[str, object]] = Queue()
        self.report: Report | None = None
        self.selected: Observation | None = None
        self.true_color: Image.Image | None = None
        self.detection_mask: Image.Image | None = None
        self.aerial: AerialImage | None = None
        self.expanded = False
        self.map_photo: ImageTk.PhotoImage | None = None
        self.pending_draw: str | None = None
        self.zoom_level = 0
        self.map_center = (0.5, 0.5)
        self.pan_position: tuple[int, int] | None = None
        self.touchpad_delta = 0
        self.active_job: str | None = None

        last_day = datetime.now(AUSTIN).date() - timedelta(days=1)
        self.start_value = tk.StringVar(value=(last_day - timedelta(days=29)).isoformat())
        self.end_value = tk.StringVar(value=last_day.isoformat())
        self.imagery = tk.StringVar(value="sentinel")
        self.show_detections = tk.BooleanVar(value=True)

        root.title("Lady Bird Lake Vegetation Calculator")
        root.geometry("1190x800")
        root.minsize(880, 680)
        root.configure(bg=PAGE)
        root.protocol("WM_DELETE_WINDOW", self._close)
        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(1, weight=1)
        self._configure_style()
        self._build_header()
        self._build_dashboard()
        self._set_empty("Run an analysis to see satellite observations.")
        self.start_entry.focus_set()

    def _configure_style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TButton", font=(FONT, 10), padding=(11, 7), background=PAPER,
                        foreground=INK, bordercolor=LINE, relief="flat")
        style.map("TButton", background=[("pressed", "#dbe9ec"), ("active", "#eaf2f4")],
                  foreground=[("disabled", "#768993")])
        style.configure("Run.TButton", background=TEAL, foreground=PAPER, bordercolor=TEAL,
                        font=(FONT, 10, "bold"), padding=(15, 8))
        style.map("Run.TButton", background=[("disabled", "#dde9e9"), ("active", "#00554f")],
                  foreground=[("disabled", MUTED)])
        style.configure("Header.TButton", background=HEADER, foreground=PAPER,
                        bordercolor="#66828e", padding=(13, 7))
        style.map("Header.TButton", background=[("active", "#1b4b5c")],
                  foreground=[("disabled", "#92aab4"), ("active", PAPER)])
        style.configure("TEntry", fieldbackground=PAPER, foreground=INK, bordercolor=LINE,
                        insertcolor=INK, padding=(8, 6))
        style.map("TEntry", bordercolor=[("focus", TEAL)])
        style.configure("Horizontal.TProgressbar", troughcolor=PAGE, background=TEAL,
                        bordercolor=LINE, lightcolor=TEAL, darkcolor=TEAL, thickness=5)
        style.configure("Treeview", background=PAPER, fieldbackground=PAPER, foreground=INK,
                        rowheight=29, font=(FONT, 10), borderwidth=0)
        style.configure("Treeview.Heading", background=PAGE, foreground=INK,
                        font=(FONT, 9, "bold"), padding=(5, 5), relief="flat")
        style.map("Treeview.Heading", background=[("active", PAGE)])
        style.map("Treeview", background=[("selected", "#d2ebe9")],
                  foreground=[("selected", INK)])
        style.configure("Results.TNotebook", background=PAPER, borderwidth=0)
        style.configure("Results.TNotebook.Tab", background=PAGE, foreground=MUTED,
                        font=(FONT, 9), padding=(9, 6))
        style.map("Results.TNotebook.Tab", background=[("selected", "#d2ebe9")],
                  foreground=[("selected", INK)])
        style.configure("MapZoom.TButton", padding=(8, 4), font=(FONT, 10, "bold"))
        style.configure("Map.TCheckbutton", background=PAPER, foreground=INK,
                        font=(FONT, 9), padding=(6, 4))

    def _build_header(self):
        header = tk.Frame(self.root, bg=HEADER, padx=24, pady=17)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(0, weight=1)
        label(header, "Lady Bird Lake Vegetation Calculator", size=23, color=PAPER,
              background=HEADER, bold=True).grid(row=0, column=0, sticky="w")
        label(header, "Sentinel-2 surface vegetation estimates for Lady Bird Lake in Austin, Texas",
              color=HEADER_MUTED, background=HEADER).grid(row=1, column=0, sticky="w", pady=(3, 0))
        self.settings_button = ttk.Button(header, text="Settings", style="Header.TButton",
                                          command=self._show_settings)
        self.settings_button.grid(row=0, column=1, rowspan=2, sticky="e", padx=(12, 0))
        ttk.Button(header, text="Calculation method", style="Header.TButton",
                   command=self._show_method).grid(row=0, column=2, rowspan=2, sticky="e", padx=(8, 0))

    def _build_dashboard(self):
        dashboard = tk.Frame(self.root, bg=PAGE)
        dashboard.grid(row=1, column=0, sticky="nsew", padx=24, pady=(16, 14))
        dashboard.grid_columnconfigure(0, weight=3, minsize=355)
        dashboard.grid_columnconfigure(1, weight=5, minsize=395)
        dashboard.grid_rowconfigure(1, weight=1)

        self._build_dates(dashboard)
        self._build_results(dashboard)
        self._build_preview(dashboard)

        footer = label(
            dashboard,
            "Estimates use surface reflectance. Algae and mixed pixels can affect results. "
            "Submerged plants may be missed.",
            size=9,
            color=MUTED,
            background=PAGE,
        )
        footer.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        wrap_to_width(footer)

    def _build_dates(self, parent):
        controls = tk.Frame(parent, bg=PAPER, highlightbackground=LINE, highlightthickness=1,
                            padx=15, pady=12)
        self.date_panel = controls
        controls.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        controls.grid_columnconfigure(3, weight=1)
        label(controls, "Start date", bold=True).grid(row=0, column=0, sticky="w")
        label(controls, "End date", bold=True).grid(row=0, column=1, sticky="w")
        self.start_entry = ttk.Entry(controls, textvariable=self.start_value, width=13, font=(FONT, 11))
        self.end_entry = ttk.Entry(controls, textvariable=self.end_value, width=13, font=(FONT, 11))
        self.start_entry.grid(row=1, column=0, sticky="ew", padx=(0, 10))
        self.end_entry.grid(row=1, column=1, sticky="ew", padx=(0, 14))
        for entry in (self.start_entry, self.end_entry):
            entry.bind("<Return>", self._start_analysis)
        self.run_button = ttk.Button(controls, text="Analyze dates", style="Run.TButton",
                                     command=self._start_analysis)
        self.run_button.grid(row=1, column=2, sticky="w", padx=(0, 21))
        label(controls, "YYYY-MM-DD · range includes both dates", size=9, color=MUTED).grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(4, 0)
        )
        self.status = label(controls, "Choose dates to search the public Sentinel-2 archive.", color=MUTED)
        self.status.grid(row=0, column=3, rowspan=2, sticky="ew")
        wrap_to_width(self.status)
        self.progress = ttk.Progressbar(controls, mode="indeterminate")
        self.progress.grid(row=2, column=3, sticky="ew", pady=(7, 4))
        self.progress.grid_remove()

    def _build_results(self, parent):
        result = tk.Frame(parent, bg=PAPER, highlightbackground=LINE, highlightthickness=1,
                          padx=15, pady=12)
        self.results_panel = result
        result.grid(row=1, column=0, sticky="nsew", padx=(0, 12))
        result.grid_columnconfigure(0, weight=1)
        result.grid_rowconfigure(6, weight=1)
        label(result, "Mean candidate coverage", size=13, bold=True).grid(row=0, column=0, sticky="w")
        self.mean = label(result, "—", size=43, color=TEAL, bold=True)
        self.mean.grid(row=1, column=0, sticky="w", pady=(0, 1))
        self.sample = label(result, size=10, color=MUTED)
        self.sample.grid(row=2, column=0, sticky="ew")
        wrap_to_width(self.sample)
        self.period = label(result, size=9, color=MUTED)
        self.period.grid(row=3, column=0, sticky="ew", pady=(2, 0))
        self.notes_button = ttk.Button(result, text="View analysis notes", command=self._show_notices)
        self.notes_button.grid(row=4, column=0, sticky="w", pady=(4, 0))
        self.notes_button.grid_remove()

        actions = tk.Frame(result, bg=PAPER)
        actions.grid(row=5, column=0, sticky="ew", pady=(12, 6))
        actions.grid_columnconfigure(0, weight=1)
        label(actions, "Coverage details", size=12, bold=True).grid(row=0, column=0, sticky="w")
        self.export_button = ttk.Button(actions, text="Save dates CSV", command=self._export)
        self.export_button.grid(row=0, column=1, sticky="e")

        self.results_tabs = ttk.Notebook(result, style="Results.TNotebook")
        self.results_tabs.grid(row=6, column=0, sticky="nsew")
        self.month_tab = tk.Frame(self.results_tabs, bg=PAPER)
        dates_tab = tk.Frame(self.results_tabs, bg=PAPER)
        self.results_tabs.add(self.month_tab, text="Monthly breakdown")
        self.results_tabs.add(dates_tab, text="Observation dates")
        self.results_tabs.enable_traversal()

        self.month_table = self._build_table(self.month_tab, (
            ("month", "Month", 90, "w"),
            ("mean", "Mean cover", 87, "e"),
            ("usable", "Usable dates", 92, "e"),
        ), selectmode="none")
        month_detail = label(self.month_tab, "Partial months use dates within the selected range.",
                             size=9, color=MUTED)
        month_detail.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        wrap_to_width(month_detail)

        self.table = self._build_table(dates_tab, (
            ("date", "Date", 89, "w"),
            ("candidate", "Candidate", 71, "e"),
            ("clear", "Clear", 54, "e"),
            ("status", "Status", 94, "w"),
        ), selectmode="browse")
        self.table.bind("<<TreeviewSelect>>", self._select_date)

        self.detail = label(dates_tab, size=9, color=MUTED)
        self.detail.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        wrap_to_width(self.detail)

    def _build_table(self, parent, columns, *, selectmode):
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(0, weight=1)
        table_frame = tk.Frame(parent, bg=PAPER, highlightbackground=LINE, highlightthickness=1)
        table_frame.grid(row=0, column=0, sticky="nsew")
        table_frame.grid_columnconfigure(0, weight=1)
        table_frame.grid_rowconfigure(0, weight=1)
        table = ttk.Treeview(table_frame, columns=tuple(column[0] for column in columns),
                             show="headings", selectmode=selectmode, height=5)
        for field, heading, width, anchor in columns:
            table.heading(field, text=heading, anchor=anchor)
            table.column(field, width=width, minwidth=width - 6, anchor=anchor)
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        table.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        table.tag_configure("alternate", background="#f4f8fa")
        return table

    def _build_preview(self, parent):
        preview = tk.Frame(parent, bg=PAPER, highlightbackground=LINE, highlightthickness=1,
                           padx=15, pady=12)
        self.preview_panel = preview
        preview.grid(row=1, column=1, sticky="nsew")
        preview.grid_columnconfigure(0, weight=1)
        preview.grid_rowconfigure(3, weight=1)
        preview.grid_rowconfigure(4, minsize=24)
        self.preview_title = label(preview, "Satellite preview", size=13, bold=True)
        self.preview_title.grid(row=0, column=0, sticky="w")
        self.expand_map = ttk.Button(preview, text="Expand map", command=self._toggle_expanded,
                                     style="MapZoom.TButton")
        self.expand_map.grid(row=0, column=1, sticky="e")
        self.root.bind("<Escape>", self._escape_map, add="+")
        self.preview_subtitle = label(preview, "Select an observation to inspect its image.",
                                      size=9, color=MUTED)
        self.preview_subtitle.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(2, 7))
        wrap_to_width(self.preview_subtitle)

        choices = tk.Frame(preview, bg=PAPER)
        choices.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 7))
        choices.grid_columnconfigure(2, weight=1)
        for index, (name, value) in enumerate((("Sentinel‑2", "sentinel"), ("Detailed aerial", "aerial"))):
            button = tk.Radiobutton(
                choices, text=name, value=value, variable=self.imagery, command=self._update_layer,
                indicatoron=False, relief="flat", borderwidth=0, highlightthickness=1,
                highlightbackground=LINE, highlightcolor=TEAL, padx=8, pady=5, bg=PAPER, fg=INK,
                selectcolor="#d2ebe9", activebackground="#eaf2f4", activeforeground=INK,
                disabledforeground="#768993", font=(FONT, 9),
            )
            button.grid(row=0, column=index, padx=(index * 4, 0))
        self.detections_button = ttk.Checkbutton(
            choices, text="Detections", variable=self.show_detections,
            command=self._update_layer, style="Map.TCheckbutton",
        )
        self.detections_button.grid(row=0, column=3, sticky="e")

        self.canvas = tk.Canvas(preview, bg=MAP, width=1, height=1, highlightthickness=0)
        self.canvas.grid(row=3, column=0, columnspan=2, sticky="nsew")
        self.canvas.bind("<Configure>", self._schedule_map)
        # On Windows, a different widget can receive the wheel event when it has focus.
        self.root.bind("<MouseWheel>", self._wheel_zoom, add="+")
        if self.root.tk.call("info", "commands", "::tk::PreciseScrollDeltas"):
            self.root.bind("<TouchpadScroll>", lambda event: self._wheel_zoom(event, touchpad=True), add="+")
        self.canvas.bind("<Button-4>", lambda event: self._zoom_map(1, (event.x, event.y)))
        self.canvas.bind("<Button-5>", lambda event: self._zoom_map(-1, (event.x, event.y)))
        self.canvas.bind("<ButtonPress-1>", self._start_pan)
        self.canvas.bind("<B1-Motion>", self._pan_map)
        self.canvas.bind("<ButtonRelease-1>", self._stop_pan)
        self.canvas.bind("<Double-Button-1>", self._double_click_zoom)

        zoom_controls = tk.Frame(self.canvas, bg=MAP)
        zoom_controls.place(relx=1, x=-10, y=10, anchor="ne")
        self.zoom_readout = label(zoom_controls, "1×", color=HEADER_MUTED, background=MAP,
                                  bold=True, width=5)
        self.zoom_readout.grid(row=0, column=0)
        self.zoom_out = ttk.Button(zoom_controls, text="−", width=2, style="MapZoom.TButton",
                                   command=lambda: self._zoom_map(-1))
        self.zoom_in = ttk.Button(zoom_controls, text="+", width=2, style="MapZoom.TButton",
                                  command=lambda: self._zoom_map(1))
        self.fit_map = ttk.Button(zoom_controls, text="Fit", width=4, style="MapZoom.TButton",
                                  command=self._fit_map)
        for index, button in enumerate((self.zoom_out, self.zoom_in, self.fit_map), start=1):
            button.grid(row=0, column=index, padx=(2, 0))

        self.legend = tk.Frame(preview, bg=PAPER)
        self.legend.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        for index, name in enumerate(("Candidate", "Obscured / no data", "Shoreline buffer"), start=2):
            color = "#%02x%02x%02x" % tuple(CLASS_COLORS[index, :3])
            mark = tk.Frame(self.legend, bg=color, width=9, height=9)
            column = 2 * (index - 2)
            mark.grid(row=0, column=column, padx=(0, 4))
            label(self.legend, name, size=9, color=MUTED).grid(
                row=0, column=column + 1, padx=(0, 12), sticky="w"
            )
        self.source_caption = label(preview, size=9, color=MUTED)
        self.source_caption.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(1, 0))
        wrap_to_width(self.source_caption)
        self.timeline = Timeline(preview, self._seek_observation, self._save_video)
        self.timeline.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(7, 0))

        self.video_feedback = tk.Frame(preview, bg=PAPER)
        self.video_feedback.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.video_feedback.grid_columnconfigure(0, weight=1)
        self.video_progress = ttk.Progressbar(self.video_feedback, mode="determinate")
        self.video_progress.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.video_status = label(self.video_feedback, size=9, color=MUTED)
        self.video_status.grid(row=0, column=1, sticky="e")

    def _start_analysis(self, _event=None):
        if self.active_job is not None:
            return
        dates = []
        for name, variable, entry in (
            ("start", self.start_value, self.start_entry),
            ("end", self.end_value, self.end_entry),
        ):
            value = variable.get().strip()
            try:
                parsed = date.fromisoformat(value)
                if parsed.isoformat() != value:
                    raise ValueError
                dates.append(parsed)
            except ValueError:
                self.status.configure(text=f"Enter a valid {name} date in YYYY-MM-DD format.", fg=ERROR)
                entry.focus_set()
                return
        start, end = dates
        if end < start:
            self.status.configure(text="The end date must be on or after the start date.", fg=ERROR)
            self.end_entry.focus_set()
            return

        self._set_empty("Waiting for satellite observations…", f"{start.isoformat()} to {end.isoformat()}")
        self.active_job = "analysis"
        for control in (self.run_button, self.start_entry, self.end_entry, self.settings_button):
            control.state(["disabled"])
        self.status.configure(text="Searching Sentinel-2 observations…", fg=MUTED)
        self.progress.grid()
        self.progress.start(14)
        Thread(target=self._run_worker, args=(start, end, self.settings), daemon=True).start()
        self.root.after(80, self._poll_worker,
                        lambda message: self.status.configure(text=message, fg=MUTED),
                        self._finish_analysis)

    def _run_worker(self, start: date, end: date, settings: Settings):
        try:
            report = analyze(start, end, settings=settings,
                             progress=lambda message: self.events.put(("progress", message)))
        except Exception as error:
            self.events.put(("error", str(error).strip() or type(error).__name__))
        else:
            self.events.put(("complete", report))

    def _poll_worker(self, show_progress, finish):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "progress":
                    show_progress(value)
                else:
                    finish(kind, value)
                    return
        except Empty:
            self.root.after(80, self._poll_worker, show_progress, finish)

    def _finish_analysis(self, kind, value):
        self.active_job = None
        self.progress.stop()
        self.progress.grid_remove()
        for control in (self.run_button, self.start_entry, self.end_entry, self.settings_button):
            control.state(["!disabled"])
        if kind == "error":
            self.sample.configure(text="Analysis unavailable")
            self.detail.configure(text="Check the dates or try the analysis again.")
            self.status.configure(text=value, fg=ERROR)
            return
        self._show_report(value)

    def _set_empty(self, message, period=""):
        self.report = None
        self.timeline.set_frames(())
        self.video_feedback.grid_remove()
        self.table.delete(*self.table.get_children())
        self.month_table.delete(*self.month_table.get_children())
        self.mean.configure(text="—")
        self.sample.configure(text="Waiting for observations" if period else "No analysis yet")
        self.period.configure(text=period)
        self.detail.configure(text=message)
        self.export_button.state(["disabled"])
        self.notes_button.grid_remove()
        self._view_date(None)

    def _show_report(self, report: Report):
        self.report = report
        observations = report.observations
        eligible = [index for index, item in enumerate(observations) if item.status == "Included"]
        for index, month in enumerate(report.monthly_breakdown()):
            self.month_table.insert("", "end", values=(
                month.month.strftime("%b %Y"),
                "No estimate" if month.mean_percent is None else percent(month.mean_percent, decimals=2),
                f"{month.usable_dates} of {month.acquisition_dates}",
            ), tags=("alternate",) if index % 2 else ())
        self.results_tabs.select(self.month_tab)
        self.mean.configure(text=percent(report.mean_percent, decimals=2))
        self.sample.configure(text=f"{len(eligible)} of {len(observations)} observation dates included")
        settings = report.settings
        self.period.configure(
            text=f"{report.start.isoformat()} to {report.end.isoformat()}\n"
            f"{settings.shoreline_buffer_m:g} m inset · ≥{settings.min_clear_percent:g}% clear · "
            f"NDVI ≥{settings.ndvi_threshold:g}"
        )
        self.export_button.state(["!disabled"])
        if report.warnings:
            self.notes_button.grid()
        if not observations:
            message = "No Sentinel-2 observations were found in this date range."
            self.status.configure(text=message, fg=MUTED)
            self.detail.configure(text=message)
            return

        for index, item in enumerate(observations):
            status = "Low clear area" if item.status == "Insufficient clear area" else item.status
            self.table.insert("", "end", iid=str(index),
                              values=(item.date.isoformat(), percent(item.coverage_percent, decimals=2),
                                      percent(item.clear_percent), status),
                              tags=("alternate",) if index % 2 else ())
        if eligible:
            initial_index = eligible[-1]
            message = "Analysis complete. Select a date to inspect its image and quality mask."
        else:
            initial_index = next((i for i in range(len(observations) - 1, -1, -1)
                                  if observations[i].clear_percent is not None), len(observations) - 1)
            message = "No dates met the quality threshold. Select a date to inspect its result."
        self.timeline.set_frames([
            (index, item.date.strftime("%b %d, %Y"))
            for index, item in enumerate(observations) if item.has_preview
        ], selected=initial_index)
        self.status.configure(text=message, fg=MUTED)
        self._seek_observation(initial_index)

    def _seek_observation(self, index: int):
        if self.report is None or not 0 <= index < len(self.report.observations):
            return
        row = str(index)
        if self.table.selection() != (row,):
            self.table.selection_set(row)
        self.table.focus(row)
        self.table.see(row)
        self._show_observation(index)

    def _select_date(self, _event=None):
        selection = self.table.selection()
        if self.report is not None and selection:
            self._show_observation(int(selection[0]))

    def _show_observation(self, index):
        item = self.report.observations[index]
        self.timeline.select(index)
        if self.selected is not item:
            self._view_date(item)

    def _view_date(self, item: Observation | None):
        self.selected = item
        self.true_color = None
        self.detection_mask = None
        self.pan_position = None
        self.touchpad_delta = 0
        if item is None:
            self.zoom_level = 0
            self.map_center = (0.5, 0.5)
            self.preview_title.configure(text="Satellite preview")
            self.preview_subtitle.configure(text="Select an observation to inspect its image.")
        else:
            self.preview_title.configure(text=item.date.strftime("%b %d, %Y"))
            subtitle = "Sentinel‑2 imagery unavailable"
            if item.clear_percent is not None:
                coverage = (
                    f"{percent(item.coverage_percent, decimals=2)} candidate cover"
                    if item.coverage_percent is not None else "Low clear area"
                )
                subtitle = f"{coverage} · {percent(item.clear_percent)} clear"
            self.detail.configure(text=item.detail or item.status)
            rgb = item.image
            classes = item.classes
            if rgb is not None:
                self.true_color = sentinel_image(rgb)
            if classes is not None:
                self.detection_mask = Image.fromarray(classes)
            if rgb is None and item.has_preview:
                subtitle += " · Sentinel‑2 true color unavailable"
            self.preview_subtitle.configure(text=subtitle)
        self._update_layer()

    def _update_layer(self):
        caption = "Sentinel‑2 · 10 m pixels"
        if self.imagery.get() == "aerial":
            try:
                if self.aerial is None:
                    self.aerial = load_aerial()
                if self.report is not None and self.aerial.bounds != self.report.bounds:
                    raise ValueError("Aerial and Sentinel‑2 extents differ.")
            except (OSError, ValueError, TypeError, KeyError):
                self.imagery.set("sentinel")
                caption = "Detailed aerial unavailable. Showing Sentinel‑2."
            else:
                caption = f"Aerial reference · {self.aerial.caption}"
        self.source_caption.configure(text=caption)
        self.detections_button.state(["!disabled" if self.detection_mask is not None else "disabled"])
        if self._map_overlay() is not None:
            self.legend.grid()
        else:
            self.legend.grid_remove()
        self._sync_zoom_controls()
        self._schedule_map()

    def _toggle_expanded(self):
        self.expanded = not self.expanded
        if self.expanded:
            self.date_panel.grid_remove()
            self.results_panel.grid_remove()
            self.preview_panel.grid_configure(column=0, columnspan=2)
            self.expand_map.configure(text="Restore layout")
        else:
            self.preview_panel.grid_configure(column=1, columnspan=1)
            self.date_panel.grid()
            self.results_panel.grid()
            self.expand_map.configure(text="Expand map")

    def _escape_map(self, _event):
        if self.expanded:
            self._toggle_expanded()

    def _map_basemap(self):
        if self.imagery.get() == "aerial" and self.aerial is not None:
            return self.aerial.image
        return self.true_color

    def _map_overlay(self):
        return self.detection_mask if self.show_detections.get() else None

    def _map_image(self):
        return self._map_basemap() or self._map_overlay()

    def _map_view(self, image):
        size = (self.canvas.winfo_width(), self.canvas.winfo_height())
        fit = min((pixels - 16) / source for pixels, source in zip(size, image.size))
        return size, fit

    def _sync_zoom_controls(self):
        available = self._map_image() is not None
        can_pan = available and self.zoom_level > 0
        zoom = f"{MAP_ZOOM_STEP ** self.zoom_level:.1f}".removesuffix(".0")
        self.zoom_readout.configure(text=f"{zoom}×" if available else "—")
        for button, enabled in (
            (self.zoom_out, can_pan),
            (self.zoom_in, available and self.zoom_level < MAX_MAP_ZOOM_LEVEL),
            (self.fit_map, can_pan),
        ):
            button.state(["!disabled" if enabled else "disabled"])
        self.canvas.configure(cursor="fleur" if can_pan else "")

    def _double_click_zoom(self, event):
        self.pan_position = None
        self._zoom_map(1, (event.x, event.y))

    def _wheel_zoom(self, event, *, touchpad=False):
        x = event.x_root - self.canvas.winfo_rootx()
        y = event.y_root - self.canvas.winfo_rooty()
        if not (0 <= x < self.canvas.winfo_width() and 0 <= y < self.canvas.winfo_height()):
            self.touchpad_delta = 0
            return
        delta = event.delta
        if touchpad:
            _, vertical = self.root.tk.call("::tk::PreciseScrollDeltas", delta)
            delta = int(vertical)
            if self.touchpad_delta * delta < 0:
                self.touchpad_delta = 0
            self.touchpad_delta += delta
            if abs(self.touchpad_delta) < 40:
                return "break"
            delta, self.touchpad_delta = self.touchpad_delta, 0
        if delta:
            self._zoom_map(1 if delta > 0 else -1, (x, y))
        return "break"

    def _zoom_map(self, direction, anchor=None):
        image = self._map_image()
        level = max(0, min(MAX_MAP_ZOOM_LEVEL, self.zoom_level + direction))
        if image is None or level == self.zoom_level:
            return
        size, fit = self._map_view(image)
        if fit <= 0:
            return
        before = fit * MAP_ZOOM_STEP ** self.zoom_level
        after = fit * MAP_ZOOM_STEP ** level
        center = clamp_map_center(self.map_center, image.size, size, before)
        if anchor is not None:
            # Keep the source point under the cursor fixed until it reaches an image edge.
            center = tuple(
                coordinate + (pointer - viewport / 2) * (1 / before - 1 / after) / source
                for coordinate, pointer, viewport, source in zip(center, anchor, size, image.size)
            )
        self.zoom_level = level
        self.map_center = clamp_map_center(center, image.size, size, after)
        self._sync_zoom_controls()
        self._schedule_map()

    def _fit_map(self):
        self.zoom_level = 0
        self.map_center = (0.5, 0.5)
        self.pan_position = None
        self.touchpad_delta = 0
        self._sync_zoom_controls()
        self._schedule_map()

    def _start_pan(self, event):
        if self.zoom_level > 0 and self._map_image() is not None:
            self.pan_position = (event.x, event.y)

    def _pan_map(self, event):
        image = self._map_image()
        if self.pan_position is None or image is None:
            return
        position = (event.x, event.y)
        previous, self.pan_position = self.pan_position, position
        size, fit = self._map_view(image)
        if fit <= 0:
            return
        scale = fit * MAP_ZOOM_STEP ** self.zoom_level
        center = clamp_map_center(self.map_center, image.size, size, scale)
        center = tuple(
            coordinate + (start - end) / (scale * source)
            for coordinate, start, end, source in zip(center, previous, position, image.size)
        )
        self.map_center = clamp_map_center(center, image.size, size, scale)
        self._schedule_map()

    def _stop_pan(self, _event):
        self.pan_position = None

    def _schedule_map(self, _event=None):
        if self.pending_draw is None:
            self.pending_draw = self.root.after(16, self._draw_map)

    def _draw_map(self):
        self.pending_draw = None
        self.canvas.delete("all")
        self.map_photo = None
        width = self.canvas.winfo_width()
        height = self.canvas.winfo_height()
        if width < 50 or height < 50:
            return
        base = self._map_basemap()
        mask = self._map_overlay()
        image = base or mask
        if image is None:
            message = "Satellite preview will appear here" if self.selected is None else "No preview for this observation"
            if self.detection_mask is not None:
                message = "Turn on Detections to see the observation mask."
            self.canvas.create_text(width / 2, height / 2, text=message, fill=HEADER_MUTED,
                                    font=(FONT, 11), width=width - 32, justify="center")
            return

        size, fit = self._map_view(image)
        scale = fit * MAP_ZOOM_STEP ** self.zoom_level
        viewport = render_map(base, mask, size, self.map_center, scale)
        self.map_photo = ImageTk.PhotoImage(viewport, master=self.root)
        self.canvas.create_image(0, 0, image=self.map_photo, anchor="nw")

        bounds = self.report.bounds if self.report is not None else self.aerial.bounds if self.aerial else None
        if bounds is not None:
            xmin, _, xmax, _ = bounds
            extent = xmax - xmin
            if extent > 0 and math.isfinite(extent) and width >= 175 and height >= 80:
                self._draw_scale(width, height, scale * image.width / extent)

    def _draw_scale(self, width, height, pixels_per_meter):
        available_meters = min(96, width / 4) / pixels_per_meter
        magnitude = 10 ** math.floor(math.log10(available_meters))
        meters = max(unit * magnitude for unit in (1, 2, 5) if unit * magnitude <= available_meters)
        length = meters * pixels_per_meter
        caption = f"{meters / 1000:g} km" if meters >= 1000 else f"{meters:g} m"
        x, y = 13, height - 15
        self.canvas.create_rectangle(x - 6, y - 21, x + max(50, length) + 6, y + 8,
                                     fill=MAP, outline="")
        self.canvas.create_text(x, y - 5, text=caption, fill=PAPER, font=(FONT, 8), anchor="sw")
        self.canvas.create_line(x, y - 3, x, y, x + length, y, x + length, y - 3, fill=PAPER)

    def _export(self):
        report = self.report
        if report is None:
            return
        filename = filedialog.asksaveasfilename(
            parent=self.root,
            title="Save vegetation observations",
            defaultextension=".csv",
            initialfile=f"lady-bird-lake_{report.start.isoformat()}_{report.end.isoformat()}.csv",
            filetypes=(("CSV files", "*.csv"), ("All files", "*.*")),
        )
        if filename:
            try:
                write_csv(report, Path(filename))
            except OSError as error:
                messagebox.showerror("Unable to save CSV", str(error), parent=self.root)
            else:
                self.status.configure(text=f"Saved {Path(filename).name}", fg=MUTED)

    def _save_video(self):
        report = self.report
        if report is None or self.active_job is not None:
            return
        total = sum(item.has_preview for item in report.observations)
        if not total:
            return

        self.timeline.stop()
        aerial = self.aerial if self.imagery.get() == "aerial" else None
        speed = self.timeline.speed
        viewport = (self.map_center, MAP_ZOOM_STEP ** self.zoom_level)
        filename = filedialog.asksaveasfilename(
            parent=self.root,
            title="Save timelapse video",
            defaultextension=".mp4",
            initialfile=f"lady-bird-lake_timelapse_{report.start.isoformat()}_{report.end.isoformat()}.mp4",
            filetypes=(("MP4 video", "*.mp4"),),
        )
        if not filename:
            return
        path = Path(filename)
        if path.suffix.lower() != ".mp4":
            messagebox.showerror("Unable to save video", "Choose a filename ending in .mp4.", parent=self.root)
            return

        self.active_job = "video"
        self.timeline.set_exporting(True)
        self.run_button.state(["disabled"])
        self.video_feedback.grid()
        self.video_progress.grid()
        self._show_video_progress((0, total))
        worker = Thread(target=self._run_video_worker, args=(report, path, aerial, speed, viewport), daemon=True)
        try:
            worker.start()
        except RuntimeError as error:
            self._finish_video("error", str(error))
            return
        self.root.after(80, self._poll_worker, self._show_video_progress, self._finish_video)

    def _run_video_worker(
        self,
        report: Report,
        path: Path,
        aerial: AerialImage | None,
        speed: float,
        viewport: tuple[tuple[float, float], float],
    ):
        try:
            export_video(report, path, aerial=aerial, speed=speed, viewport=viewport,
                         progress=lambda done, total: self.events.put(("progress", (done, total))))
        except Exception as error:
            self.events.put(("error", str(error).strip() or type(error).__name__))
        else:
            self.events.put(("complete", None))

    def _show_video_progress(self, count: tuple[int, int]):
        done, total = count
        message = "Finishing video…" if done == total else f"Saving video ({done}/{total})"
        self.video_progress.configure(value=done, maximum=total)
        self.video_status.configure(text=message, fg=MUTED)

    def _finish_video(self, kind, value):
        self.active_job = None
        self.timeline.set_exporting(False)
        self.run_button.state(["!disabled"])
        self.video_progress.grid_remove()
        if kind == "error":
            self.video_status.configure(text="Video save failed", fg=ERROR)
            messagebox.showerror("Unable to save video", value, parent=self.root)
        else:
            self.video_status.configure(text="Video saved", fg=MUTED)

    def _close(self):
        if self.active_job == "video":
            messagebox.showinfo("Saving video", "Keep the calculator open until the video finishes saving.",
                                parent=self.root)
            return
        self.root.destroy()

    def _show_settings(self):
        window = tk.Toplevel(self.root)
        window.title("Analysis settings")
        window.transient(self.root)
        window.resizable(False, False)
        content = tk.Frame(window, bg=PAPER, padx=16, pady=14)
        content.pack(fill="both", expand=True)
        content.grid_columnconfigure(0, weight=1)
        specs = (
            ("min_clear_percent", "Minimum clear area (%)"),
            ("shoreline_buffer_m", "Shoreline inset (meters)"),
            ("ndvi_threshold", "NDVI threshold (0 to 1)"),
        )
        values = {}
        entries = []
        for row, (name, title) in enumerate(specs):
            variable = tk.StringVar(window, value=f"{getattr(self.settings, name):g}")
            values[name] = variable
            label(content, title).grid(row=row, column=0, sticky="w", pady=4)
            entry = ttk.Entry(content, textvariable=variable, width=11, font=(FONT, 10))
            entry.grid(row=row, column=1, sticky="e", padx=(16, 0), pady=4)
            entries.append(entry)
        label(content, "A 0 m inset includes the full mapped lake boundary.", size=9,
              color=MUTED).grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 6))
        feedback = label(content, color=ERROR, size=9, wraplength=330)
        feedback.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        buttons = tk.Frame(content, bg=PAPER)
        buttons.grid(row=5, column=0, columnspan=2, sticky="ew")
        buttons.grid_columnconfigure(1, weight=1)

        def restore_defaults():
            defaults = Settings()
            for name, variable in values.items():
                variable.set(f"{getattr(defaults, name):g}")
            feedback.configure(text="")

        def save(_event=None):
            try:
                numbers = {name: float(value.get()) for name, value in values.items()}
            except ValueError:
                feedback.configure(text="Enter a number in each field.")
                return
            try:
                self.settings = Settings(**numbers)
            except ValueError as error:
                feedback.configure(text=str(error))
                return
            self.status.configure(text="Settings saved for the next analysis.", fg=MUTED)
            window.destroy()

        ttk.Button(buttons, text="Restore defaults", command=restore_defaults).grid(row=0, column=0)
        ttk.Button(buttons, text="Cancel", command=window.destroy).grid(row=0, column=2, padx=(0, 6))
        ttk.Button(buttons, text="Save settings", style="Run.TButton", command=save).grid(row=0, column=3)
        window.bind("<Return>", save)
        window.bind("<Escape>", lambda _event: window.destroy())
        window.grab_set()
        entries[0].focus_set()

    def _show_method(self):
        settings = self.settings if self.report is None else self.report.settings
        method = (
            "For each observation date, the calculator identifies clear Sentinel-2 pixels "
            f"inside the lake boundary, excluding a {settings.shoreline_buffer_m:g} m shoreline buffer. "
            "The clear percentage is the share of the remaining analysis area with usable imagery. "
            f"A date needs at least {settings.min_clear_percent:g}% clear area to enter the mean.\n\n"
            "Candidate coverage is the percentage of clear analysis pixels with a Normalized "
            f"Difference Vegetation Index (NDVI) of at least {settings.ndvi_threshold:g}, near-infrared "
            f"reflectance of at least {MIN_NIR * 100:g}%, and nonnegative red reflectance. "
            "Each included date contributes one percentage to the arithmetic mean. "
            "Dates without usable imagery and dates below the clear-area threshold contribute no value. "
            "Observation dates use Austin local time.\n\n"
            "The result estimates the area with a spectral signal consistent with vegetation at or "
            "above the surface. Algae, mixed pixels, and other surface conditions can affect it. "
            "Submerged plants may be missed. Field observations on the lake would be needed "
            "to calibrate these thresholds."
        )
        messagebox.showinfo("Calculation method", method, parent=self.root)

    def _show_notices(self):
        if self.report is not None and self.report.warnings:
            messagebox.showinfo("Analysis notes", "\n\n".join(self.report.warnings), parent=self.root)


def main():
    root = tk.Tk()
    LakeCalculator(root)
    root.mainloop()


if __name__ == "__main__":
    main()
