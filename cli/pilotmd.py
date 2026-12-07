#!/usr/bin/env python3
"""
PilotMD Companion CLI

Compiles a directory of Markdown (*.md) files into a Palm OS PDB database
(Creator: 'PlMD', Type: 'DATA') readable by the PilotMD Palm OS 2.0+ app.
"""

import argparse
import datetime
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import List, Optional, Tuple, Union

# Palm OS PDB constants
PDB_CREATOR = b"PlMD"
PDB_TYPE = b"DATA"
PDB_ATTR_BACKUP = 0x0008
PALM_EPOCH_OFFSET = 2082844800  # Seconds between 1904-01-01 and 1970-01-01
MAX_RECORD_SIZE = 60000         # Safe limit under Palm OS ~64KB record cap

# PilotMD record format constants
RECORD_MAGIC = b"PM"
RECORD_VERSION = 2

BLK_END = 0
BLK_H1 = 1
BLK_H2 = 2
BLK_H3 = 3
BLK_PARA = 4
BLK_BULLET = 5
BLK_QUOTE = 6
BLK_CODE = 7
BLK_HR = 8
BLK_BLANK = 9
BLK_IMAGE = 10
BLK_IMAGE_COLOR = 11

IMAGE_MAX_WIDTH = 152
IMAGE_MAX_HEIGHT = 180

STYLE_NORMAL = "\x01"
STYLE_BOLD = "\x02"
STYLE_ITALIC = "\x03"
STYLE_CODE = "\x04"

BLOCK_NAMES = {
    BLK_END: "END",
    BLK_H1: "H1",
    BLK_H2: "H2",
    BLK_H3: "H3",
    BLK_PARA: "PARA",
    BLK_BULLET: "BULLET",
    BLK_QUOTE: "QUOTE",
    BLK_CODE: "CODE",
    BLK_HR: "HR",
    BLK_BLANK: "BLANK",
    BLK_IMAGE: "IMAGE",
    BLK_IMAGE_COLOR: "IMAGE_COLOR",
}

# Unicode replacements for characters outside CP1252
UNICODE_FALLBACKS = {
    "\u2014": "--",   # em dash (also in cp1252, kept readable)
    "\u2013": "-",    # en dash
    "\u2018": "'",    # left single quote
    "\u2019": "'",    # right single quote
    "\u201c": '"',    # left double quote
    "\u201d": '"',    # right double quote
    "\u2026": "...",  # ellipsis
    "\u00a0": " ",    # nbsp
    "\u2192": "->",   # right arrow
    "\u2190": "<-",   # left arrow
    "\u2194": "<->",  # left-right arrow
    "\u2713": "[x]",  # checkmark
    "\u2714": "[x]",
    "\u2717": "[ ]",  # ballot x
    "\u2610": "[ ]",  # empty checkbox
    "\u2611": "[x]",  # checked checkbox
}


def sanitize_text(text: str) -> str:
    """Normalize Unicode and strip control characters (preserving style codes)."""
    for src, dst in UNICODE_FALLBACKS.items():
        text = text.replace(src, dst)
    text = text.replace("\t", "  ")
    # Strip any raw control characters other than our style codes (0x01-0x04)
    cleaned = []
    for ch in text:
        code = ord(ch)
        if code >= 0x20 or code in (1, 2, 3, 4):
            cleaned.append(ch)
    return "".join(cleaned)


def encode_palm(text: str) -> bytes:
    """Encode text to CP1252 (Palm OS Latin-1/Windows-1252 character set)."""
    text = sanitize_text(text)
    return text.encode("cp1252", errors="replace")


