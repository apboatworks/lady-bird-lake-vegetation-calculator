"""Render aligned lake imagery and detection layers for preview and video."""

import numpy as np
from PIL import Image


MAP = "#142934"
FRAME_MILLISECONDS = 650
CLASS_COLORS = np.array([
    (0, 0, 0, 0),       # Outside the lake
    (0, 0, 0, 0),       # Clear, below threshold
    (67, 231, 135, 185), # Vegetation candidate
    (162, 130, 244, 176), # Obscured or missing
    (255, 196, 96, 176), # Shoreline buffer
], dtype=np.uint8)


def sentinel_image(rgb: np.ndarray) -> Image.Image:
    image = Image.fromarray(rgb).convert("RGBA")
    opacity = (np.any(rgb != 0, axis=-1) * 255).astype(np.uint8)
    image.putalpha(Image.fromarray(opacity))
    return image


def clamp_map_center(center, image_size, canvas_size, scale):
    bounded = []
    for coordinate, image_pixels, canvas_pixels in zip(center, image_size, canvas_size):
        margin = min(0.5, canvas_pixels / (2 * scale * image_pixels))
        bounded.append(max(margin, min(1 - margin, coordinate)))
    return tuple(bounded)


def render_map(base, mask, size, center, scale) -> Image.Image:
    """Sample each layer to the same projected viewport, keeping mask edges discrete."""
    primary = base or mask
    if primary is None:
        return Image.new("RGBA", size, MAP)
    center = clamp_map_center(center, primary.size, size, scale)
    if base is None:
        viewport = Image.new("RGBA", size)
    else:
        resample = (
            Image.Resampling.BILINEAR
            if base.mode == "RGB" or scale < 1
            else Image.Resampling.NEAREST
        )
        fill = MAP if base.mode == "RGB" else (0, 0, 0, 0)
        viewport = _render_layer(base, size, center, scale, primary.size, resample, fill)
    if mask is not None:
        visible_mask = _render_layer(
            mask, size, center, scale, primary.size, Image.Resampling.NEAREST, 0,
        )
        palette = CLASS_COLORS
        if base is None:
            palette = CLASS_COLORS.copy()
            palette[1] = (84, 112, 125, 255)
        overlay = Image.fromarray(palette[np.asarray(visible_mask)])
        viewport = Image.alpha_composite(viewport.convert("RGBA"), overlay)
    return viewport


def _render_layer(layer, size, center, scale, image_size, resample, fill):
    dx = layer.width / (image_size[0] * scale)
    dy = layer.height / (image_size[1] * scale)
    left = center[0] * layer.width - size[0] * dx / 2
    top = center[1] * layer.height - size[1] * dy / 2
    return layer.transform(
        size, Image.Transform.AFFINE, (dx, 0, left, 0, dy, top),
        resample=resample, fillcolor=fill,
    )
