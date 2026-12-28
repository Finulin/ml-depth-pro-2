# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Feste Regeln

- **Immer auf Deutsch schreiben:** Antworten, Dokumentation, Kommentare, Docstrings, Programmmeldungen, Commits und Pull Requests. Nur Bezeichner und CLI-Parameter sind englisch, und Upstream-Dateien bleiben, wie sie sind.
- **Das Benutzerhandbuch `HANDBUCH.md` aktuell halten:** Jede Änderung, die Anwender bemerken (Parameter, Standardwerte, Ausgabedateien, Meldungen, Installation, Tempo), gehört im selben Arbeitsschritt ins Handbuch. Es richtet sich an Anwender, nicht an Entwickler; Technisches steht hier in der CLAUDE.md. Nur geprüfte Befehle und gemessene Werte aufnehmen.
- **Modelle immer im Projekt ablegen:** Gewichte gehören in `checkpoints/` im Projektordner, nie in gemeinsame Caches wie `~/.cache/torch` oder `~/.cache/huggingface`. Das gilt auch für neue Modelle und Werkzeuge: deren Speicherort entsprechend setzen und den Ordner in `.gitignore` halten.

## Projekt

Fork von Apples Depth Pro 2 (`upstream`: apple-aiml-research/ml-depth-pro-2): metrische Tiefe in Metern aus Fotos, Videos und Live-Bildern. Nur Inferenz, kein Training und keine Auswertung. `README.md` erklärt Bedienung und Ausgaben, `AGENTS.md` Codeaufbau, Gewichte und Export.

Eigene Ergänzung sind `run_depth.sh` und `depth_shots.py`, die einen Ordner mit Shot-Clips in Graustufen-Tiefenvideos umwandeln, und die Oberfläche `run_ui.sh` / `depth_ui.py` dafür. `_conda_env.sh` aktiviert für beide Scripts die Umgebung. Die Clips kommen aus dem Nachbarprojekt `../OmniShotCut`, denn Depth Pro 2 erkennt keine Schnitte.

- `main` bleibt deckungsgleich mit `upstream/main`, eigene Arbeit liegt auf Branches. Upstream-Dateien möglichst nicht ändern.
- Bisher einzige Änderung am Upstream-Code: `CHECKPOINT_DIR` und `resolve_checkpoint` in `src/depth_pro_2/model.py` (Gewichte im Projektordner). Die Angabe zu `checkpoints/` in `AGENTS.md` beschreibt noch das alte Verhalten.
- Die Modellgewichte sind nur für nicht-kommerzielle Forschung freigegeben (`LICENSE_MODEL`).

## Befehle

Lokal gilt die conda-Umgebung `depth-pro-2` (Python 3.12, Paket mit `pip install -e .` installiert). `uv` ist nicht installiert: In Befehlen aus README und AGENTS.md `uv run` weglassen.

```bash
conda activate depth-pro-2
depth-pro-2 predict -m depthpro2-s -i assets/example.jpg -o out/
depth-pro-2 predict -m depthpro2-s --window 8 --overlap 2 -i assets/example.mp4 -o out/
./run_depth.sh --input /Videos/Film_shots --shots 0-5    # aktiviert die Umgebung selbst
./run_ui.sh                                              # Oberfläche mit Batchmodus
```

- `-m depthpro2-s` immer angeben: Ohne die Option wird H+ geladen (3,5 GB). Genutzt werden ein Mac (M4, 16 GB), geeignet für S und eventuell B, und WSL mit RTX 3060 Ti (8 GB), dort ist nur S gemessen.
- Das Beispielvideo (1920x1440) dauert auf dem Mac mit Fenster 8 knapp 4 Minuten. Für schnelle Versuche vorher verkleinern; 1280x720 schafft auf dem Mac knapp 2 Frames/s, auf der RTX 3060 Ti etwa 8. Tempo immer über mehrere Clips in einem Lauf messen, der erste ist durch das Anlaufen bis zu 10-mal langsamer.
- Gewichte liegen in `checkpoints/` im Projektordner (von Git ignoriert) und werden bei Bedarf dorthin geladen, egal aus welchem Verzeichnis gestartet wird.

Lint und Format: ruff laut `.pre-commit-config.yaml` (Regeln in `pyproject.toml`, Zeilenlänge 100, Google-Docstrings). Nicht in der Umgebung installiert, Version wie dort angegeben verwenden:

```bash
ruff check . && ruff format --check .
```

Es gibt keine Tests. Änderungen an Modell oder Streaming prüft man, indem man Beispielbild und -video vorher und nachher rechnet und die Tiefe vergleicht (`--save-npz`).

Mac-Demo (Core-ML-Export und Swift-App, braucht Xcode 16 und `pip install -e ".[coreml]"`):

```bash
python -m demo.export stream -m depthpro2-s -w 4
./demo/run.sh depthpro2-s_480x854_w4.mlpackage
```

## Architektur

Ablauf: `create_model_and_transforms` → `DepthPro2.infer` (Bild oder ein Clip) bzw. `infer_video`/`stream` → `DepthStream` (`streaming.py`) → `predict_inverse_depth` (füllt auf Vielfache von 32 auf) → `MultiViewEncoder` → `DPTDecoder` → Kopf.

