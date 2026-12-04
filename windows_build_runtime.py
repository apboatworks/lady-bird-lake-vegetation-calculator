"""Use the separately installed Microsoft Visual C++ runtime in Windows builds."""

from base64 import urlsafe_b64decode
from hashlib import sha256
from importlib.metadata import distribution
from pathlib import Path, PureWindowsPath
from struct import pack_into

from pefile import DIRECTORY_ENTRY, PE


_SYSTEM_MSVCP = b"msvcp140.dll"
_RUNTIME_PREFIXES = ("msvcp140", "vcruntime140", "concrt140", "vcomp140", "ucrtbase", "api-ms-win-")
_RENAMED_RUNTIME_PREFIXES = (b"msvcp140-", b"vcruntime140-", b"concrt140-", b"vcomp140-", b"ucrtbase-")
_A4C_MSVCP = b"msvcp140-a4c2229bdc2a2a630acdc095b4d86008.dll"
_SHAPELY_MSVCP = b"msvcp140-0fa7eb792d3fbcf2233e4ea47e9144b9.dll"

# Delvewheel gives some Windows wheel dependencies a hash-suffixed DLL name.
# These are the reviewed CPython 3.14 x64 wheel versions and import locations.
_WHEELS = {
    "numpy": ("2.5.5", _A4C_MSVCP, (
        "numpy/_core/_multiarray_umath.cp314-win_amd64.pyd",
        "numpy/fft/_pocketfft_umath.cp314-win_amd64.pyd",
    )),
    "rasterio": ("1.5.2", _A4C_MSVCP, (
        "rasterio.libs/gdal-ca23e679e52f19649323f953f4a92966.dll",
        "rasterio.libs/geos-353ca83806e765757ee1ac85230fad94.dll",
        "rasterio.libs/geos_c-ee1211e77d58bd95402e455720af8ce9.dll",
        "rasterio.libs/lerc-bd596e02be0e2a4d97970986d405b306.dll",
        "rasterio.libs/proj_9-d142a65602e419d49589809f8c96ed95.dll",
    )),
    "shapely": ("2.2.0", _SHAPELY_MSVCP, (
        "shapely.libs/geos-bf067cd6ff74ee0ad5f3ff52c7ef08c9.dll",
        "shapely.libs/geos_c-6dd9fd915eef8a7928285416bef1e666.dll",
    )),
}


def _is_runtime(name):
    name = name.lower()
    return name.endswith(".dll") and name.startswith(_RUNTIME_PREFIXES)


def _imports(image):
    image.parse_data_directories(directories=[
        DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
        DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
    ])
    return (
        getattr(image, "DIRECTORY_ENTRY_IMPORT", ()),
        getattr(image, "DIRECTORY_ENTRY_DELAY_IMPORT", ()),
    )


def _rewrite_runtime_import(source, wheel_file, old_name):
    original = source.read_bytes()
    record_hash = wheel_file.hash
    if record_hash is None or record_hash.mode != "sha256":
        raise ValueError(f"Missing SHA-256 in wheel RECORD for {wheel_file}")
    expected_hash = urlsafe_b64decode(record_hash.value + "=" * (-len(record_hash.value) % 4))
    if sha256(original).digest() != expected_hash:
        raise ValueError(f"File does not match its wheel RECORD: {source}")

    with PE(data=original, fast_load=True) as image:
        security = image.OPTIONAL_HEADER.DATA_DIRECTORY[DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_SECURITY"]]
        if security.VirtualAddress or security.Size:
            raise ValueError(f"Import rewriting requires an unsigned binary: {source}")
        regular, delayed = _imports(image)
        matching = [entry for entry in regular if entry.dll.lower() == old_name]
        if (
            len(matching) != 1
            or matching[0].struct.TimeDateStamp
            or any(entry.dll.lower() == old_name for entry in delayed)
        ):
            raise ValueError(f"Expected one unbound {old_name.decode()} import in {source}")
        name_offset = image.get_offset_from_rva(matching[0].struct.Name)
        checksum_offset = image.OPTIONAL_HEADER.get_field_absolute_offset("CheckSum")

    old_name_field = matching[0].dll + b"\0"
    name_end = name_offset + len(old_name_field)
    if original[name_offset:name_end] != old_name_field:
        raise ValueError(f"Import name offset does not match the PE bytes in {source}")

    rewritten = bytearray(original)
    rewritten[name_offset:name_end] = _SYSTEM_MSVCP.ljust(len(old_name_field), b"\0")
    with PE(data=bytes(rewritten), fast_load=True) as image:
        pack_into("<I", rewritten, checksum_offset, image.generate_checksum())
    return rewritten


def prepare_binaries(binaries, work_directory):
    """Point the collection list at verified, rewritten work-directory copies."""
    sources = {PureWindowsPath(name).as_posix().lower(): Path(source) for name, source, _ in binaries}
    rewritten_sources = {}
    for package, (version, old_name, filenames) in _WHEELS.items():
        wheel = distribution(package)
        if wheel.version != version:
            raise ValueError(f"Windows runtime collection expects {package}=={version}, found {wheel.version}")
        wheel_files = {file.as_posix().lower(): file for file in wheel.files or ()}
        for filename in filenames:
            if filename not in sources or filename not in wheel_files:
                raise ValueError(f"Missing reviewed PE file from {package} wheel or collection: {filename}")
            contents = _rewrite_runtime_import(sources[filename], wheel_files[filename], old_name)
            rewritten = work_directory / filename
            rewritten.parent.mkdir(parents=True, exist_ok=True)
            rewritten.write_bytes(contents)
            rewritten_sources[filename] = str(rewritten)

    return [
        (name, rewritten_sources.get(PureWindowsPath(name).as_posix().lower(), source), typecode)
        for name, source, typecode in binaries
        if not _is_runtime(PureWindowsPath(name).name)
    ]


def verify_package(app_directory):
    """Check the final bundle for runtime DLLs and unresolved renamed imports."""
    expected = {f"_internal/{name}" for _, _, names in _WHEELS.values() for name in names}
    for binary in app_directory.rglob("*"):
        if binary.suffix.lower() not in {".dll", ".pyd", ".exe"} or not binary.is_file():
            continue
        if _is_runtime(binary.name):
            raise ValueError(f"Unexpected bundled Visual C++ runtime: {binary}")
        with PE(str(binary), fast_load=True) as image:
            regular, delayed = _imports(image)
            if any(entry.dll.lower().startswith(_RENAMED_RUNTIME_PREFIXES) for entry in (*regular, *delayed)):
                raise ValueError(f"Unexpected renamed Visual C++ runtime import in {binary}")
            relative = binary.relative_to(app_directory).as_posix().lower()
            if relative in expected:
                imports = [entry.dll.lower() for entry in regular]
                if imports.count(_SYSTEM_MSVCP) != 1 or not image.verify_checksum():
                    raise ValueError(f"Rewritten Windows import or PE checksum is invalid in {binary}")
                expected.remove(relative)
    if expected:
        raise ValueError(f"Missing rewritten PE files in the collected application: {sorted(expected)}")
