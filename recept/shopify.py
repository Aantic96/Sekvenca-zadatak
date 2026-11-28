"""Product import from a Shopify store's public /products.json, gently and with a cache."""

import html
import json
import re
import time
import urllib.parse
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx

from recept.facts import next_fact_id
from recept.media import add_image
from recept.models import Fact
from recept.project import Project

CACHE_HOURS = 24
PAGE_SIZE = 250
MAX_PAGES = 10
PHOTOS_PER_PRODUCT = 6
PHOTO_LICENSE = "Fotografija proizvoda s web trgovine brenda"
NOT_SHOPIFY = "Ovo ne izgleda kao Shopify trgovina, pa uvoz ovdje ne radi. Dodaj fotografije i činjenice ručno."


class ShopifyError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class _Blocked(Exception):
    pass


@dataclass
class Catalog:
    store_url: str
    products: list[dict]
    fetched_at: datetime
    from_cache: bool


def store_root(url: str) -> str:
    parsed = urllib.parse.urlparse(url if "://" in url else f"https://{url}")
    if not parsed.hostname:
        raise ShopifyError("Adresa trgovine nije ispravna.")
    return f"https://{parsed.hostname}"


def _client() -> httpx.Client:
    return httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": "recept/0.1"})


def _get(client: httpx.Client, url: str, sleep, **params) -> httpx.Response:
    response = client.get(url, params=params or None)
    if response.status_code == 429:
        retry_after = response.headers.get("Retry-After", "")
        sleep(max(1.0, float(retry_after)) if retry_after.replace(".", "", 1).isdigit() else 5.0)
        response = client.get(url, params=params or None)
        if response.status_code == 429:
            raise _Blocked()
    return response


def fetch_catalog(store_url: str, cache_dir: Path, client: httpx.Client | None = None, sleep=time.sleep,
                  now: datetime | None = None, max_age_hours: float = CACHE_HOURS) -> Catalog:
    root, now = store_root(store_url), now or datetime.now()
    cache = cache_dir / f"{urllib.parse.urlparse(root).hostname}.json"
    cached = json.loads(cache.read_text(encoding="utf-8")) if cache.is_file() else None

    def from_cache() -> Catalog:
        return Catalog(root, cached["products"], datetime.fromisoformat(cached["fetched_at"]), True)

    if cached and now - datetime.fromisoformat(cached["fetched_at"]) < timedelta(hours=max_age_hours):
        return from_cache()
    client, products = client or _client(), []
    try:
        for page in range(1, MAX_PAGES + 1):
            if page > 1:
                sleep(1)
            response = _get(client, f"{root}/products.json", sleep, limit=PAGE_SIZE, page=page)
            if response.status_code == 404 and page == 1:  # no /products.json: another platform, e.g. Magento
                raise ShopifyError(NOT_SHOPIFY)
            if response.status_code != 200:
                raise ShopifyError(f"Trgovina je odgovorila s greškom {response.status_code}.")
            try:
                items = response.json()["products"]
            except (ValueError, KeyError, TypeError):
                raise ShopifyError(NOT_SHOPIFY) from None
            products.extend(items)
            if len(items) < PAGE_SIZE:
                break
    except (_Blocked, httpx.HTTPError) as error:
        if cached:
            return from_cache()
        if isinstance(error, _Blocked):
            raise ShopifyError("Trgovina je privremeno blokirala zahtjeve. Pokušaj za nekoliko minuta.") from None
        raise ShopifyError(f"Trgovina nije dostupna: {error}") from None
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"fetched_at": now.isoformat(), "products": products}, ensure_ascii=False),
                     encoding="utf-8")
    return Catalog(root, products, now, False)


def croatian_price(value: str, currency: str = "€") -> str:
    whole, cents = f"{float(value):,.2f}".split(".")
    return f"{whole.replace(',', '.')},{cents} {currency}"


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def _product_facts(product: dict, currency: str) -> list[str]:
    title, lines = product["title"], [f"Naziv proizvoda: {product['title']}"]
    if product.get("product_type"):
        lines.append(f"Vrsta proizvoda ({title}): {product['product_type']}")
    description = _plain(product.get("body_html", ""))
    if description:
        lines.append(f"Opis proizvoda ({title}): {description[:600]}")
    variants = product.get("variants") or []
    for variant in variants:
        name = title if variant.get("title") in (None, "", "Default Title") else f"{title}, {variant['title']}"
        lines.append(f"Cijena ({name}): {croatian_price(variant['price'], currency)}")
    known = [variant["available"] for variant in variants if "available" in variant]
    if known:
        lines.append(f"Dostupnost ({title}): {'dostupno' if any(known) else 'trenutno nije dostupno'}")
    return lines


def import_products(project: Project, catalog: Catalog, handles: list[str], client: httpx.Client | None = None,
                    sleep=time.sleep, currency: str = "€", photos: bool = True) -> list[Fact]:
    """Turn chosen products into facts and download their photos. Re-importing updates facts in place."""
    by_handle = {product["handle"]: product for product in catalog.products}
    for handle in handles:
        if handle not in by_handle:
            raise ShopifyError(f"Proizvod „{handle}” nije u katalogu.")
    client, facts, result, downloads, failed = client or _client(), project.facts(), [], 0, []
    for handle in handles:
        product, source = by_handle[handle], f"{catalog.store_url}/products/{handle}"
        for line in _product_facts(product, currency):
            key = line.split(": ", 1)[0]
            index = next((i for i, f in enumerate(facts)
                          if f.product_handle == handle and f.source_type == "product_import"
                          and f.text.split(": ", 1)[0] == key), None)
            fact = Fact(id=facts[index].id if index is not None else next_fact_id(facts), text=line,
                        kind="verified", source_type="product_import", source=source,
                        checked_on=date.today(), product_handle=handle)
            if index is None:
                facts.append(fact)
            else:
                facts[index] = fact
            result.append(fact)
        project.save_facts(facts)
        if not photos:
            continue
        have = {item.source_url for item in project.media()}
        for number, image in enumerate((product.get("images") or [])[:PHOTOS_PER_PRODUCT], start=1):
            if image["src"] in have:
                continue
            if downloads:
                sleep(1)
            downloads += 1
            joiner = "&" if "?" in image["src"] else "?"
            try:
                response = client.get(f"{image['src']}{joiner}width=2000")
            except httpx.HTTPError:
                response = None
            if response is None or response.status_code != 200:
                failed.append(str(response.status_code) if response is not None else "mreža")
                continue
            add_image(project, "product", f"{handle}-{number}", response.content, source_url=image["src"],
                      license_note=PHOTO_LICENSE, product_handle=handle)
    if failed:
        raise ShopifyError(f"Činjenice su uvezene, ali {len(failed)} fotografija nije preuzeto "
                           f"(greška {', '.join(sorted(set(failed)))}). Pokušaj ponovno kasnije ili ih dodaj ručno.")
    return result