- **Ausgabegröße:** Das Netz liefert den Kehrwert der Tiefe, normiert auf die Brennweite. Meter = `f_px / (breite * inverse_depth)`; 0 bedeutet unendlich fern.
- **Zeitliche Stabilität** entsteht nur im Encoder: Die Blöcke in `cross_frame_blocks` lassen die Patch-Tokens aller Frames gemeinsam aufeinander achten, alle anderen Blöcke und der Decoder arbeiten pro Frame. Es gibt keine zeitliche Positionskodierung.
- **Zwei Videomodi:** `buffered` rechnet überlappende Fenster und blendet die Überlappung über. `unbuffered` rechnet Frame für Frame mit einem `KVCache` der letzten Frames.
- **Brennweite:** Der `FOVEstimator` ist ein eigenes Netz mit eigenen Gewichten. `infer_video` schätzt sie einmal aus dem ersten Fenster und behält sie für das ganze Video.
- **Dieselbe Attention gibt es dreimal:** `cross_frame_attention` (buffered), `cached_cross_frame_attention` (unbuffered) und `CausalStep` in `demo/export/stream.py` (Core ML). Änderungen am Encoder in allen dreien nachziehen. `eva_qkv_rope` und `eva_finish` bilden den `EvaBlock` von timm nach, daher die enge timm-Version in `pyproject.toml`.
- **Core-ML-Paket und Swift-App** sind über Metadaten (`demo.preset`, `demo.window`, ...), Funktionsnamen `res_<B>x<H>` und die Namen `frame` und `inverse_depth` gekoppelt. Der Export skaliert den Residual-Strom, damit er in float16 passt (`fp16.py`).

## depth_shots.py

Alle Parameter stehen im Kopf von `run_depth.sh`; neue dort, in `parse_args`, in der Oberfläche (`DEFAULTS`, `build_options`, `options`) und in `HANDBUCH.md` eintragen. Optionen, die das Ergebnis verändern, gehören zusätzlich in `origin`, sonst mischt das Fortsetzen alte und neue Tiefenvideos.

- **Ausgabe immer neben dem Original** als `<Name>_depth`, keine weiteren Dateien (kein CSV, kein JSON, kein Zielordner). Das ist so gewünscht.
- Weißpunkt, Brennweite, Quelle und Einstellungen stehen als JSON im Kommentar des Tiefenvideos (`origin`, `read_details`).
- Zwei Durchgänge pro Shot: Erst wird die Tiefe als float32 im selben Ordner zwischengespeichert, dann skaliert und kodiert. Der Weißpunkt (99,9-%-Perzentil oder `--near_m`) steht erst nach dem ganzen Shot fest.
- Grauwert g (0 bis 1) → Meter: `weiss_m / g`, `weiss_m` steht im Kommentar.
- Fertige Shots werden übersprungen, wenn Quelle und Einstellungen im Kommentar passen und die Datei nicht älter als der Clip ist. Dateien ohne diesen Kommentar werden nur mit `--overwrite` ersetzt.
- 10-bit-Werte berechnet `pack_frame` selbst. Nicht durch ffmpegs `scale` aus gray16 ersetzen: Das liegt bis zu 3 Stufen daneben (Weiß 943 statt 940). Aus demselben Grund zum Prüfen die Luma-Ebene direkt lesen.
- HDR (PQ, HLG) wandelt `hdr_to_sdr` in Python, weil ffmpeg aus conda-forge kein `zscale` hat.
- Nach Änderungen prüfen: gleiche Framezahl wie der Clip und Grauwerte gegen eine frische Berechnung. HDR-Testdateien mit selbst berechneten YUV-Werten erzeugen; über ffmpegs RGB-Umwandlung erzeugte waren falsch.

## depth_ui.py

Tkinter-Oberfläche, die pro Quelle einmal `run_depth.sh` startet, im Batchmodus nacheinander. Eigene Berechnungen macht sie nicht.

- Der Prozess läuft in einem Pseudo-Terminal mit gesetzter Fenstergröße, sonst gibt tqdm keinen Balken aus. Fortschritt und Fehler liest `read_line` aus der Ausgabe. Bei geänderten Texten in `depth_shots.py` (`Fehler: `, `Gesamtzeit: `, „mit anderen Einstellungen“, Balkenbeschriftung) dort nachziehen.
- Läuft auf dem Mac und unter WSL. Systemabhängig sind nur `show_folder` (Finder, Explorer, `xdg-open`) und `caffeinate` (nur Mac).
- Nur der Hauptthread darf Tkinter benutzen; der Lesethread übergibt alles über `output_queue`.
- Abbrechen sendet SIGINT an die Prozessgruppe, damit `depth_shots.py` seine Zwischendateien löscht.
- `depth_shots.py` nicht importieren, das würde beim Öffnen erst torch laden. `VIDEO_EXTENSIONS` und die Auswahlregel für Ordner (`is_clip`, dort in `collect_clips`) sind deshalb doppelt vorhanden und müssen gleich bleiben.
- Prüfen ohne Handarbeit: `DepthUI` in einem Script erzeugen, `SETTINGS_PATH` und `messagebox` ersetzen, Felder über `vars` setzen, `start()` aufrufen und `root.update()` in einer Schleife laufen lassen.
