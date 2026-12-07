from __future__ import annotations

import struct
import zlib
from pathlib import Path
from xml.sax.saxutils import escape


def _chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def write_png(path: Path, width: int, height: int, pixels: bytes) -> None:
    raw = bytearray()
    stride = width * 3
    for y in range(height):
        raw.append(0)
        raw.extend(pixels[y * stride : (y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + _chunk(b"IEND", b"")
    path.write_bytes(png)


def _set_pixel(buf: bytearray, width: int, height: int, x: int, y: int, color: tuple[int, int, int]) -> None:
    if x < 0 or y < 0 or x >= width or y >= height:
        return
    index = (y * width + x) * 3
    buf[index : index + 3] = bytes(color)


def _rect(buf: bytearray, width: int, height: int, x: int, y: int, w: int, h: int, fill, border) -> None:
    for py in range(y, y + h):
        for px in range(x, x + w):
            edge = px in (x, x + w - 1) or py in (y, y + h - 1)
            _set_pixel(buf, width, height, px, py, border if edge else fill)


def _line(buf, width, height, x0, y0, x1, y1, color) -> None:
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    while True:
        for ox in range(-1, 2):
            for oy in range(-1, 2):
                _set_pixel(buf, width, height, x0 + ox, y0 + oy, color)
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def render(spec: dict, svg_path: Path, png_path: Path, mermaid_path: Path) -> None:
    nodes = spec["nodes"]
    edges = spec["edges"]
    cols = 3 if len(nodes) > 1 else 1
    boxes = {}
    for index, node in enumerate(nodes):
        col = index % cols
        row = index // cols
        boxes[node["id"]] = (40 + col * 250, 80 + row * 150, 200, 72, node["label"])
    rows = max(1, (len(nodes) + cols - 1) // cols)
    width = 40 + cols * 250
    height = 100 + rows * 150
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#f7f4ee"/>',
        f'<text x="24" y="36" font-family="Segoe UI, sans-serif" font-size="20" fill="#1f2933">{escape(spec["title"])}</text>',
    ]
    mermaid = ["flowchart LR"]
    pixels = bytearray([247, 244, 238] * width * height)
    ink = (31, 41, 51)
    fill = (255, 255, 255)
    accent = (28, 100, 138)
    for ident, (x, y, w, h, label) in boxes.items():
        _rect(pixels, width, height, x, y, w, h, fill, accent)
        svg.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="#ffffff" stroke="#1c648a" stroke-width="2"/>'
        )
        svg.append(
            f'<text x="{x + 16}" y="{y + 42}" font-family="Segoe UI, sans-serif" font-size="16" fill="#1f2933">{escape(label)}</text>'
        )
        mermaid.append(f'  {ident}["{label.replace(chr(34), "")}"]')
    for edge in edges:
        if edge["src"] not in boxes or edge["dst"] not in boxes:
            continue
        x, y, w, h, _label = boxes[edge["src"]]
        x2, y2, w2, h2, _label2 = boxes[edge["dst"]]
        start = (x + w, y + h // 2)
        end = (x2, y2 + h2 // 2)
        _line(pixels, width, height, start[0], start[1], end[0], end[1], ink)
        svg.append(
            f'<line x1="{start[0]}" y1="{start[1]}" x2="{end[0]}" y2="{end[1]}" stroke="#1f2933" stroke-width="2" marker-end="url(#arrow)"/>'
        )
        if edge["label"]:
            mx = (start[0] + end[0]) // 2
            my = (start[1] + end[1]) // 2 - 8
            svg.append(
                f'<text x="{mx}" y="{my}" font-family="Segoe UI, sans-serif" font-size="12" fill="#52606d">{escape(edge["label"])}</text>'
            )
        suffix = f'|{edge["label"]}|' if edge["label"] else ""
        mermaid.append(f'  {edge["src"]} -->{suffix} {edge["dst"]}')
    svg.insert(2, '<defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto"><path d="M0,0 L6,3 L0,6 Z" fill="#1f2933"/></marker></defs>')
    svg.append("</svg>")
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text("\n".join(svg), encoding="utf-8")
    write_png(png_path, width, height, bytes(pixels))
    mermaid_path.write_text("\n".join(mermaid) + "\n", encoding="utf-8")