def parse_inline(text: str) -> str:
    """
    Convert Markdown inline formatting into PilotMD inline style escape codes:
      **bold** / __bold__       -> STYLE_BOLD ... STYLE_NORMAL
      *italic* / _italic_       -> STYLE_ITALIC ... STYLE_NORMAL
      `code`                    -> STYLE_CODE ... STYLE_NORMAL
      [label](url)              -> label (url) or label
      ![alt](src)               -> [Image: alt]
    """
    # Strip any stray control chars from source text first
    text = "".join(ch for ch in text if ord(ch) >= 0x20 or ch == "\t")

    # Images: ![alt](url) -> [Image: alt]
    text = re.sub(
        r"!\[([^\]]*)\]\([^)]+\)",
        lambda m: f"[Image: {m.group(1)}]" if m.group(1) else "[Image]",
        text,
    )

    # Links: [text](url) -> text
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1", text)

    # Tokenize inline code first so markdown inside backticks is untouched
    parts = re.split(r"(`[^`]+`)", text)
    out = []
    for part in parts:
        if len(part) >= 2 and part.startswith("`") and part.endswith("`"):
            inner = part[1:-1]
            out.append(f"{STYLE_CODE}{inner}{STYLE_NORMAL}")
        else:
            # Bold+italic ***text***
            seg = re.sub(
                r"\*\*\*([^*]+)\*\*\*",
                lambda m: f"{STYLE_BOLD}{m.group(1)}{STYLE_NORMAL}",
                part,
            )
            # Bold **text** or __text__
            seg = re.sub(
                r"\*\*([^*]+)\*\*",
                lambda m: f"{STYLE_BOLD}{m.group(1)}{STYLE_NORMAL}",
                seg,
            )
            seg = re.sub(
                r"(?<!\w)__([^_]+)__(?!\w)",
                lambda m: f"{STYLE_BOLD}{m.group(1)}{STYLE_NORMAL}",
                seg,
            )
            # Italic *text* or _text_
            seg = re.sub(
                r"(?<!\*)\*([^*]+)\*(?!\*)",
                lambda m: f"{STYLE_ITALIC}{m.group(1)}{STYLE_NORMAL}",
                seg,
            )
            seg = re.sub(
                r"(?<!\w)_([^_]+)_(?!\w)",
                lambda m: f"{STYLE_ITALIC}{m.group(1)}{STYLE_NORMAL}",
                seg,
            )
            # Strikethrough ~~text~~
            seg = re.sub(r"~~([^~]+)~~", r"\1", seg)
            # Unescape backslash-escaped punctuation
            seg = re.sub(r"\\([\\`*_{}\[\]()#+\-.!])", r"\1", seg)
            out.append(seg)

    return "".join(out)


