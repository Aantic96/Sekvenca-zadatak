import io
import subprocess

import pytest
from PIL import Image

from helpers import CROATIAN, HEIC, BASIC, font_bytes, icc_profile, image_bytes
from recept.media import (MAX_IMAGE_BYTES, UploadError, add_font, add_image, add_video, candidate_colors,
                          edge_color, ffmpeg, font_missing, prepare_for_claude, trimmed, video_info)


def test_image_is_saved_and_listed(project):
    item = add_image(project, "instagram", "Objava 1.PNG", image_bytes(fmt="PNG"), source_url="https://x/p/1")
    assert item.id == "M01" and item.file == "inputs/instagram/objava-1.png"
    assert (project.root / item.file).is_file() and project.media() == [item]
    assert add_image(project, "instagram", "Objava 1.PNG", image_bytes(fmt="PNG")).id == "M02"


def test_exif_rotation_is_applied(project):
    item = add_image(project, "media", "dog.jpg", image_bytes(400, 300, orientation=6))
    assert (item.width, item.height) == (300, 400)
    assert Image.open(project.root / item.file).size == (300, 400)


def test_location_data_is_removed(project):
    item = add_image(project, "media", "dog.jpg", image_bytes(gps=True))
    assert 0x8825 not in Image.open(project.root / item.file).getexif()


def test_heic_is_refused_with_advice(project):
    with pytest.raises(UploadError, match="JPG ili PNG"):
        add_image(project, "media", "a.heic", HEIC)
    with pytest.raises(UploadError, match="JPG ili PNG"):
        add_image(project, "media", "renamed.jpg", HEIC)


def test_renamed_text_file_is_refused(project):
    with pytest.raises(UploadError):
        add_image(project, "logo", "logo.png", b"hello")
    assert project.media() == []


def test_too_large_image_is_refused(project):
    with pytest.raises(UploadError, match="15 MB"):
        add_image(project, "media", "big.jpg", b"\xff" * (MAX_IMAGE_BYTES + 1))


def test_font_without_croatian_letters_is_refused(project):
    with pytest.raises(UploadError, match="č"):
        add_font(project, "x.ttf", font_bytes(BASIC))


def test_font_with_croatian_letters_is_kept(project):
    item = add_font(project, "Brand.ttf", font_bytes())
    assert item.kind == "font" and item.file == "inputs/fonts/brand.ttf"
    assert font_missing(project.root / item.file, "Čiji ćeš kum biti? 30,00 €") == []
    assert font_missing(project.root / item.file, "🐶") == ["🐶"]


def test_broken_font_is_refused(project):
    with pytest.raises(UploadError):
        add_font(project, "x.ttf", b"not a font")


def test_prepared_image_is_at_most_1200(tmp_path):
    big = tmp_path / "big.png"
    big.write_bytes(image_bytes(3000, 1500, fmt="PNG"))
    assert Image.open(prepare_for_claude(big, cache_dir=tmp_path / "cache")).size == (1200, 600)


def test_small_image_is_sent_as_it_is(tmp_path):
    small = tmp_path / "small.jpg"
    small.write_bytes(image_bytes(800, 600))
    assert prepare_for_claude(small) == small


def test_edge_color_is_the_border(tmp_path):
    image = Image.new("RGB", (100, 100), (250, 210, 90))
    image.paste((20, 20, 20), (20, 20, 80, 80))
    path = tmp_path / "flat.png"
    image.save(path)
    assert edge_color(path) == "#FAD25A"


def test_candidate_colors_are_hex_and_include_the_main_color(tmp_path):
    path = tmp_path / "a.png"
    path.write_bytes(image_bytes(100, 100, color=(233, 30, 99), fmt="PNG"))
    colors = candidate_colors([path], n=4)
    assert all(len(c) == 7 and c.startswith("#") for c in colors) and "#E91E63" in colors


def test_plain_margin_is_trimmed_but_the_object_is_kept(tmp_path):
    image = Image.new("RGB", (1000, 1000), (239, 239, 241))
    image.paste((120, 40, 160), (400, 300, 600, 700))
    path = tmp_path / "pack.png"
    image.save(path)
    result = Image.open(trimmed(path, cache_dir=tmp_path / "c"))
    assert result.size[0] < 400 and result.size[1] < 600
    assert result.size[0] >= 200 and result.size[1] >= 400


