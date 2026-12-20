#!/usr/bin/env bash
# Wrapper für depth_shots.py: aktiviert die conda-Umgebung depth-pro-2 und erzeugt aus
# Shot-Clips Graustufen-Tiefenvideos (weiß = nah, schwarz = unendlich fern).
#
#   ./run_depth.sh --input /Videos/Film_shots                  # -> /Videos/Film_depth/
#   ./run_depth.sh --input /Videos/Film_shots --shots 0-5      # zum Ausprobieren
#   ./run_depth.sh --input /Videos/Film_shots --codec prores --source_size
#   ./run_depth.sh --help
#
# Die Clips erzeugt OmniShotCut (run_inference.sh, split_shots.sh). Ein einzelnes Video geht
# auch, es sollte aber keine Schnitte enthalten: Depth Pro 2 erkennt sie nicht.
#
# Parameter (werden an depth_shots.py durchgereicht):
#   --input PFAD        Ordner mit Clips oder ein einzelnes Video.
#   --output_dir PFAD   Zielordner (Standard: Film_shots -> Film_depth, sonst <Name>_depth,
#                       jeweils neben der Quelle). Darin: shot_0000_depth.mp4, ... und
#                       depth.csv mit Weißpunkt und Brennweite jedes Shots.
#   --model s|b|l|h     Modellgröße (Standard: s). Für 16 GB RAM sind s und eventuell b
#                       geeignet. Wird beim ersten Mal nach checkpoints/ im Projekt geladen
#                       (97 MB, 386 MB, 1,3 GB, 3,5 GB).
#   --size N            Kürzere Bildseite für die Berechnung (Standard: 720, 0 = Original).
#                       Größer = schärfere Kanten, aber deutlich langsamer.
#   --source_size       Tiefenvideo auf die Auflösung der Quelle hochskalieren.
#   --window N          Gemeinsam verarbeitete Frames (Standard: 8). Mehr = ruhiger, braucht
#                       aber mehr Speicher und Zeit. Apples Standard ist 16.
#   --overlap N         Überlappung der Fenster (Standard: 2). Apples Standard ist 4.
#   --near_m METER      Diese Entfernung wird in allen Shots weiß, Näheres auch. Damit sind
#                       die Grauwerte zwischen den Shots vergleichbar. Standard: jeder Shot
#                       nutzt automatisch den vollen Graubereich.
#   --codec C           hevc:   H.265 10 bit, .mp4 (Standard)
#                       prores: ProRes 422 HQ 10 bit, .mov
#                       ffv1:   16 bit verlustfrei, .mkv
#   --shots A-B         Nur Shots A bis B (oder nur A), nach der Nummer im Dateinamen.
#   --overwrite         Alles neu berechnen. Ohne diese Option werden fertige Tiefenvideos
#                       übersprungen, ein abgebrochener Lauf wird also fortgesetzt.
#
# Grauwert in Meter umrechnen: Tiefe = weiss_m / g, mit g = Grauwert von 0 (schwarz) bis
# 1 (weiß) und weiss_m aus depth.csv. Das Grau ist also der Kehrwert der Tiefe.
#
# HDR-Clips (PQ, HLG) werden für das Modell nach SDR gewandelt.
#
# Umgebungsvariablen:
#   DEPTHPRO2_ENV       Name der conda-Umgebung (Standard: depth-pro-2)
#
# Lizenz: Die Modellgewichte sind nur für nicht-kommerzielle Forschung freigegeben
# (siehe LICENSE_MODEL).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_NAME="${DEPTHPRO2_ENV:-depth-pro-2}"

# conda finden (auch in nicht-interaktiven Shells, in denen `conda init` nicht gelaufen ist)
CONDA_BASE=""
if [[ -n "${CONDA_EXE:-}" ]]; then
    CONDA_BASE="$(dirname "$(dirname "$CONDA_EXE")")"
elif command -v conda >/dev/null 2>&1; then
    CONDA_BASE="$(conda info --base)"
else
    for candidate in /opt/anaconda3 /opt/miniconda3 "$HOME/anaconda3" "$HOME/miniconda3" "$HOME/miniforge3" /opt/homebrew/Caskroom/miniforge/base; do
        if [[ -f "$candidate/etc/profile.d/conda.sh" ]]; then
            CONDA_BASE="$candidate"
            break
        fi
    done
fi

if [[ -z "$CONDA_BASE" || ! -f "$CONDA_BASE/etc/profile.d/conda.sh" ]]; then
    echo "Fehler: conda nicht gefunden. Anaconda/Miniconda installieren oder CONDA_EXE setzen." >&2
    exit 1
fi

# shellcheck disable=SC1091
source "$CONDA_BASE/etc/profile.d/conda.sh"
if ! conda activate "$ENV_NAME" 2>/dev/null; then
    echo "Fehler: conda-Umgebung '$ENV_NAME' nicht gefunden." >&2
    exit 1
fi

exec python "$SCRIPT_DIR/depth_shots.py" "$@"
