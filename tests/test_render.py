import pytest
from PIL import Image

from helpers import BASIC, font_bytes, image_bytes
from recept.models import Palette, Slide
from recept.render import FEED, TALL, Renderer, Theme, build_html, contrast_ratio, text_color, unknown_fonts

LAYOUTS = ["cover", "profile", "product", "photo_text", "meme", "cta"]
PALETTE = Palette(bg="#FDF7E3", ink="#172351", accent="#F4497D", extra=["#F5D56C"])


def slide(layout="cover", **changes) -> Slide:
    data = dict(layout=layout, kicker="Apikumstvo", headline="Ovaj prosinac, nekome budi toplina.",
                body="Šest pasa čeka kuma ili kumu. Upoznaj ih.", cta="Odaberi psa", media_id="dog",
                background="bg", fact_ids=[], alt_text="Pas gleda u kameru.")
    return Slide(**(data | changes))


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    folder = tmp_path_factory.mktemp("render")
    paths = {}
    for name, size, color in (("dog", (1600, 1200), (120, 90, 60)), ("small668", (668, 667), (90, 60, 40)),
                              ("pack", (800, 1200), (250, 210, 90)), ("logo", (400, 120), (23, 35, 81))):
        paths[name] = folder / f"{name}.png"
        paths[name].write_bytes(image_bytes(*size, color=color, fmt="PNG"))
    for name, chars in (("Head", BASIC + "čćžšđČĆŽŠĐ€"), ("Body", BASIC + "čćžšđČĆŽŠĐ€"), ("Latin", BASIC)):
        paths[name] = folder / f"{name}.ttf"
        paths[name].write_bytes(font_bytes(chars, family=name))
    return paths


@pytest.fixture(scope="module")
def theme(files):
    return Theme(palette=PALETTE, font_head="Head", font_body="Body", fonts=[files["Head"], files["Body"]],
                 logo=files["logo"])


@pytest.fixture(scope="module")
def renderer():
    with Renderer() as r:
        yield r


@pytest.mark.parametrize("size", [FEED, TALL])
@pytest.mark.parametrize("layout", LAYOUTS)
def test_layout_renders_at_size(renderer, theme, files, tmp_path, layout, size):
    result = renderer.slide(slide(layout), theme, files, size, tmp_path / "out.png")
    assert Image.open(result.path).size == size and not result.overflow


def test_long_text_is_flagged_not_cut(renderer, theme, files, tmp_path):
    assert renderer.slide(slide(headline="riječ " * 80), theme, files, FEED, tmp_path / "o.png").overflow


def test_text_shrinks_before_it_is_flagged(renderer, theme, files, tmp_path):
    result = renderer.slide(slide(headline="riječ " * 12), theme, files, FEED, tmp_path / "o.png")
    assert not result.overflow and result.scale < 1


def test_croatian_text_fits(renderer, theme, files, tmp_path):
    result = renderer.slide(slide(headline="Čiji ćeš kum ili kuma biti?"), theme, files, FEED, tmp_path / "o.png")
    assert not result.overflow and result.scale == 1 and result.missing_glyphs == []


def test_missing_letters_are_reported(renderer, files, tmp_path):
    latin = Theme(palette=PALETTE, font_head="Latin", font_body="Latin", fonts=[files["Latin"]], logo=None)
    result = renderer.slide(slide(headline="Benđi"), latin, files, FEED, tmp_path / "o.png")
    assert set(result.missing_glyphs) == {"đ", "Š", "č"}


def test_small_photo_is_not_over_enlarged(renderer, theme, files, tmp_path):
    result = renderer.slide(slide("profile", media_id="small668"), theme, files, FEED, tmp_path / "o.png")
    assert 0 < result.upscale <= 1.25


def test_pack_keeps_its_aspect_ratio_and_is_not_cropped(renderer, theme, files, tmp_path):
    result = renderer.slide(slide("product", media_id="pack"), theme, files, FEED, tmp_path / "o.png")
    [image] = result.images
    assert image["fit"] == "contain" and abs(image["dw"] / image["dh"] - 800 / 1200) < 0.01


