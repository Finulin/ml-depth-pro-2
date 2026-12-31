# Benutzerhandbuch: Tiefenvideos mit Depth Pro 2

Dieses Projekt berechnet aus normalen 2D-Videos Tiefenvideos in Graustufen: Weiß ist nah, Schwarz ist unendlich fern. Grundlage ist Apples Modell Depth Pro 2.

**Inhalt:** [Schnellstart](#schnellstart) · [Installation](#installation) · [Oberfläche](#oberfläche) · [Vom Film zum Tiefenvideo](#vom-film-zum-tiefenvideo) · [Ergebnisse](#ergebnisse) · [Einstellungen](#einstellungen) · [Dauer und Speicher](#dauer-und-speicher) · [Clips zusammenfügen](#clips-zusammenfügen) · [Einzelne Fotos und Farbvorschau](#einzelne-fotos-und-farbvorschau) · [Wenn etwas nicht klappt](#wenn-etwas-nicht-klappt) · [Lizenz](#lizenz)

## Schnellstart

Mit Oberfläche, im Projektordner aufrufen:

```bash
./run_ui.sh
```

Oder im Terminal, zuerst ein paar Shots zum Ausprobieren:

```bash
./run_depth.sh --input /Videos/Film_shots --shots 0-5
```

Dann der ganze Film, schon fertige Shots werden übersprungen:

```bash
./run_depth.sh --input /Videos/Film_shots
```

Jedes Tiefenvideo liegt danach neben seinem Original: Aus `shot_0000.mp4` entsteht `shot_0000_depth.mp4` im selben Ordner.

## Installation

Voraussetzungen sind Anaconda oder Miniconda und einer dieser Rechner:

- ein Mac mit Apple-Chip
- ein Windows-PC mit NVIDIA-Grafikkarte und WSL 2 (Ubuntu), siehe auch [Windows mit WSL](#windows-mit-wsl)

Die Befehle sind auf beiden gleich, unter Windows werden sie im Ubuntu-Terminal eingegeben. Die Umgebung wird einmalig im Projektordner eingerichtet:

```bash
conda create -n depth-pro-2 python=3.12
```

```bash
conda install -n depth-pro-2 -c conda-forge ffmpeg
```

```bash
conda activate depth-pro-2
```

```bash
pip install -e .
```

Beim ersten Start lädt das Programm das Modell aus dem Internet, für die Standardgröße S zusammen 191 MB. Danach wird es lokal wiederverwendet.

### Windows mit WSL

- **Grafiktreiber:** Der NVIDIA-Treiber wird nur in Windows installiert, nicht zusätzlich in Ubuntu. `nvidia-smi` muss im Ubuntu-Terminal die Grafikkarte anzeigen.
- **Download:** `pip install -e .` lädt etwa 3 GB herunter, das kann eine Viertelstunde dauern.
- **Pfade:** Windows-Laufwerke liegen unter `/mnt`, aus `C:\Videos\Film_shots` wird `/mnt/c/Videos/Film_shots`.

So prüfst du, ob die Grafikkarte benutzt wird. Die Ausgabe muss `True` sein:

```bash
conda activate depth-pro-2
```

```bash
python -c "import torch; print(torch.cuda.is_available())"
```

Erscheint stattdessen „Segmentation fault“, ist in Ubuntu wahrscheinlich zusätzlich ein Linux-Treiber installiert (Paket `libnvidia-compute-…`), der nicht zum Windows-Treiber passt. Dann bei aktivierter Umgebung einmalig diesen Befehl ausführen. Er sorgt dafür, dass die Umgebung immer den Windows-Treiber benutzt:

```bash
mkdir -p "$CONDA_PREFIX/etc/conda/activate.d"
cat > "$CONDA_PREFIX/etc/conda/activate.d/wsl_cuda.sh" <<'EOF'
export LD_LIBRARY_PATH="$(dirname "$(ls -t /usr/lib/wsl/drivers/*/libnvidia-ptxjitcompiler.so.1 | head -n 1)")${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
EOF
```

Danach `conda activate depth-pro-2` erneut aufrufen und die Prüfung wiederholen.

### Wo liegen die Modelle?

Alle Modelle liegen im Ordner `checkpoints/` im Projekt. Nicht mehr benötigte Modelle kannst du dort löschen, bei Bedarf werden sie neu geladen:

| Datei beginnt mit | Inhalt | Größe |
|---|---|---|
| `depthpro2-fov` | Brennweiten-Schätzer, wird für alle Modelle gebraucht | 94 MB |
| `depthpro2-s` | Modell S (Standard) | 97 MB |
| `depthpro2-b` | Modell B | 386 MB |
| `depthpro2-l` | Modell L | 1,3 GB |
| `depthpro2-h` | Modell H+ | 3,5 GB |

## Oberfläche

`./run_ui.sh` öffnet ein Fenster mit allen Einstellungen, einem Fortschrittsbalken und der Ausgabe des Programms. Oben wählst du zwischen zwei Modi:

- **Einzelnes Video:** ein Video ohne Schnitte oder ein Shot-Ordner wie `Film_shots`.
- **Batch:** eine Liste von Videos und Shot-Ordnern, die nacheinander verarbeitet werden. Ein Fehler bei einer Quelle hält die übrigen nicht auf. „Ordner hinzufügen“ nimmt auch einen Ordner an, der mehrere Shot-Ordner enthält, und fügt sie einzeln hinzu.

Die Einstellungen gelten für alle Quellen. Sie entsprechen den Parametern unter [Einstellungen](#einstellungen):

| Feld | Parameter |
|---|---|
| Modell, Codec | `--model`, `--codec` |
| Auflösung | `--size`, auch eigene Werte möglich |
| Fenster, Überlappung | `--window`, `--overlap` |
| Weiß ab (m) | `--near_m`, leer = automatisch |
| Nur Shots | `--shots`, wirkt nur bei Shot-Ordnern |
| Auf Originalgröße hochskalieren | `--source_size` |
| Alles neu berechnen | `--overwrite`, schaltet sich nach dem Durchlauf wieder aus |

**Ordner öffnen** zeigt den Ordner mit Original und Tiefenvideos im Finder, unter WSL im Windows-Explorer.

**Abbrechen** beendet den laufenden Shot. Ein neuer Start macht beim nächsten offenen Shot weiter, sofern „Alles neu berechnen“ nicht angekreuzt ist.

**Verbrauchte Zeit:** Die Zeit jedes Clips steht unten in der Ausgabe. Die Gesamtzeit siehst du nach einem einzelnen Video in der Statuszeile, im Batchmodus neben jeder Quelle, z. B. „fertig, 1:05 min“.

**Befehl kopieren** legt den passenden Terminalbefehl in die Zwischenablage.

Solange ein Auftrag läuft, geht der Mac nicht von selbst in den Ruhezustand. Beim Zuklappen eines MacBooks kann er trotzdem schlafen. Unter Windows wird der Ruhezustand nicht verhindert, dort vor langen Aufträgen in den Energieeinstellungen abschalten. Einstellungen und Batchliste werden bei jedem Start in `~/.depthpro2_ui.json` gespeichert.

Quellen lassen sich auch beim Öffnen angeben, mehrere landen in der Batchliste:

```bash
./run_ui.sh /Videos/Film1_shots /Videos/Film2_shots
```

## Vom Film zum Tiefenvideo

### 1. Film in Shots zerlegen

Depth Pro 2 erkennt keine Schnitte. Über einen Schnitt hinweg würden Bilder aus verschiedenen Szenen gemeinsam berechnet. Deshalb wird der Film zuerst mit dem Projekt OmniShotCut in einzelne Clips zerlegt, im Ordner von OmniShotCut:

```bash
./run_inference.sh --input_video_path /Videos/Film.mp4
```

Das erzeugt den Ordner `/Videos/Film_shots/` mit `shot_0000.mp4`, `shot_0001.mp4` und so weiter.

Ein einzelnes Video ohne Schnitte kannst du direkt verwenden, zum Beispiel `--input /Videos/Aufnahme.mp4`.

### 2. Einstellungen an wenigen Shots testen

Wähle mit `--shots` einige typische Shots aus und sieh dir das Ergebnis an. So merkst du früh, ob Auflösung und Grauwerte passen.

### 3. Alle Shots berechnen

Ohne `--shots` werden alle Clips verarbeitet. Der Balken zeigt die Restzeit. Nach jedem Clip erscheint eine Zeile mit der verbrauchten Zeit, am Ende die Gesamtzeit einschließlich Laden des Modells:

```text
shot_0001.mp4: 26 Frames in 2,4 s (11,0 Frames/s)
Gesamtzeit: 7,1 s
```

Mit Strg+C kannst du jederzeit abbrechen: Derselbe Aufruf macht später beim nächsten offenen Shot weiter.

## Ergebnisse

Das Tiefenvideo liegt im selben Ordner wie das Original und heißt genauso mit dem Zusatz `_depth`. Es hat die gleiche Framezahl und Bildrate, aber keinen Ton. Weitere Dateien entstehen nicht.

| Original | Codec | Tiefenvideo |
|---|---|---|
| `shot_0000.mp4` | `hevc` | `shot_0000_depth.mp4` |
| `shot_0000.mp4` | `prores` | `shot_0000_depth.mov` |
| `shot_0000.mp4` | `ffv1` | `shot_0000_depth.mkv` |

Videos, deren Name auf `_depth` endet, gelten in einem Ordner als Tiefenvideos und werden nicht noch einmal umgewandelt.

**Vorsicht beim erneuten Schneiden:** OmniShotCut löscht beim Schneiden alle Dateien `shot_*.mp4` im Shot-Ordner und damit auch fertige Tiefenvideos im Codec `hevc`. Sichere sie vorher, wenn du sie behalten willst.

### Grauwerte in Meter umrechnen

Entfernung in Metern = `weiss_m` ÷ Grauwert. Der Grauwert reicht von 0 (schwarz) bis 1 (weiß), `weiss_m` steht zusammen mit Brennweite und Einstellungen im Kommentar des Tiefenvideos:

```bash
ffprobe -v error -show_entries format_tags=comment shot_0000_depth.mp4
```

Beispiel mit `weiss_m` = 2: Weiß ist 2 m entfernt, mittleres Grau (0,5) 4 m und dunkles Grau (0,1) 20 m. Die nahen Bereiche bekommen also die meisten Graustufen. Alles, was näher als `weiss_m` ist, wird ebenfalls weiß.

Die Meterangaben sind Schätzungen des Modells, denn die Brennweite wird aus dem Bild geschätzt.

## Einstellungen

| Parameter | Standard | Bedeutung |
|---|---|---|
| `--input` | – | Ordner mit Clips oder ein einzelnes Video (Pflichtangabe) |
| `--shots` | alle | nur Shots A bis B, z. B. `10-20`, oder ein einzelner, z. B. `5` |
| `--model` | `s` | Modellgröße `s`, `b`, `l` oder `h`; größer ist schärfer und ruhiger, aber langsamer |
| `--size` | `720` | kürzere Bildseite für die Berechnung in Pixeln, `0` = Originalgröße |
| `--source_size` | aus | Tiefenvideo auf die Auflösung der Quelle hochskalieren |
| `--near_m` | automatisch | diese Entfernung in Metern wird in allen Shots weiß |
| `--codec` | `hevc` | `hevc`, `prores` oder `ffv1` |
| `--window` | `8` | gemeinsam berechnete Frames; mehr ist ruhiger, aber langsamer |
| `--overlap` | `2` | gemeinsame Frames benachbarter Fenster, siehe [Fenster und Überlappung](#fenster-und-überlappung) |
| `--overwrite` | aus | alles neu berechnen statt fortzusetzen |

`./run_depth.sh --help` zeigt die Kurzfassung.

### Fenster und Überlappung

Das Modell berechnet ein Video in Gruppen von Frames, den Fenstern. Innerhalb eines Fensters ist die Tiefe ruhig, weil die Frames gemeinsam berechnet werden. Von einem Fenster zum nächsten kann sie leicht springen. Die Überlappung gibt an, wie viele Frames zwei benachbarte Fenster gemeinsam haben. Diese Frames werden doppelt berechnet und weich überblendet.

Beim Standard, Fenster 8 und Überlappung 2, sieht das so aus:

```
Fenster 1: Frames 1–8
Fenster 2: Frames 7–14
Fenster 3: Frames 13–20
```

Bei Fenster 8 wirken sich andere Werte so aus:

| Überlappung | Wirkung | Rechenaufwand (rechnerisch) |
|---|---|---|
| 0 | keine Überblendung, Sprünge am ehesten sichtbar | 1-fach |
| 2 (Standard) | kurze Überblendung, guter Kompromiss | etwa 1,3-fach |
| 4 | längere, weichere Überblendung | 2-fach |

Der Standard reicht normalerweise aus. Springt oder pumpt die Helligkeit im Tiefenvideo in regelmäßigem Abstand, beim Standard alle 6 Frames, an einem betroffenen Shot `--overlap 4` ausprobieren. Die Überlappung muss immer kleiner als das Fenster sein. Gibt es für den Shot schon ein Tiefenvideo mit einem anderen Wert, bricht das Programm mit einem Hinweis ab. Ersetzt wird es nur mit `--overwrite` (Oberfläche: „Alles neu berechnen“).

### Welche Grauwerte?

- **Automatisch:** Jeder Shot nutzt den vollen Graubereich. Das ergibt den besten Kontrast, aber die Helligkeit kann an Schnitten springen.
- **`--near_m 2`:** Alles bis 2 m Entfernung wird weiß, in allen Shots gleich. Damit sind die Shots vergleichbar, Szenen ohne nahe Objekte werden aber dunkel.

### Welcher Codec?

- **`hevc`:** 10 bit, kleine Dateien, mittlere Abweichung der Grauwerte etwa 0,1 %.
- **`prores`:** ProRes 422 HQ mit 10 bit für Schnittprogramme, Abweichung etwa 0,03 %, größere Dateien.
- **`ffv1`:** 16 bit verlustfrei, sehr große Dateien.

## Dauer und Speicher

Gemessen auf einem Mac mit M4 und 16 GB, Modell S:

| Auflösung | `--window` / `--overlap` | Tempo |
|---|---|---|
| 640x360 | 8 / 2 | etwa 12 Frames pro Sekunde |
| 1280x720 | 8 / 2 | knapp 2 Frames pro Sekunde |
| 1280x720 | 16 / 4 | gut 1 Frame pro Sekunde |

Gemessen unter WSL mit einer NVIDIA RTX 3060 Ti (8 GB), Modell S, mit mehreren kurzen Testclips nacheinander:

| Auflösung | `--window` / `--overlap` | Tempo |
|---|---|---|
| 640x480 | 8 / 2 | etwa 28 Frames pro Sekunde |
| 1280x720 | 8 / 2 | etwa 8 Frames pro Sekunde |
| 1920x1080 (`--size 1080`) | 8 / 2 | etwa 3 Frames pro Sekunde |

Dabei waren in 1280x720 höchstens 2,3 GB und in 1920x1080 höchstens 3,7 GB Grafikspeicher belegt. Der erste Clip eines Laufs kann deutlich langsamer sein, vor allem bei der ersten Nutzung einer Auflösung. Ein einzelner kurzer Clip sagt deshalb wenig über das Tempo eines ganzen Films.

Ein Film von zwei Stunden mit 24 Bildern pro Sekunde braucht bei 1280x720 also rund 25 Stunden auf dem Mac und rund 6 Stunden auf der RTX 3060 Ti. Mit `--size 360` geht es deutlich schneller, die Kanten werden aber gröber.

Für 16 GB Arbeitsspeicher sind die Modelle S und eventuell B geeignet. Getestet wurde hier nur S.

Während ein Shot berechnet wird, belegt er im Ordner des Originals zusätzlich Platz: bei 1280x720 etwa 3,7 MB pro Frame, also rund 5 GB pro Minute Shotlänge. Danach wird der Platz wieder frei.

## Clips zusammenfügen

Die Tiefenvideos lassen sich ohne neue Kodierung zu einem Video verbinden. Dafür sollten alle Shots fertig und alle Übergänge im Shot-Ordner enthalten sein, sonst ist das Ergebnis kürzer als der Film. Im Shot-Ordner ausführen, hier für den Codec `hevc`:

```bash
for f in shot_*_depth.mp4; do echo "file '$f'"; done > liste.txt
```

```bash
ffmpeg -f concat -i liste.txt -c copy -tag:v hvc1 Film_depth.mp4
```

Für ein zusammenhängendes Video empfiehlt sich `--near_m`, damit die Helligkeit an Schnitten nicht springt.

## Einzelne Fotos und Farbvorschau

Apples eigener Befehl verarbeitet auch Fotos und erzeugt eine Farbvorschau (rot = nah, blau = fern):

```bash
conda activate depth-pro-2
```

```bash
depth-pro-2 predict -m depthpro2-s --save-png16 -i foto.jpg -o out/
```

`-m depthpro2-s` immer angeben, sonst wird das 3,5 GB große Modell H+ geladen. Mit `--save-png16` entsteht zusätzlich ein Graustufenbild mit 16 bit. Alles Weitere steht in der englischen [README.md](README.md).

## Wenn etwas nicht klappt

| Meldung oder Problem | Lösung |
|---|---|
| „Tiefenvideos mit anderen Einstellungen vorhanden“ | Neben den Originalen liegen schon Tiefenvideos mit anderen Parametern oder fremde Dateien mit diesem Namen. Verschieben oder mit `--overwrite` ersetzen. |
| „ist schon ein Tiefenvideo“ | Als Quelle wurde ein Tiefenvideo gewählt statt des Originals. |
| „Speicher reicht nicht“ | `--window` und `--overlap` verkleinern, z. B. auf 4 und 1, sonst `--size` verkleinern. |
| „Clips fehlgeschlagen“ | Die genannten Dateien sind beschädigt oder nicht lesbar. Die übrigen sind fertig. Clips neu schneiden und denselben Aufruf wiederholen. |
| „Keine passenden Videos“ | Pfad prüfen. Mit `--shots` muss die Nummer am Ende des Dateinamens stehen. |
| „conda-Umgebung nicht gefunden“ | [Installation](#installation) ausführen. |
| „Segmentation fault“ unter Windows/WSL | Umgebung mit `conda activate depth-pro-2` aktivieren. Hilft das nicht: [Windows mit WSL](#windows-mit-wsl). |
| Untertitel sind im Tiefenvideo sichtbar | Das Modell erkennt eingebrannten Text als Objekt. Quelle ohne eingebrannte Untertitel verwenden. |
| Helligkeit springt zwischen Shots | `--near_m` verwenden. |
| Shot ist sehr dunkel | Bei `--near_m` einen größeren Wert wählen oder die Option weglassen. |

HDR-Videos (PQ und HLG) werden automatisch umgewandelt. Geprüft ist das mit künstlich erzeugten Testclips, noch nicht mit einem echten HDR-Film.

## Lizenz

Apples Modellgewichte sind nur für nicht-kommerzielle wissenschaftliche Forschung freigegeben. Maßgeblich ist der Text in [LICENSE_MODEL](LICENSE_MODEL).
