import json
import subprocess

import pytest
from PIL import Image

from conftest import make_analysis, make_brief, make_plan
from fake_ask import FakeAsk
from helpers import image_bytes
from recept.claude import ClaudeError
from recept.facts import add_user_fact
from recept.media import add_image, add_video, ffmpeg
from recept.models import Overlay, Post, Reel, Slide
from recept.render import Renderer
from recept.steps.posts import render_post, run_all, run_post, save_edit


def slide(layout="cover", media_id="M01", **changes):
    data = dict(layout=layout, kicker="Apikumstvo", headline="Naslov", body="Tekst.", cta="", media_id=media_id,
                background="bg", fact_ids=[], alt_text="Pas.")
    return Slide(**(data | changes))


def carousel(**changes):
    data = dict(id=1, format="carousel", goal="spremanja", reason="r", caption="Opis prve objave", hashtags=["apipet"],
                fact_ids=[], reel=None, slides=[slide(), slide("profile", headline="Benđi"), slide("cta", media_id=None)])
    return Post(**(data | changes))


def reel_post(**changes):
    reel = Reel(clip_media_id="M03", end_seconds=2.0,
                overlays=[Overlay(start=0.0, end=1.5, text="Dok mi odbrojavamo,", position="middle"),
                          Overlay(start=1.5, end=3.0, text="neki se skrivaju.", position="middle")],
                end_slide=slide("product", media_id="M02", headline="Apipet Chews Zen"))
    data = dict(id=2, format="reel", goal="kupnja", reason="r", caption="Opis druge objave", hashtags=[], fact_ids=[],
                slides=[], reel=reel)
    return Post(**(data | changes))


def single(**changes):
    data = dict(id=3, format="single", goal="komentari", reason="r", caption="Opis treće objave", hashtags=[], fact_ids=[],
                reel=None, slides=[slide("meme", kicker="POV:", headline="tvoj pas je probao Apifood.")])
    return Post(**(data | changes))


ANSWERS = {"post-1": carousel(), "post-2": reel_post(), "post-3": single()}


@pytest.fixture(scope="module")
def renderer():
    with Renderer() as r:
        yield r


@pytest.fixture
def planned(project, tmp_path):
    add_image(project, "media", "dog.jpg", image_bytes(1400, 1200, color=(120, 90, 60)), license_note="Vlastita")
    add_image(project, "product", "pack.png", image_bytes(1200, 1200, color=(239, 239, 241), fmt="PNG"),
              source_url="https://test.example/products/zen")
    clip = tmp_path / "clip.mp4"
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=640x360:r=25:d=2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)], check=True)
    add_video(project, "clip.mp4", clip.read_bytes(), source_url="https://pexels.example/1", license_note="Pexels")
    add_user_fact(project, "Kumstvo košta 19,00 € mjesečno.", "https://test.example/kumstvo")
    plan = make_plan(p1={"format": "carousel"}, p2={"format": "reel"}, p3={"format": "single"})
    for step, value in (("brief", make_brief()), ("analysis", make_analysis()), ("plan", plan)):
        number = project.save_ai(step, value) if step != "brief" else None
        project.save_current(step, value, number)
        project.approve(step)
    return project


def by_step(step):
    return ANSWERS[step]


def test_carousel_is_saved_and_rendered_in_order(planned, renderer):
    post = run_post(planned, 1, ask=FakeAsk(by_step), renderer=renderer)
    files = sorted(p.name for p in (planned.folder("post-1") / "render").glob("*.png"))
    assert files == ["01.png", "02.png", "03.png"] and planned.load_current("post-1", Post) == post
    assert Image.open(planned.folder("post-1") / "render" / "01.png").size == (1080, 1350)
    results = json.loads((planned.folder("post-1") / "render" / "results.json").read_text())
    assert [r["file"] for r in results["files"]] == ["01.png", "02.png", "03.png"]


