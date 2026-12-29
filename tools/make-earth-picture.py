#!/usr/bin/env python3
"""Makes the picture of the Earth that index.html wraps around its globe.

    python3 tools/make-earth-picture.py blue-marble.jpg

Only needed to change that picture: the page already holds the finished one, and neither
the page nor the server uses this script. It needs two extra packages, Pillow and NumPy.

The original is NASA's Blue Marble: Next Generation with topography and bathymetry, in the
public domain. THIRD-PARTY.txt says where to download it. In the original the deep sea is
nearly black, which hides the line between day and night on the globe. This script:

  1. repaints the water in lighter blues, still darker where the sea is deeper
  2. leaves the land and the ice as they are
  3. shrinks the picture to 2048 x 1024 and writes it into index.html as a JPEG in base64
"""
import base64
import io
import re
import sys
from pathlib import Path

import numpy
from PIL import Image, ImageFilter

PAGE = Path(__file__).resolve().parent.parent / "index.html"
PICTURE_SIZE = (2048, 1024)
JPEG_QUALITY = 75

# Red, green, blue. index.html uses the deep one too (SEA_COLOR) until the picture has loaded.
DEEP_WATER = (34, 92, 150)
SHALLOW_WATER = (96, 168, 214)


def fade(values, start, end):
    """0 at `start`, 1 at `end`, and a straight line between, so that edges stay smooth."""
    return numpy.clip((values - start) / (end - start), 0, 1)


def find_water(red, green, blue):
    """How much each pixel is water, from 0 to 1."""
    # The sea is clearly bluer than it is red or green. Land is green or brown, and ice has no color.
    blueness = (blue - numpy.maximum(red, green)) / (blue + 4)
    sea = fade(blueness, .15, .4)

    # Most lakes are black in the original, darker than any forest.
    brightest = numpy.maximum(numpy.maximum(red, green), blue)
    lakes = Image.fromarray((fade(brightest, 24, 14) * 255).astype("uint8"))
    # Shrinking and regrowing the dark areas drops specks, which are mountain shadows.
    lakes = lakes.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
    return numpy.maximum(sea, numpy.asarray(lakes) / 255)


def repaint_water(original):
    """The original picture with its water in lighter blues."""
    pixels = numpy.asarray(original.convert("RGB")).astype(float)
    red, green, blue = pixels[..., 0], pixels[..., 1], pixels[..., 2]
    water = find_water(red, green, blue)[..., None]
    # The original paints shallow water a brighter blue. The power brings out the sea floor.
    shallowness = fade(blue, 15, 150)[..., None] ** .8
    water_color = numpy.array(DEEP_WATER) * (1 - shallowness) + numpy.array(SHALLOW_WATER) * shallowness
    repainted = pixels * (1 - water) + water_color * water
    return Image.fromarray(repainted.round().astype("uint8"))


def main():
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 tools/make-earth-picture.py blue-marble.jpg")
    picture = repaint_water(Image.open(sys.argv[1])).resize(PICTURE_SIZE, Image.LANCZOS)
    jpeg = io.BytesIO()
    picture.save(jpeg, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)

    page = PAGE.read_bytes().decode("utf-8")
    encoded = base64.b64encode(jpeg.getvalue()).decode("ascii")
    page, replaced = re.subn(r"(const EARTH_IMAGE_URL = 'data:image/jpeg;base64,)[^']*",
                             lambda match: match.group(1) + encoded, page)
    if replaced != 1:
        sys.exit("index.html should define EARTH_IMAGE_URL exactly once. Nothing was changed.")
    PAGE.write_bytes(page.encode("utf-8"))
    print(f"Wrote a {len(jpeg.getvalue()) // 1000} KB picture into {PAGE.name}")


if __name__ == "__main__":
    main()
