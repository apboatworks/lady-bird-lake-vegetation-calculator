"""Load the bundled, georeferenced aerial reference for the map viewer."""

from dataclasses import dataclass
import json
from pathlib import Path

from PIL import Image

from calculator import CRS


ASSET = Path(__file__).resolve().parent / "data" / "lady-bird-lake-aerial"


@dataclass
class AerialImage:
    image: Image.Image
    bounds: tuple[float, float, float, float]
    caption: str


def load_aerial() -> AerialImage:
    metadata = json.loads(ASSET.with_suffix(".json").read_text(encoding="utf-8"))
    bounds = tuple(float(value) for value in metadata["bounds"])
    west, south, east, north = bounds
    resolution = float(metadata["resolution_m"])
    if metadata["crs"] != CRS or resolution <= 0 or east <= west or north <= south:
        raise ValueError("Unexpected aerial reference projection or extent.")
    expected_size = (round((east - west) / resolution), round((north - south) / resolution))
    with Image.open(ASSET.with_suffix(".jpg")) as photo:
        if photo.size != expected_size:
            raise ValueError("The aerial reference does not match its projected extent.")
        photo.load()
        image = photo if photo.mode == "RGB" else photo.convert("RGB")
    caption = f"{metadata['attribution']} · {metadata['capture_label']} · {resolution:g} m"
    return AerialImage(image, bounds, caption)
