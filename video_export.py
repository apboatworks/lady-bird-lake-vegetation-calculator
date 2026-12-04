"""Create an MP4 of the dated Sentinel-2 detection previews."""

from __future__ import annotations

from collections.abc import Callable
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageFont

from aerial import AerialImage
from calculator import Observation, Report
from map_render import CLASS_COLORS, FRAME_MILLISECONDS, MAP, render_map, sentinel_image
from mp4_windows import Mp4Writer


VIDEO_SIZE = (1440, 1080)
VIDEO_FPS = 20
HEADER_HEIGHT = 126
FOOTER_HEIGHT = 86
MAP_SIZE = (VIDEO_SIZE[0], VIDEO_SIZE[1] - HEADER_HEIGHT - FOOTER_HEIGHT)
MARGIN = 46
HEADER = "#123745"
MUTED = "#b9d4dc"
FOOTER_TOP = VIDEO_SIZE[1] - FOOTER_HEIGHT


def _font(size: int, *, bold: bool = False):
    windows_fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    try:
        return ImageFont.truetype(str(windows_fonts / ("segoeuib.ttf" if bold else "segoeui.ttf")), size)
    except OSError:
        return ImageFont.load_default(size=size)


class FrameRenderer:
    def __init__(self, aerial: AerialImage | None, viewport):
        self.aerial = aerial
        self.center, self.zoom = viewport
        self.title_font = _font(26, bold=True)
        self.date_font = _font(44, bold=True)
        self.small_font = _font(22)

    def render(self, observation: Observation, index: int, count: int) -> Image.Image:
        if self.aerial is None:
            rgb = observation.image
            base = sentinel_image(rgb) if rgb is not None else None
            source = "Copernicus Sentinel-2 · 10 m pixels"
        else:
            base = self.aerial.image
            source = f"Aerial reference · {self.aerial.caption}"
        classes = observation.classes
        mask = Image.fromarray(classes) if classes is not None else None
        primary = base or mask
        scale = self.zoom * min(
            (visible - 20) / pixels for visible, pixels in zip(MAP_SIZE, primary.size)
        )
        map_image = render_map(base, mask, MAP_SIZE, self.center, scale)

        frame = Image.new("RGB", VIDEO_SIZE, MAP)
        if map_image.mode == "RGBA":
            frame.paste(map_image, (0, HEADER_HEIGHT), map_image)
        else:
            frame.paste(map_image, (0, HEADER_HEIGHT))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((0, 0, VIDEO_SIZE[0], HEADER_HEIGHT - 1), fill=HEADER)
        draw.text((MARGIN, 17), "LADY BIRD LAKE", fill=MUTED, font=self.title_font)
        draw.text((MARGIN, 49), observation.date.strftime("%b %d, %Y"),
                  fill="white", font=self.date_font)
        right = VIDEO_SIZE[0] - MARGIN
        draw.text((right, 32), f"FRAME {index} / {count}", fill=MUTED,
                  font=self.title_font, anchor="rt")
        if observation.clear_percent is not None:
            clear = f"{observation.clear_percent:.1f}% of analysis area clear"
            draw.text((right, 79), clear, fill="white", font=self.small_font, anchor="rt")

        draw.rectangle((0, FOOTER_TOP, VIDEO_SIZE[0], VIDEO_SIZE[1]), fill=HEADER)
        if mask is None:
            draw.text((MARGIN, FOOTER_TOP + 11), "Detection mask unavailable for this date",
                      fill="white", font=self.small_font)
        else:
            left = MARGIN
            for value, label in (
                (2, "Vegetation candidate"), (3, "Obscured / no data"), (4, "Shoreline buffer"),
            ):
                color = tuple(int(channel) for channel in CLASS_COLORS[value, :3])
                draw.rectangle((left, FOOTER_TOP + 16, left + 15, FOOTER_TOP + 31), fill=color)
                draw.text((left + 26, FOOTER_TOP + 10), label, fill="white", font=self.small_font)
                left += 58 + int(draw.textlength(label, font=self.small_font))
        draw.text((MARGIN, FOOTER_TOP + 49), source, fill=MUTED, font=self.small_font)
        credit = f"Contains modified Copernicus Sentinel data {observation.date.year}"
        draw.text((right, FOOTER_TOP + 49), credit, fill=MUTED, font=self.small_font, anchor="rt")
        return frame


def export_video(
    report: Report,
    path: str | Path,
    *,
    aerial: AerialImage | None = None,
    speed: float = 1.0,
    viewport: tuple[tuple[float, float], float] = ((0.5, 0.5), 1.0),
    progress: Callable[[int, int], None] | None = None,
) -> None:
    """Export all available date previews and replace the destination after encoding."""
    frames = sorted(
        (obs for obs in report.observations if obs.has_preview), key=lambda obs: obs.date,
    )
    if not frames:
        raise ValueError("Analyze a date range with imagery before saving a video.")
    if not math.isfinite(speed) or speed <= 0:
        raise ValueError("Playback speed must be positive.")
    if aerial is not None and aerial.bounds != report.bounds:
        raise ValueError("The aerial reference does not match the analysis extent.")
    destination = Path(path)
    renderer = FrameRenderer(aerial, viewport)
    repeats_per_frame = VIDEO_FPS * FRAME_MILLISECONDS / (speed * 1000)

    with TemporaryDirectory(prefix=".lake-video-", dir=destination.parent) as folder:
        pending = Path(folder) / "timelapse.mp4"
        with Mp4Writer(pending, *VIDEO_SIZE, VIDEO_FPS) as writer:
            previous = 0
            for index, observation in enumerate(frames, start=1):
                total = round(index * repeats_per_frame)
                repeats = max(1, total - previous)
                frame = renderer.render(observation, index, len(frames))
                writer.write_rgb(frame.tobytes(), repeats)
                previous = total
                if progress is not None:
                    progress(index, len(frames))
        if not pending.is_file() or not pending.stat().st_size:
            raise RuntimeError("The video encoder did not produce an MP4.")
        pending.replace(destination)
