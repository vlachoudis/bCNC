"""Prusa binary G-code (.bgcode): convert to/from the plain G-code bCNC uses.

Load supports the libbgcode block layout (Deflate/Heatshrink, MeatPack).
Save matches PrusaSlicer: MeatPack (comments kept, no spaces) + Heatshrink 12/4.
See https://github.com/prusa3d/libbgcode
"""

import io
import re
import struct
import zlib

from fileformats import FileFormat, FormatError

MAGIC = b"GCDE"
VERSION = 1
CHECKSUM_NONE = 0
CHECKSUM_CRC32 = 1

BLK_FILE_METADATA = 0
BLK_GCODE = 1
BLK_SLICER_METADATA = 2
BLK_PRINTER_METADATA = 3
BLK_PRINT_METADATA = 4
BLK_THUMBNAIL = 5

COMP_NONE = 0
COMP_DEFLATE = 1
COMP_HEATSHRINK_11_4 = 2
COMP_HEATSHRINK_12_4 = 3

ENC_NONE = 0
ENC_MEATPACK = 1
ENC_MEATPACK_COMMENTS = 2

_MP_TABLE = "0123456789. \nGX"
_MP_ENABLE, _MP_DISABLE, _MP_RESET = 251, 250, 249
_MP_NO_SPACES, _MP_SPACES = 247, 246
_MP_SIGNAL = bytes((0xFF, 0xFF))
_RESPACE = re.compile(r"(?<=[0-9.A-Z])(?=[A-Z])")
_MAX_BLOCK = 256 * 1024 * 1024
_GCODE_BLOCK_SIZE = 65536  # libbgcode limit on text per G-code block


def _heatshrink_decompress(data, window_sz2, lookahead_sz2, expected):
    """Heatshrink LZSS (MSB-first), as used by libbgcode / PrusaSlicer."""
    if expected == 0:
        return b""
    mask = (1 << window_sz2) - 1
    window = bytearray(1 << window_sz2)
    head = out_pos = byte_pos = bit_buf = bits_left = 0
    out = bytearray(expected)
    n = len(data)

    def get_bits(count):
        nonlocal byte_pos, bit_buf, bits_left
        result = 0
        left = count
        while left:
            if bits_left == 0:
                if byte_pos >= n:
                    raise ValueError("truncated heatshrink stream")
                bit_buf = data[byte_pos]
                byte_pos += 1
                bits_left = 8
            take = min(left, bits_left)
            result = (result << take) | (bit_buf >> (bits_left - take))
            bit_buf &= (1 << (bits_left - take)) - 1
            bits_left -= take
            left -= take
        return result

    while out_pos < expected:
        if get_bits(1):
            value = get_bits(8)
            out[out_pos] = value
            window[head & mask] = value
            head += 1
            out_pos += 1
        else:
            index = get_bits(window_sz2)
            for _ in range(get_bits(lookahead_sz2) + 1):
                if out_pos >= expected:
                    break
                value = window[(head - index - 1) & mask]
                out[out_pos] = value
                window[head & mask] = value
                head += 1
                out_pos += 1
    return bytes(out)


def _meatpack_decode(data):
    """Decode MeatPack / MeatPack-with-comments to text."""
    table = list(_MP_TABLE)
    packing = False
    pending_raw = 0
    held = None
    chars = []
    i = 0
    n = len(data)

    while i < n:
        b = data[i]
        i += 1

        if b == 0xFF and i < n and data[i] == 0xFF:
            i += 1
            if i < n:
                cmd = data[i]
                i += 1
                if cmd == _MP_ENABLE:
                    packing = True
                elif cmd == _MP_DISABLE:
                    packing = False
                elif cmd == _MP_RESET:
                    packing = False
                    table = list(_MP_TABLE)
                elif cmd == _MP_NO_SPACES:
                    table = list(_MP_TABLE)
                    table[11] = "E"
                elif cmd == _MP_SPACES:
                    table = list(_MP_TABLE)
            continue

        if pending_raw:
            pending_raw -= 1
            chars.append(chr(b))
            if pending_raw == 0 and held is not None:
                chars.append(held)
                held = None
            continue

        if not packing:
            chars.append(chr(b))
            continue

        lo, hi = b & 0x0F, (b >> 4) & 0x0F
        if lo == 0x0F and hi == 0x0F:
            pending_raw = 2
        elif lo == 0x0F:
            pending_raw = 1
            held = table[hi]
        elif hi == 0x0F:
            chars.append(table[lo])
            pending_raw = 1
        else:
            chars.append(table[lo])
            chars.append(table[hi])

    if held is not None:
        chars.append(held)
    text = "".join(chars).encode("latin-1").decode("utf-8", "replace")

    def respace(line):
        if " " in line or line[:1] not in "GM":
            return line
        return _RESPACE.sub(" ", line)

    # Pair-packing pads with an extra newline → drop blank lines.
    lines = [respace(line) for line in text.split("\n") if line]
    return ("\n".join(lines) + "\n") if lines else ""