def floyd_steinberg_1bit(gray: List[List[float]], width: int, height: int) -> bytes:
    """Dither a 2D grayscale image (0=black, 255=white) into Palm OS 1-bit MSB-first bitmap rows."""
    row_bytes = ((width + 15) // 16) * 2
    out = bytearray(row_bytes * height)

    for y in range(height):
        row = gray[y]
        next_row = gray[y + 1] if y + 1 < height else None
        for x in range(width):
            old_val = row[x]
            new_val = 255.0 if old_val >= 128.0 else 0.0
            err = old_val - new_val

            # Palm OS 1-bit: bit=1 is black (ink), bit=0 is white (background)
            if new_val == 0.0:
                out[y * row_bytes + (x >> 3)] |= 0x80 >> (x & 7)

            if x + 1 < width:
                row[x + 1] += err * (7.0 / 16.0)
            if next_row is not None:
                if x > 0:
                    next_row[x - 1] += err * (3.0 / 16.0)
                next_row[x] += err * (5.0 / 16.0)
                if x + 1 < width:
                    next_row[x + 1] += err * (1.0 / 16.0)

    return bytes(out)


def _palm8_color_index(r: int, g: int, b: int) -> Tuple[int, Tuple[int, int, int]]:
    """
    Map an RGB triple to the nearest index in the Palm OS 3.5+ 8-bit system
    216-color web-safe palette, returning (palm_index, (qr, qg, qb)).
    """
    # Quantize each channel to {0xFF, 0xCC, 0x99, 0x66, 0x33, 0x00} (index 0..5)
    ri = max(0, min(5, 5 - int(round(r / 51.0))))
    gi = max(0, min(5, 5 - int(round(g / 51.0))))
    bi = max(0, min(5, 5 - int(round(b / 51.0))))

    qr = (5 - ri) * 51
    qg = (5 - gi) * 51
    qb = (5 - bi) * 51

    if ri == 5 and gi == 5 and bi == 5:
        return 255, (0, 0, 0)

    half = 108 if bi >= 3 else 0
    b_sub = bi % 3
    idx = half + ri * 18 + b_sub * 6 + gi
    return idx, (qr, qg, qb)


def floyd_steinberg_8bit_color(
    rgb: List[List[List[float]]], width: int, height: int
) -> bytes:
    """Dither a 2D RGB image into Palm OS 8-bit system palette indices (even rowBytes)."""
    row_bytes = ((width + 1) // 2) * 2
    out = bytearray(row_bytes * height)

    for y in range(height):
        row = rgb[y]
        next_row = rgb[y + 1] if y + 1 < height else None
        for x in range(width):
            r = max(0.0, min(255.0, row[x][0]))
            g = max(0.0, min(255.0, row[x][1]))
            b = max(0.0, min(255.0, row[x][2]))

            idx, (qr, qg, qb) = _palm8_color_index(int(r), int(g), int(b))
            out[y * row_bytes + x] = idx

            er = r - qr
            eg = g - qg
            eb = b - qb

            if x + 1 < width:
                row[x + 1][0] += er * (7.0 / 16.0)
                row[x + 1][1] += eg * (7.0 / 16.0)
                row[x + 1][2] += eb * (7.0 / 16.0)
            if next_row is not None:
                if x > 0:
                    next_row[x - 1][0] += er * (3.0 / 16.0)
                    next_row[x - 1][1] += eg * (3.0 / 16.0)
                    next_row[x - 1][2] += eb * (3.0 / 16.0)
                next_row[x][0] += er * (5.0 / 16.0)
                next_row[x][1] += eg * (5.0 / 16.0)
                next_row[x][2] += eb * (5.0 / 16.0)
                if x + 1 < width:
                    next_row[x + 1][0] += er * (1.0 / 16.0)
                    next_row[x + 1][1] += eg * (1.0 / 16.0)
                    next_row[x + 1][2] += eb * (1.0 / 16.0)

    return bytes(out)


def _read_bmp_rgb(bmp_path: Path) -> Tuple[int, int, List[List[List[float]]]]:
    """Read an uncompressed 24-bit or 32-bit BMP into a top-down 2D RGB float array."""
    data = bmp_path.read_bytes()
    if len(data) < 54 or data[:2] != b"BM":
        raise ValueError("Unsupported BMP header")

    pixel_offset = struct.unpack_from("<I", data, 10)[0]
    width = struct.unpack_from("<i", data, 18)[0]
    height_raw = struct.unpack_from("<i", data, 22)[0]
    bpp = struct.unpack_from("<H", data, 28)[0]
    compression = struct.unpack_from("<I", data, 30)[0]

    if compression not in (0, 3) or bpp not in (24, 32):
        raise ValueError(f"Unsupported BMP format (bpp={bpp}, comp={compression})")

    top_down = height_raw < 0
    height = abs(height_raw)
    bytes_per_px = bpp // 8
    stride = ((width * bytes_per_px + 3) // 4) * 4

    rgb: List[List[List[float]]] = []
    for y in range(height):
        src_y = y if top_down else (height - 1 - y)
        row_start = pixel_offset + src_y * stride
        row: List[List[float]] = []
        for x in range(width):
            px = row_start + x * bytes_per_px
            b = float(data[px])
            g = float(data[px + 1])
            r = float(data[px + 2])
            if bytes_per_px == 4:
                a = data[px + 3] / 255.0
                r = r * a + 255.0 * (1.0 - a)
                g = g * a + 255.0 * (1.0 - a)
                b = b * a + 255.0 * (1.0 - a)
            row.append([r, g, b])
        rgb.append(row)

    return width, height, rgb


def _scale_rgb(
    rgb: List[List[List[float]]], src_w: int, src_h: int, dst_w: int, dst_h: int
) -> List[List[List[float]]]:
    """Area-average downsample a 2D RGB image."""
    if src_w == dst_w and src_h == dst_h:
        return rgb
    out: List[List[List[float]]] = []
    for y in range(dst_h):
        y0 = (y * src_h) / dst_h
        y1 = ((y + 1) * src_h) / dst_h
        iy0 = int(y0)
        iy1 = max(iy0 + 1, min(src_h, int(y1 + 0.9999)))
        row: List[List[float]] = []
        for x in range(dst_w):
            x0 = (x * src_w) / dst_w
            x1 = ((x + 1) * src_w) / dst_w
            ix0 = int(x0)
            ix1 = max(ix0 + 1, min(src_w, int(x1 + 0.9999)))
            tr = tg = tb = 0.0
            count = 0
            for sy in range(iy0, iy1):
                srow = rgb[sy]
                for sx in range(ix0, ix1):
                    tr += srow[sx][0]
                    tg += srow[sx][1]
                    tb += srow[sx][2]
                    count += 1
            if count:
                row.append([tr / count, tg / count, tb / count])
            else:
                row.append([255.0, 255.0, 255.0])
        out.append(row)
    return out


def _pack_dual_image(rgb: List[List[List[float]]], nw: int, nh: int) -> Tuple[bytes, bytes]:
    """Return (mono_payload, dual_color_payload) for a scaled RGB image."""
    gray = [
        [0.299 * px[0] + 0.587 * px[1] + 0.114 * px[2] for px in row]
        for row in rgb
    ]
    mono_bits = floyd_steinberg_1bit(gray, nw, nh)
    color_bits = floyd_steinberg_8bit_color(rgb, nw, nh)
    hdr = struct.pack(">HH", nw, nh)
    return hdr + mono_bits, hdr + mono_bits + color_bits


def load_image_palmos(
    img_path: Path, max_width: int = IMAGE_MAX_WIDTH, max_height: int = IMAGE_MAX_HEIGHT
) -> Optional[Tuple[bytes, bytes]]:
    """
    Load an image, scale down to <= max_width (preserving aspect ratio),
    and return (mono_1bit_payload, dual_1bit_and_8bit_color_payload).
    """
    if not img_path.exists() or not img_path.is_file():
        return None

    # Prefer Pillow if installed
    try:
        from PIL import Image  # type: ignore

        with Image.open(img_path) as im:
            im = im.convert("RGBA")
            bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
            im = Image.alpha_composite(bg, im).convert("RGB")
            w, h = im.size
            scale = min(1.0, max_width / float(w), max_height / float(h))
            nw = max(1, int(round(w * scale)))
            nh = max(1, int(round(h * scale)))
            if (nw, nh) != (w, h):
                im = im.resize((nw, nh), Image.Resampling.LANCZOS)
            px = list(im.getdata())
            rgb = [
                [[float(px[y * nw + x][0]), float(px[y * nw + x][1]), float(px[y * nw + x][2])] for x in range(nw)]
                for y in range(nh)
            ]
            return _pack_dual_image(rgb, nw, nh)
    except ImportError:
        pass
    except Exception:
        return None

    # Fallback: macOS built-in sips -> uncompressed BMP -> pure-Python scale & dither
    if not shutil.which("sips"):
        return None

    with tempfile.TemporaryDirectory() as td:
        tmp_bmp = Path(td) / "conv.bmp"
        try:
            subprocess.run(
                ["sips", "-s", "format", "bmp", str(img_path), "--out", str(tmp_bmp)],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            w, h, rgb = _read_bmp_rgb(tmp_bmp)
            if w <= 0 or h <= 0:
                return None
            scale = min(1.0, max_width / float(w), max_height / float(h))
            nw = max(1, int(round(w * scale)))
            nh = max(1, int(round(h * scale)))
            rgb = _scale_rgb(rgb, w, h, nw, nh)
            return _pack_dual_image(rgb, nw, nh)
        except Exception:
            return None


def parse_markdown(
    content: str, fallback_title: str, base_dir: Optional[Path] = None
) -> Tuple[str, List[Tuple[int, int, Union[str, bytes]]]]:
    """
    Parse Markdown source into (title, blocks).
    Each block is (block_type, indent_px, styled_text_or_binary_payload).
    """
    lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: List[Tuple[int, int, Union[str, bytes]]] = []
    doc_title = fallback_title
    found_h1 = False

    in_code = False
    para_buf: List[str] = []

    def flush_para():
        nonlocal para_buf
        if para_buf:
            joined = " ".join(s.strip() for s in para_buf if s.strip())
            if joined:
                blocks.append((BLK_PARA, 0, parse_inline(joined)))
            para_buf = []

    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()

        # Fenced code block
        if stripped.startswith("```") or stripped.startswith("~~~"):
            flush_para()
            in_code = not in_code
            if not in_code:
                blocks.append((BLK_BLANK, 0, ""))
            i += 1
            continue

        if in_code:
            blocks.append((BLK_CODE, 4, raw.replace("\t", "  ")))
            i += 1
            continue

        # Blank line
        if not stripped:
            flush_para()
            if blocks and blocks[-1][0] != BLK_BLANK:
                blocks.append((BLK_BLANK, 0, ""))
            i += 1
            continue

        # Standalone image: ![alt](path) or ![alt](path "title")
        m_img = re.match(r'^!\[([^\]]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)$', stripped)
        if m_img:
            flush_para()
            alt = m_img.group(1).strip()
            src = m_img.group(2).strip()
            img_pair = None
            if base_dir is not None and not src.startswith(("http://", "https://")):
                img_pair = load_image_palmos((base_dir / src).resolve())
            if img_pair is not None:
                blocks.append((BLK_IMAGE_COLOR, 0, img_pair))
                if alt:
                    blocks.append((BLK_PARA, 0, f"{STYLE_ITALIC}{alt}{STYLE_NORMAL}"))
            else:
                label = f"[Image: {alt}]" if alt else "[Image]"
                blocks.append((BLK_PARA, 0, label))
            i += 1
            continue

        # Horizontal rule
        if re.match(r"^([-*_])(\s*\1){2,}$", stripped):
            flush_para()
            blocks.append((BLK_HR, 0, ""))
            i += 1
            continue

        # ATX Headings (#, ##, ###, ...)
        m_head = re.match(r"^(#{1,6})\s+(.*?)(?:\s+#+)?$", stripped)
        if m_head:
            flush_para()
            level = len(m_head.group(1))
            htext = m_head.group(2).strip()
            plain_title = re.sub(r"[`*_~]", "", htext).strip()
            if level == 1 and not found_h1 and plain_title:
                doc_title = plain_title
                found_h1 = True
            btype = BLK_H1 if level == 1 else (BLK_H2 if level == 2 else BLK_H3)
            blocks.append((btype, 0, parse_inline(htext)))
            i += 1
            continue

        # Blockquote
        if stripped.startswith(">"):
            flush_para()
            qtext = re.sub(r"^>\s?", "", stripped)
            blocks.append((BLK_QUOTE, 8, parse_inline(qtext)))
            i += 1
            continue

        # Unordered list item (-, *, +) and task lists (- [ ] / - [x])
        m_ul = re.match(r"^(\s*)[-*+]\s+(.*)$", raw)
        if m_ul:
            flush_para()
            depth = min(len(m_ul.group(1)) // 2, 3)
            item_text = m_ul.group(2).strip()
            # Handle task list checkboxes
            if item_text.startswith("[ ] "):
                prefix = "[ ] "
                item_text = item_text[4:]
            elif item_text.startswith("[x] ") or item_text.startswith("[X] "):
                prefix = "[x] "
                item_text = item_text[4:]
            else:
                # CP1252 bullet char (0x95 = U+2022)
                prefix = "\u2022 "
            indent = depth * 8
            blocks.append((BLK_BULLET, indent, prefix + parse_inline(item_text)))
            i += 1
            continue

        # Ordered list item (1. item)
        m_ol = re.match(r"^(\s*)(\d+)\.\s+(.*)$", raw)
        if m_ol:
            flush_para()
            depth = min(len(m_ol.group(1)) // 2, 3)
            num = m_ol.group(2)
            item_text = m_ol.group(3).strip()
            indent = depth * 8
            blocks.append((BLK_BULLET, indent, f"{num}. " + parse_inline(item_text)))
            i += 1
            continue

        # Setext H1/H2 underline
        if para_buf and re.match(r"^={3,}$", stripped):
            htext = " ".join(s.strip() for s in para_buf)
            para_buf = []
            if not found_h1:
                doc_title = re.sub(r"[`*_~]", "", htext).strip() or doc_title
                found_h1 = True
            blocks.append((BLK_H1, 0, parse_inline(htext)))
            i += 1
            continue
        if para_buf and re.match(r"^-{3,}$", stripped):
            htext = " ".join(s.strip() for s in para_buf)
            para_buf = []
            blocks.append((BLK_H2, 0, parse_inline(htext)))
            i += 1
            continue

        # Regular paragraph line
        para_buf.append(raw)
        i += 1

    flush_para()

    # Trim trailing blank blocks
    while blocks and blocks[-1][0] == BLK_BLANK:
        blocks.pop()

    return doc_title, blocks


def file_created_date(path: Path) -> str:
    """Return file creation date formatted in classic Palm OS Mail style (M/D/YY)."""
    st = path.stat()
    ts = getattr(st, "st_birthtime", None)
    if not ts or ts <= 0:
        ts = st.st_mtime
    dt = datetime.datetime.fromtimestamp(ts)
    return f"{dt.month}/{dt.day}/{dt.year % 100:02d}"


def encode_record(
    title: str, blocks: List[Tuple[int, int, Union[str, bytes]]], date_str: str = ""
) -> bytes:
    """Serialize a parsed Markdown document into a PilotMD v2 binary PDB record."""
    title_bytes = encode_palm(title[:63])  # Cap title to 63 bytes
    date_bytes = encode_palm(date_str[:15])  # Cap date string to 15 bytes
    buf = bytearray()

    # Header: magic(2), version(1), dateLen(1), titleLen(2), blockCount(2)
    buf.extend(
        struct.pack(
            ">2sBBHH",
            RECORD_MAGIC,
            RECORD_VERSION,
            len(date_bytes),
            len(title_bytes),
            len(blocks),
        )
    )
    buf.extend(title_bytes)
    buf.append(0)  # NUL terminator for title
    buf.extend(date_bytes)
    buf.append(0)  # NUL terminator for date
    if len(buf) % 2 != 0:
        buf.append(0)  # 2-byte alignment for m68k

    for btype, indent, payload in blocks:
        if btype == BLK_IMAGE_COLOR:
            mono_payload, color_payload = payload
            # Use dual 1-bit+8-bit color if it fits comfortably; fall back to 1-bit if near 60KB cap
            if len(buf) + 4 + len(color_payload) + 4096 <= MAX_RECORD_SIZE:
                buf.extend(struct.pack(">BBH", BLK_IMAGE_COLOR, indent & 0xFF, len(color_payload)))
                buf.extend(color_payload)
            elif len(buf) + 4 + len(mono_payload) + 6 <= MAX_RECORD_SIZE:
                buf.extend(struct.pack(">BBH", BLK_IMAGE, indent & 0xFF, len(mono_payload)))
                buf.extend(mono_payload)
            else:
                continue
            if len(buf) % 2 != 0:
                buf.append(0)  # 2-byte alignment
        elif btype == BLK_IMAGE:
            assert isinstance(payload, bytes)
            if len(buf) + 4 + len(payload) + 6 > MAX_RECORD_SIZE:
                break
            buf.extend(struct.pack(">BBH", btype, indent & 0xFF, len(payload)))
            buf.extend(payload)
            if len(buf) % 2 != 0:
                buf.append(0)  # 2-byte alignment
        else:
            assert isinstance(payload, str)
            text_bytes = encode_palm(payload)
            if len(buf) + 4 + len(text_bytes) + 6 > MAX_RECORD_SIZE:
                break
            buf.extend(struct.pack(">BBH", btype, indent & 0xFF, len(text_bytes)))
            buf.extend(text_bytes)
            buf.append(0)  # NUL terminator
            if len(buf) % 2 != 0:
                buf.append(0)  # 2-byte alignment

    # Append BLK_END sentinel
    buf.extend(struct.pack(">BBH", BLK_END, 0, 0))
    return bytes(buf)


def build_pdb(db_name: str, records: List[bytes], output_path: Path) -> None:
    """Write a Palm OS PDB file containing the given list of binary records."""
    name_bytes = encode_palm(db_name)[:31]
    name_field = name_bytes.ljust(32, b"\x00")

    now_palm = int(time.time()) + PALM_EPOCH_OFFSET
    num_records = len(records)

    # 78-byte PDB header
    header = struct.pack(
        ">32sHHIIIIII4s4sIIH",
        name_field,
        PDB_ATTR_BACKUP,
        1,              # version
        now_palm,       # creationDate
        now_palm,       # modificationDate
        0,              # lastBackupDate
        0,              # modificationNumber
        0,              # appInfoID
        0,              # sortInfoID
        PDB_TYPE,       # type ('DATA')
        PDB_CREATOR,    # creator ('PlMD')
        0,              # uniqueIDSeed
        0,              # nextRecordListID
        num_records,    # numberOfRecords
    )
    assert len(header) == 78

    # Record entry list starts right after 78-byte header, followed by 2-byte gap
    data_offset = 78 + (num_records * 8) + 2
    entry_list = bytearray()
    for idx, rec in enumerate(records):
        unique_id = idx + 1
        uid_bytes = struct.pack(">I", unique_id)[1:]  # 3-byte big-endian
        entry_list.extend(struct.pack(">IB", data_offset, 0))
        entry_list.extend(uid_bytes)
        data_offset += len(rec)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "wb") as f:
        f.write(header)
        f.write(entry_list)
        f.write(b"\x00\x00")
        for rec in records:
            f.write(rec)


def inspect_pdb(pdb_path: Path) -> None:
    """Inspect a PilotMD PDB file and print its metadata and record summary."""
    data = pdb_path.read_bytes()
    if len(data) < 78:
        raise ValueError("File is too small to be a valid PDB")

    (
        name_raw,
        attrs,
        version,
        ctime,
        mtime,
        _btime,
        _modnum,
        _appinfo,
        _sortinfo,
        db_type,
        creator,
        _uid_seed,
        _next_id,
        num_records,
    ) = struct.unpack(">32sHHIIIIII4s4sIIH", data[:78])

    name = name_raw.split(b"\x00", 1)[0].decode("cp1252", errors="replace")
    print(f"PDB: {pdb_path}")
    print(f"  Name:    {name}")
    print(f"  Type:    {db_type.decode('ascii', errors='replace')}  Creator: {creator.decode('ascii', errors='replace')}")
    print(f"  Attrs:   0x{attrs:04x}  Version: {version}  Records: {num_records}")

    offsets = []
    for i in range(num_records):
        pos = 78 + i * 8
        off = struct.unpack(">I", data[pos : pos + 4])[0]
        offsets.append(off)
    offsets.append(len(data))

    for i in range(num_records):
        rec = data[offsets[i] : offsets[i + 1]]
        magic, rver, date_len, title_len, blk_count = struct.unpack(">2sBBHH", rec[:8])
        title = rec[8 : 8 + title_len].decode("cp1252", errors="replace")
        date_str = ""
        if rver >= 2 and date_len > 0:
            dstart = 8 + title_len + 1
            date_str = rec[dstart : dstart + date_len].decode("cp1252", errors="replace")
        print(f"  [{i:2d}] {title!r} ({date_str}, {len(rec)} bytes, v{rver}, {blk_count} blocks)")


def collect_markdown_files(input_dir: Path) -> List[Path]:
    """Recursively find all *.md / *.markdown files in input_dir, sorted."""
    if not input_dir.exists():
        raise FileNotFoundError(f"Input directory not found: {input_dir}")
    files = [
        p
        for p in input_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in (".md", ".markdown")
    ]
    files.sort(key=lambda p: p.relative_to(input_dir).as_posix().lower())
    return files


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compile Markdown files into a Palm OS PDB for PilotMD."
    )
    parser.add_argument(
        "-i",
        "--input",
        default="markdown",
        help="Input directory containing Markdown files (default: markdown)",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="PilotMD-Docs.pdb",
        help="Output PDB file path (default: PilotMD-Docs.pdb)",
    )
    parser.add_argument(
        "-n",
        "--name",
        default="PilotMD-Docs",
        help="Palm OS database name, max 31 chars (default: PilotMD-Docs)",
    )
    parser.add_argument(
        "--inspect",
        metavar="PDB_FILE",
        help="Inspect an existing PilotMD PDB file instead of building",
    )
    args = parser.parse_args()

    if args.inspect:
        inspect_pdb(Path(args.inspect))
        return 0

    input_dir = Path(args.input)
    output_path = Path(args.output)
    md_files = collect_markdown_files(input_dir)

    if not md_files:
        print(f"Warning: No .md files found in {input_dir}", file=sys.stderr)

    records: List[bytes] = []
    for path in md_files:
        rel = path.relative_to(input_dir)
        fallback_title = rel.with_suffix("").as_posix()
        content = path.read_text(encoding="utf-8", errors="replace")
        date_str = file_created_date(path)
        title, blocks = parse_markdown(content, fallback_title, base_dir=path.parent)
        rec = encode_record(title, blocks, date_str)
        records.append(rec)
        print(f"  + {rel.as_posix()} -> {title!r} [{date_str}] ({len(blocks)} blocks, {len(rec)} bytes)")

    build_pdb(args.name, records, output_path)
    print(f"Wrote {output_path} ({len(records)} document(s), {output_path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
