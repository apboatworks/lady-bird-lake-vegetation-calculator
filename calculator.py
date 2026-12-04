"""Estimate visible vegetation-like cover from free Sentinel-2 imagery."""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import zlib
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from pathlib import Path
from statistics import mean
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import numpy as np
import rasterio
from rasterio.errors import RasterioError
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_geom
from shapely.geometry import mapping, shape


CATALOG = "https://earth-search.aws.element84.com/v1/search"
COLLECTION = "sentinel-2-c1-l2a"
ASSET_HOST = "e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com"
ASSET_PATH = re.compile(rf"/{COLLECTION}/(?:[A-Za-z0-9_-]+/)+[A-Za-z0-9_-]+\.tif")
ARCHIVE_START = date(2015, 6, 27)
LAKE_PATH = Path(__file__).resolve().parent / "data" / "lady-bird-lake.geojson"
AUSTIN = ZoneInfo("America/Chicago")
CRS = "EPSG:32614"
PIXEL_M = 10
MIN_NIR = 0.07
CONTEXT_M = 150
USABLE_SCL = (4, 5, 6)


@dataclass(frozen=True)
class Settings:
    ndvi_threshold: float = 0.35
    min_clear_percent: float = 80.0
    shoreline_buffer_m: float = 10.0

    def __post_init__(self):
        if not 0 <= self.ndvi_threshold <= 1:
            raise ValueError("NDVI threshold must be between 0 and 1.")
        if not 0 < self.min_clear_percent <= 100:
            raise ValueError("Minimum clear area must be greater than 0 and at most 100%.")
        if not math.isfinite(self.shoreline_buffer_m) or self.shoreline_buffer_m < 0:
            raise ValueError("Shoreline buffer must be a finite, nonnegative distance.")


@dataclass(frozen=True)
class Observation:
    date: date
    status: str
    coverage_percent: float | None
    clear_percent: float | None
    vegetation_area_m2: float | None
    clear_area_m2: float | None
    scene_ids: tuple[str, ...]
    detail: str = ""
    _shape: tuple[int, int] = field(default=(0, 0), repr=False)
    _image: bytes | None = field(default=None, repr=False)
    _classes: bytes | None = field(default=None, repr=False)

    @property
    def has_preview(self) -> bool:
        return self._image is not None or self._classes is not None

    @property
    def image(self) -> np.ndarray | None:
        if self._image is not None:
            return np.frombuffer(zlib.decompress(self._image), dtype=np.uint8).reshape(
                *self._shape, 3
            )
        return None

    @property
    def classes(self) -> np.ndarray | None:
        if self._classes is not None:
            return np.frombuffer(zlib.decompress(self._classes), dtype=np.uint8).reshape(
                self._shape
            )
        return None


@dataclass(frozen=True)
class MonthlyCoverage:
    month: date
    acquisition_dates: int
    usable_dates: int
    mean_percent: float | None


@dataclass
class Report:
    start: date
    end: date
    settings: Settings
    observations: list[Observation]
    mean_percent: float | None
    lake_area_m2: float
    analysis_area_m2: float
    bounds: tuple[float, float, float, float]
    warnings: tuple[str, ...] = ()

    def monthly_breakdown(self) -> list[MonthlyCoverage]:
        """Summarize every Austin calendar month in the requested range."""
        observations_by_month = defaultdict(list)
        for observation in self.observations:
            observations_by_month[observation.date.replace(day=1)].append(observation)

        summaries = []
        month = self.start.replace(day=1)
        final_month = self.end.replace(day=1)
        while month <= final_month:
            observations = observations_by_month[month]
            coverage = [
                observation.coverage_percent for observation in observations
                if observation.coverage_percent is not None
            ]
            summaries.append(MonthlyCoverage(
                month, len(observations), len(coverage), mean(coverage) if coverage else None,
            ))
            if month == final_month:
                break
            year_offset, next_month = divmod(month.month, 12)
            month = date(month.year + year_offset, next_month + 1, 1)
        return summaries


@dataclass
class Grid:
    bounds: tuple[float, float, float, float]
    search_bounds: tuple[float, float, float, float]
    transform: rasterio.Affine
    lake_area_m2: float
    lake: np.ndarray
    eligible: np.ndarray
    context: np.ndarray


