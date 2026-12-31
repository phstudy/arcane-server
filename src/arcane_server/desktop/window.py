"""The macOS app's window: the servers' log, Play with friends, Open game, Quit (a double-clicked app has no terminal to stop it from).

The launcher's run() goes on in a background thread with its own event loop; Tk keeps the main thread, as macOS
requires. Quit, closing the window, and the app menu's Quit all stop the servers first, then close the window.
"""

from __future__ import annotations

import asyncio
import io
import queue
import threading
import webbrowser
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, TextIO

from arcane_server.desktop.names import DISPLAY_NAME
from arcane_server.desktop.paths import Home

if TYPE_CHECKING:
    from arcane_server.desktop.launcher import Links

POLL_MS = 100
MAX_LINES = 5000


class _QueueOut(io.TextIOBase):
    def __init__(self, q: queue.Queue) -> None:
        self.q = q

    def write(self, s: str) -> int:
        self.q.put(s)
        return len(s)


def run_window(start: Callable[[asyncio.Event, TextIO], Awaitable[int]], links: Links, home: Home) -> int:
    import tkinter as tk
    from tkinter import ttk

    lines: queue.Queue = queue.Queue()
    loop = asyncio.new_event_loop()
    stop = asyncio.Event()
    result = {"code": 0}

    def serve() -> None:
        asyncio.set_event_loop(loop)
        try:
            result["code"] = loop.run_until_complete(start(stop, _QueueOut(lines)))
        except Exception as e:  # noqa: BLE001 - shown in the window
            lines.put(f"{'app':>6} | error: {e}\n")
            result["code"] = 1
        finally:
            lines.put(None)

    root = tk.Tk()
    root.title(DISPLAY_NAME)
    root.geometry("820x480")
    top = ttk.Frame(root, padding=8)
    top.pack(fill="x")
    status = ttk.Label(top, text=f"The game: {links.play}    Your data: {home.root}")
    status.pack(side="left", fill="x", expand=True)
    quitting = {"asked": False, "ended": False}

    def quit_app() -> None:
        if quitting["ended"]:
            root.destroy()
        elif not quitting["asked"]:
            quitting["asked"] = True
            status.configure(text="Stopping the servers…")
            loop.call_soon_threadsafe(stop.set)

    ttk.Button(top, text="Quit", command=quit_app).pack(side="right")
    ttk.Button(top, text="Open game", command=lambda: webbrowser.open(links.play)).pack(side="right", padx=6)
    friends = ttk.Button(top, text="Play with friends", command=lambda: webbrowser.open(links.friends), state="disabled")
    friends.pack(side="right")
    text = tk.Text(root, wrap="none", height=20, font=("Menlo", 11))
    text.pack(fill="both", expand=True, padx=8, pady=(0, 8))
    text.configure(state="disabled")
    root.protocol("WM_DELETE_WINDOW", quit_app)
    root.createcommand("tk::mac::Quit", quit_app)

    def poll() -> None:
        if links.friends:  # the page is up once the setup is done
            friends.configure(state="normal")
        ended = False
        chunks = []
        while True:
            try:
                item = lines.get_nowait()
            except queue.Empty:
                break
            if item is None:
                ended = True
                break
            chunks.append(item)
        if chunks:
            text.configure(state="normal")
            text.insert("end", "".join(chunks))
            excess = int(text.index("end-1c").split(".")[0]) - MAX_LINES
            if excess > 0:
                text.delete("1.0", f"{excess}.0")
            text.see("end")
            text.configure(state="disabled")
        if ended:
            quitting["ended"] = True
            friends.configure(state="disabled")
            if quitting["asked"]:
                root.destroy()
            else:  # stopped by itself: keep the log on screen
                status.configure(text=f"The servers stopped (exit code {result['code']}): see the log below.")
            return
        root.after(POLL_MS, poll)

    worker = threading.Thread(target=serve, name="servers", daemon=True)
    worker.start()
    root.after(POLL_MS, poll)
    root.mainloop()
    loop.call_soon_threadsafe(stop.set)
    worker.join()
    return result["code"]
