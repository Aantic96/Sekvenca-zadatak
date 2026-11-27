"""One project is one folder. Every step is saved as files, so work can stop and continue.

Each step keeps every AI version (ai-1.json, ai-2.json, ...) and one current.json, which is the
version the user edited or approved. current.json also stores a hash of what it was made from;
when that no longer matches, the step is outdated. Nothing is deleted.
"""

import hashlib
import json
import os
import re
import tempfile
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import BaseModel

from recept.models import CallRecord, Fact, MediaItem

T = TypeVar("T", bound=BaseModel)
Status = Literal["locked", "ready", "draft", "approved", "outdated"]

PROMPTS_DIR = Path(__file__).parent.parent / "prompts"
LAYOUTS_DIR = Path(__file__).parent.parent / "layouts"

POSTS = ("post-1", "post-2", "post-3")
STEPS = ("brief", "analysis", "plan", *POSTS, "check")

FOLDERS = {
    "brief": "1-brief",
    "analysis": "2-analysis",
    "plan": "3-plan",
    **{post: f"4-posts/{post}" for post in POSTS},
    "check": "5-check",
}
UPSTREAM: dict[str, tuple[str, ...]] = {
    "brief": (),
    "analysis": ("brief",),
    "plan": ("brief", "analysis"),
    **{post: ("brief", "analysis", "plan") for post in POSTS},
    "check": ("brief", "analysis", *POSTS),  # brief and analysis carry fonts and colors
}
PROMPTS = {"analysis": "analysis.md", "plan": "plan.md", **{post: "post.md" for post in POSTS}, "check": "check.md"}
INPUT_FOLDERS = ("instagram", "products", "logo", "references", "media", "fonts")
ANALYSIS_MEDIA = ("instagram", "logo", "reference")


class ProjectError(Exception):
    pass


def slugify(name: str) -> str:
    text = name.replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:60].strip("-") or "projekt"


def safe_filename(filename: str, folder: Path) -> str:
    """A plain ASCII name that does not exist in the folder yet."""
    original = Path(filename.replace("\\", "/")).name
    stem, suffix = slugify(Path(original).stem), Path(original).suffix.lower()
    suffix = suffix if re.fullmatch(r"\.[a-z0-9]{1,5}", suffix) else ""
    candidate, number = f"{stem}{suffix}", 2
    while (folder / candidate).exists():
        candidate, number = f"{stem}-{number}{suffix}", number + 1
    return candidate


