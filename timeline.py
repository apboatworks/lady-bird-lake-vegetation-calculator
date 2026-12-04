"""Playback controls for dated satellite previews."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import tkinter as tk
from tkinter import ttk

from map_render import FRAME_MILLISECONDS


class Timeline(tk.Frame):
    """Step through previews in the order supplied by the report."""

    _SPEEDS = {"0.5×": 0.5, "1×": 1, "2×": 2, "4×": 4}

    def __init__(self, parent: tk.Misc, on_frame: Callable[[int], None], on_save: Callable[[], None]):
        style = ttk.Style(parent)
        background = style.lookup("TButton", "background")
        foreground = style.lookup("TButton", "foreground")
        accent = style.lookup("Run.TButton", "background")
        border = style.lookup("TButton", "bordercolor")
        super().__init__(parent, background=background)

        style.configure("Timeline.TLabel", background=background, foreground=foreground,
                        font=("Segoe UI", 9))
        style.configure("Title.Timeline.TLabel", font=("Segoe UI", 9, "bold"))
        style.configure("Timeline.TButton", padding=(5, 3), font=("Segoe UI", 9))
        style.configure("Timeline.Run.TButton", padding=(7, 3), font=("Segoe UI", 9, "bold"))
        style.configure("Timeline.TCombobox", padding=(4, 2))
        style.configure("Timeline.Horizontal.TScale", background=accent, troughcolor=border,
                        lightcolor=accent, darkcolor=accent, bordercolor=background,
                        sliderlength=13)
        style.map("Timeline.Horizontal.TScale", background=[("disabled", border)])

        self._on_frame = on_frame
        self._frames: tuple[tuple[int, str], ...] = ()
        self._positions: dict[int, int] = {}
        self._position: int | None = None
        self._playing = False
        self._exporting = False
        self._start_at_beginning = True
        self._timer: str | None = None
        self._speed = tk.StringVar(master=self, value="1×")
        self._slider_value = tk.DoubleVar(master=self)
        self.grid_columnconfigure(0, weight=1)

        transport = tk.Frame(self, background=background)
        transport.grid(sticky="ew")
        transport.grid_columnconfigure(4, weight=1)
        ttk.Label(transport, text="Timelapse", style="Title.Timeline.TLabel").grid(
            row=0, column=0, padx=(0, 8), sticky="w"
        )
        self._previous = ttk.Button(transport, text="‹ Prev", width=6, style="Timeline.TButton",
                                    command=lambda: self._step(-1))
        self._play = ttk.Button(transport, width=7, style="Timeline.Run.TButton",
                                command=self._toggle_play)
        self._next = ttk.Button(transport, text="Next ›", width=6, style="Timeline.TButton",
                                command=lambda: self._step(1))
        for column, button in enumerate((self._previous, self._play, self._next), start=1):
            button.grid(row=0, column=column, padx=(0, 3))
            button.bind("<Return>", lambda event: event.widget.invoke())

        ttk.Label(transport, text="Speed", style="Timeline.TLabel").grid(
            row=0, column=5, padx=(4, 4)
        )
        self._speed_menu = ttk.Combobox(
            transport, textvariable=self._speed, values=tuple(self._SPEEDS), width=4,
            state="readonly", font=("Segoe UI", 9), style="Timeline.TCombobox",
        )
        self._speed_menu.grid(row=0, column=6)
        self._speed_menu.bind("<<ComboboxSelected>>", self._change_speed)

        scrub_row = tk.Frame(self, background=background)
        scrub_row.grid(sticky="ew", pady=(4, 0))
        scrub_row.grid_columnconfigure(0, weight=1)
        self._scrubber = ttk.Scale(
            scrub_row, from_=0, to=1, length=90, orient="horizontal", variable=self._slider_value,
            command=self._scrub, style="Timeline.Horizontal.TScale",
        )
        self._scrubber.grid(row=0, column=0, sticky="ew")
        self._scrubber.bind("<Button-1>", self._scrub_pointer)
        self._scrubber.bind("<B1-Motion>", self._scrub_pointer)
        self._scrubber.bind("<space>", self._toggle_from_keyboard)
        self._caption = ttk.Label(scrub_row, style="Timeline.TLabel", anchor="e", width=24)
        self._caption.grid(row=0, column=1, padx=(8, 0))
        self._save = ttk.Button(scrub_row, text="Save video", style="Timeline.TButton", command=on_save)
        self._save.grid(row=0, column=2, padx=(8, 0))
        self._save.bind("<Return>", lambda event: event.widget.invoke())
        self._refresh()

    @property
    def speed(self) -> float:
        return self._SPEEDS[self._speed.get()]

    def set_exporting(self, exporting: bool):
        self._exporting = exporting
        self.stop()

    def set_frames(self, frames: Sequence[tuple[int, str]], selected: int | None = None):
        """Replace the available frames without calling the selection callback."""
        self._cancel_timer()
        self._playing = False
        self._start_at_beginning = True
        self._frames = tuple(frames)
        self._positions = {key: position for position, (key, _) in enumerate(self._frames)}
        self._scrubber.configure(to=max(1, len(self._frames) - 1))
        first = 0 if self._frames else None
        self._set_position(first if selected is None else self._positions.get(selected))

    def select(self, key: int):
        """Sync an external selection, pausing if it changes the current frame."""
        position = self._positions.get(key)
        if position != self._position:
            self._cancel_timer()
            self._playing = False
            self._start_at_beginning = False
            self._set_position(position)

    def stop(self):
        """Pause on the current frame."""
        self._cancel_timer()
        self._playing = False
        self._refresh()

    def destroy(self):
        self._cancel_timer()
        super().destroy()

    def _set_position(self, position: int | None, *, notify: bool = False):
        changed = position != self._position
        self._position = position
        self._slider_value.set(0 if position is None else position)
        self._refresh()
        if notify and changed and position is not None:
            self._on_frame(self._frames[position][0])

    def _refresh(self):
        size = len(self._frames)
        current = self._position
        can_export = bool(size) and not self._exporting
        can_play = size > 1 and not self._exporting
        self._play.state(["!disabled" if can_play else "disabled"])
        self._scrubber.state(["!disabled" if can_play else "disabled"])
        self._speed_menu.state(["!disabled" if can_export else "disabled"])
        self._save.state(["!disabled" if can_export else "disabled"])
        self._previous.state(["!disabled" if can_play and current is not None and current > 0
                              else "disabled"])
        self._next.state(["!disabled" if can_export and (current is None or current < size - 1)
                          else "disabled"])

        if self._playing:
            play_label = "Pause"
        elif can_play and current == size - 1 and not self._start_at_beginning:
            play_label = "Replay"
        else:
            play_label = "Play"
        self._play.configure(text=play_label)
        if current is not None:
            self._caption.configure(text=f"{self._frames[current][1]}  ·  {current + 1} / {size}")
        else:
            self._caption.configure(text=f"{size} frames" if size else "No frames")

    def _step(self, direction: int):
        if self._exporting or not self._frames:
            return
        self._cancel_timer()
        self._playing = False
        self._start_at_beginning = False
        position = 0 if self._position is None else self._position + direction
        self._set_position(min(max(0, position), len(self._frames) - 1), notify=True)

    def _scrub(self, value: str | float):
        if self._exporting or len(self._frames) < 2:
            return
        self._cancel_timer()
        self._playing = False
        self._start_at_beginning = False
        position = min(max(0, round(float(value))), len(self._frames) - 1)
        self._set_position(position, notify=True)

    def _scrub_pointer(self, event: tk.Event):
        if not self._scrubber.instate(["disabled"]):
            self._scrubber.focus_set()
            self._scrub(self._scrubber.get(event.x, event.y))
        return "break"

    def _toggle_from_keyboard(self, _event: tk.Event):
        self._toggle_play()
        return "break"

    def _toggle_play(self):
        if self._playing:
            self.stop()
        elif not self._exporting and len(self._frames) > 1:
            self._playing = True
            start_at_beginning = self._start_at_beginning
            self._start_at_beginning = False
            if start_at_beginning or self._position is None or self._position == len(self._frames) - 1:
                self._set_position(0, notify=True)
            else:
                self._refresh()
            self._schedule()

    def _cancel_timer(self):
        if self._timer is not None:
            self.after_cancel(self._timer)
            self._timer = None

    def _schedule(self):
        if self._playing and self._timer is None:
            interval = round(FRAME_MILLISECONDS / self.speed)
            self._timer = self.after(interval, self._advance)

    def _change_speed(self, _event: tk.Event):
        self._cancel_timer()
        self._schedule()

    def _advance(self):
        self._timer = None
        assert self._position is not None
        position = self._position + 1
        self._playing = position < len(self._frames) - 1
        self._set_position(position, notify=True)
        self._schedule()
