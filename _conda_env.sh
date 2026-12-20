# Gemeinsame Hilfsfunktion der Wrapper-Scripts: aktiviert die conda-Umgebung depth-pro-2
# (oder $DEPTHPRO2_ENV). Wird per `source` eingebunden, nicht direkt ausgeführt.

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
