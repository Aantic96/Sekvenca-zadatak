"""Step 2: brand analysis from screenshots, logo, references, labels and facts."""

from recept.claude import ask as ask_claude
from recept.config import Config
from recept.facts import add_proposed
from recept.media import candidate_colors
from recept.models import Analysis, Brief, Claim, Palette
from recept.project import Project
from recept.steps.common import facts_block, images_for_claude, instructions, json_block, media_line, require, save_run
from recept.claude import data_block

LIMITS = {"instagram": 15, "logo": 1, "reference": 2}
MAX_LABELS = 4


def _evidence_ok(claim: Claim, media_ids: set[str]) -> bool:
    return bool(claim.evidence) and all(e in media_ids or e.startswith(("http://", "https://")) for e in claim.evidence)


SNAP_DISTANCE = 48  # RGB distance under which a color counts as "the same" as a screenshot color


def _rgb(value: str) -> tuple[int, ...]:
    return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))


def _snap(color: str, candidates: list[str]) -> tuple[str, bool]:
    """The nearest screenshot color if it is close; otherwise the color as given, marked as not found."""
    try:
        target = _rgb(color)
    except ValueError:
        return candidates[0], False
    nearest = min(candidates, key=lambda c: sum((a - b) ** 2 for a, b in zip(_rgb(c), target)))
    close = sum((a - b) ** 2 for a, b in zip(_rgb(nearest), target)) ** 0.5 <= SNAP_DISTANCE
    return (nearest, True) if close else (color.upper(), False)


def _confidence_cap(screenshots: int) -> int:
    return 0 if screenshots < 4 else 1 if screenshots < 8 else 2


def run_analysis(project: Project, ask=ask_claude, config: Config | None = None) -> Analysis:
    require(project, "analysis")
    config = config or Config()
    brief = project.load_current("brief", Brief)
    media = project.active_media()
    chosen = []
    for kind, limit in LIMITS.items():
        chosen += [item for item in media if item.kind == kind][:limit]
    chosen += [item for item in media if item.is_label][:MAX_LABELS]
    shots = [item for item in chosen if item.kind == "instagram"]
    colors = candidate_colors([project.root / item.file for item in shots + [i for i in chosen if i.kind == "logo"]], 10)
    image_list = "\n".join(f"Slika {n}: {media_line(item)}" for n, item in enumerate(chosen, start=1))
    prompt = "\n\n".join([
        instructions("analysis"),
        json_block("brief", brief),
        data_block("slike", image_list or "(nema slika)"),
        data_block("kandidati boja", ", ".join(colors) or "(nema)"),
        facts_block(project.facts()),
    ])
    upstream = project.upstream_hash("analysis")
    ids = {item.id for item in media}

    result = ask(prompt, images_for_claude(project, chosen, config), Analysis, step="analysis",
                 project=project, config=config)

    def fix(claims: list[Claim]) -> list[Claim]:
        return [c if _evidence_ok(c, ids) else c.model_copy(update={"kind": "assumption"}) for c in claims]

    palette, notes = result.palette, []
    if colors:
        snapped = {}
        for role in ("bg", "ink", "accent"):
            snapped[role], found = _snap(getattr(palette, role), colors)
            if not found:
                notes.append(Claim(text=f"Boja {snapped[role]} ({role}) nije pronađena na snimkama zaslona; provjeri je.",
                                   kind="assumption", evidence=[]))
        extra = [color for color, found in (_snap(c, colors) for c in palette.extra) if found]
        palette = Palette(extra=list(dict.fromkeys(extra)), **snapped)
    levels = ["low", "medium", "high"]
    confidence = levels[min(levels.index(result.confidence), _confidence_cap(len(shots)))]
    proposed = [p for p in result.proposed_facts if p.media_id in ids]
    result = result.model_copy(update={
        "tone": fix(result.tone), "themes": fix(result.themes),
        "people_products": fix(result.people_products), "palette": palette, "confidence": confidence,
        "visual_style": fix(result.visual_style) + notes,
        "proposed_facts": proposed,
    })
    add_proposed(project, proposed)
    save_run(project, "analysis", result, upstream)
    return result
