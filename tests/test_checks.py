import json
import zipfile

import pytest

from fake_ask import FakeAsk
from helpers import Shop, product
from recept.checks import ClaudeReview, ReviewItem, bad_numbers, run_code_checks
from recept.export import export_zip
from recept.models import CheckItem, CheckReport, Post
from recept.project import ProjectError
from recept.steps.check import run_check, set_override
from recept.steps.posts import run_post, save_edit
from test_posts import ANSWERS, by_step, planned, renderer, slide  # noqa: F401  (fixtures)

FACTS = ["Kumstvo košta 19,00 € mjesečno.", "98% mesa u sastavu, 40g"]
OK = ClaudeReview(items=[ReviewItem(post_id=None, status="pass", message="U redu.")])


@pytest.mark.parametrize("text,bad", [
    ("Subota, 7:00.", []), ("Samo 4,99 €", ["4,99"]), ("98% mesa", []), ("99% mesa", ["99"]),
    ("Kumstvo od 19 €", []), ("Slajd 4/8", []), ("1.234,50 €", ["1.234,50"]), ("Bez brojeva.", []),
])
def test_numbers_need_facts(text, bad):  # noqa: F811
    assert bad_numbers(text, FACTS) == bad


@pytest.fixture
def made(planned, renderer):  # noqa: F811
    for n in (1, 2, 3):
        run_post(planned, n, ask=FakeAsk(by_step), renderer=renderer)
    return planned


def kinds(items, status="fail"):
    return {item.id.split(":")[0] for item in items if item.status == status}


def edit(project, n, renderer, **slide_changes):  # noqa: F811
    post = project.load_current(f"post-{n}", Post)
    slides = [post.slides[0].model_copy(update=slide_changes), *post.slides[1:]]
    save_edit(project, n, post.model_copy(update={"slides": slides}), renderer=renderer)


def test_overlay_text_is_judged_as_large_text(made):
    rows = json.loads((made.folder("post-2") / "render" / "results.json").read_text())["files"]
    assert [r["kind"] for r in rows] == ["overlay", "overlay", "slide"]


def test_clean_posts_pass_code_checks(made):
    assert kinds(run_code_checks(made)) == set()


def test_disease_word_fails(made, renderer):  # noqa: F811
    edit(made, 3, renderer, body="Liječi anksioznost.")
    assert "claims" in kinds(run_code_checks(made))


def test_avoided_phrase_fails(made, renderer):  # noqa: F811
    from conftest import make_brief

    made.save_current("brief", make_brief(avoid_phrases=["najbolji"]), None)
    made.approve("brief")
    edit(made, 3, renderer, body="Najbolji keksi.")
    assert "avoid" in kinds(run_code_checks(made))


def test_number_without_fact_fails_and_with_fact_passes(made, renderer):  # noqa: F811
    edit(made, 1, renderer, body="Kumstvo od 19 €.")
    assert "numbers" in kinds(run_code_checks(made))
    edit(made, 1, renderer, body="Kumstvo od 19 €.", fact_ids=["F01"])
    assert "numbers" not in kinds(run_code_checks(made))


def test_overflow_fails(made, renderer):  # noqa: F811
    edit(made, 3, renderer, headline="riječ " * 80)
    assert "fit" in kinds(run_code_checks(made))


def test_missing_alt_text_fails(made, renderer):  # noqa: F811
    edit(made, 1, renderer, alt_text="")
    assert "alt" in kinds(run_code_checks(made))


def test_media_without_source_fails(made):
    media = made.media()
    media[0] = media[0].model_copy(update={"source_url": None, "license_note": None})
    made.save_media(media)
    assert "license" in kinds(run_code_checks(made))


def test_wrong_product_name_case_warns(made, renderer):  # noqa: F811
    from recept.facts import add_user_fact

    facts = made.facts()
    made.save_facts(facts)
    add_user_fact(made, "Naziv proizvoda: Apipet Chews Zen", None)
    edit(made, 3, renderer, body="Probaj apipet chews zen.")
    assert "product_name" in kinds(run_code_checks(made), "warn")


