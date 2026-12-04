"""Point Rasterio to the projection and driver data in the Windows bundle."""

import os
from pathlib import Path
import sys


# PyInstaller runs this hook before Rasterio or GDAL is loaded.
bundle = Path(sys._MEIPASS) / "rasterio"
os.environ["PROJ_DATA"] = str(bundle / "proj_data")
os.environ["GDAL_DATA"] = str(bundle / "gdal_data")
