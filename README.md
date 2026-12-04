# Lady Bird Lake Vegetation Calculator

Choose an inclusive start and end date to estimate mean visible vegetation-like cover on Lady Bird Lake. The calculator downloads the necessary portions of free Copernicus Sentinel-2 imagery and runs locally. It uses a public data endpoint and requires internet access.

## Run on Windows

[Download the Windows setup EXE](https://github.com/apboatworks/lady-bird-lake-vegetation-calculator/releases/latest/download/LadyBirdLakeVegetationCalculator-Setup.exe) or use the portable ZIP from the [Releases page](https://github.com/apboatworks/lady-bird-lake-vegetation-calculator/releases/latest).

The setup extracts the application to a folder on a 64-bit Windows 10 or 11 PC. Install the free Microsoft Visual C++ v14 x64 Redistributable first if setup prompts for it. The portable ZIP uses the same prerequisite. [Microsoft's x64 runtime installer](https://aka.ms/vc14/vc_redist.x64.exe)

Open **Lady Bird Lake Vegetation Calculator.exe** from the application folder. For the portable ZIP, extract the full archive and keep `_internal` beside the executable. Release notes include SHA-256 checksums. Windows may show a warning because the application and setup are unsigned.

The application runs locally. It sends the requested dates and public lake bounds to the Element 84 catalog and reads the matching Copernicus imagery over HTTPS. No account or API key is required.

Enter the dates as `YYYY-MM-DD` and select **Analyze dates**. **Monthly breakdown** shows mean cover and how many acquisition dates qualified in each month. Each usable date contributes equally. The **Observation dates** tab lets you select a date to inspect the true-color satellite image and classification. **Save dates CSV** exports the per-date estimates, scene IDs and range settings.

Scroll or double-click over the preview to zoom toward the pointer, or use the **+** and **−** buttons. Drag to pan and select **Fit** to show the whole lake. **Expand map** gives imagery and playback more room. Press **Esc** to restore the dashboard. The viewer keeps your zoom and position across dates and layers within an analysis.

Choose **Sentinel‑2** for the observation’s true-color imagery or **Detailed aerial** for a fixed, higher-resolution reference. The aerial layer uses public USDA NAIP photography from August 21–22, 2024, sampled to a 1.25 m grid for the app. **Detections** works independently over either image and shows the selected Sentinel‑2 date’s vegetation-like pixels and quality mask. [USDA NAIP imagery information](https://www.usgs.gov/national-map-supporting-themes)

Use **Play**, the timeline slider, or the step buttons to move through available previews in the analyzed date range. Each frame uses a satellite acquisition date. Frames show cloudy and missing regions when the quality mask is available. The aerial reference stays fixed during playback.

Select **Save video** beside the playback controls to export an MP4 on Windows. The video uses the selected imagery layer, map view, and playback speed. Each frame includes the acquisition date and the detection overlay when a mask is available, even if **Detections** is turned off in the viewer.

Use **Settings** to adjust the minimum clear area, the shoreline inset, or the NDVI threshold. A zero-meter inset includes the shoreline within the mapped lake polygon. Using the same settings across ranges makes their results easier to compare.

## Run from source

**Launch Calculator.cmd** starts the GUI from source. It uses Python 3.11 or newer and installs the dependencies into a virtual environment in this folder on first launch.

The command-line calculator can run the same analysis from PowerShell. This example has public imagery for several dates.

```powershell
.\.venv\Scripts\python.exe calculator.py 2025-08-01 2025-08-18 --csv results.csv
```

To set up on another platform, create a virtual environment, install `requirements.txt` with that environment's Python, and run `python app.py`. The desktop window uses Tkinter, which some Linux distributions package separately. The command-line calculator uses the same data and method. Run `python calculator.py --help` for options.

## Build the Windows executable

From the project folder on 64-bit Windows, install the runtime dependencies and PyInstaller into a local virtual environment. Use the current security release of Python 3.14.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt 'pyinstaller==6.22.3' 'numpy==2.5.5' 'rasterio==1.5.2' 'shapely==2.2.0' 'Pillow==13.0.0'
.\.venv\Scripts\python.exe -m PyInstaller --clean --noconfirm windows-gui.spec
```

The build appears in `dist/Lady Bird Lake Vegetation Calculator/`. Distribute the entire folder together so users can run the application and replace third-party DLLs. The release build uses these exact wheels so it can verify and normalize their DLL import names for Microsoft's separately installed runtime.

To create the offline setup EXE, use the NSIS 3.13 compiler and the repository's `installer.nsi` file.

```powershell
makensis /WX '/DAPP_DIR=dist\Lady Bird Lake Vegetation Calculator' '/DSETUP_EXE=dist\LadyBirdLakeVegetationCalculator-Setup.exe' installer.nsi
```

## How coverage is calculated

1. Search Element 84 Earth Search for public Sentinel-2 Collection 1 Level-2A imagery intersecting the lake's bounding box. Group acquisitions by Austin calendar date. Multiple tiles or passes on one day fill each other's gaps. The clearest lake view supplies overlapping pixels.
2. Use the City of Austin's water polygon, including its island cutouts, on a fixed 10 m grid. By default the analysis goes 10 m inward from the lake and island shorelines to reduce mixed pixels and overhanging trees. This leaves about 165 hectares (408 acres) in the analysis area. The boundary is a fixed historical reference that can differ from a given image's waterline.
3. Use the 20 m Sentinel-2 Scene Classification Layer to retain classes 4, 5 and 6 (vegetation, non-vegetated and water). Mask clouds, cloud shadow, unclassified areas and missing pixels.
4. Apply each band's published scale and offset, then calculate NDVI as `(B08 - B04) / (B08 + B04)`. Flag a clear 10 m pixel as vegetation-like when NDVI is at least 0.35, corrected near-infrared reflectance is at least 0.07, and corrected red reflectance is nonnegative. The near-infrared floor suppresses weak signals over dark water.
5. Include dates with at least 80% of the analysis area usable. Daily coverage is the flagged area divided by the clear part of the analysis area. The range mean weights each included date equally. Gaps between overpasses and dates with insufficient clear area contribute no value. A range with no usable dates has no estimate.

The earliest Lady Bird Lake acquisition found in the Collection 1 catalog during verification was December 3, 2017. The catalog can contain gaps within the archive.

This is a provisional estimate of vegetation-like surface cover. Floating algae, shallow or turbid water, tree canopy and mixed pixels can affect the result. The inset also removes real nearshore vegetation. Deep or sparse submerged plants can escape detection. Site-specific field observations would be needed to calibrate the thresholds and quantify accuracy.

## Data sources

- Modified Copernicus Sentinel-2 data accessed through the public [Element 84 Earth Search catalog](https://github.com/Element84/earth-search/blob/main/docs/collections/sentinel-2-l2a.md). [Copernicus Sentinel-2 mission and data](https://dataspace.copernicus.eu/data-collections/copernicus-sentinel-missions/sentinel-2).
- Lake shoreline from the City of Austin, Austin Technology Services (GIS). [Boundary provenance](data/README.md).
- August 2024 aerial photography from the USDA Farm Production and Conservation Business Center, Geospatial Enterprise Operations, resampled from 0.6 m to the app's 1.25 m grid. [NAIP imagery](https://catalog.data.gov/dataset/national-agriculture-imagery-program-naip-imagery) · [Bundled aerial metadata](data/lady-bird-lake-aerial.json).
- Background on Sentinel-2's ability to detect aquatic plants. [Near-infrared reflectance thresholding for macrophyte identification](https://www.cambridge.org/core/journals/environmental-conservation/article/nearinfrared-reflectance-thresholding-for-macrophyte-identification-in-temperate-lakes-using-sentinel2/229241AE4BBE3F2689AD3C9DE6968A87).
