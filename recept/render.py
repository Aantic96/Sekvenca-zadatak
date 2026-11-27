"""Turns a slide into a PNG: an HTML layout filled with the brand's colors, fonts and photos.

Products, packs and logos are only scaled and cropped, never redrawn. Text shrinks to 60% of its
size at most; if it still does not fit, the slide is flagged instead of cut.
"""

import re
import tempfile
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup
from playwright.sync_api import sync_playwright

from recept.media import edge_color, font_family, font_missing, font_weight, trimmed
from recept.models import Palette, Position, Slide

LAYOUTS_DIR = Path(__file__).parent.parent / "layouts"
FEED = (1080, 1350)
TALL = (1080, 1920)
FRAME_HEIGHT = 1350
FALLBACK_FONTS = "'Helvetica Neue', Arial, sans-serif"


@dataclass
class Theme:
    palette: Palette
    font_head: str | None
    font_body: str | None
    fonts: list[Path] = field(default_factory=list)
    logo: Path | None = None


@dataclass
class RenderResult:
    path: Path
    overflow: bool
    scale: float
    upscale: float
    contrast: float
    contrast_large: float
    missing_glyphs: list[str]
    text_box: tuple[float, float] | None
    images: list[dict]


# colors

def _color(value: str, fallback: str) -> str:
    return value.upper() if re.fullmatch(r"#[0-9A-Fa-f]{6}", value or "") else fallback


def _luminance(color: str) -> float:
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(a: str, b: str) -> float:
    light, dark = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def text_color(background: str, palette: Palette, minimum: float = 4.5) -> str:
    """The brand's ink or background color if readable, otherwise the most readable option.

    Body text needs 4.5:1; large or bold text such as headlines and buttons may use 3:1.
    """
    brand = [_color(palette.ink, "#111111"), _color(palette.bg, "#FFFFFF")]
    for color in brand:
        if contrast_ratio(color, background) >= minimum:
            return color
    return max([*brand, "#FFFFFF", "#111111"], key=lambda color: contrast_ratio(color, background))


# fonts

def _safe_family(name: str | None) -> str | None:
    cleaned = re.sub(r"[^A-Za-z0-9 _-]", "", name or "").strip()
    return cleaned or None


def _font_faces(fonts: list[Path]) -> tuple[str, dict[str, list[tuple[int, Path]]]]:
    css, families = [], {}
    for path in fonts:
        family, weight = _safe_family(font_family(path)), font_weight(path)
        if not family:
            continue
        families.setdefault(family, []).append((weight, path))
        url = "file://" + urllib.parse.quote(str(path.resolve()))
        css.append(f"@font-face{{font-family:'{family}';src:url('{url}');font-weight:{weight};font-display:block}}")
    return "\n".join(css), families


def _resolve(families: dict, name: str | None) -> str | None:
    """The added font family a brief name refers to, ignoring case and extra spaces."""
    cleaned = _safe_family(re.sub(r"\s+", " ", name or ""))
    if cleaned is None:
        return None
    return next((family for family in families if family.lower() == cleaned.lower()), cleaned)


def unknown_fonts(names: list[str | None], fonts: list[Path]) -> list[str]:
    """Brief font names no added font file provides: their text would fall back to Helvetica."""
    _, families = _font_faces(fonts)
    wanted = dict.fromkeys(name.strip() for name in names if name and name.strip())
    return [name for name in wanted if _resolve(families, name) not in families]


def _weight(families, family: str | None, wanted: int) -> int:
    weights = [weight for weight, _ in families.get(family or "", [])]
    return min(weights, key=lambda weight: (abs(weight - wanted), -weight)) if weights else wanted


def _missing(families, family: str | None, texts: list[str]) -> list[str]:
    if not family or family not in families:
        return []
    path = families[family][0][1]
    return font_missing(path, " ".join(texts))


# html

_env = Environment(loader=FileSystemLoader(LAYOUTS_DIR), autoescape=select_autoescape(["html"]),
                   trim_blocks=True, lstrip_blocks=True)


def _common(theme: Theme, size: tuple[int, int], panel: str, ink_minimum: float = 4.5) -> dict:
    palette = theme.palette
    accent, ink = _color(palette.accent, "#E91E63"), text_color(panel, palette, minimum=ink_minimum)
    pill_bg = accent if contrast_ratio(accent, panel) >= 1.5 else _color(palette.ink, "#111111")
    font_css, families = _font_faces(theme.fonts)
    head, body = _resolve(families, theme.font_head), _resolve(families, theme.font_body)
    stack = lambda family: (f"'{family}', " if family in families else "") + FALLBACK_FONTS  # noqa: E731
    return dict(
        w=size[0], h=size[1], frame_top=(size[1] - FRAME_HEIGHT) // 2, panel=panel, ink=ink,
        pill_bg=pill_bg, pill_ink=text_color(pill_bg, palette, minimum=3), accent=accent,
        font_css=Markup(font_css), head_stack=Markup(stack(head)), body_stack=Markup(stack(body)),
        head_weight=_weight(families, head, 700), body_weight=_weight(families, body, 400),
        body_bold=_weight(families, body, 700),
        logo=theme.logo.resolve().as_uri() if theme.logo else None,
        _families=families, _head=head, _body=body,
    )