def test_check_merges_claude_review_and_saves(made, renderer):  # noqa: F811
    approve_posts(made)
    review = ClaudeReview(items=[ReviewItem(post_id=2, status="warn", message="Ton je preozbiljan.")])
    report = run_check(made, ask=FakeAsk(review), refresh=False, renderer=renderer)
    assert any(i.source == "claude" and i.post_id == 2 for i in report.items)
    assert made.load_current("check", CheckReport) == report and made.status("check") == "draft"


def test_check_needs_approved_posts(made, renderer):  # noqa: F811
    made.save_current("post-1", made.load_current("post-1", Post), 1)
    with pytest.raises(ProjectError):
        run_check(made, ask=FakeAsk(OK), refresh=False, renderer=renderer)


def approve_posts(project):
    for n in (1, 2, 3):
        project.approve(f"post-{n}")


def test_changed_price_is_flagged(made, renderer, tmp_path):  # noqa: F811
    from recept.shopify import fetch_catalog, import_products

    shop = Shop([product(handle="kumstvo", title="Kumstvo", price="19.00")])
    catalog = fetch_catalog("https://www.apipet.eu", tmp_path / "a", shop.client(), sleep=lambda s: None)
    imported = import_products(made, catalog, ["kumstvo"], shop.client(), sleep=lambda s: None, photos=False)
    price = next(f for f in imported if f.text.startswith("Cijena"))
    edit(made, 1, renderer, body="Kumstvo od 19 €.", fact_ids=[price.id])
    approve_posts(made)
    assert "numbers" not in kinds(run_check(made, ask=FakeAsk(OK), refresh=False, renderer=renderer).items)
    newer = Shop([product(handle="kumstvo", title="Kumstvo", price="21.00")])
    report = run_check(made, ask=FakeAsk(OK), refresh=True, client=newer.client(), sleep=lambda s: None,
                       renderer=renderer)
    assert "numbers" in kinds(report.items)


def test_refresh_failure_is_a_warning(made, renderer):  # noqa: F811
    from recept.facts import add_user_fact

    approve_posts(made)
    facts = made.facts()
    made.save_facts([*facts])
    add_user_fact(made, "x", None)
    blocked = Shop(status=429)
    made.save_facts([f.model_copy(update={"source_type": "product_import", "product_handle": "kumstvo",
                                          "source": "https://www.apipet.eu/products/kumstvo"}) for f in made.facts()])
    report = run_check(made, ask=FakeAsk(OK), refresh=True, client=blocked.client(), sleep=lambda s: None,
                       renderer=renderer)
    assert "prices" in kinds(report.items, "warn")


def test_failed_check_does_not_block_export(made, renderer):  # noqa: F811
    """Findings inform; the person approving decides. The ZIP still shows what was left open."""
    edit(made, 3, renderer, body="Liječi sve.")
    approve_posts(made)
    run_check(made, ask=FakeAsk(OK), refresh=False, renderer=renderer)
    made.approve("check")
    with zipfile.ZipFile(export_zip(made)) as archive:
        report = json.loads(archive.read("provjera.json"))
    assert any(item["status"] == "fail" and not item["override_reason"] for item in report["data"]["items"])


def test_override_survives_a_rerun(made, renderer):  # noqa: F811
    edit(made, 3, renderer, body="Liječi sve.")
    approve_posts(made)
    item = next(i for i in run_check(made, ask=FakeAsk(OK), refresh=False, renderer=renderer).items if i.status == "fail")
    set_override(made, item.id, "Razlog.")
    again = run_check(made, ask=FakeAsk(OK), refresh=False, renderer=renderer)
    assert next(i for i in again.items if i.id == item.id).override_reason == "Razlog."


