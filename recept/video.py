"""Builds a reel: one clip, up to four timed text overlays, then a closing product frame.

At most 15 seconds, 1080x1920, 30 fps, H.264, yuv420p and no audio. A clip shorter than its text
holds its last frame; a longer one is cut where the text ends.
"""

import subprocess
from pathlib import Path

from recept.media import UploadError, VideoInfo, ffmpeg, video_info

MAX_SECONDS = 15.0
MAX_OVERLAYS = 4
SIZE = (1080, 1920)
FPS = 30


def _check(overlays: list[tuple[Path, float, float]], end_seconds: float) -> float:
    if not 1 <= len(overlays) <= MAX_OVERLAYS:
        raise UploadError(f"Reel treba imati od 1 do {MAX_OVERLAYS} teksta.")
    for _, start, end in overlays:
        if start < 0 or end <= start:
            raise UploadError(f"Tekst od {start} do {end} s nema ispravno vrijeme.")
    if not 1 <= end_seconds <= 5:
        raise UploadError("Završni kadar treba trajati od 1 do 5 sekundi.")
    main = max(end for _, _, end in overlays)
    if main + end_seconds > MAX_SECONDS:
        raise UploadError(f"Reel bi trajao {main + end_seconds:.1f} s, a najviše može 15 s. Skrati tekstove.")
    return main


def build_reel(clip: Path, overlays: list[tuple[Path, float, float]], end_frame: Path, end_seconds: float,
               out: Path) -> VideoInfo:
    main = _check(overlays, end_seconds)
    width, height = SIZE
    inputs = ["-i", str(clip)]
    for path, _, _ in overlays:
        inputs += ["-i", str(path)]
    inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{end_seconds}", "-i", str(end_frame)]
    chain = [
        f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1,"
        f"fps={FPS},tpad=stop_mode=clone:stop_duration={main},trim=duration={main},setpts=PTS-STARTPTS[v0]"
    ]
    for index, (_, start, end) in enumerate(overlays, start=1):
        chain.append(f"[v{index - 1}][{index}:v]overlay=0:0:enable='between(t,{start},{end})'[v{index}]")
    last, end_input = len(overlays), len(overlays) + 1
    chain.append(f"[v{last}]format=yuv420p[main]")
    chain.append(
        f"[{end_input}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={FPS},format=yuv420p[end]"
    )
    chain.append("[main][end]concat=n=2:v=1:a=0[out]")
    out.parent.mkdir(parents=True, exist_ok=True)
    command = [
        ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", *inputs,
        "-filter_complex", ";".join(chain), "-map", "[out]", "-an", "-map_metadata", "-1", "-map_chapters", "-1",
        "-fflags", "+bitexact",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
        "-movflags", "+faststart", str(out),
    ]
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode != 0:
        raise UploadError(f"Izrada videa nije uspjela: {done.stderr.strip()[-400:]}")
    return video_info(out)


def extract_frame(video: Path, seconds: float, out: Path) -> Path:
    """One frame as PNG, for the reel's cover."""
    out.parent.mkdir(parents=True, exist_ok=True)
    command = [ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{seconds}", "-i", str(video),
               "-frames:v", "1", str(out)]
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode != 0 or not out.exists():
        raise UploadError(f"Kadar iz videa nije spremljen: {done.stderr.strip()[-300:]}")
    return out
