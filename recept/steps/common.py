"""Shared pieces for the AI steps: prompts, data blocks, and saving a run."""

from pathlib import Path

from pydantic import BaseModel

from recept import project as project_module
from recept.claude import data_block
from recept.config import Config
from recept.media import prepare_for_claude
from recept.models import Fact, MediaItem
from recept.project import Project, ProjectError

STEP_NAMES = {"brief": "brief", "analysis": "analizu", "plan": "plan"}


def require(project: Project, step: str) -> None:
    if not project.can_run(step):
        missing = [s for s in project_module.UPSTREAM[step] if project.status(s) != "approved"]
        names = ", ".join(STEP_NAMES.get(s, s.replace("post-", "objavu ")) for s in missing)
        raise ProjectError(f"Najprije odobri: {names}.")


def instructions(name: str) -> str:
    return (project_module.PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8").strip()


def json_block(label: str, model: BaseModel) -> str:
    return data_block(label, model.model_dump_json(indent=2))


def facts_block(facts: list[Fact]) -> str:
    lines = [f"{f.id} | {f.text} | izvor: {f.source}" for f in facts]
    return data_block("činjenice", "\n".join(lines) or "(nema)")


def media_line(item: MediaItem) -> str:
    parts = [item.id, item.kind, item.file]
    if item.width and item.height:
        parts.append(f"{item.width}x{item.height}")
    if item.product_handle:
        parts.append(f"proizvod: {item.product_handle}")
    if item.is_label:
        parts.append("etiketa")
    if item.source_url:
        parts.append(f"izvor: {item.source_url}")
    return " | ".join(parts)


def images_for_claude(project: Project, items: list[MediaItem], config: Config, max_px: int | None = None) -> list[Path]:
    cache = project.root / ".cache" / "claude"
    return [prepare_for_claude(project.root / item.file, max_px or config.max_image_px, cache_dir=cache)
            for item in items]


def save_run(project: Project, step: str, value: BaseModel, upstream: str) -> None:
    """Keep the AI version and make it the current draft. `upstream` is from before the call."""
    number = project.save_ai(step, value, upstream)
    project.save_current(step, value, number)
