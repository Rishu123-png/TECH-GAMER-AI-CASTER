"""Grayscale PNG encoder for Frame previews (stdlib zlib only).

Lets the web rehearsal dashboard show a real ``/preview.png`` from the
capture worker without Pillow/OpenCV. PNG spec: signature + IHDR +
zlib-compressed scanlines (filter type 0) + IEND, CRC32 per chunk.
"""
from __future__ import annotations

import binascii
import struct
import zlib

from ..vision.detector import Frame


def _chunk(tag: bytes, data: bytes) -> bytes:
    crc = binascii.crc32(tag)
    crc = binascii.crc32(data, crc) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def frame_to_png(frame: Frame) -> bytes:
    if frame.width <= 0 or frame.height <= 0 or len(frame.gray) < frame.width * frame.height:
        raise ValueError("invalid frame for PNG encoding")
    scanlines = bytearray()
    stride = frame.width
    for y in range(frame.height):
        scanlines.append(0)  # filter: none
        scanlines += frame.gray[y * stride:(y + 1) * stride]
    ihdr = struct.pack(">IIBBBBB", frame.width, frame.height,
                       8,      # bit depth
                       0,      # colour type: grayscale
                       0, 0, 0)  # compression, filter, interlace
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", zlib.compress(bytes(scanlines), 6))
            + _chunk(b"IEND", b""))
