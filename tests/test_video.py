import subprocess

import pytest
from PIL import Image

from recept.media import UploadError, ffmpeg, video_info
from recept.video import build_reel, extract_frame


def make_clip(path, seconds, audio=False):
    command = [ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c=blue:s=1920x1080:r=25:d={seconds}"]
    if audio:
        command += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    subprocess.run([*command, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-shortest", str(path)], check=True)
    return path


@pytest.fixture(scope="module")
def assets(tmp_path_factory):
    folder = tmp_path_factory.mktemp("video")
    overlay = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    overlay.paste((230, 20, 20, 255), (340, 760, 740, 1160))
    overlay.save(folder / "overlay.png")
    Image.new("RGB", (1080, 1350), (20, 200, 40)).save(folder / "end.png")
    return {
        "clip": make_clip(folder / "clip.mp4", 6, audio=True),
        "short": make_clip(folder / "short.mp4", 3),
        "overlay": folder / "overlay.png",
        "end": folder / "end.png",
        "folder": folder,
    }


def build(assets, clip="clip", times=((0.5, 2.0),), end_seconds=2.5, name="reel.mp4"):
    overlays = [(assets["overlay"], start, end) for start, end in times]
    return build_reel(assets[clip], overlays, assets["end"], end_seconds, assets["folder"] / name)


def pixel(assets, video, seconds):
    frame = extract_frame(video, seconds, assets["folder"] / f"frame-{seconds}.png")
    return Image.open(frame).convert("RGB").getpixel((540, 960))


@pytest.fixture(scope="module")
def reel(assets):
    return build(assets, times=((0.5, 2.0), (2.5, 4.0)))


def test_output_format(reel):
    assert (reel.width, reel.height, reel.fps, reel.codec, reel.pix_fmt, reel.has_audio) == (
        1080, 1920, 30, "h264", "yuv420p", False)
    assert reel.seconds == pytest.approx(6.5, abs=0.15)


def test_overlay_is_visible_only_in_its_time(assets, reel):
    shown, hidden, end = pixel(assets, reel.path, 1.0), pixel(assets, reel.path, 2.2), pixel(assets, reel.path, 5.5)
    assert shown[0] > 180 and shown[2] < 80
    assert hidden[2] > 180 and hidden[0] < 80
    assert end[1] > 150 and end[0] < 80 and end[2] < 80


def test_short_clip_holds_last_frame(assets):
    info = build(assets, clip="short", times=((0.5, 8.0),), name="short-out.mp4")
    assert info.seconds == pytest.approx(10.5, abs=0.15)
    assert pixel(assets, info.path, 7.0)[0] > 180


def test_long_clip_is_cut_to_the_text(assets):
    assert build(assets, times=((0.0, 3.0),), name="cut.mp4").seconds == pytest.approx(5.5, abs=0.15)


def test_over_15_seconds_is_refused(assets):
    with pytest.raises(UploadError, match="15"):
        build(assets, times=((0.5, 14.0),), name="long.mp4")


@pytest.mark.parametrize("times", [(), ((0, 1),) * 5, ((2.0, 1.0),), ((-1.0, 1.0),)])
def test_bad_overlay_timing_is_refused(assets, times):
    with pytest.raises(UploadError):
        build(assets, times=times, name="bad.mp4")


def test_frame_can_be_saved_as_cover(assets, reel):
    cover = extract_frame(reel.path, 1.0, assets["folder"] / "cover.png")
    assert Image.open(cover).size == (1080, 1920)


def test_result_is_readable_by_probe(reel):
    assert video_info(reel.path).seconds == reel.seconds


def test_reel_has_no_tags_from_the_clip(assets):
    tagged = assets["folder"] / "tagged.mp4"
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-i", str(assets["short"]), "-c", "copy",
                    "-metadata", "title=Tajna", "-metadata", "comment=45.8150 15.9819", str(tagged)], check=True)
    assets["tagged"] = tagged
    reel = build(assets, clip="tagged", name="tagged-reel.mp4")
    text = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(reel.path)], capture_output=True, text=True).stderr
    assert "Tajna" not in text and "45.8150" not in text

