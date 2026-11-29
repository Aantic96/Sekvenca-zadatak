"""The local web interface. Pages only read saved files; Claude is called only from the Run buttons."""

import mimetypes
import re
import urllib.parse
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from recept.claude import ask as ask_claude
from recept.claude import preflight
from recept.config import Config
from recept.export import export_zip
from recept.facts import add_user_fact, confirm_fact
from recept.jobs import Jobs, describe
from recept.media import UploadError, add_font, add_image, add_video, fetch_google_font, font_family, thumbnail
from recept.models import Analysis, Brief, CheckReport, Overlay, Palette, Plan, PlanPost, Post, Reel, Slide
from recept.project import STEPS, Project, ProjectError, slugify
from recept.render import unknown_fonts
from recept.shopify import ShopifyError, fetch_catalog, import_products, store_root
from recept.steps.analysis import run_analysis
from recept.steps.check import run_check, set_override
from recept.steps.plan import run_plan
from recept.steps.posts import render_post, run_all, run_post, save_edit
from recept.steps.common import require

HERE = Path(__file__).parent
PAGES = {"brief": "brief", "analiza": "analysis", "plan": "plan", "izrada": "post-1", "provjera": "check"}
STATUS_LABELS = {"locked": "zaključano", "ready": "spremno", "draft": "nacrt", "approved": "odobreno",
                 "outdated": "zastarjelo"}
STEP_NAMES = {"brief": "brief", "analysis": "analiza", "plan": "plan", "post-1": "objava 1", "post-2": "objava 2",
              "post-3": "objava 3", "posts": "sve objave", "check": "provjera", "import": "uvoz proizvoda"}
CHECK_ORDER = {"fail": 0, "warn": 1}  # what needs attention first; passes last
VIDEO = (".mp4", ".mov", ".m4v", ".webm")


def _lines(text: str) -> list[str]:
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def _csv(text: str) -> list[str]:
    return [part.strip() for part in (text or "").replace("\n", ",").split(",") if part.strip()]


def _handle(text: str | None) -> str | None:
    """A product key in Shopify's handle form, so a typed name and an imported product match."""
    return slugify(text) if text and re.search(r"\w", text) else None


def _go(url: str, msg: str = "", err: str = "") -> RedirectResponse:
    path, hash_, fragment = url.partition("#")  # the message must come before #objava-N to reach the page
    query = urllib.parse.urlencode({k: v for k, v in (("msg", msg), ("err", err)) if v})
    return RedirectResponse(path + (f"?{query}" if query else "") + hash_ + fragment, status_code=303)