def finished(project, renderer):  # noqa: F811
    approve_posts(project)
    run_check(project, ask=FakeAsk(OK), refresh=False, renderer=renderer)
    project.approve("check")
    return project


def test_export_needs_approved_check(made):
    approve_posts(made)
    with pytest.raises(ProjectError):
        export_zip(made)


def test_zip_has_everything(made, renderer):  # noqa: F811
    path = export_zip(finished(made, renderer))
    names = set(zipfile.ZipFile(path).namelist())
    assert {"objava-1/01.png", "objava-1/03.png", "objava-2/reel.mp4", "objava-2/cover.png", "objava-3/01.png",
            "objave.md", "cinjenice.json", "promptovi/post.md", "provjera.json", "brief.json", "analiza.json",
            "plan.json", "izvori.md", "pozivi.jsonl", "vrijeme.md", "ai-verzije/plan/ai-1.json", "tvoje-verzije/post-1.json",
            "ulazi/manifest.json"} <= names
    assert not any(n.startswith("objava-2/overlay") or n.endswith("results.json") for n in names)
    text = zipfile.ZipFile(path).read("objave.md").decode()
    assert "## Objava 1" in text and "Opis prve objave" in text and "#apipet" in text


def test_posts_summary_says_which_file_goes_where(made, renderer):  # noqa: F811
    text = zipfile.ZipFile(export_zip(finished(made, renderer))).read("objave.md").decode()
    overview = text.split("## Objava 1")[0]
    assert "## Kako objaviti" in overview
    assert "**Objava 1 · karusel, 3 slajda (1080 × 1350 px):** objava-1/01.png do objava-1/03.png, tim redom." in overview
    assert "**Objava 2 · reel (1080 × 1920 px):** video objava-2/reel.mp4, naslovna slika objava-2/cover.png." in overview
    assert "**Objava 3 · jedna slika (1080 × 1350 px):** objava-3/01.png." in overview
    assert "## Objava 1 · karusel" in text and "carousel" not in text


def test_zip_has_no_secrets_or_absolute_paths(made, renderer):  # noqa: F811
    path = export_zip(finished(made, renderer))
    archive = zipfile.ZipFile(path)
    for name in archive.namelist():
        if name.endswith((".json", ".md", ".jsonl", ".txt")):
            text = archive.read(name).decode()
            assert str(made.root) not in text and "/Users/" not in text and "sk-ant-" not in text, name



def test_check_rerenders_posts_before_checking(made, renderer):  # noqa: F811
    from conftest import make_analysis

    before = (made.folder("post-1") / "render" / "01.png").read_bytes()
    made.save_current("analysis", make_analysis(palette={"bg": "#112233", "ink": "#FFFFFF", "accent": "#FFCC00",
                                                         "extra": []}), 1)
    for step in ("analysis", "plan", "post-1", "post-2", "post-3"):
        made.approve(step)
    run_check(made, ask=FakeAsk(OK), refresh=False, renderer=renderer)
    assert (made.folder("post-1") / "render" / "01.png").read_bytes() != before


def test_zip_keeps_the_users_earlier_versions(made, renderer):  # noqa: F811
    edit(made, 1, renderer, headline="Moj naslov")
    run_post(made, 1, ask=FakeAsk(by_step), renderer=renderer)
    names = set(zipfile.ZipFile(export_zip(finished(made, renderer))).namelist())
    assert "tvoje-verzije/post-1/user-1.json" in names


def test_brief_font_without_a_file_warns(made):
    from conftest import make_brief
    from helpers import font_bytes
    from recept.media import add_font

    add_font(made, "Test.ttf", font_bytes(family="Test"), license_note="OFL")
    made.save_current("brief", make_brief(font_head="Bakbak Onee", font_body="test"), None)
    items = [item for item in run_code_checks(made) if item.id.startswith("font:")]
    assert [(item.status, item.post_id) for item in items] == [("warn", None)] and "Bakbak Onee" in items[0].message

