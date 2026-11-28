"""Step 4: each post is written by Claude, then rendered locally. Edits re-render without Claude."""

import json
import threading
from contextlib import nullcontext
from dataclasses import asdict
from pathlib import Path

from recept.claude import ClaudeError, data_block
from recept.claude import ask as ask_claude
from recept.config import Config
from recept.media import UploadError
from recept.models import Analysis, Brief, Plan, Post, Slide
from recept.project import Project, ProjectError
from recept.render import FEED, TALL, Renderer, RenderResult, Theme
from recept.steps.common import facts_block, images_for_claude, instructions, json_block, media_line, require
from recept.video import MAX_OVERLAYS, MAX_SECONDS, build_reel, extract_frame

VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v", ".webm")
SLIDES = {"carousel": (2, 10), "single": (1, 1), "story": (1, 7), "reel": (0, 0)}
SIZES = {"carousel": FEED, "single": FEED, "story": TALL}
PREVIEW_PX = 512
MAX_PREVIEWS = 16


def _is_video(file: str) -> bool:
    return file.lower().endswith(VIDEO_SUFFIXES)


def post_rules(project: Project, n: int):
    """Rules an answer or an edit must follow. Raises ValueError with a Croatian explanation."""
    plan_post = project.load_current("plan", Plan).posts[n - 1]
    usable = {fact.id for fact in project.facts() if fact.usable}
    media = project.active_media()
    images = {item.id for item in media if item.kind != "font" and not _is_video(item.file)}
    videos = {item.id for item in media if _is_video(item.file)}

    def check(post: Post) -> None:
        if post.id != n:
            raise ValueError(f"Objava mora imati id {n}.")
        if post.format != plan_post.format:
            raise ValueError(f"Plan traži format {plan_post.format}, a odgovor je {post.format}.")
        low, high = SLIDES[post.format]
        if not low <= len(post.slides) <= high:
            raise ValueError(f"Format {post.format} treba od {low} do {high} slajdova, a ima {len(post.slides)}.")
        slides = list(post.slides)
        if post.format == "reel":
            reel = post.reel
            if reel is None:
                raise ValueError("Reel mora imati dio `reel`.")
            if reel.clip_media_id not in videos:
                raise ValueError(f"{reel.clip_media_id} nije video iz materijala.")
            if not 1 <= len(reel.overlays) <= MAX_OVERLAYS:
                raise ValueError(f"Reel treba od 1 do {MAX_OVERLAYS} teksta.")
            for overlay in reel.overlays:
                if overlay.start < 0 or overlay.end <= overlay.start:
                    raise ValueError(f"Tekst „{overlay.text}” nema ispravno vrijeme.")
            total = max(o.end for o in reel.overlays) + reel.end_seconds
            if total > MAX_SECONDS or not 1 <= reel.end_seconds <= 5:
                raise ValueError(f"Reel bi trajao {total:.1f} s; najviše 15 s, završni kadar 1–5 s.")
            slides.append(reel.end_slide)
        elif post.reel is not None:
            raise ValueError("Samo reel smije imati dio `reel`.")
        for index, slide in enumerate(slides, start=1):
            if slide.media_id and slide.media_id not in images:
                raise ValueError(f"Slajd {index}: {slide.media_id} nije slika iz materijala.")
        used = set(post.fact_ids).union(*(slide.fact_ids for slide in slides))
        unknown = sorted(used - usable)
        if unknown:
            raise ValueError(f"Činjenice {', '.join(unknown)} ne postoje ili nisu potvrđene.")

    return check


def theme_for(project: Project) -> Theme:
    brief, analysis = project.load_current("brief", Brief), project.load_current("analysis", Analysis)
    media = project.active_media()
    fonts = [project.root / item.file for item in media if item.kind == "font"]
    logos = [project.root / item.file for item in media if item.kind == "logo"]
    logo = logos[-1] if logos else None  # the latest upload wins; exclude a logo to fall back
    return Theme(palette=analysis.palette, font_head=brief.font_head, font_body=brief.font_body, fonts=fonts, logo=logo)


def _summary(project: Project, n: int) -> str:
    plan, lines = project.load_current("plan", Plan), []
    for k in (1, 2, 3):
        if k == n:
            continue
        post = project.load_current(f"post-{k}", Post)
        if post is None:
            lines.append(f"Objava {k} (plan): {plan.posts[k - 1].concept}")
            continue
        texts = [s.headline for s in post.slides] + ([o.text for o in post.reel.overlays] if post.reel else [])
        lines.append(f"Objava {k} ({post.format}): naslovi: {' / '.join(texts)[:300]}; opis: {post.caption[:200]}")
    return data_block("druge objave", "\n".join(lines))


_render_locks: dict[Path, threading.Lock] = {}
_render_locks_guard = threading.Lock()


def render_post(project: Project, n: int, renderer: Renderer | None = None) -> list[RenderResult]:
    """Renders of one post run one at a time: each starts by deleting the files the other may be writing."""
    folder = (project.folder(f"post-{n}") / "render").resolve()
    with _render_locks_guard:
        lock = _render_locks.setdefault(folder, threading.Lock())
    with lock:
        return _render_post(project, n, folder, renderer)


