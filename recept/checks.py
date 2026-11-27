"""Checks that need no AI: facts, numbers, wording, fit, contrast, files, sources and alt text."""

import json
import re
from typing import Literal

from recept.config import Config
from recept.models import Brief, CheckItem, Model, Post, Slide
from recept.project import Project
from recept.render import unknown_fonts

CLOCK = re.compile(r"\b\d{1,2}:\d{2}\b")
COUNTER = re.compile(r"\b\d+\s*/\s*\d+\b")
NUMBER = re.compile(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?")
FEED, TALL = (1080, 1350), (1080, 1920)


class ReviewItem(Model):
    post_id: int | None
    status: Literal["pass", "warn", "fail"]
    message: str


class ClaudeReview(Model):
    items: list[ReviewItem]


def _value(token: str) -> float:
    return float(token.replace(".", "").replace(",", "."))


def bad_numbers(text: str, fact_texts: list[str]) -> list[str]:
    """Numbers in the text that no listed fact contains. Clock times and slide counters are exempt."""
    known = {_value(t) for fact in fact_texts for t in NUMBER.findall(fact)}
    cleaned = COUNTER.sub(" ", CLOCK.sub(" ", text))
    return [token for token in NUMBER.findall(cleaned) if _value(token) not in known]


def can_export(report) -> bool:
    return all(item.status != "fail" or (item.override_reason or "").strip() for item in report.items)


def _slides(post: Post) -> list[Slide]:
    return [*post.slides, *([post.reel.end_slide] if post.reel else [])]


def _texts(post: Post) -> list[tuple[str, str]]:
    found = []
    for index, slide in enumerate(_slides(post), start=1):
        for field in ("kicker", "headline", "body", "cta"):
            if getattr(slide, field):
                found.append((f"slajd {index}", getattr(slide, field)))
    if post.reel:
        found += [(f"tekst u reelu {i}", o.text) for i, o in enumerate(post.reel.overlays, start=1)]
    found.append(("opis", post.caption))
    return found


def _item(kind: str, n: int | None, detail: str, status: str, message: str) -> CheckItem:
    return CheckItem(id=f"{kind}:{n or 'sve'}:{detail[:60]}", source="code", status=status, message=message, post_id=n)


def run_code_checks(project: Project, config: Config | None = None) -> list[CheckItem]:
    config = config or Config()
    brief = project.load_current("brief", Brief)
    facts = {fact.id: fact for fact in project.facts()}
    media = {item.id: item for item in project.media()}
    titles = [f.text.split(": ", 1)[1] for f in facts.values() if f.text.startswith("Naziv proizvoda: ")]
    items: list[CheckItem] = []
    fonts = [project.root / item.file for item in project.active_media() if item.kind == "font"]
    for name in unknown_fonts([brief.font_head, brief.font_body], fonts):
        items.append(_item("font", None, name, "warn", f"Font „{name}” nije dodan u projekt, pa objave koriste "
                           "zamjenski font. Dodaj ga u briefu ili ispravi naziv."))
    for n in (1, 2, 3):
        post = project.load_current(f"post-{n}", Post)
        if post is None:
            items.append(_item("missing", n, "", "fail", f"Objava {n} još nije izrađena."))
            continue
        slides = _slides(post)
        listed = set(post.fact_ids).union(*(slide.fact_ids for slide in slides))
        for fact_id in sorted(listed):
            fact = facts.get(fact_id)
            if fact is None or not fact.usable:
                items.append(_item("facts", n, fact_id, "fail", f"Činjenica {fact_id} ne postoji ili nije potvrđena."))
        fact_texts = [facts[f].text for f in listed if f in facts]
        for where, text in _texts(post):
            for token in bad_numbers(text, fact_texts):
                items.append(_item("numbers", n, f"{where}:{token}", "fail",
                                   f"{where}: broj {token} nije u navedenim činjenicama. Dodaj činjenicu ili ga ukloni."))
            lowered = text.lower()
            for phrase in brief.avoid_phrases:
                if phrase.strip() and phrase.strip().lower() in lowered:
                    items.append(_item("avoid", n, f"{where}:{phrase}", "fail", f"{where}: izbjegavaj „{phrase}”."))
            for stem in config.disease_stems:
                if re.search(rf"\b{re.escape(stem)}", text, re.IGNORECASE):
                    items.append(_item("claims", n, f"{where}:{stem}", "fail",
                                       f"{where}: „{stem}…” upućuje na tvrdnju o bolesti ili liječenju."))
            for title in titles:
                if title.lower() in lowered and title not in text:
                    items.append(_item("product_name", n, f"{where}:{title}", "warn",
                                       f"{where}: naziv proizvoda piše se „{title}”."))
        for index, slide in enumerate(slides, start=1):
            if not slide.alt_text.strip():
                items.append(_item("alt", n, str(index), "fail", f"Slajd {index} nema alternativni tekst."))
        used = {slide.media_id for slide in slides if slide.media_id} | ({post.reel.clip_media_id} if post.reel else set())
        for media_id in sorted(used):
            item = media.get(media_id)
            if item is None or not (item.source_url or item.license_note):
                items.append(_item("license", n, media_id, "fail", f"Dodaj izvor i licencu za materijal {media_id}."))
        items += _render_checks(project, n, post)
    return items


def _render_checks(project: Project, n: int, post: Post) -> list[CheckItem]:
    folder = project.folder(f"post-{n}") / "render"
    results_file = folder / "results.json"
    if not results_file.is_file():
        return [_item("files", n, "", "fail", f"Objava {n} nije izrađena (nema slika).")]
    results, items = json.loads(results_file.read_text(encoding="utf-8")), []
    for row in results["files"]:
        name = row["file"]
        if row["overflow"]:
            items.append(_item("fit", n, name, "fail", f"{name}: tekst ne stane ni kad se smanji. Skrati ga."))
        if row["missing_glyphs"]:
            items.append(_item("glyphs", n, name, "warn", f"{name}: font nema znakove {' '.join(row['missing_glyphs'])}."))
        if row.get("kind") != "overlay" and row["contrast"] < 4.5:  # overlays are large text: 3:1 below
            items.append(_item("contrast", n, name, "fail", f"{name}: kontrast teksta {row['contrast']}:1 (treba 4,5:1)."))
        if row["contrast_large"] < 3:
            items.append(_item("contrast", n, f"{name}:large", "fail",
                               f"{name}: kontrast naslova ili gumba {row['contrast_large']}:1 (treba 3:1)."))
        if row["upscale"] > 1.25 + 1e-6:
            items.append(_item("upscale", n, name, "fail", f"{name}: fotografija je previše povećana."))
    if post.format == "reel":
        video = results.get("video") or {}
        good = (video.get("width"), video.get("height"), video.get("codec"), video.get("pix_fmt")) == (
            1080, 1920, "h264", "yuv420p")
        if not (folder / "reel.mp4").is_file() or not good or video.get("has_audio") or video.get("seconds", 99) > 15.2:
            items.append(_item("files", n, "reel", "fail", "Reel nije u ispravnom formatu (1080×1920, H.264, do 15 s)."))
    else:
        from PIL import Image

        size = TALL if post.format == "story" else FEED
        for index in range(1, len(post.slides) + 1):
            path = folder / f"{index:02d}.png"
            if not path.is_file() or Image.open(path).size != size:
                items.append(_item("files", n, path.name, "fail", f"{path.name} nedostaje ili nije {size[0]}×{size[1]}."))
    return items