def _write(path: Path, text: str) -> None:
    """Write to a temporary file first, so an interrupted write keeps the old file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _write_json(path: Path, data: Any) -> None:
    _write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


class Project:
    def __init__(self, root: Path):
        self.root = root
        self.name: str = _read_json(root / "project.json")["name"]

    # opening

    @classmethod
    def create(cls, base: Path, name: str) -> "Project":
        slug, number = slugify(name), 2
        base.mkdir(parents=True, exist_ok=True)
        root = base / slug
        while True:
            try:
                root.mkdir()
                break
            except FileExistsError:
                root, number = base / f"{slug}-{number}", number + 1
        for folder in INPUT_FOLDERS:
            (root / "inputs" / folder).mkdir(parents=True)
        created = datetime.now().isoformat(timespec="seconds")
        _write_json(root / "project.json", {"name": name, "slug": root.name, "created": created})
        return cls(root)

    @classmethod
    def open(cls, base: Path, slug: str) -> "Project":
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", slug) or not (base / slug / "project.json").is_file():
            raise ProjectError(f"Projekt „{slug}” ne postoji.")
        return cls(base / slug)

    @classmethod
    def list(cls, base: Path) -> "list[Project]":
        if not base.is_dir():
            return []
        found = [cls(folder) for folder in base.iterdir() if (folder / "project.json").is_file()]
        return sorted(found, key=lambda project: project.name.lower())

    # versions

    def folder(self, step: str) -> Path:
        return self.root / FOLDERS[step]

    def ai_versions(self, step: str) -> "list[int]":
        names = (re.fullmatch(r"ai-(\d+)\.json", path.name) for path in self.folder(step).glob("ai-*.json"))
        return sorted(int(match[1]) for match in names if match)

    def save_ai(self, step: str, obj: BaseModel, upstream: str | None = None) -> int:
        """Pass `upstream` from before a long run, so edits made meanwhile are noticed."""
        number = max(self.ai_versions(step), default=0) + 1
        envelope = {"upstream": upstream or self.upstream_hash(step), "data": obj.model_dump(mode="json")}
        _write_json(self.folder(step) / f"ai-{number}.json", envelope)
        return number

    def load_ai(self, step: str, number: int, model: type[T]) -> T:
        return model.model_validate(_read_json(self.folder(step) / f"ai-{number}.json")["data"])

    def _current(self, step: str) -> dict | None:
        path = self.folder(step) / "current.json"
        return _read_json(path) if path.is_file() else None

    def user_versions(self, step: str) -> "list[int]":
        names = (re.fullmatch(r"user-(\d+)\.json", path.name) for path in self.folder(step).glob("user-*.json"))
        return sorted(int(match[1]) for match in names if match)

    def load_user(self, step: str, number: int, model: type[T]) -> T:
        return model.model_validate(_read_json(self.folder(step) / f"user-{number}.json")["data"])

    def _archive_if_edited(self, step: str, previous: dict) -> None:
        """Keep a user-edited version as user-<n>.json before anything replaces it."""
        source = self.folder(step) / f"ai-{previous['from_ai']}.json"
        if previous["from_ai"] is not None and source.is_file() and _read_json(source)["data"] == previous["data"]:
            return
        number = max(self.user_versions(step), default=0) + 1
        _write_json(self.folder(step) / f"user-{number}.json", previous)

    def save_current(self, step: str, obj: BaseModel, from_ai: int | None) -> None:
        data, previous = obj.model_dump(mode="json"), self._current(step)
        if from_ai is None:
            upstream = self.upstream_hash(step)
        else:
            upstream = _read_json(self.folder(step) / f"ai-{from_ai}.json")["upstream"]
        unchanged = previous is not None and previous["data"] == data and previous["from_ai"] == from_ai
        if unchanged:
            return
        if previous is not None and previous["data"] != data:
            self._archive_if_edited(step, previous)
        _write_json(
            self.folder(step) / "current.json",
            {"from_ai": from_ai, "upstream": upstream, "approved": False, "data": data},
        )

    def load_current(self, step: str, model: type[T]) -> T | None:
        current = self._current(step)
        return model.model_validate(current["data"]) if current else None

    def current_from_ai(self, step: str) -> int | None:
        current = self._current(step)
        return current["from_ai"] if current else None

    # status

    def upstream_hash(self, step: str) -> str:
        """Hash of everything this step is made from."""
        parts: list[Any] = [self._upstream_data(step, source) for source in UPSTREAM[step]]
        if step in PROMPTS:
            path = PROMPTS_DIR / PROMPTS[step]
            parts.append(path.read_text(encoding="utf-8").strip() if path.is_file() else "")
        if step == "analysis":
            used = [item for item in self.active_media() if item.kind in ANALYSIS_MEDIA or item.is_label]
            parts.append(sorted(item.sha256 for item in used))
        if step in POSTS:
            parts.append(sorted(item.sha256 for item in self.active_media() if item.kind in ("logo", "font")))
            parts.append(sorted((path.name, path.read_text(encoding="utf-8").strip())
                                for path in LAYOUTS_DIR.glob("*.html")) if LAYOUTS_DIR.is_dir() else [])
        if step == "check":
            parts.append([fact.model_dump(mode="json") for fact in self.facts()])
        text = json.dumps(parts, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()

    def _upstream_data(self, step: str, source: str) -> Any:
        current = self._current(source)
        if current is None:
            return None
        if source == "plan" and step in POSTS:
            return current["data"]["posts"][POSTS.index(step)]  # a post depends only on its own plan card
        return current["data"]

    def can_run(self, step: str) -> bool:
        return all(self.status(source) == "approved" for source in UPSTREAM[step])

    def status(self, step: str) -> Status:
        current = self._current(step)
        if current is None:
            return "ready" if self.can_run(step) else "locked"
        changed = current["upstream"] != self.upstream_hash(step)
        if changed or any(self.status(source) == "outdated" for source in UPSTREAM[step]):
            return "outdated"
        return "approved" if current["approved"] else "draft"

    def approve(self, step: str) -> None:
        """Approving an outdated step means the user looked and it still holds."""
        current = self._current(step)
        if current is None:
            raise ProjectError("Ovaj korak još nema rezultat.")
        current |= {"approved": True, "upstream": self.upstream_hash(step)}
        _write_json(self.folder(step) / "current.json", current)

    # facts, media, calls

    def facts(self) -> "list[Fact]":
        path = self.root / "facts.json"
        return [Fact.model_validate(item) for item in _read_json(path)] if path.is_file() else []

    def save_facts(self, facts: "list[Fact]") -> None:
        _write_json(self.root / "facts.json", [fact.model_dump(mode="json") for fact in facts])

    def media(self) -> "list[MediaItem]":
        path = self.root / "inputs" / "manifest.json"
        return [MediaItem.model_validate(item) for item in _read_json(path)] if path.is_file() else []

    def active_media(self) -> "list[MediaItem]":
        return [item for item in self.media() if not item.excluded]

    def save_media(self, media: "list[MediaItem]") -> None:
        _write_json(self.root / "inputs" / "manifest.json", [item.model_dump(mode="json") for item in media])

    def log_call(self, record: CallRecord) -> None:
        with (self.root / "calls.jsonl").open("a", encoding="utf-8") as file:
            file.write(record.model_dump_json() + "\n")

    def calls(self) -> "list[CallRecord]":
        path = self.root / "calls.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
        return [CallRecord.model_validate_json(line) for line in lines if line.strip()]
