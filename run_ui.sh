#!/usr/bin/env bash
# Startet die Oberfläche für run_depth.sh in der conda-Umgebung depth-pro-2.
#
#   ./run_ui.sh                                        # mit den zuletzt benutzten Einstellungen
#   ./run_ui.sh /Videos/Film_shots                     # Quelle gleich vorauswählen
#   ./run_ui.sh /Videos/Film1_shots /Videos/Film2_shots   # mehrere Quellen: Batchliste
#
# Die Einstellungen werden beim Start eines Auftrags in ~/.depthpro2_ui.json gespeichert.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/_conda_env.sh"

exec python "$SCRIPT_DIR/depth_ui.py" "$@"
