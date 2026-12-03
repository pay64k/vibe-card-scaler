from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from PIL import Image, ImageOps, ImageTk

from .card_library import (
    LIBRARY_CATEGORIES,
    CardLibrary,
    load_library_root,
    save_library_root,
)
from .cpu_runtime import (
    AIInferenceSession,
    AIEngineError,
    AIInstallError,
    OperationCancelled,
    install_runtime,
    is_runtime_installed,
    runtime_directory,
)
from .decklist import DeckCard, DeckListError, parse_decklist
from .image_engine import (
    AI_MODELS,
    SUPPORTED_SUFFIXES,
    SCALE_FACTOR,
    Engine,
    upscale_file,
)
from .limitless_import import CardImageFetchError


APP_TITLE = "CardSharp"
BG = "#111318"
PANEL = "#191c23"
PANEL_ALT = "#20242d"
TEXT = "#f3f4f6"
MUTED = "#a0a6b3"
ACCENT = "#9ce66e"


class CardSharpApp:
    def __init__(self, root: tk.Tk, library: CardLibrary) -> None:
        self.root = root
        self.library = library
        self.root.title(APP_TITLE)
        screen_width = root.winfo_screenwidth()
        screen_height = root.winfo_screenheight()
        window_width = min(1020, max(640, int(screen_width * 0.94)))
        window_height = min(700, max(480, int(screen_height * 0.88)))
        root.minsize(min(800, window_width), min(560, window_height))
        left = max(0, (screen_width - window_width) // 2)
        top = max(0, (screen_height - window_height) // 2)
        root.geometry(f"{window_width}x{window_height}+{left}+{top}")
        self.root.configure(bg=BG)

        self.image_paths: list[Path] = []
        self.output_dir = tk.StringVar(value=str(library.root))
        self.engine = tk.StringVar(value=Engine.DETAIL.value)
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.cancel_event = threading.Event()
        self.worker: threading.Thread | None = None
        self.deck_worker: threading.Thread | None = None
        self.status_text = tk.StringVar(value="Add images or import a decklist to get started.")
        self.installing_ai = False
        self.deck_dialog: tk.Toplevel | None = None
        self.deck_text: ScrolledText | None = None
        self.deck_folder = tk.StringVar(
            value=str(library.root / "Limitless" / "originals")
        )
        self.deck_status: tk.StringVar | None = None
        self.deck_fetch_button: tk.Button | None = None
        self.deck_close_button: tk.Button | None = None
        self.deck_cancel_button: tk.Button | None = None
        self.deck_download_active = False

        self._configure_styles()
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _configure_styles(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "Treeview",
            background=PANEL,
            fieldbackground=PANEL,
            foreground=TEXT,
            borderwidth=0,
            rowheight=32,
        )
        style.map("Treeview", background=[("selected", "#313b2d")])
        style.configure(
            "Treeview.Heading",
            background=PANEL_ALT,
            foreground=MUTED,
            relief="flat",
            font=("Segoe UI", 9, "bold"),
        )
        style.configure("Horizontal.TProgressbar", troughcolor=PANEL_ALT, background=ACCENT)

    def _build_ui(self) -> None:
        header = tk.Frame(self.root, bg=BG, padx=18, pady=12)
        header.pack(fill="x")
        tk.Label(
            header, text="CARDSHARP", bg=BG, fg=ACCENT,
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w")
        tk.Label(
            header, text="Upscale your cards for print", bg=BG, fg=TEXT,
            font=("Segoe UI", 23, "bold"),
        ).pack(anchor="w", pady=(5, 2))
        tk.Label(
            header,
            text="Local card library · Limitless imports · fixed 4× output",
            bg=BG, fg=MUTED, font=("Segoe UI", 10),
        ).pack(anchor="w")

        content = tk.Frame(self.root, bg=BG, padx=18)
        content.pack(fill="both", expand=True)
        content.columnconfigure(0, weight=3)
        content.columnconfigure(1, weight=2)
        content.rowconfigure(0, weight=1)

        self._build_images_panel(content)
        self._build_settings_panel(content)

        footer = tk.Frame(self.root, bg=BG, padx=18, pady=10)
        footer.pack(fill="x")
        self.progress = ttk.Progressbar(footer, mode="determinate", maximum=100)
        self.progress.pack(fill="x", pady=(0, 10))
        row = tk.Frame(footer, bg=BG)
        row.pack(fill="x")
        tk.Label(
            row, textvariable=self.status_text, bg=BG, fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(side="left", fill="x", expand=True)
        self.cancel_button = tk.Button(
            row, text="Cancel", command=self._cancel,
            bg=PANEL_ALT, fg=TEXT, activebackground="#343a45",
            activeforeground=TEXT, relief="flat", padx=16, pady=9,
            font=("Segoe UI", 9, "bold"), state="disabled",
        )
        self.cancel_button.pack(side="right", padx=(8, 0))
        self.start_button = tk.Button(
            row, text="Upscale at 4×", command=self._start,
            bg=ACCENT, fg="#172014", activebackground="#b5f28c",
            activeforeground="#172014", relief="flat", padx=20, pady=9,
            font=("Segoe UI", 10, "bold"),
        )
        self.start_button.pack(side="right")

    def _build_images_panel(self, parent: tk.Frame) -> None:
        panel = tk.Frame(parent, bg=PANEL, padx=18, pady=16)
        panel.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        panel.rowconfigure(2, weight=1)
        panel.columnconfigure(0, weight=1)

        title_row = tk.Frame(panel, bg=PANEL)
        title_row.grid(row=0, column=0, sticky="ew")
        tk.Label(
            title_row, text="Your images", bg=PANEL, fg=TEXT,
            font=("Segoe UI", 13, "bold"),
        ).pack(side="left")
        self.image_count = tk.Label(
            title_row, text="0 images", bg=PANEL, fg=MUTED,
            font=("Segoe UI", 9),
        )
        self.image_count.pack(side="right")

        actions = tk.Frame(panel, bg=PANEL)
        actions.grid(row=1, column=0, sticky="ew", pady=(12, 10))
        primary_actions = tk.Frame(actions, bg=PANEL)
        primary_actions.pack(fill="x")
        self.decklist_button = self._small_button(
            primary_actions, "Paste decklist", self._open_decklist_dialog
        )
        self.decklist_button.pack(side="left", padx=(0, 8))
        self.add_button = self._small_button(primary_actions, "＋  Add images", self._add_images)
        self.add_button.pack(side="left")
        self.library_button = self._small_button(primary_actions, "Browse library", self._browse_library)
        self.library_button.pack(side="left", padx=(8, 0))
        secondary_actions = tk.Frame(actions, bg=PANEL)
        secondary_actions.pack(fill="x", pady=(7, 0))
        self.reveal_button = self._small_button(
            secondary_actions, "Reveal folder", self._reveal_library
        )
        self.reveal_button.pack(side="left", padx=(0, 8))
        self.remove_button = self._small_button(
            secondary_actions, "Remove selected", self._remove_selected
        )
        self.remove_button.pack(side="left")
        self.clear_button = self._small_button(secondary_actions, "Clear", self._clear_images)
        self.clear_button.pack(side="right")

        columns = ("name", "dimensions", "status")
        self.image_table = ttk.Treeview(panel, columns=columns, show="headings", selectmode="extended")
        self.image_table.heading("name", text="FILE")
        self.image_table.heading("dimensions", text="SIZE")
        self.image_table.heading("status", text="STATUS")
        self.image_table.column("name", width=210, anchor="w")
        self.image_table.column("dimensions", width=90, anchor="center")
        self.image_table.column("status", width=100, anchor="center")
        self.image_table.grid(row=2, column=0, sticky="nsew")

    def _build_settings_panel(self, parent: tk.Frame) -> None:
        panel = tk.Frame(parent, bg=PANEL, padx=18, pady=18)
        panel.grid(row=0, column=1, sticky="nsew")
        canvas = tk.Canvas(panel, bg=PANEL, highlightthickness=0)
        scrollbar = ttk.Scrollbar(panel, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        body = tk.Frame(canvas, bg=PANEL)
        body_window = canvas.create_window((0, 0), window=body, anchor="nw")
        body.columnconfigure(0, weight=1)
        body.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(body_window, width=event.width),
        )

        tk.Label(
            body, text="Upscaling settings", bg=PANEL, fg=TEXT,
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w")
        tk.Label(
            body, text="Choose an AI model or traditional filter",
            bg=PANEL, fg=MUTED, font=("Segoe UI", 9),
        ).grid(row=1, column=0, sticky="w", pady=(4, 18))

        tk.Label(
            body, text="ENGINE", bg=PANEL, fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).grid(row=2, column=0, sticky="w")
        self.engine_picker = ttk.Combobox(
            body, textvariable=self.engine,
            values=[engine.value for engine in Engine],
            state="readonly",
        )
        self.engine_picker.grid(row=3, column=0, sticky="ew", pady=(7, 5))
        self.engine_picker.bind("<<ComboboxSelected>>", self._update_engine_help)
        self.engine_hint = tk.StringVar()
        tk.Label(
            body,
            textvariable=self.engine_hint,
            bg=PANEL, fg=MUTED, wraplength=265, justify="left",
            font=("Segoe UI", 9),
        ).grid(row=4, column=0, sticky="w", pady=(0, 20))

        tk.Label(
            body, text="OUTPUT SIZE", bg=PANEL, fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).grid(row=5, column=0, sticky="w")
        size = tk.Frame(body, bg=PANEL_ALT, padx=12, pady=11)
        size.grid(row=6, column=0, sticky="ew", pady=(7, 18))
        tk.Label(
            size, text="4×", bg=PANEL_ALT, fg=ACCENT,
            font=("Segoe UI", 18, "bold"),
        ).pack(side="left")
        tk.Label(
            size, text="  Locked for print-ready exports",
            bg=PANEL_ALT, fg=TEXT, font=("Segoe UI", 9),
        ).pack(side="left")

        tk.Label(
            body, text="CARD LIBRARY", bg=PANEL, fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).grid(row=7, column=0, sticky="w")
        output_row = tk.Frame(body, bg=PANEL)
        output_row.grid(row=8, column=0, sticky="ew", pady=(7, 18))
        output_row.columnconfigure(0, weight=1)
        self.output_entry = tk.Entry(
            output_row, textvariable=self.output_dir,
            bg=PANEL_ALT, fg=TEXT, insertbackground=TEXT,
            relief="flat", font=("Segoe UI", 9), state="readonly",
        )
        self.output_entry.grid(row=0, column=0, sticky="ew", ipady=9, padx=(0, 8))
        self.browse_button = self._small_button(output_row, "Choose", self._choose_output)
        self.browse_button.grid(row=0, column=1)

        details = tk.Frame(body, bg=PANEL_ALT, padx=12, pady=12)
        details.grid(row=9, column=0, sticky="ew")
        tk.Label(
            details, text="WHAT TO EXPECT", bg=PANEL_ALT, fg=ACCENT,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w")
        tk.Label(
            details,
            text="AI can synthesize detail and may change fine text. Compare results before printing; traditional filters remain available.",
            bg=PANEL_ALT, fg=MUTED, wraplength=255, justify="left",
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(6, 0))

        self.install_button = self._small_button(
            body, "Install CPU AI (~220 MB)", self._install_ai_engine
        )
        self.install_button.grid(row=10, column=0, sticky="ew", pady=(14, 5))
        self.install_status = tk.StringVar()
        tk.Label(
            body, textvariable=self.install_status, bg=PANEL, fg=MUTED,
            wraplength=265, justify="left", font=("Segoe UI", 8),
        ).grid(row=11, column=0, sticky="w")
        self._update_engine_help()
        self._update_ai_install_status()

    @staticmethod
    def _small_button(parent: tk.Widget, text: str, command: object) -> tk.Button:
        return tk.Button(
            parent, text=text, command=command,
            bg=PANEL_ALT, fg=TEXT, activebackground="#343a45",
            activeforeground=TEXT, relief="flat", padx=11, pady=7,
            font=("Segoe UI", 9),
        )

    def _open_decklist_dialog(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        if self.deck_download_active:
            return

        dialog = tk.Toplevel(self.root)
        self.deck_dialog = dialog
        dialog.title("Import Limitless decklist")
        dialog.transient(self.root)
        dialog.configure(bg=PANEL)
        dialog.geometry("680x660")
        dialog.minsize(580, 560)
        dialog.columnconfigure(0, weight=1)
        dialog.rowconfigure(2, weight=1)

        tk.Label(
            dialog, text="Import a decklist", bg=PANEL, fg=TEXT,
            font=("Segoe UI", 16, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=20, pady=(18, 4))
        tk.Label(
            dialog,
            text="Paste Limitless-format rows. Card images are saved as full-size originals; "
            "nothing is upscaled until you click “Upscale at 4×”.",
            bg=PANEL, fg=MUTED, wraplength=625, justify="left",
            font=("Segoe UI", 9),
        ).grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 12))

        self.deck_text = ScrolledText(
            dialog, height=18, wrap="none",
            bg=PANEL_ALT, fg=TEXT, insertbackground=TEXT,
            relief="flat", font=("Consolas", 10),
        )
        self.deck_text.grid(row=2, column=0, sticky="nsew", padx=20)

        folder_row = tk.Frame(dialog, bg=PANEL)
        folder_row.grid(row=3, column=0, sticky="ew", padx=20, pady=(14, 8))
        folder_row.columnconfigure(1, weight=1)
        tk.Label(
            folder_row, text="Saved in library:", bg=PANEL, fg=MUTED,
            font=("Segoe UI", 9),
        ).grid(row=0, column=0, sticky="w", padx=(0, 8))
        tk.Label(
            folder_row, textvariable=self.deck_folder, bg=PANEL, fg=TEXT,
            font=("Segoe UI", 9), anchor="w",
        ).grid(row=0, column=1, sticky="ew")

        self.deck_status = tk.StringVar(
            value="One original per distinct card; filenames do not include deck quantities."
        )
        tk.Label(
            dialog, textvariable=self.deck_status, bg=PANEL, fg=MUTED,
            wraplength=625, justify="left", font=("Segoe UI", 9),
        ).grid(row=4, column=0, sticky="ew", padx=20, pady=(0, 12))

        buttons = tk.Frame(dialog, bg=PANEL)
        buttons.grid(row=5, column=0, sticky="ew", padx=20, pady=(0, 18))
        self.deck_cancel_button = self._small_button(
            buttons, "Cancel download", self._cancel_deck_download
        )
        self.deck_cancel_button.pack(side="left")
        self.deck_cancel_button.configure(state="disabled")
        self.deck_close_button = self._small_button(
            buttons, "Close", self._close_decklist_dialog
        )
        self.deck_close_button.pack(side="right")
        self.deck_fetch_button = tk.Button(
            buttons, text="Fetch card images", command=self._start_deck_import,
            bg=ACCENT, fg="#172014", activebackground="#b5f28c",
            activeforeground="#172014", relief="flat", padx=16, pady=8,
            font=("Segoe UI", 9, "bold"),
        )
        self.deck_fetch_button.pack(side="right", padx=(0, 8))
        dialog.protocol("WM_DELETE_WINDOW", self._close_decklist_dialog)
        dialog.grab_set()
        self.deck_text.focus_set()

    def _start_deck_import(self) -> None:
        if self.deck_download_active or self.deck_text is None:
            return
        try:
            cards = parse_decklist(self.deck_text.get("1.0", "end"))
        except DeckListError as error:
            messagebox.showerror("Invalid decklist", str(error), parent=self.deck_dialog)
            return

        directory = self.library.root / "Limitless" / "originals"
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            messagebox.showerror("Cannot create folder", str(error), parent=self.deck_dialog)
            return

        self.cancel_event.clear()
        self.deck_download_active = True
        self._set_processing_controls(processing=True)
        self.cancel_button.configure(state="disabled")
        if self.deck_fetch_button:
            self.deck_fetch_button.configure(state="disabled")
        if self.deck_close_button:
            self.deck_close_button.configure(state="disabled")
        if self.deck_cancel_button:
            self.deck_cancel_button.configure(state="normal")
        if self.deck_status:
            self.deck_status.set(f"Fetching {len(cards)} distinct card image(s)…")
        self.progress.configure(maximum=len(cards), value=0)
        self.status_text.set("Fetching full-size card images…")
        self.deck_worker = threading.Thread(
            target=self._download_deck_images,
            args=(tuple(cards),),
            daemon=True,
        )
        self.deck_worker.start()
        self.root.after(100, self._poll_events)

    def _download_deck_images(self, cards: tuple[DeckCard, ...]) -> None:
        saved_paths: list[Path] = []
        failures: list[str] = []
        cancelled = False
        for index, card in enumerate(cards):
            if self.cancel_event.is_set():
                cancelled = True
                break
            try:
                saved_paths.append(self.library.add_limitless_card(card))
            except (CardImageFetchError, OSError, ValueError) as error:
                failures.append(f"{card.display_name}: {error}")
            self.events.put(("download_progress", (index + 1, len(cards), card.display_name)))

        if self.cancel_event.is_set():
            cancelled = True
        self.events.put((
            "download_finished",
            (tuple(saved_paths), tuple(failures), cancelled),
        ))

    def _finish_deck_import(
        self,
        saved_paths: tuple[Path, ...],
        failures: tuple[str, ...],
        cancelled: bool,
    ) -> None:
        self.deck_download_active = False
        self._set_processing_controls(processing=False)
        if self.deck_fetch_button:
            self.deck_fetch_button.configure(state="normal")
        if self.deck_close_button:
            self.deck_close_button.configure(state="normal")
        if self.deck_cancel_button:
            self.deck_cancel_button.configure(state="disabled")

        added = self._append_image_paths(saved_paths, "Ready")
        if added:
            self.start_button.configure(state="normal")
            self.status_text.set(
                f"{len(saved_paths)} full-size card image(s) ready. "
                "Nothing has been upscaled yet."
            )
        elif not failures:
            self.status_text.set("No new images were added; matching files are already in the queue.")
        if self.deck_status:
            if cancelled:
                self.deck_status.set(
                    f"Download cancelled. {len(saved_paths)} card image(s) are ready; "
                    f"{len(failures)} failed."
                )
            else:
                self.deck_status.set(
                    f"Ready: {len(saved_paths)} full-size card image(s); "
                    f"{len(failures)} failed. Upscaling has not started."
                )

        if failures:
            details = "\n".join(failures[:8])
            if len(failures) > 8:
                details += f"\n…and {len(failures) - 8} more card(s) failed."
            messagebox.showwarning(
                "Some card images could not be fetched",
                details,
                parent=self.deck_dialog,
            )

    def _cancel_deck_download(self) -> None:
        if self.deck_download_active:
            self.cancel_event.set()
            if self.deck_cancel_button:
                self.deck_cancel_button.configure(state="disabled")
            if self.deck_status:
                self.deck_status.set("Cancelling after the current card image…")

    def _close_decklist_dialog(self) -> None:
        if self.deck_download_active:
            self._cancel_deck_download()
            return
        if self.deck_dialog:
            self.deck_dialog.grab_release()
            self.deck_dialog.destroy()
        self.deck_dialog = None
        self.deck_text = None
        self.deck_status = None
        self.deck_fetch_button = None
        self.deck_close_button = None
        self.deck_cancel_button = None

    def _add_images(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        paths = filedialog.askopenfilenames(
            title="Choose card images",
            filetypes=[
                ("Supported images", "*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff *.gif"),
                ("All files", "*.*"),
            ],
        )
        selected_paths = [
            Path(path_text)
            for path_text in paths
            if Path(path_text).suffix.lower() in SUPPORTED_SUFFIXES
        ]
        try:
            image_paths = self.library.add_manual_images(selected_paths)
        except OSError as error:
            messagebox.showerror("Could not add images to library", str(error))
            return
        added = self._append_image_paths(image_paths, "Queued")
        self._update_image_count()
        if added:
            self.status_text.set("Added card originals to the library. Ready to upscale.")
        elif selected_paths:
            self.status_text.set("No new images added; matching originals are already in the library.")

    def _append_image_paths(self, paths: tuple[Path, ...] | list[Path], status: str) -> int:
        first_added: str | None = None
        added = 0
        for path in paths:
            if path in self.image_paths:
                continue
            self.image_paths.append(path)
            try:
                with Image.open(path) as image:
                    size = f"{image.width} × {image.height}"
            except OSError:
                size = "Unreadable"
            item = str(len(self.image_paths) - 1)
            self.image_table.insert(
                "", "end", iid=item, values=(path.name, size, status)
            )
            if first_added is None:
                first_added = item
            added += 1

        self._update_image_count()
        if first_added is not None:
            self.image_table.selection_set(first_added)
            self.image_table.see(first_added)
        return added

    def _remove_selected(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        selected = {int(item) for item in self.image_table.selection()}
        if not selected:
            return
        self.image_paths = [path for index, path in enumerate(self.image_paths) if index not in selected]
        self._refresh_image_table()
        self._update_image_count()

    def _clear_images(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        self.image_paths.clear()
        self.image_table.delete(*self.image_table.get_children())
        self._update_image_count()
        self.status_text.set("Add images or import a decklist to get started.")
        self.progress["value"] = 0

    def _refresh_image_table(self) -> None:
        self.image_table.delete(*self.image_table.get_children())
        for index, path in enumerate(self.image_paths):
            try:
                with Image.open(path) as image:
                    size = f"{image.width} × {image.height}"
            except OSError:
                size = "Unreadable"
            self.image_table.insert("", "end", iid=str(index), values=(path.name, size, "Queued"))

    def _update_image_count(self) -> None:
        count = len(self.image_paths)
        self.image_count.configure(text=f"{count} image" if count == 1 else f"{count} images")
        if not count:
            self.start_button.configure(state="disabled")
        elif not (self.worker and self.worker.is_alive()):
            self.start_button.configure(state="normal")

    def _browse_library(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("Card library")
        dialog.transient(self.root)
        dialog.configure(bg=PANEL)
        dialog.geometry("850x560")
        dialog.minsize(700, 460)
        dialog.columnconfigure(0, weight=3)
        dialog.columnconfigure(1, weight=2)
        dialog.rowconfigure(1, weight=1)

        tk.Label(
            dialog, text=str(self.library.root), bg=PANEL, fg=MUTED,
            font=("Segoe UI", 9), anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="ew", padx=16, pady=12)

        notebook = ttk.Notebook(dialog)
        notebook.grid(row=1, column=0, sticky="nsew", padx=(16, 8), pady=(0, 12))
        preview = tk.Label(
            dialog, text="Select a card to preview", bg="#0d0f13", fg=MUTED,
            font=("Segoe UI", 9),
        )
        preview.grid(row=1, column=1, sticky="nsew", padx=(8, 16), pady=(0, 12))
        preview_images: list[ImageTk.PhotoImage | None] = [None]
        trees: dict[str, ttk.Treeview] = {}
        context_tree: list[ttk.Treeview | None] = [None]
        context_menu = tk.Menu(dialog, tearoff=False)
        context_menu.add_command(
            label="Open original in photo viewer",
            command=lambda: self._open_library_image(context_tree[0]),
        )
        context_menu.add_command(
            label="Open upscaled in photo viewer",
            command=lambda: self._open_library_upscaled(context_tree[0]),
        )
        context_menu.add_separator()
        context_menu.add_command(
            label="Delete upscaled image",
            command=lambda: self._remove_library_upscale(context_tree[0]),
        )

        def show_selected(tree: ttk.Treeview) -> None:
            selection = tree.selection()
            if not selection:
                preview.configure(image="", text="Select a card to preview")
                preview_images[0] = None
                return
            try:
                with Image.open(Path(selection[0])) as image:
                    thumbnail = ImageOps.exif_transpose(image).convert("RGBA")
                    thumbnail.thumbnail((320, 420), Image.Resampling.LANCZOS)
                    preview_images[0] = ImageTk.PhotoImage(thumbnail)
                preview.configure(image=preview_images[0], text="")
            except OSError:
                preview_images[0] = None
                preview.configure(image="", text="Preview unavailable")

        def show_context_menu(event: tk.Event, tree: ttk.Treeview) -> None:
            row = tree.identify_row(event.y)
            if not row:
                return
            tree.selection_set(row)
            context_tree[0] = tree
            source = Path(row)
            context_menu.entryconfigure(
                1,
                state="normal" if self.library.contains_upscaled(source) else "disabled",
            )
            context_menu.entryconfigure(
                3,
                state="normal" if self.library.contains_upscaled(source) else "disabled",
            )
            context_menu.tk_popup(event.x_root, event.y_root)

        for category in LIBRARY_CATEGORIES:
            tab = tk.Frame(notebook, bg=PANEL)
            notebook.add(tab, text=category)
            tab.rowconfigure(0, weight=1)
            tab.columnconfigure(0, weight=1)
            tree = ttk.Treeview(
                tab, columns=("dimensions", "upscale_mode"), show="tree headings",
                selectmode="browse",
            )
            tree.heading("#0", text="CARD")
            tree.heading("dimensions", text="ORIGINAL SIZE")
            tree.heading("upscale_mode", text="UPSCALE MODE / MODEL")
            tree.column("#0", width=190, anchor="w")
            tree.column("dimensions", width=90, anchor="center")
            tree.column("upscale_mode", width=200, anchor="w")
            tree.grid(row=0, column=0, sticky="nsew")
            scrollbar = ttk.Scrollbar(tab, orient="vertical", command=tree.yview)
            scrollbar.grid(row=0, column=1, sticky="ns")
            tree.configure(yscrollcommand=scrollbar.set)
            trees[str(tab)] = tree
            tree.bind(
                "<Button-3>",
                lambda event, selected=tree: show_context_menu(event, selected),
            )
            originals = self.library.root / category / "originals"
            for path in sorted(originals.iterdir(), key=lambda item: item.name.casefold()):
                if not path.is_file() or path.suffix.lower() not in SUPPORTED_SUFFIXES:
                    continue
                try:
                    with Image.open(path) as image:
                        dimensions = f"{image.width} × {image.height}"
                except OSError:
                    dimensions = "Unreadable"
                tree.insert(
                    "", "end", iid=str(path),
                    text=path.name,
                    values=(dimensions, self.library.upscale_mode(path)),
                )
            tree.bind("<<TreeviewSelect>>", lambda _event, selected=tree: show_selected(selected))

        active_tree: list[ttk.Treeview] = [next(iter(trees.values()))]

        def change_tab(_event: object = None) -> None:
            active_tree[0] = trees[notebook.select()]
            show_selected(active_tree[0])

        notebook.bind("<<NotebookTabChanged>>", change_tab)

        buttons = tk.Frame(dialog, bg=PANEL)
        buttons.grid(row=2, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 14))
        self._small_button(
            buttons, "Add selected to queue",
            lambda: self._add_library_selection(active_tree[0]),
        ).pack(side="left")
        self._small_button(buttons, "Close", dialog.destroy).pack(side="right")

    def _remove_library_upscale(self, tree: ttk.Treeview | None) -> None:
        if tree is None:
            return
        selection = tree.selection()
        if not selection:
            return
        source = Path(selection[0])
        output = self.library.output_path_for(source)
        if not messagebox.askyesno(
            "Delete upscaled image",
            f"Delete the saved upscaled image for {source.name}?",
            parent=tree.winfo_toplevel(),
        ):
            return
        try:
            removed = self.library.remove_upscaled(source)
        except OSError as error:
            messagebox.showerror("Could not delete upscaled image", str(error))
            return
        if removed and tree.exists(str(source)):
            values = list(tree.item(str(source), "values"))
            values[1] = "No"
            tree.item(str(source), values=values)
            self.status_text.set(f"Deleted {output.name} from the card library.")

    def _open_library_image(self, tree: ttk.Treeview | None) -> None:
        if tree is None:
            return
        selection = tree.selection()
        if not selection:
            return
        source = Path(selection[0])
        try:
            os.startfile(str(source))
        except OSError as error:
            messagebox.showerror(
                "Could not open card image",
                str(error),
                parent=tree.winfo_toplevel(),
            )

    def _open_library_upscaled(self, tree: ttk.Treeview | None) -> None:
        if tree is None:
            return
        selection = tree.selection()
        if not selection:
            return
        source = Path(selection[0])
        output = self.library.output_path_for(source)
        if not output.is_file():
            return
        try:
            os.startfile(str(output))
        except OSError as error:
            messagebox.showerror(
                "Could not open upscaled image",
                str(error),
                parent=tree.winfo_toplevel(),
            )

    def _add_library_selection(self, tree: ttk.Treeview) -> None:
        if self.worker and self.worker.is_alive():
            return
        if self.deck_download_active:
            return
        selection = tree.selection()
        if not selection:
            return
        added = self._append_image_paths((Path(selection[0]),), "Ready")
        if added:
            self.status_text.set("Library card added to the upscaling queue.")

    def _reveal_library(self) -> None:
        try:
            os.startfile(str(self.library.root))
        except OSError as error:
            messagebox.showerror("Could not open card library folder", str(error))

    def _choose_output(self) -> None:
        if self.image_paths:
            messagebox.showwarning(
                "Clear the queue first",
                "Remove queued cards before changing the library folder.",
            )
            return
        directory = filedialog.askdirectory(
            title="Choose card library folder",
            initialdir=self.output_dir.get() or str(Path.home()),
        )
        if directory:
            new_library = CardLibrary(Path(directory))
            try:
                new_library.initialize()
                save_library_root(new_library.root)
            except OSError as error:
                messagebox.showerror("Cannot use card library folder", str(error))
                return
            self.library = new_library
            self.output_dir.set(str(new_library.root))
            self.deck_folder.set(str(new_library.root / "Limitless" / "originals"))

    def _start(self) -> None:
        if not self.image_paths:
            return
        if all(self.library.contains_upscaled(path) for path in self.image_paths):
            self._set_all_status("Already upscaled")
            self.status_text.set("All queued cards already have upscaled copies in the library.")
            self.progress.configure(maximum=len(self.image_paths), value=len(self.image_paths))
            return
        try:
            engine = Engine(self.engine.get())
        except ValueError:
            messagebox.showerror("Choose an engine", "Select one of the available image engines.")
            return
        if engine in AI_MODELS and not is_runtime_installed():
            messagebox.showwarning(
                "AI engine not installed",
                "Install the local Real-ESRGAN engine and models in the settings before using AI.",
            )
            return

        self.cancel_event.clear()
        self._set_processing_controls(processing=True)
        self.cancel_button.configure(state="normal")
        self._set_all_status("Queued")
        self.progress.configure(maximum=len(self.image_paths), value=0)
        self.status_text.set("Preparing images…")
        self.worker = threading.Thread(
            target=self._process_images,
            args=(tuple(self.image_paths), engine),
            daemon=True,
        )
        self.worker.start()
        self.root.after(100, self._poll_events)

    def _process_images(self, paths: tuple[Path, ...], engine: Engine) -> None:
        succeeded = 0
        failed = 0
        cancelled = False
        ai_session: AIInferenceSession | None = None
        if engine in AI_MODELS:
            self.events.put(("status", (0, "Loading CPU AI model")))
            try:
                ai_session = AIInferenceSession(
                    AI_MODELS[engine],
                    cancel_event=self.cancel_event,
                )
            except OperationCancelled:
                self.events.put(("finished", (0, 0, True)))
                return
            except AIEngineError as error:
                for index in range(len(paths)):
                    self.events.put(("error", (index, str(error))))
                self.events.put(("finished", (0, len(paths), False)))
                return

        for index, path in enumerate(paths):
            if self.cancel_event.is_set():
                cancelled = True
                break
            self.events.put(("status", (index, "Processing")))
            try:
                if self.library.contains_upscaled(path):
                    self.events.put(("skipped", index))
                    self.events.put(("progress", index + 1))
                    continue
                output_path = self.library.output_path_for(path)
                output_path.parent.mkdir(parents=True, exist_ok=True)
                original_size = upscale_file(
                    path,
                    output_path,
                    engine,
                    cancel_event=self.cancel_event,
                    ai_session=ai_session,
                )
                output_size = (original_size[0] * SCALE_FACTOR, original_size[1] * SCALE_FACTOR)
                self.events.put(("success", (index, output_path, output_size)))
                succeeded += 1
            except OperationCancelled:
                self.events.put(("status", (index, "Cancelled")))
                cancelled = True
                break
            except (OSError, ValueError) as error:
                self.events.put(("error", (index, str(error))))
                failed += 1
            except AIEngineError as error:
                self.events.put(("error", (index, str(error))))
                failed += 1
            self.events.put(("progress", index + 1))

        if self.cancel_event.is_set():
            cancelled = True
        if ai_session is not None:
            ai_session.close()
        self.events.put(("finished", (succeeded, failed, cancelled)))

    def _poll_events(self) -> None:
        try:
            while True:
                event, payload = self.events.get_nowait()
                if event == "status":
                    index, status = payload
                    self._set_status(index, status)
                    self.status_text.set(f"Upscaling {index + 1} of {len(self.image_paths)}…")
                elif event == "success":
                    index, output_path, size = payload
                    self._set_status(index, "Done")
                    self.status_text.set(f"Saved {output_path.name} · {size[0]} × {size[1]}")
                elif event == "skipped":
                    self._set_status(payload, "Already upscaled")
                    self.status_text.set(
                        f"Skipped {self.image_paths[payload].name}; an upscaled copy is already in the library."
                    )
                elif event == "error":
                    index, error = payload
                    self._set_status(index, "Failed")
                    self.status_text.set(f"Could not upscale {self.image_paths[index].name}: {error}")
                elif event == "progress":
                    self.progress["value"] = payload
                elif event == "install_progress":
                    self.progress.configure(maximum=100)
                    self.progress["value"] = payload
                    self.status_text.set(f"Installing local AI engine… {payload}%")
                elif event == "download_progress":
                    completed, total, card_name = payload
                    self.progress.configure(maximum=total)
                    self.progress["value"] = completed
                    self.status_text.set(f"Fetched {completed} of {total}: {card_name}")
                    if self.deck_status:
                        self.deck_status.set(f"Fetched {completed} of {total}: {card_name}")
                elif event == "download_finished":
                    saved_paths, failures, cancelled = payload
                    self._finish_deck_import(saved_paths, failures, cancelled)
                    return
                elif event == "install_finished":
                    succeeded, error = payload
                    self._finish_ai_install(succeeded, error)
                    return
                elif event == "finished":
                    succeeded, failed, cancelled = payload
                    self._finish(succeeded, failed, cancelled)
                    return
        except queue.Empty:
            pass
        self.root.after(100, self._poll_events)

    def _finish(self, succeeded: int, failed: int, cancelled: bool) -> None:
        self._set_processing_controls(processing=False)
        self.cancel_button.configure(state="disabled")
        if cancelled:
            self.status_text.set(f"Cancelled · {succeeded} saved · {failed} failed")
        elif failed:
            self.status_text.set(f"Finished · {succeeded} saved · {failed} failed")
            messagebox.showwarning(
                "Some images could not be processed",
                f"{failed} image(s) failed. See the image list for details.",
            )
        else:
            self.status_text.set(
                f"Done · {succeeded} image(s) saved to the card library; "
                f"{len(self.image_paths) - succeeded} already existed."
            )

    def _set_status(self, index: int, status: str) -> None:
        item = str(index)
        if self.image_table.exists(item):
            values = list(self.image_table.item(item, "values"))
            values[2] = status
            self.image_table.item(item, values=values)

    def _set_all_status(self, status: str) -> None:
        for item in self.image_table.get_children():
            self._set_status(int(item), status)

    def _set_processing_controls(self, processing: bool) -> None:
        button_state = "disabled" if processing else "normal"
        self.add_button.configure(state=button_state)
        self.decklist_button.configure(state=button_state)
        self.remove_button.configure(state=button_state)
        self.clear_button.configure(state=button_state)
        self.start_button.configure(
            state="disabled" if processing or not self.image_paths else "normal"
        )
        self.engine_picker.configure(state="disabled" if processing else "readonly")
        self.install_button.configure(state="disabled" if processing or is_runtime_installed() else "normal")
        self.browse_button.configure(state=button_state)
        self.output_entry.configure(state="disabled" if processing else "readonly")
        self.library_button.configure(state=button_state)
        self.reveal_button.configure(state=button_state)

    def _update_engine_help(self, _event: object = None) -> None:
        try:
            engine = Engine(self.engine.get())
        except ValueError:
            return
        descriptions = {
            Engine.DETAIL: "Lanczos enlargement with gentle sharpening. Best traditional default for card artwork.",
            Engine.SMOOTH: "Bicubic enlargement with lighter sharpening for a softer result.",
            Engine.PIXEL_ART: "Nearest-neighbor enlargement preserves hard pixel edges.",
            Engine.AI_GENERAL: "Real-ESRGAN general-purpose AI model for card art. May redraw tiny text or fine details.",
            Engine.AI_ANIME: "Anime-tuned Real-ESRGAN model for illustrated cards; compare against the general model.",
        }
        self.engine_hint.set(descriptions[engine])

    def _update_ai_install_status(self) -> None:
        installed = is_runtime_installed()
        self.install_button.configure(
            text="CPU AI installed" if installed else "Install CPU AI (~220 MB)",
            state="disabled" if installed else "normal",
        )
        if installed:
            self.install_status.set("Real-ESRGAN is ready for local CPU inference.")
        else:
            self.install_status.set(
                "Installs a local CPU-only PyTorch runtime and downloads official x4 models."
            )

    def _install_ai_engine(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        if is_runtime_installed():
            self._update_ai_install_status()
            return
        if not messagebox.askyesno(
            "Install CPU AI engine",
            "Install a CPU-only PyTorch runtime and download the official Real-ESRGAN AI models "
            "(about 220 MB total)? The files will be stored locally. Inference will use your CPU.",
        ):
            return

        self.cancel_event.clear()
        self.installing_ai = True
        self._set_processing_controls(processing=True)
        self.cancel_button.configure(state="normal")
        self.progress.configure(maximum=100, value=0)
        self.status_text.set("Installing CPU AI runtime…")

        def install() -> None:
            try:
                destination = install_runtime(
                    progress=lambda value: self.events.put(("install_progress", value)),
                    cancel_event=self.cancel_event,
                )
            except OperationCancelled:
                self.events.put(("install_finished", (False, "Installation cancelled.")))
            except (AIInstallError, OSError) as error:
                self.events.put(("install_finished", (False, str(error))))
            else:
                self.events.put(("install_finished", (True, str(destination))))

        self.worker = threading.Thread(target=install, daemon=True)
        self.worker.start()
        self.root.after(100, self._poll_events)

    def _finish_ai_install(self, succeeded: bool, result: str) -> None:
        self.installing_ai = False
        self._set_processing_controls(processing=False)
        self.cancel_button.configure(state="disabled")
        self._update_ai_install_status()
        if succeeded:
            self.status_text.set("CPU AI engine installed and ready for offline use.")
        elif result == "Installation cancelled.":
            self.status_text.set(result)
        else:
            self.status_text.set("CPU AI installation failed.")
            messagebox.showerror(
                "CPU AI installation failed",
                f"{result}\n\nInstall location: {runtime_directory()}",
            )

    def _cancel(self) -> None:
        self.cancel_event.set()
        self.cancel_button.configure(state="disabled")
        if self.installing_ai:
            self.status_text.set("Cancelling CPU AI installation…")
        else:
            self.status_text.set("Finishing the current image, then cancelling…")

    def _on_close(self) -> None:
        self.cancel_event.set()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    try:
        library_root = load_library_root()
    except OSError as error:
        messagebox.showerror("Could not load card library", str(error), parent=root)
        root.destroy()
        return
    is_new_library = library_root is None
    if is_new_library:
        selected = filedialog.askdirectory(
            title="Choose a folder for your card library",
            initialdir=str(Path.home()),
            parent=root,
        )
        if not selected:
            root.destroy()
            return
        library_root = Path(selected)

    library = CardLibrary(library_root)
    try:
        library.initialize()
        if is_new_library:
            save_library_root(library.root)
    except OSError as error:
        messagebox.showerror("Could not create card library", str(error), parent=root)
        root.destroy()
        return

    CardSharpApp(root, library)
    root.mainloop()


if __name__ == "__main__":
    main()