def create_app(base_dir: Path, config: Config | None = None, *, ask=ask_claude, preflight_fn=preflight,
               allowed_hosts=("127.0.0.1", "localhost")) -> FastAPI:
    config = config or Config()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.globals.update(labels=STATUS_LABELS, steps=STEPS, step_names=STEP_NAMES)
    jobs = Jobs()

    @app.middleware("http")
    async def guard(request: Request, call_next):
        """Only this computer's browser may use the app: blocks other hosts and cross-site form posts."""
        if (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]") not in allowed_hosts:
            return PlainTextResponse("Nedopušten host.", status_code=403)
        origin = request.headers.get("origin")
        if request.method == "POST" and origin and urllib.parse.urlparse(origin).hostname not in allowed_hosts:
            return PlainTextResponse("Nedopušten izvor zahtjeva.", status_code=403)
        parts = request.url.path.split("/")
        if request.method == "POST" and len(parts) > 3 and parts[1] == "p" and parts[3] != "run":
            running = jobs.state(parts[2])
            if running and running.running:  # a running step reads and writes the same files
                back = urllib.parse.urlparse(request.headers.get("referer") or "").path or f"/p/{parts[2]}/brief"
                return _go(back, err=f"Pričekaj da završi korak koji se izvodi ({STEP_NAMES.get(running.step, running.step)}).")
        return await call_next(request)

    def get(slug: str) -> Project:
        try:
            return Project.open(base_dir, slug)
        except ProjectError:
            raise HTTPException(404) from None

    def page(request: Request, name: str, project: Project | None = None, status_code: int = 200, **context):
        if project is not None:
            context |= {"project": project, "status": {s: project.status(s) for s in STEPS},
                        "job": jobs.state(project.root.name), "slug": project.root.name}
        context |= {"msg": request.query_params.get("msg", ""), "err": request.query_params.get("err", "")}
        return templates.TemplateResponse(request, name, context, status_code=status_code)

    # home

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        projects = [(p, {s: p.status(s) for s in STEPS}) for p in Project.list(base_dir)]
        return page(request, "home.html", projects=projects)

    @app.post("/new")
    def new(name: str = Form(...)):
        if not name.strip():
            return _go("/", err="Upiši naziv projekta.")
        project = Project.create(base_dir, name.strip())
        return _go(f"/p/{project.root.name}/brief")

    @app.get("/p/{slug}")
    def project_root(slug: str):
        get(slug)
        return _go(f"/p/{slug}/brief")

    # files and jobs

    @app.get("/p/{slug}/file/{path:path}")
    def file(slug: str, path: str):
        project = get(slug)
        target = (project.root / path).resolve()
        if not target.is_relative_to(project.root.resolve()) or not target.is_file():
            raise HTTPException(404)
        return FileResponse(target, media_type=mimetypes.guess_type(target.name)[0] or "application/octet-stream")

    @app.get("/p/{slug}/thumb/{media_id}")
    def thumb(slug: str, media_id: str):
        """A small copy of an uploaded picture, to see it rather than know it by name."""
        project = get(slug)
        item = next((m for m in project.media() if m.id == media_id and not m.file.lower().endswith(VIDEO)), None)
        if item is None or not (project.root / item.file).is_file():
            raise HTTPException(404)
        return FileResponse(thumbnail(project.root / item.file, project.root / ".cache" / "thumbs", item.sha256),
                            media_type="image/jpeg")

    @app.get("/p/{slug}/job")
    def job(slug: str):
        state = jobs.state(get(slug).root.name)
        if state is None:
            return JSONResponse({"running": False, "status": None, "step": None, "message": ""})
        return JSONResponse({"running": state.running, "status": state.status, "step": state.step,
                             "message": state.message})

    def runner(project: Project, step: str):
        if step == "analysis":
            return lambda: run_analysis(project, ask=ask, config=config) and "Analiza je gotova."
        if step == "plan":
            return lambda: run_plan(project, ask=ask, config=config) and "Plan je gotov."
        if step in ("post-1", "post-2", "post-3"):
            n = int(step[-1])
            return lambda: run_post(project, n, ask=ask, config=config) and f"Objava {n} je gotova."
        if step == "posts":
            def all_posts():
                results = run_all(project, ask=ask, config=config)
                failed = {n: r for n, r in results.items() if isinstance(r, Exception)}
                if len(failed) == 3:
                    raise RuntimeError("; ".join(f"Objava {n}: {describe(e)}" for n, e in failed.items()))
                return " ".join(f"Objava {n}: {describe(r) if n in failed else 'gotova.'}" for n, r in results.items())
            return all_posts
        if step == "check":
            return lambda: run_check(project, ask=ask, config=config) and "Provjera je gotova."
        raise HTTPException(404)

    @app.post("/p/{slug}/run/{step}")
    def run(request: Request, slug: str, step: str, confirm_key: str = Form("")):
        project = get(slug)
        fn = runner(project, step)
        target = "izrada" if step.startswith("post") else {"analysis": "analiza", "plan": "plan", "check": "provjera"}[step]
        try:
            require(project, step if step != "posts" else "post-1")
        except ProjectError as error:
            return _go(f"/p/{slug}/{target}", err=str(error))
        status = preflight_fn()
        problem = None
        if not status.installed:
            problem = "Claude Code nije instaliran. Upute su u README-u."
        elif not status.signed_in:
            problem = "Claude Code nije prijavljen. U terminalu pokreni `claude` i prijavi se, pa pokušaj ponovno."
        if problem or (status.api_key_set and not confirm_key):
            return page(request, "confirm.html", project, problem=problem, step=step, status_info=status)
        if not jobs.start(project.root.name, step, fn):
            return page(request, "confirm.html", project, status_code=409, step=step, status_info=status,
                        problem="Drugi korak se još izvodi. Pričekaj da završi.")
        return _go(f"/p/{slug}/{target}")

    # 1. brief

    def catalog_for(project: Project, brief: Brief | None):
        if not brief or not brief.website_url:
            return None
        try:
            root = store_root(brief.website_url)
            cache = project.root / ".cache" / "shopify" / f"{urllib.parse.urlparse(root).hostname}.json"
            return fetch_catalog(root, cache.parent) if cache.is_file() else None
        except ShopifyError:
            return None

    @app.get("/p/{slug}/brief", response_class=HTMLResponse)
    def brief_page(request: Request, slug: str):
        project = get(slug)
        brief = project.load_current("brief", Brief)
        media, facts, catalog = project.media(), project.facts(), catalog_for(project, brief)
        fonts = [(item, font_family(project.root / item.file)) for item in media if item.kind == "font"]
        active_fonts = [project.root / item.file for item in project.active_media() if item.kind == "font"]
        font_warnings = unknown_fonts([brief.font_head, brief.font_body], active_fonts) if brief else []
        products: dict[str, str] = {}  # handle -> name, offered when a product photo is uploaded by hand
        for fact in facts:
            if fact.product_handle and fact.text.startswith("Naziv proizvoda: "):
                products[fact.product_handle] = fact.text.split(": ", 1)[1]
        for fact in facts:
            if fact.product_handle:
                products.setdefault(fact.product_handle, fact.product_handle)
        for item in catalog.products if catalog else []:  # Shopify's JSON, kept as dictionaries
            products.setdefault(item["handle"], item["title"])
        for name in brief.featured_products if brief else []:
            if _handle(name):
                products.setdefault(_handle(name), name)
        return page(request, "brief.html", project, brief=brief, media=media, fonts=fonts, facts=facts,
                    catalog=catalog, video=VIDEO, products=products, font_warnings=font_warnings)

    @app.post("/p/{slug}/brief")
    def brief_save(slug: str, brand_name: str = Form(""), instagram_url: str = Form(""), website_url: str = Form(""),
                   why_brand: str = Form(""), audience: str = Form(""), goals: str = Form(""),
                   featured_products: str = Form(""), idea_1: str = Form(""), idea_2: str = Form(""),
                   idea_3: str = Form(""), inspiration: str = Form(""), avoid_phrases: str = Form(""),
                   font_head: str = Form(""), font_body: str = Form(""), action: str = Form("save")):
        project = get(slug)
        brief = Brief(brand_name=brand_name.strip(), instagram_url=instagram_url.strip(),
                      website_url=website_url.strip(), why_brand=why_brand.strip(), audience=audience.strip(),
                      goals=_lines(goals), featured_products=_lines(featured_products),
                      ideas=[i.strip() for i in (idea_1, idea_2, idea_3) if i.strip()],
                      inspiration=inspiration.strip(), avoid_phrases=_lines(avoid_phrases),
                      font_head=font_head.strip() or None, font_body=font_body.strip() or None)
        project.save_current("brief", brief, None)
        if action == "approve":
            if not brief.brand_name or not brief.instagram_url:
                return _go(f"/p/{slug}/brief", err="Za odobrenje upiši barem naziv brenda i Instagram profil.")
            project.approve("brief")
            return _go(f"/p/{slug}/analiza", msg="Brief je odobren.")
        return _go(f"/p/{slug}/brief", msg="Spremljeno.")

    @app.post("/p/{slug}/upload")
    def upload(slug: str, kind: str = Form(...), files: list[UploadFile] = File(...), source_url: str = Form(""),
               license_note: str = Form(""), is_label: str = Form(""), product_handle: str = Form("")):
        project = get(slug)
        if kind not in ("instagram", "logo", "product", "reference", "media", "font"):
            raise HTTPException(400)
        added = 0
        try:
            for upload in files:
                data, name = upload.file.read(), upload.filename or "datoteka"
                meta = {"source_url": source_url.strip() or None, "license_note": license_note.strip() or None}
                if kind == "font":
                    add_font(project, name, data, **meta)
                elif name.lower().endswith(VIDEO):
                    add_video(project, name, data, **meta)
                else:
                    add_image(project, kind, name, data, is_label=bool(is_label),
                              product_handle=_handle(product_handle), **meta)
                added += 1
        except UploadError as error:
            return _go(f"/p/{slug}/brief", err=error.message)
        return _go(f"/p/{slug}/brief", msg=f"Dodano datoteka: {added}.")

    @app.post("/p/{slug}/font")
    def google_font(slug: str, family: str = Form(...)):
        project = get(slug)
        try:
            items = fetch_google_font(project, family)
        except UploadError as error:
            return _go(f"/p/{slug}/brief", err=error.message)
        return _go(f"/p/{slug}/brief", msg=f"Font {family} dodan ({len(items)} datoteke).")

    @app.post("/p/{slug}/shop")
    def shop(slug: str):
        project = get(slug)
        brief = project.load_current("brief", Brief)
        if not brief or not brief.website_url:
            return _go(f"/p/{slug}/brief", err="Najprije upiši i spremi web-stranicu brenda.")
        try:
            catalog = fetch_catalog(brief.website_url, project.root / ".cache" / "shopify")
        except ShopifyError as error:
            return _go(f"/p/{slug}/brief", err=error.message)
        return _go(f"/p/{slug}/brief", msg=f"Pronađeno proizvoda: {len(catalog.products)}.")

    @app.post("/p/{slug}/shop/import")
    def shop_import(slug: str, handles: list[str] = Form([])):
        project = get(slug)
        catalog = catalog_for(project, project.load_current("brief", Brief))
        if catalog is None or not handles:
            return _go(f"/p/{slug}/brief", err="Odaberi proizvode za uvoz.")

        def work():
            import_products(project, catalog, handles)
            return f"Uvezeno proizvoda: {len(handles)}."

        if not jobs.start(project.root.name, "import", work):
            return _go(f"/p/{slug}/brief", err="Drugi korak se još izvodi.")
        return _go(f"/p/{slug}/brief")

    @app.post("/p/{slug}/fact")
    def fact_add(slug: str, text: str = Form(...), source: str = Form("")):
        project = get(slug)
        if text.strip():
            add_user_fact(project, text, source.strip() or None)
        return _go(f"/p/{slug}/brief", msg="Činjenica dodana.")

    @app.post("/p/{slug}/fact/{fact_id}/confirm")
    def fact_confirm(slug: str, fact_id: str, back: str = Form("brief")):
        project = get(slug)
        try:
            confirm_fact(project, fact_id)
        except KeyError:
            raise HTTPException(404) from None
        return _go(f"/p/{slug}/{back if back in PAGES else 'brief'}", msg=f"{fact_id} je potvrđena.")

    @app.post("/p/{slug}/media/{media_id}/exclude")
    def media_exclude(slug: str, media_id: str):
        project = get(slug)
        media = project.media()
        if not any(m.id == media_id for m in media):
            raise HTTPException(404)
        project.save_media([m.model_copy(update={"excluded": not m.excluded}) if m.id == media_id else m for m in media])
        return _go(f"/p/{slug}/brief", msg=f"{media_id} je {'isključen' if any(m.id == media_id and not m.excluded for m in media) else 'vraćen'}.")

    @app.post("/p/{slug}/media/{media_id}")
    def media_note(slug: str, media_id: str, source_url: str = Form(""), license_note: str | None = Form(None),
                   product_handle: str | None = Form(None)):
        project = get(slug)
        update = {"source_url": source_url.strip() or None}
        if license_note is not None:  # only material that can appear in a post has this field
            update["license_note"] = license_note.strip() or None
        if product_handle is not None:  # only product photos have this field
            update["product_handle"] = _handle(product_handle)
        media = [m.model_copy(update=update) if m.id == media_id else m for m in project.media()]
        project.save_media(media)
        return _go(f"/p/{slug}/brief", msg=f"{media_id} ažuriran.")

    # 2. analysis

    @app.get("/p/{slug}/analiza", response_class=HTMLResponse)
    def analysis_page(request: Request, slug: str):
        project = get(slug)
        analysis = project.load_current("analysis", Analysis)
        ai = project.current_from_ai("analysis")
        return page(request, "analysis.html", project, analysis=analysis, facts=project.facts(),
                    media={m.id: m for m in project.media()}, ai_version=ai,
                    locked=None if project.can_run("analysis") else "Najprije odobri brief.")

    @app.post("/p/{slug}/analiza")
    def analysis_save(slug: str, bg: str = Form(...), ink: str = Form(...), accent: str = Form(...),
                      extra: str = Form(""), dos: str = Form(""), donts: str = Form(""),
                      action: str = Form("save")):
        project = get(slug)
        analysis = project.load_current("analysis", Analysis)
        if analysis is None:
            raise HTTPException(404)
        edited = analysis.model_copy(update={
            "palette": Palette(bg=bg, ink=ink, accent=accent, extra=_csv(extra)),
            "dos": _lines(dos), "donts": _lines(donts)})
        project.save_current("analysis", edited, project.current_from_ai("analysis"))
        if action == "approve":
            project.approve("analysis")
            return _go(f"/p/{slug}/plan", msg="Analiza je odobrena.")
        return _go(f"/p/{slug}/analiza", msg="Spremljeno.")

    # 3. plan

    @app.get("/p/{slug}/plan", response_class=HTMLResponse)
    def plan_page(request: Request, slug: str):
        project = get(slug)
        locked = None if project.can_run("plan") or project.load_current("plan", Plan) else "Najprije odobri brief i analizu."
        return page(request, "plan.html", project, plan=project.load_current("plan", Plan), locked=locked,
                    facts={f.id: f for f in project.facts()})

    @app.post("/p/{slug}/plan")
    async def plan_save(request: Request, slug: str):
        project = get(slug)
        form = await request.form()
        try:
            posts = [PlanPost(
                id=n, goal=form[f"p{n}_goal"], format=form[f"p{n}_format"], concept=form[f"p{n}_concept"],
                hook=form[f"p{n}_hook"], why_fits=form[f"p{n}_why_fits"],
                idea_source=project.load_current("plan", Plan).posts[n - 1].idea_source,
                products=_csv(form.get(f"p{n}_products", "")), fact_ids=_csv(form.get(f"p{n}_fact_ids", "")),
                media_needed=_csv(form.get(f"p{n}_media_needed", ""))) for n in (1, 2, 3)]
        except (KeyError, ValidationError) as error:
            return _go(f"/p/{slug}/plan", err=f"Plan nije ispravan: {error}")
        usable = {f.id for f in project.facts() if f.usable}
        unknown = sorted({f for p in posts for f in p.fact_ids} - usable)
        if unknown:
            return _go(f"/p/{slug}/plan", err=f"Činjenice {', '.join(unknown)} ne postoje ili nisu potvrđene.")
        project.save_current("plan", Plan(posts=posts), project.current_from_ai("plan"))
        if form.get("action") == "approve":
            project.approve("plan")
            return _go(f"/p/{slug}/izrada", msg="Plan je odobren.")
        return _go(f"/p/{slug}/plan", msg="Spremljeno.")

    # 4. posts

    def post_view(project: Project, n: int) -> dict:
        step = f"post-{n}"
        post = project.load_current(step, Post)
        folder = project.folder(step) / "render"
        files = sorted((p.name, int(p.stat().st_mtime)) for p in folder.iterdir() if p.suffix in (".png", ".mp4")
                       and not p.name.startswith(("overlay-", "end."))) if folder.is_dir() else []
        ai_number = project.current_from_ai(step)
        ai = project.load_ai(step, ai_number, Post) if ai_number else None
        return {"n": n, "step": step, "post": post, "files": files, "ai": ai if ai != post else None,
                "status": project.status(step), "can_run": project.can_run(step)}

    @app.get("/p/{slug}/izrada", response_class=HTMLResponse)
    def posts_page(request: Request, slug: str):
        project = get(slug)
        media = project.active_media()
        images = [m for m in media if m.kind != "font" and not m.file.lower().endswith(VIDEO)]
        videos = [m for m in media if m.file.lower().endswith(VIDEO)]
        plan = project.load_current("plan", Plan)
        locked = None if project.can_run("post-1") or any(project.load_current(f"post-{n}", Post) for n in (1, 2, 3)) \
            else "Najprije odobri brief, analizu i plan."
        return page(request, "posts.html", project, views=[post_view(project, n) for n in (1, 2, 3)], plan=plan,
                    images=images, videos=videos, locked=locked)

    @app.post("/p/{slug}/izrada/{n}")
    async def post_save(request: Request, slug: str, n: int):
        project = get(slug)
        if n not in (1, 2, 3):
            raise HTTPException(404)
        old = project.load_current(f"post-{n}", Post)
        if old is None:
            raise HTTPException(404)
        form = await request.form()

        def slide_from(prefix: str, original: Slide) -> Slide:
            return Slide(layout=form.get(f"{prefix}_layout", original.layout),
                         kicker=form.get(f"{prefix}_kicker", ""), headline=form.get(f"{prefix}_headline", ""),
                         body=form.get(f"{prefix}_body", ""), cta=form.get(f"{prefix}_cta", ""),
                         media_id=form.get(f"{prefix}_media_id") or None,
                         background=form.get(f"{prefix}_background", original.background),
                         fact_ids=_csv(form.get(f"{prefix}_fact_ids", "")), alt_text=form.get(f"{prefix}_alt_text", ""))

        try:
            slides = [slide_from(f"s{i}", s) for i, s in enumerate(old.slides)]
            reel = None
            if old.reel:
                overlays = [Overlay(text=form.get(f"o{i}_text", ""), start=float(form.get(f"o{i}_start", o.start)),
                                    end=float(form.get(f"o{i}_end", o.end)),
                                    position=form.get(f"o{i}_position", o.position))
                            for i, o in enumerate(old.reel.overlays)]
                reel = Reel(clip_media_id=form.get("clip_media_id", old.reel.clip_media_id), overlays=overlays,
                            end_slide=slide_from("end", old.reel.end_slide),
                            end_seconds=float(form.get("end_seconds", old.reel.end_seconds)))
            post = old.model_copy(update={"slides": slides, "reel": reel, "caption": form.get("caption", ""),
                                          "goal": str(form.get("goal", old.goal)).strip() or old.goal,
                                          "reason": str(form.get("reason", old.reason)).strip() or old.reason,
                                          "hashtags": _csv(form.get("hashtags", "").replace(" ", ",")),
                                          "fact_ids": _csv(form.get("fact_ids", ""))})
            await run_in_threadpool(save_edit, project, n, post)  # Playwright cannot run on the event loop
        except (ValueError, ValidationError, UploadError) as error:
            return _go(f"/p/{slug}/izrada", err=f"Objava {n}: {describe(error)}")
        return _go(f"/p/{slug}/izrada#objava-{n}", msg=f"Objava {n} je spremljena i ponovno složena.")

    @app.post("/p/{slug}/izrada/{n}/slika")
    def post_image(slug: str, n: int, files: list[UploadFile] = File(...), slide: str = Form("0"),
                   source_url: str = Form(""), license_note: str = Form("")):
        """Upload a photo and put it on one slide right away, without going back to the brief."""
        project = get(slug)
        post = project.load_current(f"post-{n}", Post) if n in (1, 2, 3) else None
        if post is None:
            raise HTTPException(404)
        if not (slide == "end" and post.reel) and not (slide.isdigit() and int(slide) < len(post.slides)):
            return _go(f"/p/{slug}/izrada#objava-{n}", err="Odaberi slajd za sliku.")
        try:
            upload = files[0]
            item = add_image(project, "media", upload.filename or "slika", upload.file.read(),
                             source_url=source_url.strip() or None, license_note=license_note.strip() or None)
            if slide == "end":
                end = post.reel.end_slide.model_copy(update={"media_id": item.id})
                post = post.model_copy(update={"reel": post.reel.model_copy(update={"end_slide": end})})
            else:
                slides = [s.model_copy(update={"media_id": item.id}) if i == int(slide) else s
                          for i, s in enumerate(post.slides)]
                post = post.model_copy(update={"slides": slides})
            save_edit(project, n, post)
        except (ValueError, ValidationError, UploadError) as error:
            return _go(f"/p/{slug}/izrada#objava-{n}", err=f"Objava {n}: {describe(error)}")
        return _go(f"/p/{slug}/izrada#objava-{n}", msg=f"Slika {item.id} je dodana i objava {n} ponovno složena.")

    @app.post("/p/{slug}/approve/{step}")
    def approve(slug: str, step: str):
        project = get(slug)
        if step not in STEPS:
            raise HTTPException(404)
        try:
            if step.startswith("post-") and project.status(step) == "outdated":
                render_post(project, int(step[-1]))  # approve what will actually be exported
            project.approve(step)
        except (ProjectError, UploadError, OSError) as error:
            return _go(f"/p/{slug}/brief", err=describe(error))
        target = "izrada" if step.startswith("post") else "provjera"
        return _go(f"/p/{slug}/{target}", msg="Odobreno.")

    # 5. check and export

    @app.get("/p/{slug}/provjera", response_class=HTMLResponse)
    def check_page(request: Request, slug: str):
        project = get(slug)
        report = project.load_current("check", CheckReport)
        exports = sorted((project.root / "export").glob("*.zip")) if (project.root / "export").is_dir() else []
        locked = None if project.can_run("check") or report else "Najprije odobri sve tri objave."
        items = sorted(report.items, key=lambda item: CHECK_ORDER.get(item.status, 2)) if report else []
        outdated = report is not None and project.status("check") == "outdated"
        return page(request, "check.html", project, report=report, items=items,
                    exports=[p.name for p in exports], locked=locked, outdated=outdated)

    @app.post("/p/{slug}/provjera/override")
    def override(slug: str, item_id: str = Form(...), reason: str = Form("")):
        project = get(slug)
        try:
            set_override(project, item_id, reason)
        except (KeyError, AttributeError):
            raise HTTPException(404) from None
        return _go(f"/p/{slug}/provjera", msg="Napomena je spremljena.")

    @app.post("/p/{slug}/provjera/approve")
    def check_approve(slug: str):
        project = get(slug)
        report = project.load_current("check", CheckReport)
        if report is None:
            return _go(f"/p/{slug}/provjera", err="Najprije pokreni provjeru.")
        project.approve("check")  # an outdated report is approved as it is: re-checking is the user's choice
        try:
            path = export_zip(project)
        except ProjectError as error:
            return _go(f"/p/{slug}/provjera", err=f"Provjera je odobrena, ali izvoz nije uspio: {error}")
        return _go(f"/p/{slug}/file/export/{path.name}")

    @app.post("/p/{slug}/export")
    def export(slug: str):
        project = get(slug)
        try:
            path = export_zip(project)
        except ProjectError as error:
            return _go(f"/p/{slug}/provjera", err=str(error))
        return _go(f"/p/{slug}/file/export/{path.name}")

    return app
