from datetime import date, datetime

import pytest

from conftest import make_analysis, make_brief, make_plan, make_post
from recept.models import Brief, CallRecord, Fact, MediaItem, Plan
from recept.project import Project, ProjectError, safe_filename, slugify


def media(id="M01", kind="instagram", sha="a" * 64, **changes):
    data = dict(id=id, kind=kind, file=f"inputs/{kind}/{id}.png", sha256=sha, source_url=None,
                license_note=None, width=100, height=100)
    return MediaItem(**(data | changes))


def fact(id="F01", text="Cijena je 5,50 €"):
    return Fact(id=id, text=text, kind="verified", source_type="product_import",
                source="https://test.example/products/a", checked_on=date(2026, 11, 25))


# names

def test_slugs_are_safe_and_unique(tmp_path):
    a = Project.create(tmp_path, "Čaša & Đir")
    b = Project.create(tmp_path, "Čaša & Đir")
    assert a.root.name == "casa-dir" and b.root.name == "casa-dir-2"
    assert a.name == b.name == "Čaša & Đir"


@pytest.mark.parametrize("name,slug", [("ŽŠČĆĐ", "zsccd"), ("  a  b ", "a-b"), ("🐶", "projekt"),
                                       ("../../etc", "etc"), ("x" * 200, "x" * 60)])
def test_slugify(name, slug):
    assert slugify(name) == slug


def test_filenames_are_safe_and_do_not_collide(tmp_path):
    first = safe_filename("Čaša 1.PNG", tmp_path)
    (tmp_path / first).touch()
    assert first == "casa-1.png" and safe_filename("čaša 1.png", tmp_path) == "casa-1-2.png"
    assert safe_filename("../../x.jpg", tmp_path) == "x.jpg"


# opening

def test_reopened_project_keeps_everything(tmp_path, prompts_dir):
    Project.create(tmp_path, "Test").save_current("brief", make_brief(), None)
    assert Project.open(tmp_path, "test").load_current("brief", Brief) == make_brief()


@pytest.mark.parametrize("slug", ["missing", "..", "../x", "", "Test"])
def test_bad_slug_is_refused(tmp_path, slug):
    Project.create(tmp_path / "projects", "Test")
    with pytest.raises(ProjectError):
        Project.open(tmp_path / "projects", slug)


def test_list_skips_other_folders(tmp_path):
    Project.create(tmp_path, "B")
    Project.create(tmp_path, "A")
    (tmp_path / "not-a-project").mkdir()
    assert [p.name for p in Project.list(tmp_path)] == ["A", "B"]
    assert Project.list(tmp_path / "missing") == []


# versions

def test_ai_versions_are_kept(project):
    other = make_plan(p1={"concept": "Drugi"})
    assert project.save_ai("plan", make_plan()) == 1 and project.save_ai("plan", other) == 2
    assert project.load_ai("plan", 1, Plan) == make_plan() and project.load_ai("plan", 2, Plan) == other
    assert project.ai_versions("plan") == [1, 2]


def test_edit_keeps_the_ai_version_and_remembers_it(project):
    n = project.save_ai("plan", make_plan())
    edited = make_plan(p1={"hook": "Moja udica"})
    project.save_current("plan", edited, n)
    assert project.load_current("plan", Plan) == edited
    assert project.load_ai("plan", n, Plan) == make_plan() and project.current_from_ai("plan") == n


def test_missing_step_loads_as_none(project):
    assert project.load_current("plan", Plan) is None and project.current_from_ai("plan") is None


# status

def test_step_is_locked_until_previous_is_approved(project):
    assert project.status("brief") == "ready" and project.status("plan") == "locked"
    project.save_current("brief", make_brief(), None)
    assert project.status("brief") == "draft" and not project.can_run("analysis")
    project.approve("brief")
    assert project.status("analysis") == "ready" and project.can_run("analysis")


def test_empty_step_cannot_be_approved(project):
    with pytest.raises(ProjectError):
        project.approve("plan")


def test_editing_approved_step_needs_new_approval(approved_through_plan):
    p = approved_through_plan
    p.save_current("plan", make_plan(p2={"hook": "Novo"}), 1)
    assert p.status("plan") == "draft"


def test_saving_the_same_content_keeps_approval(approved_through_plan):
    approved_through_plan.save_current("plan", make_plan(), 1)
    assert approved_through_plan.status("plan") == "approved"


def test_editing_brief_marks_later_steps_outdated(approved_through_plan):
    p = approved_through_plan
    p.save_current("brief", make_brief(audience="Vlasnici mačaka"), None)
    assert p.status("analysis") == "outdated" and p.status("plan") == "outdated"
    assert p.load_current("plan", Plan) == make_plan()


def test_outdated_spreads_to_the_end(approved_through_check):
    p = approved_through_check
    p.save_current("brief", make_brief(audience="Vlasnici mačaka"), None)
    assert p.status("post-1") == p.status("check") == "outdated"


