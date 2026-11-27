"""Step 5: refresh prices, run the code checks, ask Claude to review, and keep the user's reasons."""

import time
from urllib.parse import urlparse

from recept.checks import ClaudeReview, run_code_checks
from recept.claude import ask as ask_claude
from recept.claude import data_block
from recept.config import Config
from recept.models import Analysis, CheckItem, CheckReport, Post
from recept.project import Project
from recept.shopify import ShopifyError, fetch_catalog, import_products
from recept.steps.common import facts_block, instructions, json_block, require, save_run
from recept.steps.posts import render_post


def refresh_prices(project: Project, client=None, sleep=time.sleep) -> CheckItem | None:
    imported = [fact for fact in project.facts() if fact.source_type == "product_import" and fact.product_handle]
    if not imported:
        return None
    root = f"https://{urlparse(imported[0].source).hostname}"
    handles = list(dict.fromkeys(fact.product_handle for fact in imported))
    try:
        catalog = fetch_catalog(root, project.root / ".cache" / "shopify", client, sleep=sleep, max_age_hours=1)
        known = {product["handle"] for product in catalog.products}
        import_products(project, catalog, [h for h in handles if h in known], client, sleep=sleep, photos=False)
        if catalog.from_cache:
            raise ShopifyError(f"korišteni su podaci od {catalog.fetched_at:%d.%m.%Y. %H:%M}")
    except ShopifyError as error:
        return CheckItem(id="prices:0:refresh", source="code", status="warn", post_id=None,
                         message=f"Cijene nisu osvježene: {error.message}")
    return None


def run_check(project: Project, ask=ask_claude, config: Config | None = None, refresh: bool = True,
              client=None, sleep=time.sleep, renderer=None) -> CheckReport:
    require(project, "check")
    config = config or Config()
    from contextlib import nullcontext

    from recept.render import Renderer

    with nullcontext(renderer) if renderer else Renderer() as r:  # check exactly what will be exported
        for n in (1, 2, 3):
            render_post(project, n, r)
    items = []
    if refresh:
        warning = refresh_prices(project, client, sleep)
        items += [warning] if warning else []
    items += run_code_checks(project, config)
    posts = [project.load_current(f"post-{n}", Post) for n in (1, 2, 3)]
    prompt = "\n\n".join([
        instructions("check"),
        json_block("analiza", project.load_current("analysis", Analysis)),
        facts_block([fact for fact in project.facts() if fact.usable]),
        *(json_block(f"objava {post.id}", post) for post in posts),
        data_block("nalazi automatske provjere", "\n".join(f"{i.status}: {i.message}" for i in items) or "(nema)"),
    ])
    upstream = project.upstream_hash("check")
    review = ask(prompt, [], ClaudeReview, step="check", project=project, config=config)
    items += [CheckItem(id=f"claude:{r.post_id or 0}:{index}", source="claude", status=r.status, message=r.message,
                        post_id=r.post_id) for index, r in enumerate(review.items, start=1)]
    previous = project.load_current("check", CheckReport)
    reasons = {i.id: (i.message, i.override_reason) for i in (previous.items if previous else []) if i.override_reason}
    items = [i.model_copy(update={"override_reason": reasons[i.id][1]})
             if i.id in reasons and reasons[i.id][0] == i.message else i for i in items]
    report = CheckReport(items=items)
    save_run(project, "check", report, upstream)
    return report


def set_override(project: Project, item_id: str, reason: str) -> CheckReport:
    report = project.load_current("check", CheckReport)
    items = [i.model_copy(update={"override_reason": reason.strip() or None}) if i.id == item_id else i
             for i in report.items]
    if not any(i.id == item_id for i in items):
        raise KeyError(item_id)
    report = CheckReport(items=items)
    project.save_current("check", report, project.current_from_ai("check"))
    return report
