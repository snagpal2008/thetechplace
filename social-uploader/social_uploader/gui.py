"""A small desktop window (Tkinter, part of standard Python) for picking videos and uploading them."""

from __future__ import annotations

import queue
import threading
from pathlib import Path

from .config import Settings
from .manifest import item_from_dict, load_manifest
from .models import PLATFORMS, PRIVACY_VALUES, VideoItem
from .runner import run, save_report, summary

LABELS = {
    "youtube": "YouTube Shorts",
    "facebook": "Facebook video",
    "facebook_reels": "Facebook Reels",
    "instagram_reels": "Instagram Reels",
}

SHORT = {"youtube": "YT", "facebook": "FB", "facebook_reels": "FBR", "instagram_reels": "IG"}


def launch(settings: Settings) -> None:
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except ImportError as exc:
        raise SystemExit("Tkinter is not installed. On Linux: sudo apt install python3-tk") from exc

    root = tk.Tk()
    root.title("Social video uploader")
    root.geometry("980x680")
    items: list[VideoItem] = []
    events: queue.Queue = queue.Queue()

    # --- Video list -------------------------------------------------------
    top = ttk.Frame(root, padding=8)
    top.pack(fill="both", expand=True)
    buttons = ttk.Frame(top)
    buttons.pack(fill="x")
    tree = ttk.Treeview(top, columns=("title", "platforms", "status"), show="tree headings", height=10)
    tree.heading("#0", text="File")
    tree.heading("title", text="Title")
    tree.heading("platforms", text="Platforms")
    tree.heading("status", text="Status")
    tree.column("#0", width=220)
    tree.column("title", width=280)
    tree.column("platforms", width=250)
    tree.column("status", width=180)
    tree.pack(fill="both", expand=True, pady=6)

    # --- Editor for the selected video -----------------------------------
    editor = ttk.LabelFrame(top, text="Selected video", padding=8)
    editor.pack(fill="x")
    title_var = tk.StringVar()
    tags_var = tk.StringVar()
    privacy_var = tk.StringVar(value="public")
    platform_vars = {p: tk.BooleanVar(value=True) for p in PLATFORMS}
    ttk.Label(editor, text="Title").grid(row=0, column=0, sticky="w")
    ttk.Entry(editor, textvariable=title_var, width=70).grid(row=0, column=1, columnspan=4, sticky="we")
    ttk.Label(editor, text="Description").grid(row=1, column=0, sticky="nw")
    desc = tk.Text(editor, height=3, width=70, wrap="word")
    desc.grid(row=1, column=1, columnspan=4, sticky="we", pady=4)
    ttk.Label(editor, text="Tags").grid(row=2, column=0, sticky="w")
    ttk.Entry(editor, textvariable=tags_var, width=40).grid(row=2, column=1, sticky="we")
    ttk.Label(editor, text="Privacy").grid(row=2, column=2, sticky="e")
    ttk.Combobox(editor, textvariable=privacy_var, values=PRIVACY_VALUES, state="readonly", width=10).grid(row=2, column=3, sticky="w")
    plat_frame = ttk.Frame(editor)
    plat_frame.grid(row=3, column=1, columnspan=4, sticky="w", pady=4)
    for p in PLATFORMS:
        ttk.Checkbutton(plat_frame, text=LABELS[p], variable=platform_vars[p]).pack(side="left", padx=4)
    editor.columnconfigure(1, weight=1)

    log_box = tk.Text(top, height=10, state="disabled", wrap="word")
    log_box.pack(fill="both", expand=True, pady=(6, 0))

    def log(msg: str) -> None:
        events.put(("log", msg))

    def refresh() -> None:
        tree.delete(*tree.get_children())
        for n, it in enumerate(items):
            tree.insert("", "end", iid=str(n), text=it.name,
                        values=(it.title, ", ".join(it.platforms), ""))

    def selected() -> list[int]:
        return [int(i) for i in tree.selection()]

    def on_select(_event=None) -> None:
        sel = selected()
        if len(sel) != 1:
            return
        it = items[sel[0]]
        title_var.set(it.title)
        desc.delete("1.0", "end")
        desc.insert("1.0", it.description)
        tags_var.set(", ".join(it.tags))
        privacy_var.set(it.privacy)
        for p in PLATFORMS:
            platform_vars[p].set(p in it.platforms)

    def apply_edit(to_all: bool = False) -> None:
        targets = range(len(items)) if to_all else selected()
        chosen = [p for p in PLATFORMS if platform_vars[p].get()]
        if not chosen:
            messagebox.showwarning("Platforms", "Tick at least one platform.")
            return
        for n in targets:
            it = items[n]
            if not to_all:
                it.title = title_var.get().strip() or it.title
                it.description = desc.get("1.0", "end").strip()
                it.tags = [t.strip().lstrip("#") for t in tags_var.get().split(",") if t.strip()]
            it.privacy = privacy_var.get()
            it.platforms = chosen
        refresh()

    def add_files() -> None:
        paths = filedialog.askopenfilenames(title="Choose videos",
                                            filetypes=[("Videos", "*.mp4 *.mov *.m4v"), ("All files", "*.*")])
        for path in paths:
            p = Path(path)
            items.append(item_from_dict({"file": str(p)}, p.parent))
        refresh()

    def open_manifest() -> None:
        path = filedialog.askopenfilename(title="Open manifest", filetypes=[("CSV / JSON", "*.csv *.json")])
        if path:
            try:
                items.extend(load_manifest(path))
            except (ValueError, OSError) as exc:
                messagebox.showerror("Manifest", str(exc))
            refresh()

    def remove() -> None:
        for n in sorted(selected(), reverse=True):
            items.pop(n)
        refresh()

    def start_upload(dry_run: bool = False) -> None:
        if not items:
            messagebox.showinfo("Upload", "Add some videos first.")
            return
        upload_btn.state(["disabled"])
        batch = list(items)

        def work() -> None:
            results = run(batch, settings, dry_run=dry_run, log=log,
                          on_progress=lambda v, p, f: events.put(("progress", v, p, f)))
            log("\n" + summary(results))
            if not dry_run:
                log(f"Report saved to {save_report(results, settings.log_dir)}")
            events.put(("done",))

        threading.Thread(target=work, daemon=True).start()

    status: dict[str, dict[str, str]] = {}

    def pump() -> None:
        while not events.empty():
            event = events.get()
            if event[0] == "log":
                log_box.configure(state="normal")
                log_box.insert("end", event[1] + "\n")
                log_box.see("end")
                log_box.configure(state="disabled")
            elif event[0] == "progress":
                _, video, platform, fraction = event
                text = "failed" if fraction < 0 else ("done" if fraction >= 1 else f"{fraction:.0%}")
                status.setdefault(video, {})[platform] = text
                for n, it in enumerate(items):
                    if it.name == video and tree.exists(str(n)):
                        parts = [f"{SHORT[p]}:{s}" for p, s in status[video].items()]
                        tree.set(str(n), "status", " ".join(parts))
            elif event[0] == "done":
                upload_btn.state(["!disabled"])
        root.after(200, pump)

    ttk.Button(buttons, text="Add videos…", command=add_files).pack(side="left")
    ttk.Button(buttons, text="Open CSV/JSON…", command=open_manifest).pack(side="left", padx=4)
    ttk.Button(buttons, text="Remove", command=remove).pack(side="left")
    ttk.Button(buttons, text="Save edits to selected", command=apply_edit).pack(side="left", padx=(16, 4))
    ttk.Button(buttons, text="Platforms/privacy → all", command=lambda: apply_edit(True)).pack(side="left")
    upload_btn = ttk.Button(buttons, text="Upload all", command=start_upload)
    upload_btn.pack(side="right")
    ttk.Button(buttons, text="Dry run", command=lambda: start_upload(True)).pack(side="right", padx=4)
    tree.bind("<<TreeviewSelect>>", on_select)

    pump()
    root.mainloop()
