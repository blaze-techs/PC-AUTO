"""On-screen overlay: annotations, live status and a stop button.

This is the Skydive-style HUD: drawings are painted on a click-through,
always-on-top layer so the agent can circle a control while it works, and the
user always has a visible stop switch.

Tkinter is used because it ships with CPython on Windows, so the frozen exe
needs no extra runtime.
"""
from __future__ import annotations

import logging
import queue
import threading
import time

log = logging.getLogger(__name__)


class NullHud:
    """Used on headless machines and in tests."""

    def __init__(self, *args, **kwargs) -> None:
        self.shapes: list[dict] = []
        self.status_text = ""

    def start(self) -> None:
        return None

    def run(self) -> None:
        return None

    def annotate(self, shape: dict) -> None:
        self.shapes.append(shape)

    def status(self, text: str) -> None:
        self.status_text = text

    def set_state(self, state: str) -> None:
        self.status_text = f"{state}"

    def set_callbacks(self, **kwargs) -> None:
        return None

    def clear(self) -> None:
        self.shapes.clear()

    def stop(self) -> None:
        return None


class Hud:
    """Tkinter overlay. Call :meth:`run` from the main thread."""

    def __init__(self, width: int = 0, height: int = 0, opacity: float = 0.92,
                 title: str = "PC Auto") -> None:
        self.width = width
        self.height = height
        self.opacity = opacity
        self.title = title
        self._queue: "queue.Queue[tuple[str, object]]" = queue.Queue()
        self._root = None
        self._canvas = None
        self._status_var = None
        self._thread_id: int | None = None
        self._shapes: list[dict] = []
        self._callbacks: dict[str, object] = {}
        self._stop_event = threading.Event()
        self._expiry: list[tuple[float, int]] = []

    # ------------------------------------------------------------- thread safe
    def annotate(self, shape: dict, ttl: float = 6.0) -> None:
        self._queue.put(("annotate", (shape, ttl)))

    def status(self, text: str) -> None:
        self._queue.put(("status", text))

    def set_state(self, state: str) -> None:
        self._queue.put(("state", state))

    def set_callbacks(self, **kwargs) -> None:
        self._callbacks.update(kwargs)

    def clear(self) -> None:
        self._queue.put(("clear", None))

    def stop(self) -> None:
        self._stop_event.set()
        self._queue.put(("quit", None))

    # ------------------------------------------------------------------- build
    def start(self) -> bool:
        """Create the window. Returns False when tkinter/display is unavailable."""
        try:
            import tkinter as tk
        except Exception as exc:  # pragma: no cover
            log.info("tkinter unavailable: %s", exc)
            return False
        try:
            root = tk.Tk()
        except Exception as exc:  # pragma: no cover
            log.info("no display for HUD: %s", exc)
            return False

        self._root = root
        self._thread_id = threading.get_ident()
        root.title(self.title)
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        try:
            root.attributes("-alpha", self.opacity)
        except Exception:
            pass
        width = self.width or root.winfo_screenwidth()
        height = self.height or root.winfo_screenheight()
        root.geometry(f"{width}x{height}+0+0")
        try:
            root.attributes("-transparentcolor", "#010203")
            root.configure(bg="#010203")
            transparent = "#010203"
        except Exception:  # X11/macOS
            root.configure(bg="black")
            transparent = "black"

        canvas = tk.Canvas(root, width=width, height=height, bg=transparent,
                           highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)
        self._canvas = canvas

        bar = tk.Frame(root, bg="#111318", padx=8, pady=6)
        bar.place(x=16, y=16)
        self._status_var = tk.StringVar(value="PC Auto ready")
        tk.Label(bar, textvariable=self._status_var, fg="#e8eaed", bg="#111318",
                 font=("Segoe UI", 11, "bold")).pack(side="left", padx=(2, 10))
        tk.Button(bar, text="STOP", command=self._fire("stop"), bg="#c62828", fg="white",
                  relief="flat", font=("Segoe UI", 10, "bold"), padx=10).pack(side="left")
        tk.Button(bar, text="Pause", command=self._fire("pause"), bg="#37474f", fg="white",
                  relief="flat", font=("Segoe UI", 10), padx=8).pack(side="left", padx=4)

        root.after(40, self._drain)
        return True

    def run(self) -> None:
        if self._root is None and not self.start():
            return
        try:
            self._root.mainloop()  # type: ignore[union-attr]
        finally:
            self._root = None

    # ------------------------------------------------------------------ events
    def _fire(self, name: str):
        def handler(_event=None):
            callback = self._callbacks.get(name)
            if callback:
                try:
                    callback()
                except Exception as exc:  # pragma: no cover
                    log.warning("hud callback %s failed: %s", name, exc)
        return handler

    def _drain(self) -> None:
        if self._root is None:
            return
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "annotate":
                    shape, ttl = payload  # type: ignore[misc]
                    self._draw(shape, ttl)
                elif kind == "status":
                    if self._status_var is not None:
                        self._status_var.set(str(payload))
                elif kind == "state":
                    if self._status_var is not None:
                        self._status_var.set(f"PC Auto - {payload}")
                elif kind == "clear":
                    self._canvas.delete("all")  # type: ignore[union-attr]
                    self._shapes.clear()
                elif kind == "quit":
                    self._root.quit()
                    return
        except queue.Empty:
            pass
        self._expire()
        self._root.after(40, self._drain)

    def _expire(self) -> None:
        now = time.time()
        keep = []
        for expiry, item_id in self._expiry:
            if now >= expiry:
                try:
                    self._canvas.delete(item_id)  # type: ignore[union-attr]
                except Exception:
                    pass
            else:
                keep.append((expiry, item_id))
        self._expiry = keep

    def _draw(self, shape: dict, ttl: float) -> None:
        if self._canvas is None:
            return
        kind = str(shape.get("kind", "circle")).lower()
        color = shape.get("color", "#ff3b30")
        width = int(shape.get("width", 4))
        label = shape.get("label", "")
        items: list[int] = []
        try:
            if kind in {"circle", "ring", "highlight"}:
                x, y = float(shape.get("x", 0)), float(shape.get("y", 0))
                r = float(shape.get("r", 40))
                items.append(self._canvas.create_oval(x - r, y - r, x + r, y + r,
                                                      outline=color, width=width))
            elif kind in {"rect", "box"}:
                items.append(self._canvas.create_rectangle(
                    float(shape.get("x", 0)), float(shape.get("y", 0)),
                    float(shape.get("x2", 0)), float(shape.get("y2", 0)),
                    outline=color, width=width))
            elif kind in {"arrow", "line"}:
                items.append(self._canvas.create_line(
                    float(shape.get("x", 0)), float(shape.get("y", 0)),
                    float(shape.get("x2", 0)), float(shape.get("y2", 0)),
                    fill=color, width=width, arrow="last"))
            elif kind in {"text", "label"}:
                items.append(self._canvas.create_text(
                    float(shape.get("x", 40)), float(shape.get("y", 60)),
                    text=str(shape.get("label", "")), fill=color, anchor="nw",
                    font=("Segoe UI", int(shape.get("size", 16)), "bold")))
            if label and kind not in {"text", "label"}:
                items.append(self._canvas.create_text(
                    float(shape.get("x", 0)) + 8, float(shape.get("y", 0)) - 24,
                    text=str(label), fill=color, anchor="nw", font=("Segoe UI", 12, "bold")))
        except Exception as exc:  # pragma: no cover
            log.debug("annotation failed: %s", exc)
            return
        self._shapes.append(shape)
        expiry = time.time() + max(0.5, ttl)
        for item in items:
            self._expiry.append((expiry, item))
