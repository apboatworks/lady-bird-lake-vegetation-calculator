"""Stream RGB image frames to an H.264 MP4 using Windows Media Foundation."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
from threading import get_ident
from uuid import UUID

from PIL import Image


_HRESULT = ctypes.c_int32
_DWORD = ctypes.c_uint32
_UINT64 = ctypes.c_uint64
_LONGLONG = ctypes.c_int64
_VOID_PTR = ctypes.c_void_p
_VOID_PTR_REF = ctypes.POINTER(_VOID_PTR)


class _Guid(ctypes.Structure):
    _fields_ = [
        ("data1", _DWORD),
        ("data2", ctypes.c_uint16),
        ("data3", ctypes.c_uint16),
        ("data4", ctypes.c_ubyte * 8),
    ]


_GUID_REF = ctypes.POINTER(_Guid)


def _guid(value: str) -> _Guid:
    return _Guid.from_buffer_copy(UUID(value).bytes_le)


# Windows SDK mfapi.h and mfobjects.h.
_MAJOR_TYPE = _guid("48eba18e-f8c9-4687-bf11-0a74c9f96a8f")
_SUBTYPE = _guid("f7e34c9a-42e8-4714-b74b-cb29d72c35e5")
_AVG_BITRATE = _guid("20332624-fb0d-4d9e-bd0d-cbf6786c102e")
_INTERLACE_MODE = _guid("e2724bb8-e676-4806-b4b2-a8d6efb44ccd")
_FRAME_SIZE = _guid("1652c33d-d6b2-4012-b834-72030849a37d")
_FRAME_RATE = _guid("c459a2e8-3d2c-4e44-b132-fee5156c7bb0")
_PIXEL_ASPECT_RATIO = _guid("c6376a1e-8d0a-4027-be45-6d9a0ad39bb6")
_YUV_MATRIX = _guid("3e23d450-2c75-4d25-a00e-b91670d12327")
_NOMINAL_RANGE = _guid("c21b8ee5-b956-4071-8daf-325edf5cab11")
_VIDEO = _guid("73646976-0000-0010-8000-00aa00389b71")
_H264 = _guid("34363248-0000-0010-8000-00aa00389b71")
_NV12 = _guid("3231564e-0000-0010-8000-00aa00389b71")

_MEDIA_FEATURE_MESSAGE = (
    "MP4 export requires Windows Media Foundation with H.264 encoding. "
    "On Windows N editions, install the Media Feature Pack."
)
_LUMA_RANGE = tuple(round(16 + value * 219 / 255) for value in range(256))
_CHROMA_RANGE = tuple(round(16 + value * 224 / 255) for value in range(256))
_TICKS_PER_SECOND = 10_000_000


def _function(dll, name, *argtypes, restype=_HRESULT):
    function = getattr(dll, name)
    function.argtypes = argtypes
    function.restype = restype
    return function


def _method(interface, index, restype, argtypes):
    vtable = ctypes.cast(interface, ctypes.POINTER(ctypes.POINTER(_VOID_PTR)))[0]
    return ctypes.WINFUNCTYPE(restype, _VOID_PTR, *argtypes)(vtable[index])


def _check(result: int, operation: str) -> None:
    if result < 0:
        code = result & 0xFFFFFFFF
        description = ctypes.FormatError(result).strip()
        raise OSError(f"{operation} failed (0x{code:08X}): {description}")


def _call(interface, index, operation, argtypes, *args):
    _check(_method(interface, index, _HRESULT, argtypes)(interface, *args), operation)


def _release(interface):
    if interface:
        _method(interface, 2, _DWORD, ())(interface)  # IUnknown::Release


class Mp4Writer:
    """Write at a fixed frame rate. Use the writer on its creating thread."""

    def __init__(self, path: Path, width: int, height: int, fps: int):
        if os.name != "nt":
            raise OSError(_MEDIA_FEATURE_MESSAGE)
        if width < 16 or height < 16 or width % 2 or height % 2:
            raise ValueError("Video width and height must be even and at least 16 pixels.")
        if fps <= 0:
            raise ValueError("Video frame rate must be positive.")

        self._width = width
        self._height = height
        self._fps = fps
        self._frame_index = 0
        self._thread_id = get_ident()
        self._writer = _VOID_PTR()
        self._stream = _DWORD()
        self._com_started = False
        self._mf_started = False
        self._closed = False

        try:
            # Load the system's DLLs even if the calling app has other DLLs nearby.
            ole32 = ctypes.WinDLL("ole32.dll", winmode=0x800)
            mfplat = ctypes.WinDLL("mfplat.dll", winmode=0x800)
            mfreadwrite = ctypes.WinDLL("mfreadwrite.dll", winmode=0x800)
        except OSError as error:
            raise OSError(_MEDIA_FEATURE_MESSAGE) from error

        self._co_uninitialize = _function(ole32, "CoUninitialize", restype=None)
        self._mf_shutdown = _function(mfplat, "MFShutdown")
        self._make_sample = _function(mfplat, "MFCreateSample", _VOID_PTR_REF)
        self._make_buffer = _function(mfplat, "MFCreateMemoryBuffer", _DWORD, _VOID_PTR_REF)
        make_media_type = _function(mfplat, "MFCreateMediaType", _VOID_PTR_REF)
        make_writer = _function(
            mfreadwrite, "MFCreateSinkWriterFromURL", ctypes.c_wchar_p,
            _VOID_PTR, _VOID_PTR, _VOID_PTR_REF,
        )
        co_initialize = _function(ole32, "CoInitializeEx", _VOID_PTR, _DWORD)
        mf_startup = _function(mfplat, "MFStartup", _DWORD, _DWORD)

        try:
            result = co_initialize(None, 0)  # COINIT_MULTITHREADED
            if result & 0xFFFFFFFF != 0x80010106:  # The caller already initialized an STA.
                _check(result, "Initialize Windows COM")
                self._com_started = True
            _check(mf_startup(0x00020070, 0), "Start Windows Media Foundation")
            self._mf_started = True
            _check(make_writer(os.fspath(path), None, None, ctypes.byref(self._writer)), "Open MP4 output")
            self._configure(make_media_type)
        except BaseException:
            self._dispose()
            raise

    def _configure(self, make_media_type):
        encoded = _VOID_PTR()
        source = _VOID_PTR()
        try:
            _check(make_media_type(ctypes.byref(encoded)), "Create H.264 media type")
            self._set_video_format(encoded, _H264)
            # Preserve map detail at both slideshow and normal video frame rates.
            bitrate = max(2_000_000, self._width * self._height * self._fps // 3)
            _call(encoded, 21, "Set H.264 bitrate", (_GUID_REF, _DWORD), ctypes.byref(_AVG_BITRATE), bitrate)
            _call(
                self._writer, 3, "Configure H.264 output", (_VOID_PTR, ctypes.POINTER(_DWORD)),
                encoded, ctypes.byref(self._stream),
            )

            _check(make_media_type(ctypes.byref(source)), "Create NV12 media type")
            self._set_video_format(source, _NV12)
            try:
                _call(
                    self._writer, 4, "Select Windows H.264 encoder", (_DWORD, _VOID_PTR, _VOID_PTR),
                    self._stream, source, None,
                )
                _call(self._writer, 5, "Start H.264 encoding", ())
            except OSError as error:
                raise OSError(f"{_MEDIA_FEATURE_MESSAGE} {error}") from error
        finally:
            _release(source)
            _release(encoded)

    def _set_video_format(self, media_type, subtype):
        for key, value in ((_MAJOR_TYPE, _VIDEO), (_SUBTYPE, subtype)):
            # IMFAttributes::SetGUID
            _call(media_type, 24, "Set video format", (_GUID_REF, _GUID_REF), ctypes.byref(key), ctypes.byref(value))
        for key, value in ((_INTERLACE_MODE, 2), (_YUV_MATRIX, 2), (_NOMINAL_RANGE, 2)):
            # Progressive scan, BT.601 matrix, and limited range.
            _call(media_type, 21, "Set video format", (_GUID_REF, _DWORD), ctypes.byref(key), value)
        dimensions = (
            (_FRAME_SIZE, self._width, self._height),
            (_FRAME_RATE, self._fps, 1),
            (_PIXEL_ASPECT_RATIO, 1, 1),
        )
        for key, high, low in dimensions:
            # IMFAttributes::SetUINT64 packs a ratio or frame size into one field.
            _call(media_type, 22, "Set video dimensions", (_GUID_REF, _UINT64), ctypes.byref(key), (high << 32) | low)

    def _nv12(self, frame: bytes) -> bytearray:
        width, height = self._width, self._height
        luminance, cb, cr = Image.frombytes("RGB", (width, height), frame).convert("YCbCr").split()
        chroma_size = (width // 2, height // 2)
        luminance = luminance.point(_LUMA_RANGE).tobytes()
        chroma_u = cb.resize(chroma_size, Image.Resampling.BOX).point(_CHROMA_RANGE).tobytes()
        chroma_v = cr.resize(chroma_size, Image.Resampling.BOX).point(_CHROMA_RANGE).tobytes()

        # NV12 stores one full-size Y plane followed by interleaved Cb and Cr.
        chroma = bytearray(len(chroma_u) * 2)
        chroma[::2] = chroma_u
        chroma[1::2] = chroma_v
        return bytearray(luminance) + chroma

    def write_rgb(self, frame: bytes, repeats: int) -> None:
        self._check_thread()
        if self._closed:
            raise RuntimeError("The MP4 writer is closed.")
        if len(frame) != self._width * self._height * 3:
            raise ValueError("RGB frame data does not match the video dimensions.")
        if repeats < 1:
            raise ValueError("Repeat count must be positive.")

        data = self._nv12(frame)
        buffer = _VOID_PTR()
        try:
            _check(self._make_buffer(len(data), ctypes.byref(buffer)), "Allocate video frame")
            address = _VOID_PTR()
            _call(
                buffer, 3, "Lock video frame", (_VOID_PTR_REF, _VOID_PTR, _VOID_PTR),
                ctypes.byref(address), None, None,
            )
            try:
                ctypes.memmove(address, (ctypes.c_ubyte * len(data)).from_buffer(data), len(data))
            finally:
                _call(buffer, 4, "Unlock video frame", ())
            _call(buffer, 6, "Set video frame length", (_DWORD,), len(data))

            # Each sample has its own timestamp. Identical samples share the immutable buffer.
            for _ in range(repeats):
                self._write_sample(buffer)
        finally:
            _release(buffer)

    def _write_sample(self, buffer):
        start = self._frame_index * _TICKS_PER_SECOND // self._fps
        end = (self._frame_index + 1) * _TICKS_PER_SECOND // self._fps
        sample = _VOID_PTR()
        try:
            _check(self._make_sample(ctypes.byref(sample)), "Create video sample")
            _call(sample, 42, "Attach video frame", (_VOID_PTR,), buffer)
            _call(sample, 36, "Set video frame timestamp", (_LONGLONG,), start)
            _call(sample, 38, "Set video frame duration", (_LONGLONG,), end - start)
            _call(self._writer, 6, "Write H.264 video frame", (_DWORD, _VOID_PTR), self._stream, sample)
            self._frame_index += 1
        finally:
            _release(sample)

    def _check_thread(self):
        if get_ident() != self._thread_id:
            raise RuntimeError("Use and close the MP4 writer on the thread that created it.")

    def _dispose(self):
        _release(self._writer)
        if self._mf_started:
            self._mf_shutdown()
        if self._com_started:
            self._co_uninitialize()
        self._closed = True

    def close(self) -> None:
        """Finalize the MP4 and release its native resources."""
        if self._closed:
            return
        self._check_thread()
        try:
            if not self._frame_index:
                raise ValueError("An MP4 requires at least one video frame.")
            _call(self._writer, 11, "Finalize MP4 output", ())
        finally:
            self._dispose()

    def __enter__(self) -> Mp4Writer:
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        if exc_type is None:
            self.close()
        elif not self._closed:
            self._check_thread()
            self._dispose()
