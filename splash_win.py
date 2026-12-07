"""Minimal dark frameless progress overlay for Manual / Urgent updates with instant Skip."""

from __future__ import annotations

import queue
import threading


class PreBootSplash:
    """Optional non-blocking loading bar shown ONLY for urgent/manual updates, always with instant Skip."""

    def __init__(self, title: str = "WirelessUP", status: str = "Checking urgent update...") -> None:
        self.title = title
        self._status = status
        self.skipped = threading.Event()
        self._closed = threading.Event()
        self._q: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run_tk, daemon=True, name="WirelessUP-Splash")
        self._thread.start()
        self._ready.wait(timeout=1.0)

    def update_progress(self, done_bytes: int, total_bytes: int, status: str = "") -> None:
        if self._closed.is_set():
            return
        self._q.put(("progress", int(done_bytes), int(total_bytes), str(status or "")))

    def close(self) -> None:
        if self._closed.is_set():
            return
        self._closed.set()
        self._q.put(("close", 0, 0, ""))

    def _run_tk(self) -> None:
        try:
            import tkinter as tk
        except Exception:
            self._ready.set()
            return

        try:
            root = tk.Tk()
        except Exception:
            self._ready.set()
            return

        root.overrideredirect(True)
        root.attributes("-topmost", True)
        w, h = 380, 148
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
        root.geometry(f"{w}x{h}+{x}+{y}")
        root.configure(bg="#14171F")

        outer = tk.Frame(root, bg="#14171F", highlightbackground="#272D3C", highlightthickness=1)
        outer.pack(fill="both", expand=True)

        hdr = tk.Label(
            outer,
            text=self.title,
            bg="#14171F",
            fg="#F3F4F6",
            font=("Segoe UI", 11, "bold"),
            anchor="w",
        )
        hdr.pack(fill="x", padx=18, pady=(16, 2))

        status_var = tk.StringVar(value=self._status)
        status_lbl = tk.Label(
            outer,
            textvariable=status_var,
            bg="#14171F",
            fg="#9CA3AF",
            font=("Segoe UI", 9),
            anchor="w",
        )
        status_lbl.pack(fill="x", padx=18, pady=(0, 10))

        bar_w = 344
        canvas = tk.Canvas(outer, width=bar_w, height=6, bg="#1B1F2A", highlightthickness=0)
        canvas.pack(padx=18, pady=(0, 8))
        fill_rect = canvas.create_rectangle(0, 0, 24, 6, fill="#E5A93C", width=0)

        foot = tk.Frame(outer, bg="#14171F")
        foot.pack(fill="x", padx=18, pady=(4, 14))

        meta_var = tk.StringVar(value="0%")
        meta_lbl = tk.Label(
            foot,
            textvariable=meta_var,
            bg="#14171F",
            fg="#9CA3AF",
            font=("Consolas", 9),
            anchor="w",
        )
        meta_lbl.pack(side="left")

        def _on_skip() -> None:
            self.skipped.set()
            self._closed.set()
            try:
                root.destroy()
            except Exception:
                pass

        skip_btn = tk.Button(
            foot,
            text="Open Now / Skip",
            command=_on_skip,
            bg="#1F2430",
            fg="#F3F4F6",
            activebackground="#272D3C",
            activeforeground="#F3F4F6",
            relief="flat",
            bd=0,
            padx=12,
            pady=4,
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        skip_btn.pack(side="right")

        self._ready.set()

        def _poll() -> None:
            if self._closed.is_set():
                try:
                    root.destroy()
                except Exception:
                    pass
                return
            try:
                while True:
                    kind, done_b, total_b, text = self._q.get_nowait()
                    if kind == "close":
                        self._closed.set()
                        root.destroy()
                        return
                    if text:
                        status_var.set(text)
                    if total_b > 0:
                        pct = max(0.0, min(1.0, done_b / total_b))
                        canvas.coords(fill_rect, 0, 0, int(bar_w * pct), 6)
                        meta_var.set(f"{int(pct * 100)}%  ({done_b // 1024} / {total_b // 1024} KB)")
                    elif done_b > 0:
                        meta_var.set(f"{done_b // 1024} KB")
            except queue.Empty:
                pass
            root.after(40, _poll)

        root.after(40, _poll)
        try:
            root.mainloop()
        except Exception:
            pass
        finally:
            self._closed.set()