def build_html(slide: Slide, theme: Theme, media: Mapping[str, Path], size: tuple[int, int],
               whole: frozenset[str] | set[str] = frozenset()) -> str:
    return _build(slide, theme, media, size, whole)[0]


def _build(slide: Slide, theme: Theme, media: Mapping[str, Path], size: tuple[int, int],
           whole: frozenset[str] | set[str] = frozenset()) -> tuple[str, dict]:
    """`whole` lists media (packs, logos, labels) that are shown complete in every layout, never cropped."""
    original = media[slide.media_id] if slide.media_id else None
    keep_whole = original is not None and (slide.layout == "product" or slide.media_id in whole)
    photo_path = trimmed(original) if keep_whole else original
    palette = theme.palette
    panel = {
        "bg": _color(palette.bg, "#FFFFFF"),
        "accent": _color(palette.accent, "#E91E63"),
        "ink": _color(palette.ink, "#111111"),
        "photo_edge": edge_color(original) if original else _color(palette.bg, "#FFFFFF"),
    }[slide.background]
    context = _common(theme, size, panel)
    context.update(s=slide, photo=photo_path.resolve().as_uri() if photo_path else None,
                   photo_fit="contain" if keep_whole else "",
                   photo_bg=edge_color(original) if keep_whole else panel)
    html = _env.get_template(f"{slide.layout}.html").render(**context)
    return html, context


def _contrasts(context: dict, slide: Slide) -> tuple[float, float]:
    """Body text against its panel, and the weakest large text (headline or button)."""
    text = contrast_ratio(context["ink"], context["panel"])
    large = min(text, contrast_ratio(context["pill_ink"], context["pill_bg"])) if slide.cta else text
    return round(text, 2), round(large, 2)


class Renderer:
    """Keeps one Chromium open for many slides. Use as a context manager."""

    def __enter__(self) -> "Renderer":
        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch()
        return self

    def __exit__(self, *exc) -> None:
        self._browser.close()
        self._playwright.stop()

    def _shoot(self, html: str, size: tuple[int, int], out: Path, transparent: bool) -> dict:
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="recept-render-") as folder:
            page_file = Path(folder) / "page.html"
            page_file.write_text(html, encoding="utf-8")
            page = self._browser.new_page(viewport={"width": size[0], "height": size[1]}, device_scale_factor=1)
            try:
                page.goto(page_file.as_uri())
                metrics = page.evaluate("() => window.__measure()")
                page.screenshot(path=str(out), omit_background=transparent)
            finally:
                page.close()
        return metrics

    def slide(self, slide: Slide, theme: Theme, media: Mapping[str, Path], size: tuple[int, int],
              out: Path, whole: frozenset[str] | set[str] = frozenset()) -> RenderResult:
        html, context = _build(slide, theme, media, size, whole)
        metrics = self._shoot(html, size, out, transparent=False)
        families = context["_families"]
        missing = list(dict.fromkeys(
            _missing(families, context["_head"], [slide.kicker, slide.headline])
            + _missing(families, context["_body"], [slide.body, slide.cta])
        ))
        return RenderResult(
            path=out, overflow=metrics["overflow"], scale=metrics["scale"], upscale=round(metrics["upscale"], 3),
            contrast=_contrasts(context, slide)[0], contrast_large=_contrasts(context, slide)[1],
            missing_glyphs=missing,
            text_box=tuple(metrics["textBox"]) if metrics["textBox"] else None, images=metrics["images"],
        )

    def overlay(self, text: str, position: Position, theme: Theme, out: Path,
                size: tuple[int, int] = TALL) -> RenderResult:
        """Text on a transparent canvas, laid over a video."""
        context = _common(theme, size, _color(theme.palette.accent, "#E91E63"), ink_minimum=3)
        html = _env.get_template("overlay.html").render(text=text, position=position, **context)
        metrics = self._shoot(html, size, out, transparent=True)
        return RenderResult(
            path=out, overflow=metrics["overflow"], scale=metrics["scale"], upscale=0.0,
            contrast=round(contrast_ratio(context["ink"], context["panel"]), 2),
            contrast_large=round(contrast_ratio(context["ink"], context["panel"]), 2),
            missing_glyphs=_missing(context["_families"], context["_head"], [text]),
            text_box=tuple(metrics["textBox"]) if metrics["textBox"] else None, images=[],
        )
