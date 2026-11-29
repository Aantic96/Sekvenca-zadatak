import threading
import time

import pytest
from fastapi.testclient import TestClient

from conftest import make_analysis, make_brief, make_plan
from fake_ask import FakeAsk
from helpers import image_bytes
from recept.claude import Preflight
from recept.models import Brief, Plan, Post
from recept.project import Project
from recept.web.app import create_app

READY = Preflight(installed=True, signed_in=True, auth_method="claude.ai", plan="pro", api_key_set=False, version="2")
KEY = Preflight(installed=True, signed_in=True, auth_method="claude.ai", plan="pro", api_key_set=True, version="2")
OUT = Preflight(installed=True, signed_in=False, auth_method=None, plan=None, api_key_set=False, version="2")


def no_preflight():
    raise AssertionError("Claude must not be checked when only viewing pages")


def client_for(base, ask=None, preflight=lambda: READY):
    app = create_app(base, ask=ask or FakeAsk(make_analysis()), preflight_fn=preflight,
                     allowed_hosts=("127.0.0.1", "localhost", "testserver"))
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def base(project):
    return project.root.parent


def approve_brief(project):
    project.save_current("brief", make_brief(), None)
    project.approve("brief")


def wait_idle(client, slug="test", seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if not client.get(f"/p/{slug}/job").json()["running"]:
            return client.get(f"/p/{slug}/job").json()
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_home_lists_projects_and_creates_one(base):
    client = client_for(base)
    assert "Test" in client.get("/").text
    response = client.post("/new", data={"name": "Novi brend"})
    assert response.status_code == 303 and response.headers["location"] == "/p/novi-brend/brief"
    assert Project.open(base, "novi-brend").name == "Novi brend"


def test_brief_is_saved_and_approved(base, project):
    client = client_for(base)
    form = {"brand_name": "Apipet", "instagram_url": "https://www.instagram.com/apipet.eu/",
            "website_url": "https://www.apipet.eu", "why_brand": "Razlog", "audience": "Vlasnici pasa",
            "goals": "spremanja\nkomentari", "featured_products": "Apipet Chews Zen", "idea_1": "Apikumstvo",
            "idea_2": "", "idea_3": "Meme", "inspiration": "", "avoid_phrases": "", "font_head": "Bakbak One",
            "font_body": "", "action": "approve"}
    assert client.post("/p/test/brief", data=form).status_code == 303
    brief = project.load_current("brief", Brief)
    assert brief.goals == ["spremanja", "komentari"] and brief.ideas == ["Apikumstvo", "Meme"]
    assert brief.font_body is None and project.status("brief") == "approved"


def test_upload_is_listed(base, project):
    client = client_for(base)
    files = [("files", ("objava.png", image_bytes(fmt="PNG"), "image/png"))]
    response = client.post("/p/test/upload", data={"kind": "instagram", "source_url": "https://x/p/1"}, files=files)
    assert response.status_code == 303 and project.media()[0].kind == "instagram"
    assert "objava.png" in client.get("/p/test/brief").text


def test_bad_upload_shows_croatian_message(base):
    client = client_for(base)
    files = [("files", ("a.heic", b"\x00\x00\x00\x18ftypheic" + b"\x00" * 40, "image/heic"))]
    response = client.post("/p/test/upload", data={"kind": "media"}, files=files)
    assert "JPG" in client.get(response.headers["location"]).text


def test_second_run_is_ignored(base, project):
    approve_brief(project)
    release = threading.Event()

    def slow(step):
        release.wait(10)
        return make_analysis()

    client = client_for(base, ask=FakeAsk(slow))
    assert client.post("/p/test/run/analysis").status_code == 303
    assert client.post("/p/test/run/analysis").status_code == 409
    release.set()
    assert wait_idle(client)["status"] == "done" and project.status("analysis") == "draft"


def test_failed_run_shows_the_reason(base, project):
    approve_brief(project)
    client = client_for(base, ask=FakeAsk(make_analysis(), fail_on={"analysis"}))
    client.post("/p/test/run/analysis")
    assert wait_idle(client)["status"] == "error"
    assert "limit" in client.get("/p/test/analiza").text.lower()


def test_signed_out_claude_is_explained_before_running(base, project):
    approve_brief(project)
    response = client_for(base, preflight=lambda: OUT).post("/p/test/run/analysis")
    assert response.status_code == 200 and "prijav" in response.text.lower()


def test_api_key_needs_confirmation(base, project):
    approve_brief(project)
    client = client_for(base, preflight=lambda: KEY)
    response = client.post("/p/test/run/analysis")
    assert response.status_code == 200 and "ANTHROPIC_API_KEY" in response.text and "confirm_key" in response.text
    assert client.post("/p/test/run/analysis", data={"confirm_key": "1"}).status_code == 303
    wait_idle(client)


def test_foreign_origin_is_refused(base):
    client = client_for(base)
    assert client.post("/new", data={"name": "x"}, headers={"origin": "https://evil.example"}).status_code == 403
    assert client.post("/new", data={"name": "x"}, headers={"origin": "http://127.0.0.1:8000"}).status_code == 303


def test_foreign_host_is_refused(base):
    assert client_for(base).get("/", headers={"host": "evil.example"}).status_code == 403


@pytest.mark.parametrize("path", ["/p/..%2f..%2fetc/brief", "/p/nema/brief", "/p/test/file/../../../etc/passwd",
                                  "/p/test/file/%2e%2e/%2e%2e/project.json", "/p/test/nepostoji"])
def test_path_tricks_are_refused(base, path):
    assert client_for(base).get(path).status_code == 404


def test_files_of_another_project_cannot_be_read(base):
    Project.create(base, "Drugi")
    client = client_for(base)
    assert client.get("/p/drugi/file/project.json").status_code == 200
    assert client.get("/p/test/file/%2e%2e/drugi/project.json").status_code == 404


def test_locked_step_explains_why(base):
    assert "Najprije odobri" in client_for(base).get("/p/test/plan").text


def test_plan_edit_is_saved(base, project):
    approve_brief(project)
    for step, value in (("analysis", make_analysis()), ("plan", make_plan())):
        n = project.save_ai(step, value)
        project.save_current(step, value, n)
    project.approve("analysis")
    form = {f"p{n}_{field}": getattr(make_plan().posts[n - 1], field)
            for n in (1, 2, 3) for field in ("goal", "format", "concept", "hook", "why_fits")}
    form |= {f"p{n}_{field}": "" for n in (1, 2, 3) for field in ("products", "fact_ids", "media_needed")}
    form["p2_hook"] = "Moja udica"
    assert client_for(base).post("/p/test/plan", data=form).status_code == 303
    assert project.load_current("plan", Plan).posts[1].hook == "Moja udica" and project.current_from_ai("plan") == 1


STEPS = ["brief", "analiza", "plan", "izrada", "provjera"]


def test_finished_project_opens_without_claude(made_project):
    client = client_for(made_project.root.parent, preflight=no_preflight)
    for step in STEPS:
        page = client.get(f"/p/{made_project.root.name}/{step}")
        assert page.status_code == 200, step
    assert "01.png" in client.get(f"/p/{made_project.root.name}/izrada").text
    image = client.get(f"/p/{made_project.root.name}/file/4-posts/post-1/render/01.png")
    assert image.status_code == 200 and image.headers["content-type"] == "image/png"


def test_post_edit_rerenders(made_project):
    client = client_for(made_project.root.parent)
    post = made_project.load_current("post-3", Post)
    form = {"caption": post.caption, "hashtags": "apipet psi", "fact_ids": ""}
    for field in ("layout", "kicker", "body", "cta", "media_id", "background", "alt_text"):
        form[f"s0_{field}"] = getattr(post.slides[0], field) or ""
    form["s0_headline"] = "Subota, 7:00."
    form["s0_fact_ids"] = ""
    response = client.post(f"/p/{made_project.root.name}/izrada/3", data=form)
    assert response.status_code == 303
    assert made_project.load_current("post-3", Post).slides[0].headline == "Subota, 7:00."
    assert made_project.load_current("post-3", Post).hashtags == ["apipet", "psi"]


def test_post_goal_and_reasoning_can_be_edited(made_project):
    """They go into objave.md, so a reasoning that a later edit made untrue must be fixable."""
    client = client_for(made_project.root.parent)
    post = made_project.load_current("post-3", Post)
    form = {"caption": post.caption, "hashtags": "", "fact_ids": "", "goal": "Komentari i označavanja.",
            "reason": "Fotografija psa na krevetu dodana je ručno."}
    for field in ("layout", "kicker", "headline", "body", "cta", "media_id", "background", "alt_text"):
        form[f"s0_{field}"] = getattr(post.slides[0], field) or ""
    form["s0_fact_ids"] = ""
    page = client.get(f"/p/{made_project.root.name}/izrada").text
    assert 'name="goal"' in page and 'name="reason"' in page
    client.post(f"/p/{made_project.root.name}/izrada/3", data=form)
    saved = made_project.load_current("post-3", Post)
    assert (saved.goal, saved.reason) == ("Komentari i označavanja.", "Fotografija psa na krevetu dodana je ručno.")
    del form["goal"], form["reason"]  # an older form without the fields keeps them
    client.post(f"/p/{made_project.root.name}/izrada/3", data=form)
    assert made_project.load_current("post-3", Post).reason == "Fotografija psa na krevetu dodana je ručno."


def test_override_and_export(made_project, renderer):  # noqa: F811
    from recept.steps.check import run_check
    from test_checks import OK

    slug = made_project.root.name
    for n in (1, 2, 3):
        made_project.approve(f"post-{n}")
    run_check(made_project, ask=FakeAsk(OK), refresh=False, renderer=renderer)
    client = client_for(made_project.root.parent)
    assert client.post(f"/p/{slug}/provjera/approve").status_code == 303
    response = client.post(f"/p/{slug}/export")
    assert response.status_code == 303
    download = client.get(response.headers["location"])
    assert download.status_code == 200 and download.content[:2] == b"PK"


@pytest.fixture
def made_project(planned, renderer):  # noqa: F811
    from test_posts import by_step
    from recept.steps.posts import run_post

    for n in (1, 2, 3):
        run_post(planned, n, ask=FakeAsk(by_step), renderer=renderer)
    return planned


from test_posts import planned, renderer  # noqa: E402,F401  (fixtures)



def test_changes_are_refused_while_a_step_runs(base, project):
    approve_brief(project)
    release = threading.Event()

    def slow(step):
        release.wait(10)
        return make_analysis()

    client = client_for(base, ask=FakeAsk(slow))
    client.post("/p/test/run/analysis")
    files = [("files", ("objava.png", image_bytes(fmt="PNG"), "image/png"))]
    response = client.post("/p/test/upload", data={"kind": "instagram"}, files=files)
    assert response.status_code == 303 and "err=" in response.headers["location"] and project.media() == []
    release.set()
    wait_idle(client)
    assert client.post("/p/test/upload", data={"kind": "instagram"}, files=files).status_code == 303
    assert len(project.media()) == 1


def test_media_can_be_excluded_and_restored(base, project):
    client = client_for(base)
    client.post("/p/test/upload", data={"kind": "instagram"}, files=[("files", ("a.png", image_bytes(fmt="PNG"), "image/png"))])
    client.post("/p/test/media/M01/exclude")
    assert project.media()[0].excluded and project.active_media() == []
    client.post("/p/test/media/M01/exclude")
    assert not project.media()[0].excluded


def test_style_change_rerenders_on_approval_and_marks_the_check_outdated(made_project, renderer):  # noqa: F811
    from conftest import make_analysis
    from recept.steps.check import run_check
    from test_checks import OK

    slug, client = made_project.root.name, client_for(made_project.root.parent)
    for n in (1, 2, 3):
        made_project.approve(f"post-{n}")
    run_check(made_project, ask=FakeAsk(OK), refresh=False, renderer=renderer)
    made_project.approve("check")
    before = (made_project.folder("post-1") / "render" / "01.png").read_bytes()
    dark = make_analysis(palette={"bg": "#112233", "ink": "#FFFFFF", "accent": "#FFCC00", "extra": []})
    made_project.save_current("analysis", dark, 1)
    made_project.approve("analysis")
    for n in (1, 2, 3):
        assert client.post(f"/p/{slug}/approve/post-{n}").status_code == 303
    assert (made_project.folder("post-1") / "render" / "01.png").read_bytes() != before
    assert made_project.status("check") == "outdated"
    assert "promijenile nakon provjere" in client.get(f"/p/{slug}/provjera").text


def test_post_edited_after_the_check_can_be_exported_without_a_new_check(made_project, renderer):  # noqa: F811
    """Re-checking is the user's choice: e.g. a dog's photo swapped after the check."""
    from recept.steps.check import run_check
    from recept.steps.posts import save_edit
    from test_checks import OK

    slug, client = made_project.root.name, client_for(made_project.root.parent)
    for n in (1, 2, 3):
        made_project.approve(f"post-{n}")
    run_check(made_project, ask=FakeAsk(OK), refresh=False, renderer=renderer)
    post = made_project.load_current("post-1", Post)
    swapped = [post.slides[0].model_copy(update={"media_id": "M02"}), *post.slides[1:]]
    save_edit(made_project, 1, post.model_copy(update={"slides": swapped}), renderer=renderer)
    assert client.post(f"/p/{slug}/approve/post-1").status_code == 303
    assert made_project.status("check") == "outdated"
    assert "promijenile nakon provjere" in client.get(f"/p/{slug}/provjera").text
    response = client.post(f"/p/{slug}/provjera/approve")
    assert "/file/export/" in response.headers["location"] and made_project.status("check") == "approved"


def test_slide_photo_is_shown_and_can_be_picked_by_its_picture(made_project):
    import io

    from PIL import Image

    slug, client = made_project.root.name, client_for(made_project.root.parent)
    chosen = made_project.load_current("post-1", Post).slides[0].media_id
    page = client.get(f"/p/{slug}/izrada").text
    assert f'class="preview" src="/p/{slug}/thumb/{chosen}"' in page
    assert f'data-pick="{chosen}"' in page
    thumb = client.get(f"/p/{slug}/thumb/{chosen}")
    assert thumb.status_code == 200 and thumb.headers["content-type"] == "image/jpeg"
    assert max(Image.open(io.BytesIO(thumb.content)).size) <= 240
    assert client.get(f"/p/{slug}/thumb/M99").status_code == 404


def test_failures_are_listed_first(base, project):
    from recept.models import CheckItem, CheckReport

    items = [CheckItem(id=f"x:1:{status}", source="code", status=status, message=f"NALAZ-{status}", post_id=1)
             for status in ("pass", "warn", "fail")]
    project.save_current("check", CheckReport(items=items), None)
    html = client_for(base, preflight=no_preflight).get("/p/test/provjera").text
    assert html.index("NALAZ-fail") < html.index("NALAZ-warn") < html.index("NALAZ-pass")


def test_running_step_is_named_in_croatian(base, project):
    approve_brief(project)
    release = threading.Event()

    def slow(step):
        release.wait(10)
        return make_analysis()

    client = client_for(base, ask=FakeAsk(slow))
    client.post("/p/test/run/analysis")
    try:
        assert "Izvodi se: analiza." in client.get("/p/test/analiza").text
        refused = client.post("/p/test/fact", data={"text": "Nešto"}, headers={"referer": "http://testserver/p/test/brief"})
        assert "(analiza)" in client.get(refused.headers["location"]).text
    finally:
        release.set()
        wait_idle(client)


def test_product_photo_can_be_linked_to_a_product(base, project):
    from datetime import date

    from recept.models import Fact

    project.save_facts([Fact(id="F01", text="Naziv proizvoda: ApiBites Sardina", kind="verified",
                             source_type="product_import", source="https://test.example/products/apibites-sardina",
                             checked_on=date.today(), product_handle="apibites-sardina")])
    project.save_current("brief", make_brief(featured_products=["Apipet Chews Zen"]), None)
    client = client_for(base, preflight=no_preflight)
    html = client.get("/p/test/brief").text
    assert '<option value="apibites-sardina">' in html and '<option value="apipet-chews-zen">' in html
    files = [("files", ("zen.jpg", image_bytes(), "image/jpeg"))]
    client.post("/p/test/upload", data={"kind": "product", "product_handle": "Apipet Chews Zen"}, files=files)
    assert project.media()[0].product_handle == "apipet-chews-zen"
    client.post("/p/test/media/M01", data={"source_url": "", "license_note": "Vlastita", "product_handle": "apibites-sardina"})
    assert project.media()[0].product_handle == "apibites-sardina"
    client.post("/p/test/media/M01", data={"source_url": "", "license_note": "Vlastita"})  # a form without the field
    assert project.media()[0].product_handle == "apibites-sardina"


def test_brief_warns_about_a_font_that_is_not_added(base, project):
    project.save_current("brief", make_brief(font_head="Bakbak Onee"), None)
    html = client_for(base, preflight=no_preflight).get("/p/test/brief").text
    assert "Font „Bakbak Onee” nije dodan" in html



def test_licence_is_asked_only_where_media_can_be_published(base, project):
    client = client_for(base, preflight=no_preflight)
    html = client.get("/p/test/brief").text
    forms = {chunk.split('"', 1)[0]: chunk.split("</form>", 1)[0] for chunk in html.split('name="kind" value="')[1:]}
    assert {kind for kind, form in forms.items() if 'name="license_note"' in form} == {"product", "media", "font"}
    assert all('name="source_url"' in forms[kind] for kind in ("instagram", "logo", "reference", "product", "media"))
    files = [("files", ("objava.png", image_bytes(fmt="PNG"), "image/png"))]
    client.post("/p/test/upload", data={"kind": "instagram", "license_note": "stara napomena"}, files=files)
    client.post("/p/test/media/M01", data={"source_url": "https://www.instagram.com/p/abc/"})  # no licence field
    item = project.media()[0]
    assert item.source_url == "https://www.instagram.com/p/abc/" and item.license_note == "stara napomena"


def test_brief_page_offers_products_from_the_saved_catalog(base, project):
    import json
    from datetime import datetime

    from helpers import product

    project.save_current("brief", make_brief(website_url="https://test.example/"), None)
    cache = project.root / ".cache" / "shopify" / "test.example.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps({"fetched_at": datetime.now().isoformat(), "products": [product()]}))
    response = client_for(base, preflight=no_preflight).get("/p/test/brief")
    assert response.status_code == 200
    assert '<option value="apibites-sardina">ApiBites Sardina</option>' in response.text


def test_open_failures_do_not_block_approval_or_export(made_project, renderer):  # noqa: F811
    from recept.checks import ClaudeReview, ReviewItem
    from recept.steps.check import run_check

    slug = made_project.root.name
    for n in (1, 2, 3):
        made_project.approve(f"post-{n}")
    failing = ClaudeReview(items=[ReviewItem(post_id=2, status="fail", message="Skrivena tvrdnja.")])
    run_check(made_project, ask=FakeAsk(failing), refresh=False, renderer=renderer)
    client = client_for(made_project.root.parent)
    assert "disabled" not in client.get(f"/p/{slug}/provjera").text.split("Odobri provjeru")[0].rsplit("<form", 1)[1]
    client.post(f"/p/{slug}/provjera/approve")
    assert made_project.status("check") == "approved"
    response = client.post(f"/p/{slug}/export")
    assert client.get(response.headers["location"]).content[:2] == b"PK"



def _unconfirmed_fact(project, source="inputs/instagram/objava.jpg"):
    from datetime import date

    from recept.models import Fact

    project.save_facts([Fact(id="F01", text="178 g", kind="verified", source_type="screenshot", source=source,
                             checked_on=date.today())])


def test_facts_read_from_images_show_the_image(base, project):
    approve_brief(project)
    project.save_current("analysis", make_analysis(), None)
    _unconfirmed_fact(project)
    html = client_for(base, preflight=no_preflight).get("/p/test/analiza").text
    assert '<img src="/p/test/file/inputs/instagram/objava.jpg"' in html


def test_post_page_adds_an_image_to_a_chosen_slide(made_project):
    slug, client = made_project.root.name, client_for(made_project.root.parent)
    page = client.get(f"/p/{slug}/izrada").text
    assert "Spremi i ponovno složi" not in page and ">Spremi</button>" in page
    files = [("files", ("pas-u-krevetu.jpg", image_bytes(1200, 1200), "image/jpeg"))]
    response = client.post(f"/p/{slug}/izrada/3/slika", data={"slide": "0", "source_url": "https://pexels.example/2",
                                                              "license_note": "Pexels"}, files=files)
    location = response.headers["location"]
    assert "/izrada?msg=" in location and location.endswith("#objava-3")  # the message reaches the page
    added = made_project.media()[-1]
    assert added.kind == "media" and added.license_note == "Pexels"
    assert made_project.load_current("post-3", Post).slides[0].media_id == added.id
    client.post(f"/p/{slug}/izrada/2/slika", data={"slide": "end", "license_note": "Vlastita"}, files=files)
    assert made_project.load_current("post-2", Post).reel.end_slide.media_id == made_project.media()[-1].id


def test_brief_is_saved_and_approved_from_one_bar_at_the_bottom(base, project):
    html = client_for(base, preflight=no_preflight).get("/p/test/brief").text
    assert html.count('value="approve"') == 1 and 'form="brief"' in html
    assert html.index('value="approve"') > html.index("Dodaj činjenicu")


def test_product_list_can_be_searched(base, project):
    import json
    from datetime import datetime

    from helpers import product

    project.save_current("brief", make_brief(website_url="https://test.example/"), None)
    cache = project.root / ".cache" / "shopify" / "test.example.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps({"fetched_at": datetime.now().isoformat(), "products": [product()]}))
    html = client_for(base, preflight=no_preflight).get("/p/test/brief").text
    assert 'data-filter="proizvodi-trgovine"' in html and 'id="proizvodi-trgovine"' in html


def test_one_button_approves_the_check_and_exports(made_project, renderer):  # noqa: F811
    from recept.steps.check import run_check
    from test_checks import OK

    slug = made_project.root.name
    for n in (1, 2, 3):
        made_project.approve(f"post-{n}")
    run_check(made_project, ask=FakeAsk(OK), refresh=False, renderer=renderer)
    client = client_for(made_project.root.parent)
    page = client.get(f"/p/{slug}/provjera").text
    assert "Odobri i izvezi ZIP" in page and "Izvezi ZIP</button>" not in page.replace("Odobri i izvezi ZIP", "")
    response = client.post(f"/p/{slug}/provjera/approve")
    assert made_project.status("check") == "approved" and response.headers["location"].endswith(".zip")
