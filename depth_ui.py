"""Einfache Oberfläche für run_depth.sh mit Einzel- und Batchmodus.

Jede Quelle (Video oder Shot-Ordner) wird als eigener Aufruf von run_depth.sh verarbeitet, im
Batchmodus nacheinander. Start über run_ui.sh.
"""

import codecs
import fcntl
import json
import os
import pty
import queue
import re
import shlex
import signal
import struct
import subprocess
import sys
import termios
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

TITLE = "Depth Pro 2 – Tiefenvideos"
SCRIPT_DIR = Path(__file__).resolve().parent
RUN_SCRIPT = SCRIPT_DIR / "run_depth.sh"
SETTINGS_PATH = Path.home() / ".depthpro2_ui.json"

# Wie VIDEO_EXTENSIONS in depth_shots.py; von dort importieren würde erst torch laden
VIDEO_EXTENSIONS = {".mov", ".mp4", ".m4v", ".avi", ".mkv", ".webm", ".mpg", ".mpeg", ".mts"}

MODELS = {
    "S – schnell (97 MB)": "s",
    "B – genauer (386 MB)": "b",
    "L – über 16 GB RAM (1,3 GB)": "l",
    "H+ – über 16 GB RAM (3,5 GB)": "h",
}
CODECS = {
    "HEVC 10 bit (.mp4)": "hevc",
    "ProRes 422 HQ (.mov)": "prores",
    "FFV1 16 bit verlustfrei (.mkv)": "ffv1",
}
ORIGINAL_SIZE = "Original"
SIZES = ["360", "480", "720", "1080", ORIGINAL_SIZE]

# tqdm-Zeile, z. B. "Tiefe shot_0005 (6/27):  39%|███   | 281/721 [00:18<00:27, 12.3 Frames/s]"
PROGRESS_RE = re.compile(r"^(?P<phase>.+?):\s+(?P<percent>\d+)%\|[^|]*\|\s*(?P<rest>.*)$")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

#: Alle Werte sind Text oder Wahrheitswerte; geprüft wird erst beim Start in options().
DEFAULTS = {
    "source": "",
    "output_parent": "",
    "model": next(iter(MODELS)),
    "size": "720",
    "source_size": False,
    "window": "8",
    "overlap": "2",
    "near_m": "",
    "codec": next(iter(CODECS)),
    "shots": "",
    "overwrite": False,
}


def is_video(path):
    return path.suffix.lower() in VIDEO_EXTENSIONS and not path.name.startswith(".")


def find_sources(folder):
    """Der Ordner selbst, wenn Videos darin liegen, sonst seine Unterordner mit Videos."""

    def has_videos(path):
        return any(is_video(p) for p in path.iterdir())

    if has_videos(folder):
        return [folder]
    return sorted(
        p for p in folder.iterdir() if p.is_dir() and not p.name.startswith(".") and has_videos(p)
    )


def output_dir_for(source, parent):
    """Zielordner einer Quelle: <Name>_depth, neben der Quelle oder im gewählten Ordner."""
    name = source.stem if source.is_file() else source.name
    return (Path(parent) if parent else source.parent) / (name.removesuffix("_shots") + "_depth")


