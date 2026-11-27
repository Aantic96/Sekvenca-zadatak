"""The ZIP a reviewer needs: posts, captions, every intermediate result, prompts, inputs and sources."""

import json
import zipfile
from datetime import date
from pathlib import Path

from recept import project as project_module
from recept.models import Post
from recept.project import STEPS, Project, ProjectError
from recept.render import TALL
from recept.steps.posts import SIZES

FILES = {"brief": "brief.json", "analysis": "analiza.json", "plan": "plan.json", "check": "provjera.json"}
FORMAT_NAMES = {"carousel": "karusel", "reel": "reel", "single": "jedna slika", "story": "story"}


def _slides(count: int) -> str:
    few = count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14)
    return f"{count} {'slajd' if count % 10 == 1 and count % 100 != 11 else 'slajda' if few else 'slajdova'}"


def _where(n: int, post: Post, files: list[str]) -> str:
    """One line telling which file is which part of the post."""
    paths = [f"objava-{n}/{name}" for name in files]
    width, height = SIZES.get(post.format, TALL)
    label = FORMAT_NAMES[post.format]
    if post.format == "reel":
        videos, images = [p for p in paths if p.endswith(".mp4")], [p for p in paths if not p.endswith(".mp4")]
        where = f"video {', '.join(videos)}" + (f", naslovna slika {', '.join(images)}" if images else "")
    else:
        label += f", {_slides(len(paths))}" if len(paths) > 1 else ""
        where = f"{paths[0]} do {paths[-1]}" if len(paths) > 2 else " i ".join(paths)
        where += ", tim redom" if len(paths) > 1 else ""
    return f"- **Objava {n} · {label} ({width} × {height} px):** {where}."


def _posts_markdown(project: Project) -> str:
    facts = {fact.id: fact for fact in project.facts()}
    posts = [project.load_current(f"post-{n}", Post) for n in (1, 2, 3)]
    files = [sorted(p.name for p in (project.folder(f"post-{n}") / "render").iterdir() if _deliverable(p))
             for n in (1, 2, 3)]
    lines = [f"# {project.name}: tri objave", "", "## Kako objaviti", ""]
    lines += [_where(n, post, names) for n, post, names in zip((1, 2, 3), posts, files)]
    lines += ["", "Opis, oznake i alternativni tekst svake objave nalaze se ispod.", ""]
    for n, post, names in zip((1, 2, 3), posts, files):
        lines += [f"## Objava {n} · {FORMAT_NAMES[post.format]}", "", f"**Cilj:** {post.goal}", "",
                  f"**Obrazloženje:** {post.reason}", "", f"**Datoteke:** {', '.join(f'objava-{n}/{f}' for f in names)}", "", "**Opis:**", "", post.caption,
                  "", " ".join(f"#{tag.lstrip('#')}" for tag in post.hashtags), "", "**Alternativni tekst:**", ""]
        slides = [*post.slides, *([post.reel.end_slide] if post.reel else [])]
        lines += [f"{i}. {s.alt_text}" for i, s in enumerate(slides, start=1)] + [""]
        used = sorted(set(post.fact_ids).union(*(s.fact_ids for s in slides)))
        if used:
            lines += ["**Korištene činjenice:**", ""]
            lines += [f"- {f}: {facts[f].text} ({facts[f].source})" for f in used if f in facts] + [""]
    return "\n".join(lines)


def _sources_markdown(project: Project) -> str:
    lines = ["# Izvori", "", "## Materijali", ""]
    for item in project.media():
        lines.append(f"- {item.id} `{item.file}`: {item.source_url or 'bez poveznice'}; {item.license_note or 'bez napomene'}")
    lines += ["", "## Činjenice", ""]
    lines += [f"- {f.id} ({f.kind}, {f.source_type}): {f.text}. Izvor: {f.source}, provjereno {f.checked_on}"
              for f in project.facts()]
    return "\n".join(lines) + "\n"


def _deliverable(path: Path) -> bool:
    return path.suffix in (".png", ".mp4") and not path.name.startswith(("overlay-", "end."))


def export_zip(project: Project) -> Path:
    not_approved = [step for step in (*project_module.POSTS, "check") if project.status(step) != "approved"]
    if not_approved:
        raise ProjectError(f"Prije izvoza odobri: {', '.join(not_approved)}.")
    out = project.root / "export" / f"{project.root.name}-{date.today():%Y-%m-%d}.zip"
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for n in (1, 2, 3):
            for path in sorted((project.folder(f"post-{n}") / "render").iterdir()):
                if _deliverable(path):
                    archive.write(path, f"objava-{n}/{path.name}")
        archive.writestr("objave.md", _posts_markdown(project))
        archive.writestr("izvori.md", _sources_markdown(project))
        for step, name in FILES.items():
            archive.write(project.folder(step) / "current.json", name)
        archive.writestr("cinjenice.json", json.dumps([f.model_dump(mode="json") for f in project.facts()],
                                                      ensure_ascii=False, indent=2))
        for step in STEPS:
            folder = project.folder(step)
            for path in sorted(folder.glob("ai-*.json")):
                archive.write(path, f"ai-verzije/{step}/{path.name}")
            if (folder / "current.json").is_file():
                archive.write(folder / "current.json", f"tvoje-verzije/{step}.json")
            for path in sorted(folder.glob("user-*.json")):
                archive.write(path, f"tvoje-verzije/{step}/{path.name}")
        for path in sorted(project_module.PROMPTS_DIR.glob("*.md")):
            archive.write(path, f"promptovi/{path.name}")
        for path in sorted((project.root / "inputs").rglob("*")):
            if path.is_file():
                archive.write(path, f"ulazi/{path.relative_to(project.root / 'inputs').as_posix()}")
        calls = project.calls()
        archive.writestr("pozivi.jsonl", "".join(call.model_dump_json() + "\n" for call in calls))
        archive.writestr("vrijeme.md", _waiting_markdown(calls))
    return out


def _waiting_markdown(calls) -> str:
    """Generation waiting time per step, so it can be reported apart from active work."""
    totals: dict[str, list[float]] = {}
    for call in calls:
        totals.setdefault(call.step, []).append(call.duration_s)
    lines = ["# Čekanje na generiranje", "", "| Korak | Pozivi | Sekunde |", "|---|---|---|"]
    lines += [f"| {step} | {len(values)} | {sum(values):.0f} |" for step, values in totals.items()]
    total = sum(sum(values) for values in totals.values())
    return "\n".join(lines + ["", f"Ukupno: {total / 60:.1f} min ({len(calls)} poziva)."]) + "\n"