def _meatpack_encode(text):
    """MeatPack with comments kept and spaces omitted (PrusaSlicer style)."""
    nibble = {c: i for i, c in enumerate(_MP_TABLE)}
    nibble["E"] = nibble.pop(" ")  # no-spaces: slot 11 encodes 'E'
    out = bytearray(_MP_SIGNAL + bytes((_MP_ENABLE,))
                    + _MP_SIGNAL + bytes((_MP_NO_SPACES,)))
    packing = True

    def pack_pair(a, b):
        la, lb = nibble.get(a), nibble.get(b)
        if la is not None and lb is not None:
            return bytes(((lb << 4) | la,))
        if la is not None:
            return bytes((0xF0 | la, ord(b)))
        if lb is not None:
            return bytes(((lb << 4) | 0x0F, ord(a)))
        return bytes((0xFF, ord(a), ord(b)))

    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = line.lstrip(" \t")
        if stripped.startswith(";"):
            if packing:
                out += _MP_SIGNAL + bytes((_MP_DISABLE,))
                packing = False
            out += (line + "\n").encode("utf-8")
            continue
        code = stripped.rstrip(" \t").replace(" ", "").replace("\t", "")
        if not code:
            continue
        if not packing:
            out += _MP_SIGNAL + bytes((_MP_ENABLE,))
            packing = True
        raw = code.encode("utf-8")
        raw += b"\n\n" if len(raw) % 2 == 0 else b"\n"
        for i in range(0, len(raw), 2):
            out += pack_pair(chr(raw[i]), chr(raw[i + 1]))
    return bytes(out)


def _heatshrink_compress(data, window_sz2, lookahead_sz2):
    """Heatshrink LZSS encoder (inverse of _heatshrink_decompress)."""
    size = len(data)
    window = (1 << window_sz2) - 1
    max_match = 1 << lookahead_sz2
    ref_bits = 1 + window_sz2 + lookahead_sz2
    output = bytearray()
    pending = pending_bits = pos = 0
    rfind = data.rfind

    def emit(bits, count):
        nonlocal pending, pending_bits
        pending = (pending << count) | bits
        pending_bits += count
        while pending_bits >= 8:
            pending_bits -= 8
            output.append((pending >> pending_bits) & 0xFF)
            pending &= (1 << pending_bits) - 1

    while pos < size:
        limit = min(max_match, size - pos)
        start = 0 if pos <= window else pos - window
        best = best_at = 0
        length = 2
        while length <= limit:
            found = rfind(data[pos:pos + length], start, pos + length - 1)
            if found < 0:
                break
            matched = length
            while matched < limit and data[found + matched] == data[pos + matched]:
                matched += 1
            best, best_at, length = matched, found, matched + 1
        if best:
            emit(((pos - best_at - 1) << lookahead_sz2) | (best - 1), ref_bits)
            pos += best
        else:
            emit(0x100 | data[pos], 9)
            pos += 1

    if pending_bits:
        emit(0, 8 - pending_bits)
    return bytes(output)


def _decompress(comp, payload, uncompressed_size):
    if comp == COMP_NONE:
        out = payload
    elif comp == COMP_DEFLATE:
        out = zlib.decompress(payload)
    elif comp == COMP_HEATSHRINK_11_4:
        out = _heatshrink_decompress(payload, 11, 4, uncompressed_size)
    elif comp == COMP_HEATSHRINK_12_4:
        out = _heatshrink_decompress(payload, 12, 4, uncompressed_size)
    else:
        raise ValueError(f"unsupported compression {comp}")
    if len(out) != uncompressed_size:
        raise ValueError(
            f"decompressed size {len(out)} != declared {uncompressed_size}")
    return out