def _lake_grid(settings: Settings) -> Grid:
    features = json.loads(LAKE_PATH.read_text(encoding="utf-8"))["features"]
    geometry = features[0]["geometry"]
    lake = shape(transform_geom("EPSG:4326", CRS, geometry))
    interior = lake.buffer(-settings.shoreline_buffer_m)
    context = lake.buffer(CONTEXT_M)
    xmin, ymin, xmax, ymax = context.bounds
    west = math.floor(xmin / PIXEL_M) * PIXEL_M
    south = math.floor(ymin / PIXEL_M) * PIXEL_M
    east = math.ceil(xmax / PIXEL_M) * PIXEL_M
    north = math.ceil(ymax / PIXEL_M) * PIXEL_M
    transform = from_origin(west, north, PIXEL_M, PIXEL_M)
    size = ((north - south) // PIXEL_M, (east - west) // PIXEL_M)

    def mask(polygon):
        return geometry_mask(
            [mapping(polygon)], out_shape=size, transform=transform, invert=True
        )

    if interior.is_empty:
        raise ValueError("The shoreline buffer excludes the entire lake.")
    lake_pixels = mask(lake)
    eligible = mask(interior) & lake_pixels
    if not eligible.any():
        raise ValueError("The shoreline buffer leaves no 10 m pixels to analyze.")
    return Grid(
        (west, south, east, north),
        shape(geometry).bounds,
        transform,
        lake.area,
        lake_pixels,
        eligible,
        mask(context),
    )


def _local_date(item: dict) -> date:
    timestamp = item["properties"]["datetime"]
    return datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone(AUSTIN).date()


def _catalog_items(start: date, end: date, grid: Grid) -> dict[date, list[dict]]:
    if end < ARCHIVE_START:
        return {}
    first = datetime.combine(max(start, ARCHIVE_START), time.min, AUSTIN)
    last = datetime.combine(end, time.max, AUSTIN)
    interval = "/".join(point.astimezone(timezone.utc).isoformat() for point in (first, last))
    params = {
        "collections": COLLECTION,
        "bbox": ",".join(map(str, grid.search_bounds)),
        "datetime": interval,
        "limit": 100,
    }
    url = f"{CATALOG}?{urlencode(params)}"
    seen_pages = set()
    seen_items = set()
    days = defaultdict(list)
    try:
        while url:
            if not url.startswith(f"{CATALOG}?") or url in seen_pages:
                raise ValueError("Unexpected catalog pagination link.")
            seen_pages.add(url)
            request = Request(url, headers={"User-Agent": "LadyBirdLakeVegetationCalculator/1.0"})
            with urlopen(request, timeout=30) as response:
                page = json.load(response)
            for item in page["features"]:
                day = _local_date(item)
                if start <= day <= end and item["id"] not in seen_items:
                    days[day].append(item)
                    seen_items.add(item["id"])
            url = next((link["href"] for link in page["links"] if link["rel"] == "next"), None)
    except (URLError, OSError, KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(f"Could not search the free Sentinel-2 catalog. {exc}") from exc
    return days


def _asset_url(asset: dict) -> str:
    if not isinstance(asset, dict):
        raise ValueError("Unexpected Sentinel-2 imagery asset.")
    href = asset.get("href")
    media_type = asset.get("type")
    if not isinstance(href, str) or not isinstance(media_type, str):
        raise ValueError("Sentinel-2 imagery asset is missing its URL or media type.")
    if media_type.split(";", 1)[0].strip().lower() != "image/tiff":
        raise ValueError("Expected a Sentinel-2 GeoTIFF imagery asset.")

    url = urlsplit(href)
    if (
        url.scheme != "https"
        or url.netloc != ASSET_HOST
        or not ASSET_PATH.fullmatch(url.path)
        or href != f"https://{ASSET_HOST}{url.path}"
    ):
        raise ValueError("Unexpected Sentinel-2 imagery URL.")
    return href


def _read_asset(asset: dict, grid: Grid, *, rgb: bool = False) -> np.ndarray:
    height, width = grid.lake.shape
    with rasterio.open(_asset_url(asset), driver="GTiff") as source:
        with WarpedVRT(
            source, crs=CRS, transform=grid.transform, width=width, height=height,
            src_nodata=0, nodata=0, resampling=rasterio.enums.Resampling.nearest,
        ) as crop:
            if rgb:
                return crop.read((1, 2, 3)).transpose(1, 2, 0)
            return crop.read(1)


def _reflectance(raw: np.ndarray, asset: dict) -> np.ndarray:
    calibration = asset["raster:bands"][0]
    return raw.astype(np.float64) * calibration["scale"] + calibration["offset"]


def _classify(
    assets: dict, grid: Grid, settings: Settings
) -> tuple[np.ndarray, np.ndarray]:
    scl = _read_asset(assets["scl"], grid)
    valid = grid.eligible & np.isin(scl, USABLE_SCL)
    if not valid.any():
        return valid, valid.copy()
    red_dn = _read_asset(assets["red"], grid)
    nir_dn = _read_asset(assets["nir"], grid)
    valid &= (red_dn != 0) & (nir_dn != 0)
    red = _reflectance(red_dn, assets["red"])
    nir = _reflectance(nir_dn, assets["nir"])
    # For nonnegative red and bright NIR, NDVI has a positive denominator.
    candidate = (
        valid & (red >= 0) & (nir >= MIN_NIR)
        & ((nir - red) >= settings.ndvi_threshold * (nir + red))
    )
    return valid, candidate


def _observe(
    day: date, items: list[dict], grid: Grid, settings: Settings, previews: bool
) -> Observation:
    valid = np.zeros_like(grid.eligible)
    candidate = np.zeros_like(valid)
    scenes = []
    errors = []
    preview_errors = 0
    scene_ids = tuple(sorted(item["id"] for item in items))
    for item in items:
        try:
            scene_valid, scene_candidate = _classify(item["assets"], grid, settings)
        except (RasterioError, OSError, KeyError, IndexError, TypeError, ValueError) as exc:
            message = str(exc).partition("\n")[0] or type(exc).__name__
            errors.append(f"{item['id']} ({message})")
            continue
        scenes.append((int(scene_valid.sum()), item["id"], scene_valid, scene_candidate, item))

    if not scenes:
        return Observation(day, "Read error", None, None, None, None, scene_ids, " | ".join(errors))

    # Prefer the clearest lake view on overlap and fill gaps from other tiles or passes.
    scenes.sort(key=lambda scene: (-scene[0], scene[1]))
    image = np.zeros((*valid.shape, 3), dtype=np.uint8) if previews else None
    for _, _, scene_valid, scene_candidate, item in scenes:
        newly_clear = scene_valid & ~valid
        candidate |= scene_candidate & newly_clear
        valid |= scene_valid
        if image is not None:
            try:
                rgb = _read_asset(item["assets"]["visual"], grid, rgb=True)
                can_draw = grid.context & np.any(rgb != 0, axis=2)
                draw = can_draw & (newly_clear | ~np.any(image != 0, axis=2))
                image[draw] = rgb[draw]
            except (RasterioError, OSError, KeyError, ValueError):
                preview_errors += 1

    clear = int(valid.sum())
    flagged = int(candidate.sum())
    clear_percent = 100.0 * clear / int(grid.eligible.sum())
    status = "Included" if clear_percent >= settings.min_clear_percent else "Insufficient clear area"
    coverage = 100.0 * flagged / clear if status == "Included" else None
    detail = []
    if coverage is None:
        detail.append(f"Below the {settings.min_clear_percent:g}% clear-area requirement.")
    if errors:
        detail.append("Could not read imagery for " + " | ".join(errors))
    if preview_errors:
        detail.append(f"True-color imagery unavailable for {preview_errors} tile(s).")
    compressed_image = None
    compressed_classes = None
    if previews:
        classes = np.zeros(valid.shape, dtype=np.uint8)
        classes[grid.lake & ~grid.eligible] = 4
        classes[grid.eligible & ~valid] = 3
        classes[valid] = 1
        classes[candidate] = 2
        compressed_classes = zlib.compress(classes.tobytes(), level=3)
        if image is not None and image.any():
            compressed_image = zlib.compress(image.tobytes(), level=3)
    return Observation(
        day, status, coverage, clear_percent, flagged * PIXEL_M**2, clear * PIXEL_M**2,
        scene_ids, " ".join(detail), valid.shape, compressed_image, compressed_classes,
    )


def analyze(
    start: date,
    end: date,
    *,
    settings: Settings = Settings(),
    progress: Callable[[str], None] | None = None,
    previews: bool = True,
) -> Report:
    """Analyze the inclusive range in Austin calendar dates."""
    if start > end:
        raise ValueError("Start date must be on or before the end date.")
    if end == date.max:
        raise ValueError("End date is outside the supported calendar range.")
    observations = []
    with rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        GDAL_HTTP_CONNECTTIMEOUT="10",
        GDAL_HTTP_TIMEOUT="30",
        GDAL_HTTP_MAX_RETRY="2",
        GDAL_HTTP_RETRY_DELAY="1",
    ):
        # Initialize GDAL and its projection data on this analysis thread before
        # either the lake grid or the catalog search transforms coordinates.
        grid = _lake_grid(settings)
        if progress:
            progress("Searching the free Sentinel-2 catalog…")
        days = _catalog_items(start, end, grid)
        for index, (day, items) in enumerate(sorted(days.items()), start=1):
            if progress:
                progress(f"Reading imagery for {day.isoformat()} ({index} of {len(days)} dates)…")
            observations.append(_observe(day, items, grid, settings, previews))

    included = [obs.coverage_percent for obs in observations if obs.coverage_percent is not None]
    warnings = []
    if start < ARCHIVE_START:
        warnings.append(f"The Sentinel-2 archive starts in {ARCHIVE_START.year}.")
    if not days:
        warnings.append("The catalog returned no acquisitions for these dates.")
    elif not included:
        warnings.append("No date qualified for a range average.")
    if any(obs.status == "Read error" or "Could not read imagery" in obs.detail for obs in observations):
        warnings.append("Some imagery could not be read. See the affected dates for details.")
    return Report(
        start, end, settings, observations, mean(included) if included else None,
        grid.lake_area_m2, int(grid.eligible.sum()) * PIXEL_M**2, grid.bounds,
        tuple(warnings),
    )


def _csv_text(value: str) -> str:
    first = value.lstrip(" ")[:1]
    if first and (first in "=+-@＝＋－＠" or ord(first) < 32):
        return "'" + value
    return value


def write_csv(report: Report, path: str | Path) -> None:
    """Export one row per acquisition date and the range mean and settings."""
    range_values = [
        report.start, report.end, report.mean_percent,
        sum(obs.status == "Included" for obs in report.observations), report.analysis_area_m2,
        report.settings.ndvi_threshold, MIN_NIR, report.settings.min_clear_percent,
        report.settings.shoreline_buffer_m, COLLECTION,
    ]
    with Path(path).open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow([
            "date_austin", "status", "vegetation_like_cover_percent", "clear_lake_percent",
            "candidate_area_m2", "clear_area_m2", "scene_ids", "detail",
            "range_start_austin", "range_end_austin", "range_mean_percent", "included_dates",
            "eligible_lake_area_m2", "ndvi_threshold", "minimum_nir_reflectance",
            "minimum_clear_percent", "shoreline_buffer_m", "catalog_collection",
        ])
        for obs in report.observations:
            writer.writerow([
                obs.date, obs.status, obs.coverage_percent, obs.clear_percent,
                obs.vegetation_area_m2, obs.clear_area_m2,
                _csv_text(" ".join(obs.scene_ids)), _csv_text(obs.detail),
                *range_values,
            ])
        if not report.observations:
            writer.writerow([
                "", "No acquisitions", "", "", "", "", "",
                _csv_text(" ".join(report.warnings)), *range_values,
            ])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=date.fromisoformat, help="start date, YYYY-MM-DD in Austin")
    parser.add_argument("end", type=date.fromisoformat, help="inclusive end date, YYYY-MM-DD in Austin")
    parser.add_argument("--csv", type=Path, help="write a per-date CSV report")
    parser.add_argument("--ndvi", type=float, default=Settings.ndvi_threshold, help="NDVI threshold")
    parser.add_argument("--min-clear", type=float, default=Settings.min_clear_percent, help="minimum clear percentage")
    parser.add_argument("--shoreline-buffer", type=float, default=Settings.shoreline_buffer_m, help="inward buffer in meters")
    args = parser.parse_args()
    try:
        settings = Settings(args.ndvi, args.min_clear, args.shoreline_buffer)
        report = analyze(
            args.start, args.end, settings=settings,
            progress=lambda message: print(message.replace("…", "...")), previews=False,
        )
        if args.csv:
            write_csv(report, args.csv)
    except (RuntimeError, OSError, ValueError) as exc:
        parser.exit(1, f"Error: {exc}\n")
    print()
    included = sum(obs.status == "Included" for obs in report.observations)
    for obs in report.observations:
        clear = f"{obs.clear_percent:.1f}% clear" if obs.clear_percent is not None else "clear area unavailable"
        cover = f"{obs.coverage_percent:.2f}% cover" if obs.coverage_percent is not None else obs.status
        print(f"{obs.date}  {cover}  |  {clear}")
        if obs.detail:
            print(f"            {obs.detail}")
    if report.mean_percent is not None:
        print(f"\nMean vegetation-like cover: {report.mean_percent:.2f}% across {included} dates.")
    print(f"Eligible lake area: {report.analysis_area_m2 / 10_000:.1f} ha.")
    for warning in report.warnings:
        print(warning)
    if args.csv:
        print(f"CSV saved to {args.csv.resolve()}")


if __name__ == "__main__":
    main()