def test_reel_gets_video_and_cover(planned, renderer):
    run_post(planned, 2, ask=FakeAsk(by_step), renderer=renderer)
    folder = planned.folder("post-2") / "render"
    results = json.loads((folder / "results.json").read_text())
    assert (folder / "reel.mp4").is_file() and Image.open(folder / "cover.png").size == (1080, 1920)
    assert results["video"]["width"] == 1080 and results["video"]["seconds"] == pytest.approx(5.0, abs=0.2)


def test_previews_are_small_images_only(planned, renderer):
    fake = FakeAsk(by_step)
    run_post(planned, 1, ask=fake, renderer=renderer)
    assert len(fake.images[0]) == 2 and all(max(Image.open(p).size) <= 512 for p in fake.images[0])
    assert "M03" in fake.prompt and "video" in fake.prompt


def test_one_failure_does_not_stop_others(planned, renderer):
    result = run_all(planned, ask=FakeAsk(by_step, fail_on={"post-2"}), renderer=renderer)
    assert isinstance(result[2], ClaudeError) and isinstance(result[1], Post) and isinstance(result[3], Post)


def test_prompt_contains_other_posts_summary(planned, renderer):
    run_post(planned, 1, ask=FakeAsk(by_step), renderer=renderer)
    spy = FakeAsk(by_step)
    run_post(planned, 2, ask=spy, renderer=renderer)
    assert "Objava 1 (carousel)" in spy.prompt and "Benđi" in spy.prompt and "Objava 3 (plan)" in spy.prompt


def test_edit_rerenders_without_claude(planned, renderer):
    post = run_post(planned, 3, ask=FakeAsk(by_step), renderer=renderer)
    before = (planned.folder("post-3") / "render" / "01.png").read_bytes()
    edited = post.model_copy(update={"slides": [post.slides[0].model_copy(update={"headline": "Subota, 7:00."})]})
    save_edit(planned, 3, edited, renderer=renderer)
    assert planned.load_current("post-3", Post).slides[0].headline == "Subota, 7:00."
    assert (planned.folder("post-3") / "render" / "01.png").read_bytes() != before
    assert planned.current_from_ai("post-3") == 1


@pytest.mark.parametrize("bad,reason", [
    (carousel(slides=[slide(media_id="M99"), slide()]), "M99"),
    (carousel(fact_ids=["F42"]), "F42"),
    (carousel(slides=[slide(fact_ids=["F42"]), slide()]), "F42"),
    (carousel(format="single"), "format"),
    (carousel(slides=[slide()]), "slajd"),
    (carousel(slides=[slide(media_id="M03"), slide()]), "M03"),
])
def test_rule_breaks_are_rejected(planned, renderer, bad, reason):
    with pytest.raises(ClaudeError) as error:
        run_post(planned, 1, ask=FakeAsk(bad), renderer=renderer)
    assert reason in error.value.message


def test_reel_rules(planned, renderer):
    long = reel_post(reel=reel_post().reel.model_copy(update={"overlays": [Overlay(start=0, end=14, text="x",
                                                                                   position="top")]}))
    with pytest.raises(ClaudeError, match="15"):
        run_post(planned, 2, ask=FakeAsk(long), renderer=renderer)
    photo_as_clip = reel_post(reel=reel_post().reel.model_copy(update={"clip_media_id": "M01"}))
    with pytest.raises(ClaudeError, match="video"):
        run_post(planned, 2, ask=FakeAsk(photo_as_clip), renderer=renderer)


def test_bad_edit_is_refused_and_not_saved(planned, renderer):
    run_post(planned, 1, ask=FakeAsk(by_step), renderer=renderer)
    with pytest.raises(ValueError, match="M99"):
        save_edit(planned, 1, carousel(slides=[slide(media_id="M99"), slide()]), renderer=renderer)
    assert planned.load_current("post-1", Post) == carousel()


def test_post_needs_approved_plan(project, renderer):
    from recept.project import ProjectError

    with pytest.raises(ProjectError, match="Najprije odobri"):
        run_post(project, 1, ask=FakeAsk(by_step), renderer=renderer)