def _render_post(project: Project, n: int, folder: Path, renderer: Renderer | None) -> list[RenderResult]:
    post, theme = project.load_current(f"post-{n}", Post), theme_for(project)
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():
        old.unlink()  # renders are rebuilt from current.json, never edited by hand
    all_media = project.media()
    media = {item.id: project.root / item.file for item in all_media if not _is_video(item.file)}
    whole = {item.id for item in all_media if item.kind in ("product", "logo") or item.is_label}
    results, rows, video = [], [], None
    with nullcontext(renderer) if renderer else Renderer() as r:
        if post.format == "reel":
            reel, overlays = post.reel, []
            for index, overlay in enumerate(reel.overlays, start=1):
                result = r.overlay(overlay.text, overlay.position, theme, folder / f"overlay-{index:02d}.png")
                results.append(result)
                overlays.append((result.path, overlay.start, overlay.end))
            end = r.slide(reel.end_slide, theme, media, TALL, folder / "end.png", whole=whole)
            results.append(end)
            clip = next(project.root / i.file for i in project.media() if i.id == reel.clip_media_id)
            info = build_reel(clip, overlays, end.path, reel.end_seconds, folder / "reel.mp4")
            first = reel.overlays[0]
            extract_frame(info.path, (first.start + first.end) / 2, folder / "cover.png")
            video = {k: (str(Path(v).name) if k == "path" else v) for k, v in asdict(info).items()}
        else:
            for index, slide in enumerate(post.slides, start=1):
                results.append(r.slide(slide, theme, media, SIZES[post.format], folder / f"{index:02d}.png", whole=whole))
    for result in results:
        row = asdict(result)
        row["file"] = result.path.name
        row["kind"] = "overlay" if result.path.name.startswith("overlay-") else "slide"
        del row["path"]
        rows.append(row)
    (folder / "results.json").write_text(json.dumps({"files": rows, "video": video}, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    return results


def _previews(media, needed: list[str]):
    """What Claude sees: media the plan card names, then photos and references, then up to two per product."""
    candidates = [item for item in media if item.kind in ("product", "media", "reference") and not _is_video(item.file)]
    by_id = {item.id: item for item in candidates}
    ordered = [by_id[i] for i in needed if i in by_id]
    ordered += [item for item in candidates if item.kind in ("media", "reference")]
    seen: dict[str | None, int] = {}
    for item in candidates:
        if item.kind == "product":
            seen[item.product_handle] = seen.get(item.product_handle, 0) + 1
            if seen[item.product_handle] <= 2:
                ordered.append(item)
    ordered += candidates
    unique = {item.id: item for item in reversed(ordered)}
    return [unique[i] for i in dict.fromkeys(item.id for item in ordered)][:MAX_PREVIEWS]


def run_post(project: Project, n: int, ask=ask_claude, config: Config | None = None,
             renderer: Renderer | None = None) -> Post:
    step = f"post-{n}"
    require(project, step)
    config = config or Config()
    plan = project.load_current("plan", Plan)
    media = project.active_media()
    previews = _previews(media, plan.posts[n - 1].media_needed)
    listing = [media_line(item) + (" | video" if _is_video(item.file) else "") for item in media if item.kind != "font"]
    prompt = "\n\n".join([
        instructions("post"),
        data_block("broj objave", str(n)),
        json_block("plan objave", plan.posts[n - 1]),
        json_block("brief", project.load_current("brief", Brief)),
        json_block("analiza", project.load_current("analysis", Analysis)),
        facts_block([fact for fact in project.facts() if fact.usable]),
        data_block("materijali", "\n".join(listing) or "(nema)"),
        data_block("pregledi", "Priložene slike su redom: " + ", ".join(item.id for item in previews)),
        _summary(project, n),
    ])
    upstream = project.upstream_hash(step)
    post = ask(prompt, images_for_claude(project, previews, config, max_px=PREVIEW_PX), Post, step=step,
               project=project, config=config, check=post_rules(project, n))
    number = project.save_ai(step, post, upstream)
    project.save_current(step, post, number)
    render_post(project, n, renderer)
    return post


def save_edit(project: Project, n: int, post: Post, renderer: Renderer | None = None) -> list[RenderResult]:
    """Save the user's version and re-render. Claude is not called."""
    post_rules(project, n)(post)
    step = f"post-{n}"
    project.save_current(step, post, project.current_from_ai(step))
    return render_post(project, n, renderer)


def run_all(project: Project, ask=ask_claude, config: Config | None = None,
            renderer: Renderer | None = None) -> dict[int, Post | Exception]:
    """Make the posts that do not exist yet, in order; one failure does not stop the others.

    Existing posts are left alone (redo one with its own button), so edits are never replaced in bulk.
    """
    results: dict[int, Post | Exception] = {}
    with nullcontext(renderer) if renderer else Renderer() as r:
        for n in (1, 2, 3):
            existing = project.load_current(f"post-{n}", Post)
            if existing is not None:
                results[n] = existing
                continue
            try:
                results[n] = run_post(project, n, ask=ask, config=config, renderer=r)
            except (ClaudeError, UploadError, ProjectError, ValueError, OSError) as error:
                results[n] = error
    return results