def test_photo_without_margin_is_not_trimmed(tmp_path):
    path = tmp_path / "dog.jpg"
    path.write_bytes(image_bytes(800, 600))
    assert trimmed(path, cache_dir=tmp_path / "c") == path



def test_phone_jpeg_with_second_image_is_accepted(project):
    first, second = Image.new("RGB", (300, 200), (200, 30, 60)), Image.new("RGB", (150, 100), (0, 0, 0))
    buffer = io.BytesIO()
    first.save(buffer, "MPO", save_all=True, append_images=[second])
    assert Image.open(io.BytesIO(buffer.getvalue())).format == "MPO"
    item = add_image(project, "media", "IMG_0001.JPG", buffer.getvalue())
    assert (item.width, item.height) == (300, 200) and item.file.endswith(".jpg")


def _with_profile(fmt, mode="RGB", color=(255, 0, 0), profile=None):
    buffer = io.BytesIO()
    Image.new(mode, (40, 30), color).save(buffer, fmt, icc_profile=profile if profile is not None else icc_profile())
    return buffer.getvalue()


def test_phone_colours_are_converted_to_srgb(project):
    """Phone photos are often Display P3. Stored as sRGB, the browser, the palette and the edge colour agree."""
    item = add_image(project, "media", "pas.jpg", _with_profile("JPEG"))
    with Image.open(project.root / item.file) as stored:
        red, green, _ = stored.convert("RGB").getpixel((20, 15))
        assert green > 200 and red < 60 and not stored.info.get("icc_profile")


def test_transparent_png_keeps_alpha_when_converted(project):
    item = add_image(project, "logo", "logo.png", _with_profile("PNG", "RGBA", (255, 0, 0, 128)))
    with Image.open(project.root / item.file) as stored:
        red, green, _, alpha = stored.convert("RGBA").getpixel((20, 15))
        assert green > 200 and red < 60 and alpha == 128


def test_unreadable_colour_profile_is_kept_not_fatal(project):
    item = add_image(project, "media", "pas.jpg", _with_profile("JPEG", profile=b"not a profile"))
    with Image.open(project.root / item.file) as stored:
        assert stored.info.get("icc_profile") == b"not a profile"


def test_uploaded_video_loses_tags_but_keeps_rotation(project, tmp_path):
    plain, tagged = tmp_path / "plain.mp4", tmp_path / "tagged.mov"
    run = lambda *args: subprocess.run([ffmpeg(), "-y", "-loglevel", "error", *args], check=True)  # noqa: E731
    run("-f", "lavfi", "-i", "color=c=blue:s=320x180:r=25:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(plain))
    run("-display_rotation:v:0", "90", "-i", str(plain), "-c", "copy", "-metadata", "title=Tajna",
        "-metadata", "location=+45.8150+015.9819/", str(tagged))
    item = add_video(project, "IMG_0002.MOV", tagged.read_bytes(), source_url="vlastito", license_note="moje")
    stored = project.root / item.file
    text = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(stored)], capture_output=True, text=True).stderr
    assert "Tajna" not in text and "45.8150" not in text
    info = video_info(stored)
    assert (info.width, info.height) == (180, 320) and (item.width, item.height) == (180, 320)
    assert [p.name for p in stored.parent.iterdir()] == [stored.name]  # no temporary copy left behind



def test_avif_saved_under_another_name_is_accepted(project):
    """Browsers often save a website's AVIF image with a .png or .jpg name."""
    buffer = io.BytesIO()
    Image.new("RGBA", (40, 30), (255, 0, 0, 128)).save(buffer, "AVIF")
    item = add_image(project, "logo", "logo.png", buffer.getvalue())
    with Image.open(project.root / item.file) as stored:
        assert stored.format == "PNG" and stored.convert("RGBA").getpixel((20, 15))[3] == 128


def test_unsupported_format_names_the_real_format(project):
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30)).save(buffer, "GIF")
    with pytest.raises(UploadError, match=r"logo\.png.*GIF"):
        add_image(project, "logo", "logo.png", buffer.getvalue())
