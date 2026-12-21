"""QR codes for pairing, plus a LAN beacon so the phone finds the PC.

``segno`` is a pure-Python QR encoder (no Pillow, no C extension), so the same
code path works in the packaged ``.exe``. When it is missing we degrade to the
plain URL instead of failing the request.
"""
from __future__ import annotations

import io
import logging

log = logging.getLogger(__name__)


def available() -> bool:
    try:
        import segno  # noqa: F401

        return True
    except Exception:
        return False


def png(text: str, scale: int = 6, border: int = 2) -> bytes:
    """Render ``text`` as a PNG QR code."""
    import segno

    buffer = io.BytesIO()
    segno.make(text, error="m").save(buffer, kind="png", scale=max(1, scale), border=border)
    return buffer.getvalue()


def svg(text: str, scale: int = 6, border: int = 2) -> bytes:
    import segno

    buffer = io.BytesIO()
    segno.make(text, error="m").save(buffer, kind="svg", scale=max(1, scale), border=border,
                                     xmldecl=False, svgns=True)
    return buffer.getvalue()


def ascii_art(text: str) -> str:
    """Two-character-per-module QR for the terminal / the exe console."""
    try:
        import segno
    except Exception:
        return text
    code = segno.make(text, error="m")
    rows: list[str] = []
    matrix = list(code.matrix)
    for row in matrix:
        line = "".join("  " if cell else "██" for cell in row)
        rows.append(line)
    quiet = "  " * (len(matrix[0]) + 4)
    return "\n".join([quiet, quiet, *("  " + row + "  " for row in rows), quiet, quiet])


def ai_link_url(host: str, port: int, code: str, password: bool = False) -> str:
    """Deep link the phone app handles: pcauto://ai?host=..&port=..&code=.."""
    query = f"host={host}&port={port}&code={code}"
    if password:
        query += "&password=1"
    return f"pcauto://ai?{query}"


def pair_url(scheme: str, host: str, port: int, code: str = "", token: str = "") -> str:
    """The URL the phone should open/scan; the app understands both hints."""
    query = []
    if code:
        query.append(f"code={code}")
    if token:
        query.append(f"token={token}")
    suffix = ("?" + "&".join(query)) if query else ""
    return f"{scheme}://{host}:{port}/{suffix}"
