"""Bounded, explicitly public verifier results. Raw stdout stays private."""
from base64 import b64decode, b64encode
import json
import math
import re
import struct
import zlib

from .plan import unique


def label(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,47}", value)


def measurement(value):
    return (type(value) is bool or
            (type(value) in (float, int) and abs(value) <= 10**15 and math.isfinite(value)))


def diagnostic(raw, paths):
    """Only a deliberately shaped FAIL can expose measurements to the host."""
    if len(raw) <= 2048:
        try:
            result = json.loads(raw, object_pairs_hook=unique)
        except (ValueError, RecursionError):
            return {}
        if (isinstance(result, dict) and result.get("status") == "FAIL" and label(result.get("rule"))
                and not result.keys() - {"status", "rule", "path", "line", "expected", "actual", "unit"}
                and ("path" not in result or (isinstance(result["path"], str) and result["path"] in paths))
                and ("line" not in result or (type(result["line"]) is int and 0 < result["line"] <= 10**7))
                and ("unit" not in result or label(result["unit"]))
                and all(measurement(result[k]) for k in ("expected", "actual") if k in result)):
            return result
    return {}


class CheckFailure(ValueError):
    def __init__(self, check, detail):
        self.check = check
        self.detail = {"status": "FAIL", "rule": "check_failed", **detail}
        super().__init__("verifier did not confirm PASS " + json.dumps(self.detail, ensure_ascii=False))

    def response(self, writable):
        locked = "path" in self.detail and self.detail["path"] not in writable
        action = ("Read the dependency. Fix only writable inputs or report BLOCKED." if locked else
                  "Read the affected lines, edit the draft, then verify. If blocked report BLOCKED.")
        return json.dumps(dict(self.detail, action=action), ensure_ascii=False)


class RepeatedFailure(ValueError):
    pass


def preview_png(encoded):
    """Accept a single bounded, non-interlaced 8-bit render. Drop ancillary data."""
    error = ValueError("invalid PNG preview")
    data = b64decode(encoded, validate=True)
    if (not 45 <= len(data) <= 512 * 1024 or data[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
            or not data.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82")):
        raise error
    width, height, depth, color, comp, filtering, interlace = struct.unpack(">IIBBBBB", data[16:29])
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color)
    if (not 0 < width <= 2048 or not 0 < height <= 2048 or depth != 8 or not channels
            or comp or filtering or interlace):
        raise error
    clean = bytearray(data[:8])
    compressed = bytearray()
    offset = 8
    while offset < len(data) - 12:
        length, kind = struct.unpack(">I4s", data[offset:offset+8])
        end = offset + 8 + length
        if (end + 4 > len(data) - 12 or
                zlib.crc32(data[offset+4:end]) != int.from_bytes(data[end:end+4], "big")):
            raise error
        if kind == b"IDAT":
            compressed.extend(data[offset+8:end])
        elif offset != 8:
            if not kind[:1].islower() or kind in (b"tRNS", b"acTL", b"fcTL", b"fdAT"):
                raise error
            offset = end + 4
            continue
        clean.extend(data[offset:end+4])
        offset = end + 4
    stride = width * channels + 1
    size = height * stride
    decoder = zlib.decompressobj()
    try:
        scanlines = decoder.decompress(compressed, size + 1)
    except zlib.error:
        raise error from None
    if (not decoder.eof or decoder.unused_data or len(scanlines) != size
            or any(f > 4 for f in scanlines[::stride])):
        raise error
    clean.extend(data[-12:])
    return b64encode(clean).decode("ascii")


def evidence(raw, allow_image):
    """Read a trusted project renderer's numeric summary and optional bounded PNG."""
    if len(raw) > 720_000:
        raise ValueError("oversized project evidence")
    try:
        result = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise ValueError("invalid project evidence") from None
    if not isinstance(result, dict) or result.keys() - {"metrics", "png"}:
        raise ValueError("unexpected project evidence")
    metrics = result.get("metrics")
    if (not isinstance(metrics, dict) or not 1 <= len(metrics) <= 24
            or not all(label(k) and measurement(v) for k, v in metrics.items())):
        raise ValueError("expected bounded numeric project measurements")
    if "png" in result:
        if not allow_image or not isinstance(result["png"], str):
            raise ValueError("image sharing was not approved")
        result["png"] = preview_png(result["png"])
    return result