class DepthUI:
    def __init__(self, root, initial_sources=()):
        self.root = root
        self.process = None
        self.jobs = []  # offene Aufträge: (Zeile in der Batchliste oder None, Quelle, Befehl)
        self.current_item = None
        self.num_jobs = 0
        self.failed = 0
        self.cancelled = False
        self.last_error = ""
        self.output_queue = queue.Queue()

        settings, batch, tab = self.load_settings()
        if len(initial_sources) == 1:
            settings["source"], tab = initial_sources[0], 0
        elif initial_sources:
            batch, tab = list(initial_sources), 1
        self.vars = {
            key: (tk.BooleanVar if isinstance(value, bool) else tk.StringVar)(value=value)
            for key, value in settings.items()
        }

        root.title(TITLE)
        root.minsize(780, 720)
        self.build_ui()
        self.add_sources(Path(source) for source in batch)
        self.tabs.select(tab)
        self.update_target_info()
        for key in ("source", "output_parent"):
            self.vars[key].trace_add("write", lambda *_: self.update_target_info())

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self.poll_output)

    # ---------------------------------------------------------------- Aufbau

    def build_ui(self):
        main = ttk.Frame(self.root, padding=12)
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(0, weight=1)
        main.rowconfigure(5, weight=2)

        self.tabs = ttk.Notebook(main)
        self.tabs.grid(row=0, column=0, sticky="nsew")
        self.tabs.add(self.build_single_tab(), text="Einzelnes Video")
        self.tabs.add(self.build_batch_tab(), text="Batch")

        self.build_target(main).grid(row=1, column=0, sticky="ew", pady=(10, 0))
        self.build_options(main).grid(row=2, column=0, sticky="ew", pady=(10, 0))

        buttons = ttk.Frame(main)
        buttons.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        self.start_button = ttk.Button(buttons, text="Start", command=self.start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(
            buttons, text="Abbrechen", command=self.stop, state="disabled"
        )
        self.stop_button.pack(side="left", padx=(6, 0))
        ttk.Button(buttons, text="Befehl kopieren", command=self.copy_command).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(buttons, text="Zielordner öffnen", command=self.open_target).pack(side="right")

        progress = ttk.Frame(main)
        progress.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        progress.columnconfigure(0, weight=1)
        self.progress_bar = ttk.Progressbar(progress, maximum=100)
        self.progress_bar.grid(row=0, column=0, sticky="ew")
        self.status = ttk.Label(progress, text="Bereit.", wraplength=740, justify="left")
        self.status.grid(row=1, column=0, sticky="w", pady=(4, 0))

        log_frame = ttk.Frame(main)
        log_frame.grid(row=5, column=0, sticky="nsew", pady=(8, 0))
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log = tk.Text(log_frame, height=8, wrap="char", font=("Menlo", 11), state="disabled")
        self.log.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_frame, command=self.log.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scrollbar.set)
        self.log.mark_set("line_start", "end-1c")
        self.log.mark_gravity("line_start", "left")

    def build_single_tab(self):
        tab = ttk.Frame(self.tabs, padding=10)
        tab.columnconfigure(0, weight=1)
        ttk.Entry(tab, textvariable=self.vars["source"]).grid(row=0, column=0, sticky="ew")
        ttk.Button(tab, text="Video …", command=self.choose_video).grid(
            row=0, column=1, padx=(6, 0)
        )
        ttk.Button(tab, text="Shot-Ordner …", command=self.choose_folder).grid(
            row=0, column=2, padx=(6, 0)
        )
        self.hint(
            tab,
            "Ein Video ohne Schnitte oder ein Ordner mit Shots, z. B. Film_shots. Filme mit "
            "Schnitten zuerst mit OmniShotCut zerlegen.",
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))
        return tab

    def build_batch_tab(self):
        tab = ttk.Frame(self.tabs, padding=10)
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)
        self.batch = ttk.Treeview(tab, columns=("status",), height=5, selectmode="extended")
        self.batch.heading("#0", text="Quelle", anchor="w")
        self.batch.heading("status", text="Status", anchor="w")
        self.batch.column("#0", width=560)
        self.batch.column("status", width=130, stretch=False)
        self.batch.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(tab, command=self.batch.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.batch.configure(yscrollcommand=scrollbar.set)
        self.batch.bind("<BackSpace>", lambda _: self.remove_selected())
        self.batch.bind("<Delete>", lambda _: self.remove_selected())

        row = ttk.Frame(tab)
        row.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.batch_buttons = []
        for text, command in (
            ("Videos hinzufügen …", self.add_videos),
            ("Ordner hinzufügen …", self.add_folder),
            ("Entfernen", self.remove_selected),
            ("Liste leeren", self.clear_batch),
        ):
            button = ttk.Button(row, text=text, command=command)
            button.pack(side="left", padx=(0, 6))
            self.batch_buttons.append(button)
        self.hint(
            tab,
            "Die Quellen werden nacheinander verarbeitet. Ein Ordner kann Shots enthalten oder "
            "mehrere Shot-Ordner, die dann einzeln hinzugefügt werden.",
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        return tab

    def build_target(self, parent):
        frame = ttk.LabelFrame(parent, text="Speichern in", padding=8)
        frame.columnconfigure(0, weight=1)
        ttk.Entry(frame, textvariable=self.vars["output_parent"]).grid(row=0, column=0, sticky="ew")
        ttk.Button(frame, text="Auswählen …", command=self.choose_output).grid(
            row=0, column=1, padx=(6, 0)
        )
        self.target_info = self.hint(frame, "")
        self.target_info.grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        return frame

    def build_options(self, parent):
        frame = ttk.LabelFrame(parent, text="Einstellungen", padding=8)
        frame.columnconfigure(2, weight=1)
        frame.columnconfigure(5, weight=1)

        self.combobox(frame, 0, 0, "Modell", "model", list(MODELS), width=26)
        self.combobox(frame, 1, 0, "Auflösung", "size", SIZES, "kürzere Seite", state="normal")
        self.spinbox(frame, 2, 0, "Fenster", "window", 1, 64, "Frames, mehr = ruhiger")
        self.spinbox(frame, 3, 0, "Überlappung", "overlap", 0, 63, "kleiner als Fenster")

        self.combobox(frame, 0, 3, "Codec", "codec", list(CODECS), width=26)
        self.entry(frame, 1, 3, "Weiß ab (m)", "near_m", "leer = automatisch")
        self.entry(frame, 2, 3, "Nur Shots", "shots", "z. B. 10-20, leer = alle")
        ttk.Checkbutton(
            frame, text="Auf Originalgröße hochskalieren", variable=self.vars["source_size"]
        ).grid(row=3, column=3, columnspan=3, sticky="w", padx=(16, 0), pady=2)
        ttk.Checkbutton(
            frame,
            text="Alles neu berechnen (sonst werden fertige Tiefenvideos übersprungen)",
            variable=self.vars["overwrite"],
        ).grid(row=4, column=0, columnspan=6, sticky="w", pady=(6, 0))
        return frame

    def hint(self, parent, text):
        return ttk.Label(parent, text=text, foreground="gray", wraplength=720, justify="left")

    def labeled(self, parent, row, column, label, widget, hint):
        """Setzt Beschriftung, Eingabefeld und Hinweis in drei Spalten ab ``column``."""
        left = 16 if column else 0
        ttk.Label(parent, text=label).grid(
            row=row, column=column, sticky="w", pady=2, padx=(left, 0)
        )
        span = 1 if hint else 2
        widget.grid(row=row, column=column + 1, columnspan=span, sticky="w", pady=2, padx=(6, 0))
        if hint:
            ttk.Label(parent, text=hint, foreground="gray").grid(
                row=row, column=column + 2, sticky="w", padx=(6, 0)
            )

    def combobox(self, parent, row, column, label, key, values, hint="", state="readonly", width=8):
        widget = ttk.Combobox(
            parent, textvariable=self.vars[key], values=values, state=state, width=width
        )
        self.labeled(parent, row, column, label, widget, hint)

    def spinbox(self, parent, row, column, label, key, low, high, hint):
        widget = ttk.Spinbox(parent, textvariable=self.vars[key], from_=low, to=high, width=8)
        self.labeled(parent, row, column, label, widget, hint)

    def entry(self, parent, row, column, label, key, hint):
        widget = ttk.Entry(parent, textvariable=self.vars[key], width=10)
        self.labeled(parent, row, column, label, widget, hint)

    # ---------------------------------------------------------------- Eingaben

    def is_batch(self):
        return self.tabs.index("current") == 1

    def text(self, key):
        return self.vars[key].get().strip()

    def options(self):
        """Liest und prüft die Einstellungen; ``ValueError`` trägt eine verständliche Meldung."""

        def whole_number(key, label, low):
            if not re.fullmatch(r"\d+", self.text(key)) or int(self.text(key)) < low:
                raise ValueError(f"„{label}“ muss eine ganze Zahl ab {low} sein.")
            return int(self.text(key))

        size = 0 if self.text("size") == ORIGINAL_SIZE else whole_number("size", "Auflösung", 32)
        window = whole_number("window", "Fenster", 1)
        overlap = whole_number("overlap", "Überlappung", 0)
        if overlap >= window:
            raise ValueError("„Überlappung“ muss kleiner als „Fenster“ sein.")
        args = ["--model", MODELS[self.text("model")], "--size", str(size)]
        args += ["--window", str(window), "--overlap", str(overlap)]
        args += ["--codec", CODECS[self.text("codec")]]

        if near := self.text("near_m").replace(",", "."):
            if not re.fullmatch(r"\d+(\.\d+)?", near) or float(near) <= 0:
                raise ValueError(
                    "„Weiß ab (m)“ muss eine Zahl größer als 0 sein, z. B. 2 oder 1,5."
                )
            args += ["--near_m", near]
        if shots := self.text("shots").replace(" ", ""):
            if not re.fullmatch(r"\d+(-\d+)?", shots):
                raise ValueError("„Nur Shots“ muss eine Zahl oder ein Bereich wie 10-20 sein.")
            args += ["--shots", shots]
        if self.vars["source_size"].get():
            args.append("--source_size")
        if self.vars["overwrite"].get():
            args.append("--overwrite")
        return args

    def collect_jobs(self):
        """Die Aufträge des gewählten Modus; wirft ``ValueError`` bei ungültigen Eingaben."""
        options = self.options()
        if self.is_batch():
            entries = [(item, Path(self.batch.item(item, "text"))) for item in self.batch_items()]
            if not entries:
                raise ValueError("Die Batchliste ist leer.")
        else:
            if not self.text("source"):
                raise ValueError("Bitte ein Video oder einen Shot-Ordner auswählen.")
            entries = [(None, Path(self.text("source")).expanduser())]

        parent = self.text("output_parent")
        if parent and not Path(parent).expanduser().is_dir():
            raise ValueError(f"Der Ordner unter „Speichern in“ existiert nicht:\n{parent}")
        parent = parent and str(Path(parent).expanduser())

        jobs, targets = [], {}
        for item, source in entries:
            if not source.exists():
                raise ValueError(f"Nicht gefunden:\n{source}")
            if source.is_file() and not is_video(source):
                raise ValueError(f"Kein unterstütztes Video:\n{source}")
            target = output_dir_for(source, parent)
            # Gleichnamige Quellen würden sich sonst gegenseitig überschreiben
            key = str(target).casefold()
            if key in targets:
                raise ValueError(
                    f"Zwei Quellen hätten denselben Zielordner:\n{targets[key]}\n{source}\n\n"
                    "Bitte eine davon entfernen oder getrennt verarbeiten."
                )
            targets[key] = source
            command = [str(RUN_SCRIPT), "--input", str(source), "--output_dir", str(target)]
            jobs.append((item, source, command + options))
        return jobs

    def update_target_info(self):
        parent = self.text("output_parent")
        if self.is_batch():
            text = "Jede Quelle bekommt einen eigenen Ordner <Name>_depth"
            text += "." if parent else " neben der Quelle."
        elif self.text("source"):
            target = output_dir_for(Path(self.text("source")).expanduser(), parent)
            text = f"Ergebnis: {target}"
        else:
            text = "Leer = neben der Quelle."
        self.target_info.configure(text=text)

    # ---------------------------------------------------------------- Auswahl

    def initial_dir(self):
        source = self.text("source")
        folder = Path(source).expanduser().parent if source else Path.home()
        return str(folder if folder.is_dir() else Path.home())

    def ask_videos(self, multiple):
        patterns = " ".join(f"*{extension}" for extension in sorted(VIDEO_EXTENSIONS))
        ask = filedialog.askopenfilenames if multiple else filedialog.askopenfilename
        return ask(
            title="Videos auswählen" if multiple else "Video auswählen",
            initialdir=self.initial_dir(),
            filetypes=[("Videos", patterns)],
        )

    def choose_video(self):
        if path := self.ask_videos(multiple=False):
            self.vars["source"].set(path)

    def choose_folder(self):
        path = filedialog.askdirectory(title="Shot-Ordner auswählen", initialdir=self.initial_dir())
        if path:
            self.vars["source"].set(path)

    def choose_output(self):
        if path := filedialog.askdirectory(title="Tiefenvideos speichern in"):
            self.vars["output_parent"].set(path)

    def batch_items(self):
        return self.batch.get_children()

    def add_sources(self, sources):
        """Hängt Quellen an die Batchliste an, schon enthaltene werden ausgelassen."""
        known = {self.batch.item(item, "text") for item in self.batch_items()}
        for source in sources:
            if str(source) not in known:
                known.add(str(source))
                self.batch.insert("", "end", text=str(source), values=("wartet",))

    def add_videos(self):
        self.add_sources(Path(path) for path in self.ask_videos(multiple=True))

    def add_folder(self):
        path = filedialog.askdirectory(title="Ordner hinzufügen", initialdir=self.initial_dir())
        if not path:
            return
        try:
            sources = find_sources(Path(path))
        except OSError as error:
            messagebox.showerror(TITLE, f"Ordner nicht lesbar:\n{error}")
            return
        if not sources:
            messagebox.showinfo(TITLE, "In diesem Ordner und seinen Unterordnern ist kein Video.")
        self.add_sources(sources)

    def remove_selected(self):
        if self.process is None:
            self.batch.delete(*self.batch.selection())

    def clear_batch(self):
        self.batch.delete(*self.batch_items())

    # ---------------------------------------------------------------- Ablauf

    def copy_command(self):
        try:
            jobs = self.collect_jobs()
        except ValueError as error:
            messagebox.showerror(TITLE, str(error))
            return
        self.root.clipboard_clear()
        self.root.clipboard_append("\n".join(shlex.join(command) for _, _, command in jobs))
        self.status.configure(text="Befehl in die Zwischenablage kopiert.")

    def open_target(self):
        """Öffnet den Zielordner, oder den nächsten vorhandenen Ordner darüber."""
        source = self.text("source")
        if self.is_batch():
            items = self.batch.selection() or self.batch_items()
            source = self.batch.item(items[0], "text") if items else ""
        if not source:
            return
        folder = output_dir_for(Path(source).expanduser(), self.text("output_parent")).expanduser()
        while not folder.is_dir():
            folder = folder.parent
        subprocess.run(["open", str(folder)])

    def start(self):
        try:
            self.jobs = self.collect_jobs()
        except ValueError as error:
            messagebox.showerror(TITLE, str(error))
            return
        self.save_settings()
        self.num_jobs, self.failed, self.cancelled = len(self.jobs), 0, False
        for item, _, _ in self.jobs:
            if item:
                self.batch.set(item, "status", "wartet")
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.mark_set("line_start", "end-1c")
        self.log.configure(state="disabled")
        self.set_running(True)
        self.start_next()

    def set_running(self, running):
        self.start_button.state(["disabled" if running else "!disabled"])
        self.stop_button.state(["!disabled" if running else "disabled"])
        for button in self.batch_buttons:
            button.state(["disabled" if running else "!disabled"])

    def job_prefix(self):
        if self.num_jobs == 1:
            return ""
        return f"Auftrag {self.num_jobs - len(self.jobs)} von {self.num_jobs} – "

    def start_next(self):
        self.current_item, source, command = self.jobs.pop(0)
        self.last_error = ""
        self.set_item_status("läuft …")
        self.append_output(f"$ {shlex.join(command)}\n\n")
        self.progress_bar.configure(value=0)
        self.status.configure(text=f"{self.job_prefix()}{source.name}: Modell wird geladen …")

        # Pseudo-Terminal, damit tqdm seinen Fortschrittsbalken ausgibt; ohne gesetzte
        # Fenstergröße bliebe er leer
        master_fd, slave_fd = pty.openpty()
        fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 110, 0, 0))
        attributes = termios.tcgetattr(slave_fd)
        attributes[1] &= ~termios.ONLCR  # \n nicht in \r\n umwandeln
        termios.tcsetattr(slave_fd, termios.TCSANOW, attributes)
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=slave_fd,
            stderr=slave_fd,
            cwd=SCRIPT_DIR,
            start_new_session=True,
        )
        os.close(slave_fd)
        if sys.platform == "darwin":
            # Ruhezustand verhindern, solange der Auftrag läuft (endet von selbst mit ihm)
            subprocess.Popen(["caffeinate", "-i", "-w", str(self.process.pid)])
        threading.Thread(
            target=self.read_output, args=(master_fd, self.process), daemon=True
        ).start()

    def interrupt(self):
        """Wie Strg+C: depth_shots.py räumt auf und kann später fortgesetzt werden."""
        try:
            os.killpg(self.process.pid, signal.SIGINT)
        except ProcessLookupError:
            pass  # gerade von selbst fertig geworden

    def stop(self):
        if self.process is not None:
            self.cancelled = True
            self.status.configure(text="Wird abgebrochen …")
            self.interrupt()

    def on_close(self):
        if self.process is not None:
            if not messagebox.askyesno(TITLE, "Es läuft noch ein Auftrag. Abbrechen und beenden?"):
                return
            self.interrupt()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
        self.root.destroy()

    def job_finished(self, returncode):
        self.process = None
        if returncode == 0:  # auch wenn Abbrechen erst nach dem Ende ankam
            self.set_item_status("fertig")
        elif self.cancelled:
            self.set_item_status("abgebrochen")
        else:
            self.failed += 1
            self.set_item_status("Fehler")
        if self.jobs and not self.cancelled:
            self.append_output("\n")
            self.start_next()
            return

        self.set_running(False)
        self.jobs = []
        if self.cancelled:
            text = "Abgebrochen. Ein neuer Start macht beim nächsten offenen Shot weiter."
            if self.vars["overwrite"].get():
                text = "Abgebrochen. Mit „Alles neu berechnen“ beginnt ein neuer Start von vorn."
        elif self.failed and self.num_jobs == 1:
            text = self.last_error or f"Fehler (Code {returncode}), Details in der Ausgabe."
        elif self.failed:
            text = (
                f"{self.failed} von {self.num_jobs} Aufträgen mit Fehler, Details in der Ausgabe."
            )
        else:
            self.progress_bar.configure(value=100)
            text = "Fertig." if self.num_jobs == 1 else f"Alle {self.num_jobs} Aufträge fertig."
        if not self.cancelled:
            # Einmal neu berechnen genügt, der nächste Start soll wieder fortsetzen
            self.vars["overwrite"].set(False)
        self.status.configure(text=text)

    def set_item_status(self, text):
        if self.current_item:
            self.batch.set(self.current_item, "status", text)
            self.batch.see(self.current_item)

    # ---------------------------------------------------------------- Ausgabe

    def read_output(self, master_fd, process):
        """Liest im Hintergrund mit; Tkinter selbst darf nur der Hauptthread benutzen."""
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        while True:
            try:
                data = os.read(master_fd, 4096)
            except OSError:
                break
            if not data:
                break
            self.output_queue.put(("text", decoder.decode(data)))
        os.close(master_fd)
        self.output_queue.put(("exit", process.wait()))

    def poll_output(self):
        try:
            while True:
                kind, payload = self.output_queue.get_nowait()
                if kind == "text":
                    self.append_output(payload)
                else:
                    self.job_finished(payload)
        except queue.Empty:
            pass
        self.root.after(100, self.poll_output)

    def append_output(self, text):
        r"""Schreibt ins Log; \r überschreibt die aktuelle Zeile wie im Terminal."""
        self.log.configure(state="normal")
        for token in re.split(r"(\r|\n)", ANSI_RE.sub("", text)):
            if token == "\n":
                self.log.insert("end", "\n")
                self.log.mark_set("line_start", "end-1c")
            elif token == "\r":
                self.log.delete("line_start", "end-1c")
            elif token:
                self.log.insert("end", token)
                self.read_line(self.log.get("line_start", "end-1c").strip())
        self.log.configure(state="disabled")
        self.log.see("end")

    def read_line(self, line):
        """Übernimmt Fortschritt und Fehlermeldungen aus einer Ausgabezeile."""
        if match := PROGRESS_RE.match(line):
            self.progress_bar.configure(value=int(match["percent"]))
            if not self.cancelled:
                self.status.configure(
                    text=f"{self.job_prefix()}{match['phase']}: {match['percent']} %  "
                    f"{match['rest']}"
                )
        elif "Tiefenvideos mit anderen Einstellungen" in line:
            self.last_error = (
                "Im Zielordner liegen Tiefenvideos mit anderen Einstellungen. „Alles neu "
                "berechnen“ ankreuzen oder unter „Speichern in“ einen anderen Ordner wählen."
            )
        elif line.startswith("Fehler: ") or "error: " in line:
            self.last_error = line

    # ---------------------------------------------------------------- Einstellungen speichern

    def load_settings(self):
        """Gespeicherte Einstellungen, Batchliste und Reiter; Unpassendes wird ignoriert."""
        settings = dict(DEFAULTS)
        try:
            stored = json.loads(SETTINGS_PATH.read_text())
            for key, default in DEFAULTS.items():
                if isinstance(stored.get(key), type(default)):
                    settings[key] = stored[key]
            batch = [source for source in stored.get("batch", []) if isinstance(source, str)]
            tab = 1 if stored.get("tab") == 1 else 0
        except (OSError, ValueError, AttributeError, TypeError):
            return dict(DEFAULTS), [], 0
        for key, choices in (("model", MODELS), ("codec", CODECS)):
            if settings[key] not in choices:
                settings[key] = DEFAULTS[key]
        return settings, batch, tab

    def save_settings(self):
        stored = {key: variable.get() for key, variable in self.vars.items()}
        stored["overwrite"] = False
        stored["batch"] = [self.batch.item(item, "text") for item in self.batch_items()]
        stored["tab"] = self.tabs.index("current")
        try:
            SETTINGS_PATH.write_text(json.dumps(stored, indent=2, ensure_ascii=False) + "\n")
        except OSError:
            pass  # die Einstellungen sind nur Komfort


def main():
    root = tk.Tk()
    ui = DepthUI(root, [os.path.abspath(path) for path in sys.argv[1:]])
    ui.tabs.bind("<<NotebookTabChanged>>", lambda _: ui.update_target_info())
    root.mainloop()


if __name__ == "__main__":
    main()