def decode_bgcode(data):
    """Return plain G-code text from .bgcode bytes. Raises ValueError."""
    if len(data) < 10 or data[:4] != MAGIC:
        raise ValueError("not a .bgcode file")
    version, checksum_type = struct.unpack_from("<IH", data, 4)
    if version < 1:
        raise ValueError(f"unsupported .bgcode version {version}")
    if checksum_type not in (CHECKSUM_NONE, CHECKSUM_CRC32):
        raise ValueError(f"unsupported checksum type {checksum_type}")
    checksum_len = 4 if checksum_type == CHECKSUM_CRC32 else 0

    pos = 10
    parts = []
    while pos < len(data):
        if pos + 8 > len(data):
            raise ValueError("truncated block header")
        block_type, comp, uncompressed = struct.unpack_from("<HHI", data, pos)
        if uncompressed > _MAX_BLOCK:
            raise ValueError("block too large")
        if comp == COMP_NONE:
            hdr_len, payload_size = 8, uncompressed
        else:
            if pos + 12 > len(data):
                raise ValueError("truncated compressed block header")
            payload_size, = struct.unpack_from("<I", data, pos + 8)
            hdr_len = 12

        params_len = 6 if block_type == BLK_THUMBNAIL else 2
        content = pos + hdr_len
        payload_start = content + params_len
        payload_end = payload_start + payload_size
        block_end = payload_end + checksum_len
        if block_end > len(data):
            raise ValueError("truncated block")

        if checksum_len:
            stored, = struct.unpack_from("<I", data, payload_end)
            if zlib.crc32(data[pos:payload_end]) & 0xFFFFFFFF != stored:
                raise ValueError("block checksum mismatch")

        if block_type == BLK_GCODE:
            encoding, = struct.unpack_from("<H", data, content)
            raw = _decompress(comp, data[payload_start:payload_end],
                              uncompressed)
            if encoding == ENC_NONE:
                parts.append(raw.decode("utf-8", "replace"))
            elif encoding in (ENC_MEATPACK, ENC_MEATPACK_COMMENTS):
                parts.append(_meatpack_decode(raw))
            else:
                raise ValueError(f"unsupported G-code encoding {encoding}")

        pos = block_end

    if not parts:
        raise ValueError("no G-code blocks in .bgcode file")
    return "".join(parts)


def _block(block_type, params, payload, compression=COMP_NONE, compressed=None):
    if compression == COMP_NONE:
        header = struct.pack("<HHI", block_type, compression, len(payload))
        body = payload
    else:
        body = compressed
        header = struct.pack("<HHII", block_type, compression, len(payload),
                             len(body))
    chunk = header + params + body
    return chunk + struct.pack("<I", zlib.crc32(chunk) & 0xFFFFFFFF)


def _ini_block(block_type, pairs):
    text = "".join(f"{key} = {value}\n" for key, value in pairs).encode()
    return _block(block_type, struct.pack("<H", ENC_NONE), text)


def _split_gcode(text):
    """Split text into chunks of at most _GCODE_BLOCK_SIZE whole lines."""
    data = text.encode("utf-8")
    start, size = 0, len(data)
    while size - start > _GCODE_BLOCK_SIZE:
        end = data.rfind(b"\n", start, start + _GCODE_BLOCK_SIZE) + 1
        if end <= start:
            end = data.find(b"\n", start + _GCODE_BLOCK_SIZE)
            end = size if end < 0 else end + 1
        yield data[start:end]
        start = end
    if start < size:
        yield data[start:]


def encode_bgcode(text):
    """Build .bgcode: MeatPack + Heatshrink 12/4, as PrusaSlicer writes."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if text and not text.endswith("\n"):
        text += "\n"
    out = bytearray(MAGIC + struct.pack("<IH", VERSION, CHECKSUM_CRC32))
    out += _ini_block(BLK_FILE_METADATA, [("Producer", "bCNC")])
    out += _ini_block(BLK_PRINTER_METADATA, [("printer_model", "bCNC")])
    out += _ini_block(BLK_PRINT_METADATA, [("estimated printing time (normal mode)",
                                            "0")])
    out += _ini_block(BLK_SLICER_METADATA, [("slicer", "bCNC")])
    params = struct.pack("<H", ENC_MEATPACK_COMMENTS)
    for chunk in _split_gcode(text) if text else [b""]:
        encoded = _meatpack_encode(chunk.decode("utf-8"))
        compressed = _heatshrink_compress(encoded, 12, 4)
        out += _block(BLK_GCODE, params, encoded,
                      COMP_HEATSHRINK_12_4, compressed)
    return bytes(out)


class BgcodeFormat(FileFormat):
    name = _("Binary G-Code")
    extensions = (".bgcode",)
    native = False
    priority = 15

    def load(self, gcode, filename):
        try:
            with open(filename, "rb") as f:
                text = decode_bgcode(f.read())
        except ValueError as e:
            raise FormatError(f"{filename}: {e}") from e
        gcode.init()
        gcode.filename = ""
        gcode.cnc.initPath()
        gcode.cnc.resetAllMargins()
        gcode._blocksExist = False
        for line in text.splitlines():
            gcode._addLine(line.replace("\x0d", ""))
        gcode._trim()

    def save(self, gcode, filename):
        buf = io.StringIO()
        for block in gcode.blocks:
            block.write(buf)
        with open(filename, "wb") as f:
            f.write(encode_bgcode(buf.getvalue()))
        return True