def test_editing_one_plan_card_leaves_other_posts_alone(approved_through_check):
    p = approved_through_check
    p.save_current("plan", make_plan(p2={"hook": "Novo"}), 1)
    p.approve("plan")
    assert p.status("post-2") == "outdated"
    assert p.status("post-1") == p.status("post-3") == "approved"
    assert p.status("check") == "outdated"


def test_changed_prompt_marks_step_outdated(approved_through_plan, prompts_dir):
    (prompts_dir / "plan.md").write_text("Nova uputa", encoding="utf-8")
    assert approved_through_plan.status("plan") == "outdated"
    assert approved_through_plan.status("analysis") == "approved"


def test_line_endings_do_not_mark_step_outdated(approved_through_plan, prompts_dir):
    (prompts_dir / "plan.md").write_bytes(b"Uputa plan\r\n")
    assert approved_through_plan.status("plan") == "approved"


def test_approving_outdated_step_accepts_it(approved_through_plan):
    p = approved_through_plan
    p.save_current("brief", make_brief(audience="Vlasnici mačaka"), None)
    for step in ("brief", "analysis", "plan"):
        p.approve(step)
    assert p.status("plan") == "approved"


def test_result_of_a_run_started_before_an_edit_is_outdated(approved_through_plan):
    p = approved_through_plan
    n = p.save_ai("plan", make_plan())
    p.save_current("analysis", make_analysis(confidence="low"), 1)
    p.save_current("plan", make_plan(), n)
    assert p.status("plan") == "outdated"


def test_new_screenshot_outdates_analysis_but_new_stock_clip_does_not(approved_through_plan):
    p = approved_through_plan
    p.save_media([media("M01", kind="media")])
    assert p.status("analysis") == "approved"
    p.save_media([media("M01", kind="media"), media("M02", kind="instagram")])
    assert p.status("analysis") == "outdated"


def test_changed_facts_outdate_only_the_check(approved_through_check):
    p = approved_through_check
    p.save_facts([fact()])
    assert p.status("check") == "outdated" and p.status("post-1") == "approved"


# facts, media, calls

def test_facts_and_media_round_trip(project):
    project.save_facts([fact()])
    project.save_media([media()])
    assert project.facts() == [fact()] and project.media() == [media()]


def test_calls_are_appended(project):
    record = CallRecord(step="plan", model="sonnet", prompt_sha="x", started_at=datetime(2026, 11, 25, 12),
                        duration_s=1.5, input_tokens=10, output_tokens=5, result="ok")
    project.log_call(record)
    project.log_call(record)
    assert project.calls() == [record, record]


def test_interrupted_write_keeps_the_old_file(project, monkeypatch):
    project.save_current("brief", make_brief(), None)
    import recept.project as module

    def broken(*args):
        raise OSError("disk full")

    monkeypatch.setattr(module.os, "replace", broken)
    with pytest.raises(OSError):
        project.save_current("brief", make_brief(audience="x"), None)
    monkeypatch.undo()
    assert project.load_current("brief", Brief) == make_brief()
    assert not list(project.root.rglob("*.tmp"))


# review fixes

def test_rerun_keeps_the_users_edit(project):
    project.save_current("plan", make_plan(), project.save_ai("plan", make_plan()))
    edited = make_plan(p1={"hook": "Moja udica"})
    project.save_current("plan", edited, 1)
    project.save_current("plan", make_plan(p2={"hook": "AI 2"}), project.save_ai("plan", make_plan(p2={"hook": "AI 2"})))
    assert project.user_versions("plan") == [1] and project.load_user("plan", 1, Plan) == edited


def test_unedited_ai_version_is_not_archived(project):
    project.save_current("plan", make_plan(), project.save_ai("plan", make_plan()))
    project.save_current("plan", make_plan(p1={"hook": "x"}), project.save_ai("plan", make_plan(p1={"hook": "x"})))
    assert project.user_versions("plan") == []


def test_excluded_media_is_kept_but_inactive(project):
    project.save_media([media("M01"), media("M02").model_copy(update={"excluded": True})])
    assert [m.id for m in project.active_media()] == ["M01"] and len(project.media()) == 2


def test_logo_font_or_layout_change_outdates_posts(approved_through_check, tmp_path, monkeypatch):
    import recept.project as module

    layouts = tmp_path / "layouts"
    layouts.mkdir()
    (layouts / "cover.html").write_text("a", encoding="utf-8")
    monkeypatch.setattr(module, "LAYOUTS_DIR", layouts)
    p = approved_through_check
    for n in (1, 2, 3):
        p.approve(f"post-{n}")
    (layouts / "cover.html").write_text("b", encoding="utf-8")
    assert p.status("post-1") == "outdated"
    for n in (1, 2, 3):
        p.approve(f"post-{n}")
    p.save_media([media("M05", kind="logo", sha="c" * 64)])
    assert p.status("post-2") == "outdated"
