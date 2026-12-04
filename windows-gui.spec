# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path
from sys import base_prefix

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_delvewheel_libs_directory,
    collect_submodules,
    copy_metadata,
)

project = Path(SPECPATH)
datas = [
    (str(project / "data" / filename), "data")
    for filename in (
        "lady-bird-lake.geojson", "lady-bird-lake-aerial.jpg", "lady-bird-lake-aerial.json",
    )
]
datas += collect_data_files("rasterio", includes=["gdal_data/**", "proj_data/**"])
datas.append((str(Path(base_prefix) / "LICENSE.txt"), "licenses/python"))
for package in ("certifi", "numpy", "Pillow", "rasterio", "shapely", "tzdata"):
    datas += copy_metadata(package, recursive=True)
datas, binaries = collect_delvewheel_libs_directory("rasterio", datas=datas)

# Rasterio's native modules import other extensions and the HTTPS CA bundle at runtime.
hidden_imports = ["certifi"]
hidden_imports += collect_submodules(
    "rasterio", filter=lambda name: not name.startswith("rasterio.rio")
)

analysis = Analysis(
    [str(project / "app.py")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden_imports,
    runtime_hooks=[str(project / "rasterio_runtime.py")],
)
python_archive = PYZ(analysis.pure)

executable = EXE(
    python_archive,
    analysis.scripts,
    exclude_binaries=True,
    name="Lady Bird Lake Vegetation Calculator",
    console=False,
    upx=False,
)

# Windows 10 and 11 provide these components. Use the operating system's
# copies rather than picking up redistributions from the build machine.
application_binaries = [
    entry for entry in analysis.binaries
    if Path(entry[0]).name.lower() != "ucrtbase.dll"
    and not Path(entry[0]).name.lower().startswith("api-ms-win-")
]

collection = COLLECT(
    executable,
    application_binaries,
    analysis.datas,
    name="Lady Bird Lake Vegetation Calculator",
    upx=False,
)