def test_video_failure_does_not_stop_others(planned, renderer, monkeypatch):
    import recept.steps.posts as posts
    from recept.media import UploadError

    def broken(*args, **kwargs):
        raise UploadError("video pukao")

    monkeypatch.setattr(posts, "build_reel", broken)
    result = run_all(planned, ask=FakeAsk(by_step), renderer=renderer)
    assert isinstance(result[2], UploadError) and isinstance(result[3], Post)



def test_run_all_skips_posts_that_already_exist(planned, renderer):
    first = run_post(planned, 1, ask=FakeAsk(by_step), renderer=renderer)
    spy = FakeAsk(by_step)
    result = run_all(planned, ask=spy, renderer=renderer)
    assert spy.steps == ["post-2", "post-3"] and result[1] == first


def test_previews_put_planned_and_other_media_before_product_photos(planned, renderer):
    for k in range(18):
        add_image(planned, "product", f"p{k}.png", image_bytes(200, 200, fmt="PNG"), product_handle=f"h{k % 3}",
                  source_url="https://test.example/p")
    dog = add_image(planned, "media", "late-dog.jpg", image_bytes(300, 300), license_note="Vlastita")
    spy = FakeAsk(by_step)
    run_post(planned, 1, ask=spy, renderer=renderer)
    sent = spy.prompt.split('naziv="pregledi"')[1].split("</podaci>")[0]
    assert dog.id in sent and "M02" in sent and sent.count(", ") <= 15


def test_excluded_media_is_not_offered_or_used(planned, renderer):
    media = planned.media()
    media[0] = media[0].model_copy(update={"excluded": True})
    planned.save_media(media)
    spy = FakeAsk(by_step)
    with pytest.raises(ClaudeError, match="M01"):
        run_post(planned, 1, ask=spy, renderer=renderer)
    assert "M01" not in spy.prompt.split('naziv="materijali"')[1].split("</podaci>")[0]


def test_latest_logo_is_used(planned):
    from recept.steps.posts import theme_for

    add_image(planned, "logo", "stari.png", image_bytes(fmt="PNG"))
    new = add_image(planned, "logo", "novi.png", image_bytes(fmt="PNG"))
    assert theme_for(planned).logo == planned.root / new.file


def test_pack_photo_is_rendered_whole_in_any_layout(planned, renderer):
    pack_in_cover = carousel(slides=[slide("cover", media_id="M02"), slide("cta", media_id=None)])
    run_post(planned, 1, ask=FakeAsk(pack_in_cover), renderer=renderer)
    rows = json.loads((planned.folder("post-1") / "render" / "results.json").read_text())["files"]
    assert rows[0]["images"][0]["fit"] == "contain"


def test_two_renders_of_one_post_wait_for_each_other(planned, renderer, monkeypatch):
    """A second save (double click, or the check's re-render) must not delete files the first is still using."""
    import threading
    import time

    import recept.steps.posts as posts

    run_post(planned, 2, ask=FakeAsk(by_step), renderer=renderer)
    real, inside, calls = posts.build_reel, threading.Event(), []

    def slow_build(*args, **kwargs):
        calls.append(1)
        if len(calls) > 1:
            time.sleep(1.5)  # the second render is slow too, so it cannot rebuild the files in time
            return real(*args, **kwargs)
        info = real(*args, **kwargs)
        inside.set()
        time.sleep(0.8)  # reel.mp4 is written and about to be used for the cover; a second render starts now
        return info

    monkeypatch.setattr(posts, "build_reel", slow_build)
    errors = []

    def render():
        try:
            render_post(planned, 2)  # each thread its own browser: Playwright objects stay in one thread
        except Exception as error:  # noqa: BLE001 - the test reports any failure
            errors.append(error)

    first = threading.Thread(target=render)
    first.start()
    assert inside.wait(30)
    second = threading.Thread(target=render)
    second.start()
    first.join(60)
    second.join(60)
    assert errors == []
    folder = planned.folder("post-2") / "render"
    assert {"reel.mp4", "cover.png", "end.png", "results.json"} <= {p.name for p in folder.iterdir()}
