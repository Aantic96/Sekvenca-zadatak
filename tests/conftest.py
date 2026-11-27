import pytest

import recept.project as project_module
from recept.models import Analysis, Brief, Palette, Plan, PlanPost, Post
from recept.project import Project


def make_brief(**changes) -> Brief:
    data = dict(
        brand_name="Test brend",
        instagram_url="https://www.instagram.com/test/",
        website_url="https://test.example",
        why_brand="Zato što je dobar primjer.",
        audience="Vlasnici pasa",
        goals=["više spremanja"],
        featured_products=["Proizvod A"],
        ideas=[],
        inspiration="",
        avoid_phrases=[],
        font_head=None,
        font_body=None,
    )
    return Brief(**(data | changes))


def make_analysis(**changes) -> Analysis:
    data = dict(
        tone=[],
        themes=[],
        visual_style=[],
        people_products=[],
        palette=Palette(bg="#FFFFFF", ink="#111111", accent="#E91E63", extra=[]),
        dos=[],
        donts=[],
        proposed_facts=[],
        unavailable_sources=[],
        confidence="medium",
    )
    return Analysis(**(data | changes))


def make_plan_post(n: int, **changes) -> PlanPost:
    data = dict(
        id=n,
        goal=f"cilj {n}",
        format="single",
        concept=f"Koncept {n}",
        hook="Udica",
        why_fits="Odgovara tonu.",
        idea_source="ai",
        products=[],
        fact_ids=[],
        media_needed=[],
    )
    return PlanPost(**(data | changes))


def make_plan(**changes_by_post) -> Plan:
    return Plan(posts=[make_plan_post(n, **changes_by_post.get(f"p{n}", {})) for n in (1, 2, 3)])


def make_post(n: int, **changes) -> Post:
    data = dict(
        id=n,
        format="single",
        goal=f"cilj {n}",
        reason="Odgovara tonu.",
        slides=[],
        reel=None,
        caption=f"Opis {n}",
        hashtags=[],
        fact_ids=[],
    )
    return Post(**(data | changes))


@pytest.fixture
def prompts_dir(tmp_path, monkeypatch):
    folder = tmp_path / "prompts"
    folder.mkdir()
    for name in ("analysis", "plan", "post", "check"):
        (folder / f"{name}.md").write_text(f"Uputa {name}\n", encoding="utf-8")
    monkeypatch.setattr(project_module, "PROMPTS_DIR", folder)
    return folder


@pytest.fixture
def project(tmp_path, prompts_dir):
    return Project.create(tmp_path / "projects", "Test")


@pytest.fixture
def approved_through_plan(project):
    for step, obj in (("brief", make_brief()), ("analysis", make_analysis()), ("plan", make_plan())):
        number = project.save_ai(step, obj) if step != "brief" else None
        project.save_current(step, obj, number)
        project.approve(step)
    return project


@pytest.fixture
def approved_through_check(approved_through_plan):
    from recept.models import CheckReport

    project = approved_through_plan
    for n in (1, 2, 3):
        number = project.save_ai(f"post-{n}", make_post(n))
        project.save_current(f"post-{n}", make_post(n), number)
        project.approve(f"post-{n}")
    number = project.save_ai("check", CheckReport(items=[]))
    project.save_current("check", CheckReport(items=[]), number)
    project.approve("check")
    return project
