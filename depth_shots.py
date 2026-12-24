"""Erzeugt aus Shot-Clips (oder einem einzelnen Video) Graustufen-Tiefenvideos mit Depth Pro 2.

Weiß = nah, Schwarz = unendlich fern. Das Tiefenvideo liegt als <Name>_depth neben seinem Clip.
Parameter sind in run_depth.sh beschrieben.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from fractions import Fraction
from pathlib import Path

import numpy as np
import torch
from tqdm import tqdm

from depth_pro_2 import create_model_and_transforms

VIDEO_EXTENSIONS = {".mov", ".mp4", ".m4v", ".avi", ".mkv", ".webm", ".mpg", ".mpeg", ".mts"}
EXTENSIONS = {"hevc": ".mp4", "prores": ".mov", "ffv1": ".mkv"}
DEPTH_SUFFIX = "_depth"
TEMP_PREFIX = ".depth_tmp_"

#: Jeder wievielte Pixel (je Achse) in die Ermittlung des Weißpunkts eingeht.
SAMPLE_STRIDE = 16
#: Anteil der Pixel eines Shots, der unter dem Weißpunkt liegt; der Rest wird reinweiß.
WHITE_PERCENTILE = 99.9


def parse_args():
    parser = argparse.ArgumentParser(
        description="Erzeugt aus Shot-Clips Graustufen-Tiefenvideos (weiß = nah, schwarz = fern)."
    )
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Ordner mit Shot-Clips, z. B. Film_shots, oder ein einzelnes Video.",
    )
    parser.add_argument(
        "--model", choices=["s", "b", "l", "h"], default="s", help="Modellgröße (Standard: s)."
    )
    parser.add_argument(
        "--size",
        type=int,
        default=720,
        help="Kürzere Bildseite in Pixeln für die Berechnung; kleinere Videos "
        "werden nicht vergrößert, 0 = Originalgröße (Standard: 720).",
    )
    parser.add_argument(
        "--source_size",
        action="store_true",
        help="Tiefenvideo auf die Auflösung der Quelle hochskalieren.",
    )
    parser.add_argument(
        "--window", type=int, default=8, help="Gemeinsam verarbeitete Frames (Standard: 8)."
    )
    parser.add_argument(
        "--overlap",
        type=int,
        default=2,
        help="Überlappende Frames zwischen den Fenstern (Standard: 2).",
    )
    parser.add_argument(
        "--near_m",
        type=float,
        default=None,
        help="Entfernung in Metern, die weiß wird, gleich für alle Shots. "
        "Standard: für jeden Shot automatisch.",
    )
    parser.add_argument(
        "--codec",
        choices=list(EXTENSIONS),
        default="hevc",
        help="hevc: 10 bit (Standard), prores: 422 HQ, ffv1: 16 bit verlustfrei.",
    )
    parser.add_argument(
        "--shots", default=None, help="Nur Shots A-B (oder nur A), nach der Nummer im Dateinamen."
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Alles neu berechnen statt fertige Tiefenvideos zu überspringen.",
    )
    args = parser.parse_args()

    if not 0 <= args.overlap < args.window:
        parser.error("--overlap muss mindestens 0 und kleiner als --window sein.")
    if args.size < 0:
        parser.error("--size darf nicht negativ sein.")
    if args.near_m is not None and args.near_m <= 0:
        parser.error("--near_m muss größer als 0 sein.")
    if args.shots is not None and not re.fullmatch(r"\d+(-\d+)?", args.shots):
        parser.error("--shots erwartet A-B oder A, z. B. 10-20.")
    return args


def collect_clips(source, shots):
    """Die zu verarbeitenden Videos, bei einem Ordner nach Namen sortiert und ohne Tiefenvideos."""
    if source.is_file():
        return [source]
    clips = sorted(
        p
        for p in source.iterdir()
        if p.suffix.lower() in VIDEO_EXTENSIONS
        and not p.name.startswith(".")
        and not p.stem.endswith(DEPTH_SUFFIX)
    )
    if shots is not None:
        first, _, last = shots.partition("-")
        first, last = int(first), int(last or first)
        numbers = {p: re.search(r"(\d+)$", p.stem) for p in clips}
        clips = [p for p in clips if numbers[p] and first <= int(numbers[p][1]) <= last]
    return clips


def probe(path):
    """Anzeigegröße (nach Drehung), Bildrate, Framezahl laut Container und HDR-Kennzeichnung."""
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", path],
        capture_output=True,
        text=True,
    )
    streams = json.loads(result.stdout or "{}").get("streams")
    if not streams:
        raise RuntimeError(f"Kein lesbares Video: {path} {result.stderr.strip()}")
    info = streams[0]
    width, height = info["width"], info["height"]
    rotation = next(
        (int(d["rotation"]) for d in info.get("side_data_list", []) if "rotation" in d), 0
    )
    if rotation % 180:
        width, height = height, width
    fps = info.get("avg_frame_rate", "0/0")
    if fps.startswith("0/") or fps.endswith("/0"):
        fps = info["r_frame_rate"]
    return {
        "width": width,
        "height": height,
        "fps": Fraction(fps),
        "frames": int(info.get("nb_frames", 0)),
        "transfer": info.get("color_transfer", ""),
    }


def model_size(width, height, short_side):
    """Rechengröße: kürzere Seite höchstens short_side, beide Seiten gerade."""
    factor = min(1.0, short_side / min(width, height)) if short_side else 1.0
    return tuple(max(2, round(side * factor / 2) * 2) for side in (width, height))


def hdr_to_sdr(image, transfer):
    """Wandelt BT.2020-HDR (PQ oder HLG, uint16-RGB) in sRGB uint8, wie das Modell es kennt."""
    x = torch.from_numpy(image.astype(np.float32) / 65535)
    if transfer == "smpte2084":  # PQ -> Leuchtdichte, 1.0 = Referenzweiß (203 cd/m²)
        p = x.clamp(min=0) ** (1 / 78.84375)
        x = ((p - 0.8359375).clamp(min=0) / (18.8515625 - 18.6875 * p)) ** (1 / 0.1593017578125)
        x = x * (10000 / 203)
    else:  # HLG -> Szenenlicht -> Anzeige mit 1000 cd/m² (OOTF, Gamma 1,2)
        x = torch.where(
            x <= 0.5, x**2 / 3, (torch.exp((x - 0.55991073) / 0.17883277) + 0.28466892) / 12
        )
        luma = x @ torch.tensor([0.2627, 0.6780, 0.0593])
        x = x * luma.clamp(min=1e-6).unsqueeze(-1) ** 0.2 * (1000 / 203)
    # Helligkeit über das Maximum der Kanäle stauchen, damit die Farbtöne erhalten bleiben
    peak = x.amax(dim=-1, keepdim=True).clamp(min=1e-6)
    white = 1000 / 203
    x = x * ((1 + peak / white**2) / (1 + peak))
    to_bt709 = torch.tensor(
        [[1.6605, -0.5876, -0.0728], [-0.1246, 1.1329, -0.0083], [-0.0182, -0.1006, 1.1187]]
    )
    x = (x @ to_bt709.T).clamp(0, 1)
    x = torch.where(x <= 0.0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - 0.055)
    return (x * 255).round().to(torch.uint8).numpy()


def read_frames(path, info, size):
    """Liefert die Frames als RGB uint8 (H, W, 3) in Rechengröße, HDR nach SDR gewandelt."""
    width, height = size
    hdr = info["transfer"] in ("smpte2084", "arib-std-b67")
    dtype = np.dtype("<u2" if hdr else "u1")
    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-vf",
        f"scale={width}:{height}:flags=bicubic",
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb48le" if hdr else "rgb24",
        "pipe:1",
    ]
    process = subprocess.Popen(command, stdout=subprocess.PIPE)
    num_bytes = width * height * 3 * dtype.itemsize
    finished = False
    try:
        while len(data := process.stdout.read(num_bytes)) == num_bytes:
            image = np.frombuffer(data, dtype).reshape(height, width, 3)
            yield hdr_to_sdr(image, info["transfer"]) if hdr else image.copy()
        finished = True
    finally:
        if not finished:
            process.kill()
        process.stdout.close()
        code = process.wait()
    if code:
        raise RuntimeError(f"ffmpeg konnte {path} nicht vollständig dekodieren.")


def pack_frame(gray, codec):
    """Bytes eines Frames (0 bis 1) im Format, das encoder_command erwartet.

    Die Helligkeit wird hier selbst auf 10 bit im begrenzten Bereich (64-940) gerechnet: ffmpeg
    liegt bei der Umwandlung aus gray16 bis zu 3 Stufen daneben.
    """
    if codec == "ffv1":
        return (gray * 65535).round().astype("<u2").tobytes()
    luma = (64 + gray * 876).round().astype("<u2").tobytes()
    # Zwei Farbebenen mit neutralem Grau: 4:2:0 hat dafür halb so viele Werte wie 4:2:2
    chroma = np.full(gray.size // 2 if codec == "hevc" else gray.size, 512, "<u2").tobytes()
    return luma + chroma


def encoder_command(path, codec, size, target, fps, details):
    """ffmpeg-Aufruf, der die Frames aus pack_frame von stdin kodiert.

    ``details`` landet als Kommentar in der Datei, siehe read_details.
    """
    pix_fmt = {"ffv1": "gray16le", "hevc": "yuv420p10le", "prores": "yuv422p10le"}[codec]
    command = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", pix_fmt]
    if codec != "ffv1":
        command += ["-color_range", "tv", "-colorspace", "bt709"]
    command += ["-s", f"{size[0]}x{size[1]}", "-r", str(fps), "-i", "pipe:0"]
    filters = [f"scale={target[0]}:{target[1]}:flags=bicubic"] if target != size else []
    if codec == "ffv1":
        options = ["-c:v", "ffv1", "-level", "3", "-pix_fmt", pix_fmt]
    else:
        options = [
            "-color_range",
            "tv",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-pix_fmt",
            pix_fmt,
        ]
        if codec == "hevc":
            options += [
                "-c:v",
                "libx265",
                "-preset",
                "fast",
                "-crf",
                "10",
                "-tag:v",
                "hvc1",
                "-x265-params",
                "log-level=error",
            ]
        else:
            options += ["-c:v", "prores_ks", "-profile:v", "hq", "-vendor", "apl0"]
    if filters:
        command += ["-vf", ",".join(filters)]
    comment = json.dumps(details, ensure_ascii=False)
    return command + options + ["-metadata", f"comment={comment}", str(path)]


def process_clip(net, transform, clip, target, args, progress):
    """Berechnet das Tiefenvideo ``target`` zu ``clip``."""
    info = probe(clip)
    size = model_size(info["width"], info["height"], args.size)
    # 4:2:0 und 4:2:2 brauchen gerade Seiten
    output_size = (
        tuple(side // 2 * 2 for side in (info["width"], info["height"]))
        if args.source_size
        else size
    )
    raw_path = target.parent / f"{TEMP_PREFIX}{target.stem}.raw"
    video_path = target.parent / f"{TEMP_PREFIX}{target.name}"
    try:
        # 1. Durchgang: Kehrwert der Tiefe (1/m) zwischenspeichern. Der Weißpunkt steht erst
        # fest, wenn der ganze Shot berechnet ist.
        samples, count, focal_px = [], 0, None
        decoded = 0

        def frames():
            nonlocal decoded
            for image in read_frames(clip, info, size):
                decoded += 1
                yield transform(image)

        with open(raw_path, "wb") as raw:
            for prediction in net.infer_video(frames(), args.window, args.overlap):
                focal_px = float(prediction["focallength_px"])
                inverse = prediction["inverse_depth"].float().cpu().numpy() * (size[0] / focal_px)
                inverse.astype("<f4").tofile(raw)
                samples.append(inverse[::SAMPLE_STRIDE, ::SAMPLE_STRIDE].ravel())
                count += 1
                progress.update()
        if not count:
            raise RuntimeError(f"Keine Frames in {clip}.")
        if count != decoded:
            raise RuntimeError(f"{clip}: {decoded} Frames gelesen, aber {count} berechnet.")

        if args.near_m is not None:
            white = 1 / args.near_m
        else:
            white = float(np.percentile(np.concatenate(samples), WHITE_PERCENTILE))
            if white <= 0:  # alles unendlich fern, z. B. reiner Himmel
                white = 1.0

        # 2. Durchgang: auf 16 Bit skalieren und kodieren
        details = {
            "weiss_m": round(1 / white, 4),
            "brennweite_px": round(focal_px * output_size[0] / size[0], 1),
            **origin(clip, args),
        }
        command = encoder_command(video_path, args.codec, size, output_size, info["fps"], details)
        encoder = subprocess.Popen(command, stdin=subprocess.PIPE)
        try:
            with open(raw_path, "rb") as raw:
                for _ in range(count):
                    inverse = np.fromfile(raw, "<f4", size[0] * size[1])
                    encoder.stdin.write(pack_frame(np.clip(inverse / white, 0, 1), args.codec))
        except BrokenPipeError:
            pass  # der Rückgabewert unten meldet den Fehler
        finally:
            try:
                encoder.stdin.close()
            except BrokenPipeError:
                pass
            code = encoder.wait()
        if code:
            raise RuntimeError(f"ffmpeg konnte {target.name} nicht kodieren.")
        os.replace(video_path, target)
    finally:
        raw_path.unlink(missing_ok=True)
        video_path.unlink(missing_ok=True)


def origin(clip, args):
    """Quelle und Einstellungen eines Tiefenvideos, soweit sie sein Bild bestimmen."""
    keys = ("model", "size", "source_size", "window", "overlap", "near_m", "codec")
    return {"quelle": clip.name, "einstellungen": {key: getattr(args, key) for key in keys}}


def read_details(path):
    """Die beim Kodieren im Kommentar abgelegten Angaben, ``None`` bei fremden Videos."""
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json", path],
        capture_output=True,
        text=True,
    )
    try:
        tags = json.loads(result.stdout).get("format", {}).get("tags", {})
        # Matroska schreibt den Namen groß
        details = json.loads(next(v for k, v in tags.items() if k.lower() == "comment"))
    except (ValueError, StopIteration):
        return None
    return details if isinstance(details, dict) and "einstellungen" in details else None


def format_duration(seconds):
    """Dauer zum Lesen, z. B. ``8,4 s``, ``1:05 min`` oder ``2:03:07 h``."""
    if seconds < 59.95:
        return f"{seconds:.1f} s".replace(".", ",")
    minutes, seconds = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d} h" if hours else f"{minutes}:{seconds:02d} min"


def main():
    args = parse_args()
    if not args.input.exists():
        sys.exit(f"Fehler: Nicht gefunden: {args.input}")
    source = args.input.resolve()
    clips = collect_clips(source, args.shots)
    if not clips:
        sys.exit(f"Fehler: Keine passenden Videos in {source}.")
    if len({clip.stem for clip in clips}) < len(clips):
        sys.exit("Fehler: Mehrere Videos heißen bis auf die Endung gleich.")

    if source.is_file() and read_details(source):
        sys.exit(f"Fehler: {source} ist schon ein Tiefenvideo.")

    open_jobs, foreign = [], []
    for clip in clips:
        target = clip.with_name(clip.stem + DEPTH_SUFFIX + EXTENSIONS[args.codec])
        if args.overwrite or not target.exists():
            open_jobs.append((clip, target))
            continue
        details, expected = read_details(target), origin(clip, args)
        if details is None:  # nicht von hier, also nie ungefragt ersetzen
            foreign.append(target.name)
        elif target.stat().st_mtime < clip.stat().st_mtime:  # Clip wurde neu geschnitten
            open_jobs.append((clip, target))
        elif any(details.get(key) != expected[key] for key in expected):
            foreign.append(target.name)
    if foreign:
        sys.exit(
            f"Fehler: {len(foreign)} Tiefenvideos mit anderen Einstellungen vorhanden, "
            f"z. B. {foreign[0]}. Mit --overwrite ersetzen oder vorher verschieben."
        )
    if len(open_jobs) < len(clips):
        print(f"{len(clips) - len(open_jobs)} von {len(clips)} Tiefenvideos sind schon fertig.")
    if not open_jobs:
        return

    start = time.monotonic()
    total = 0
    for clip, _ in open_jobs:
        try:
            total += probe(clip)["frames"]
        except RuntimeError:
            pass  # wird unten beim Verarbeiten gemeldet
    net, transform = create_model_and_transforms(f"depthpro2-{args.model}")

    failed = []
    with tqdm(total=total or None, unit=" Frames", desc="Tiefe", smoothing=0.05) as progress:
        for number, (clip, target) in enumerate(open_jobs, 1):
            progress.set_description(f"Tiefe {clip.stem} ({number}/{len(open_jobs)})")
            clip_start, frames_before = time.monotonic(), progress.n
            try:
                process_clip(net, transform, clip, target, args, progress)
            except RuntimeError as error:
                if "out of memory" in str(error).lower():
                    progress.close()
                    sys.exit(
                        "Fehler: Speicher reicht nicht. --window, --size oder --model "
                        f"verkleinern.\n{error}"
                    )
                progress.write(f"Fehler: {error}", file=sys.stderr)
                failed.append(clip.name)
                continue
            seconds = time.monotonic() - clip_start
            frames = progress.n - frames_before
            rate = f"{frames / seconds:.1f}".replace(".", ",")
            progress.write(
                f"{clip.name}: {frames} Frames in {format_duration(seconds)} ({rate} Frames/s)"
            )

    print(f"{len(open_jobs) - len(failed)} Tiefenvideos gespeichert in {clips[0].parent}")
    print(f"Gesamtzeit: {format_duration(time.monotonic() - start)}")
    if failed:
        sys.exit(f"Fehler: {len(failed)} Clips fehlgeschlagen: {', '.join(failed[:5])}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nAbgebrochen. Ein erneuter Aufruf macht beim nächsten offenen Shot weiter.")