def test_tall_text_stays_in_safe_area(renderer, theme, files, tmp_path):
    for layout in LAYOUTS:
        top, bottom = renderer.slide(slide(layout), theme, files, TALL, tmp_path / "o.png").text_box
        assert top >= 285 and bottom <= 1635, layout


def test_overlay_is_transparent_with_text_in_safe_area(renderer, theme, tmp_path):
    for position in ("top", "middle", "bottom"):
        result = renderer.overlay("Dok mi odbrojavamo, neki se skrivaju.", position, theme, tmp_path / f"{position}.png")
        image = Image.open(result.path)
        assert image.mode == "RGBA" and image.size == TALL and image.getpixel((5, 5))[3] == 0
        assert result.text_box[0] >= 285 and result.text_box[1] <= 1635 and not result.overflow


def test_overlay_text_is_large_and_may_use_brand_ink(renderer, theme, tmp_path):
    result = renderer.overlay("Tekst", "middle", theme, tmp_path / "ov.png")
    assert result.contrast_large >= 3


def test_photo_edge_background_uses_the_photo_border(theme, files):
    html = build_html(slide("product", media_id="pack", background="photo_edge"), theme, files, FEED)
    assert "#FAD25A" in html


def test_text_is_escaped(theme, files):
    html = build_html(slide(headline="<script>alert(1)</script>"), theme, files, FEED)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


def test_missing_media_is_an_error(theme, files):
    with pytest.raises(KeyError):
        build_html(slide(media_id="nope"), theme, files, FEED)


def test_readable_text_color_is_chosen():
    assert text_color("#172351", PALETTE) in ("#FDF7E3", "#FFFFFF")
    assert text_color("#FDF7E3", PALETTE) == "#172351"
    assert contrast_ratio("#000000", "#FFFFFF") == pytest.approx(21, abs=0.01)


def test_large_bold_text_may_use_brand_ink_at_3_to_1():
    assert text_color("#F4497D", PALETTE) == "#111111"
    assert text_color("#F4497D", PALETTE, minimum=3) == "#172351"


def test_product_photo_margin_is_trimmed(theme, files, tmp_path):
    from PIL import Image as PILImage

    image = PILImage.new("RGB", (1200, 1200), (239, 239, 241))
    image.paste((120, 40, 160), (500, 400, 700, 800))
    path = tmp_path / "packshot.png"
    image.save(path)
    html = build_html(slide("product", media_id="shot"), theme, {"shot": path}, FEED)
    assert path.as_uri() not in html


def test_reported_contrast_is_readable(renderer, theme, files, tmp_path):
    for background in ("bg", "accent", "ink"):
        assert renderer.slide(slide(background=background), theme, files, FEED, tmp_path / "o.png").contrast >= 3



def test_photo_marked_whole_is_never_cropped(renderer, theme, files, tmp_path):
    for layout in ("cover", "profile", "photo_text", "meme"):
        result = renderer.slide(slide(layout, media_id="pack"), theme, files, FEED, tmp_path / "o.png", whole={"pack"})
        assert all(image["fit"] == "contain" for image in result.images), layout
    cropped = renderer.slide(slide("cover", media_id="dog"), theme, files, FEED, tmp_path / "o.png", whole={"pack"})
    assert cropped.images[0]["fit"] == "cover"


def test_font_name_is_matched_without_case(theme, files):
    lower = Theme(palette=PALETTE, font_head="head", font_body="BODY", fonts=theme.fonts, logo=None)
    html = build_html(slide(), lower, files, FEED)
    assert "'Head', " in html and "'Body', " in html


def test_font_names_without_a_file_are_listed(files):
    assert unknown_fonts(["head", "Hed", None, ""], [files["Head"]]) == ["Hed"]

