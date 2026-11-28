from datetime import datetime, timedelta

import httpx

import pytest

from helpers import Shop, product
from recept.facts import add_proposed, add_user_fact, confirm_fact
from recept.models import MediaItem, ProposedFact
from recept.shopify import ShopifyError, fetch_catalog, import_products

URL = "https://www.apipet.eu"


def noop(seconds):
    pass


def test_catalog_is_read_and_cached(tmp_path):
    shop = Shop()
    catalog = fetch_catalog(URL + "/collections/all", tmp_path, shop.client(), sleep=noop)
    assert [p["handle"] for p in catalog.products] == ["apibites-sardina"] and not catalog.from_cache
    again = fetch_catalog(URL, tmp_path, shop.client(), sleep=noop)
    assert again.from_cache and again.products == catalog.products
    assert sum("products.json" in r for r in shop.requests) == 1  # fewer than 250 products: one page


def test_old_cache_is_refreshed(tmp_path):
    fetch_catalog(URL, tmp_path, Shop().client(), sleep=noop)
    later = datetime.now() + timedelta(hours=25)
    assert not fetch_catalog(URL, tmp_path, Shop().client(), sleep=noop, now=later).from_cache


def test_requests_are_spaced(tmp_path):
    waits = []
    shop = Shop([product(handle=f"p{n}") for n in range(250)])
    fetch_catalog(URL, tmp_path, shop.client(), sleep=waits.append)
    assert len(shop.requests) == 2 and waits == [1]


def test_429_uses_cache_and_says_so(tmp_path):
    fetch_catalog(URL, tmp_path, Shop().client(), sleep=noop)
    later = datetime.now() + timedelta(hours=25)
    blocked = Shop(status=429)
    catalog = fetch_catalog(URL, tmp_path, blocked.client(), sleep=noop, now=later)
    assert catalog.from_cache and len(blocked.requests) == 2  # one wait, one retry


def test_429_without_cache_is_explained(tmp_path):
    with pytest.raises(ShopifyError, match="blokirala"):
        fetch_catalog(URL, tmp_path, Shop(status=429).client(), sleep=noop)


def test_non_shopify_site_is_explained(tmp_path):
    with pytest.raises(ShopifyError, match="Shopify"):
        fetch_catalog(URL, tmp_path, Shop(html=True).client(), sleep=noop)


def test_site_without_a_shopify_catalog_is_explained(tmp_path):
    # e.g. a Magento shop: /products.json simply does not exist
    with pytest.raises(ShopifyError, match="ne izgleda kao Shopify trgovina") as error:
        fetch_catalog(URL, tmp_path, Shop(status=404).client(), sleep=noop)
    assert "404" not in error.value.message and "ručno" in error.value.message


def test_import_creates_price_fact_with_source(project, tmp_path):
    shop = Shop()
    catalog = fetch_catalog(URL, tmp_path, shop.client(), sleep=noop)
    facts = import_products(project, catalog, ["apibites-sardina"], shop.client(), sleep=noop)
    price = [f for f in facts if "5,50 €" in f.text][0]
    assert price.usable and price.source == URL + "/products/apibites-sardina"
    assert any("ApiBites Sardina" in f.text for f in facts) and any("98% mesa" in f.text for f in facts)
    photos = [m for m in project.media() if m.kind == "product"]
    assert len(photos) == 2 and photos[0].product_handle == "apibites-sardina"
    assert all("width=2000" in r for r in shop.requests if "cdn.shopify" in r)


def test_prices_use_croatian_format(project, tmp_path):
    shop = Shop([product(price="1234.5")])
    catalog = fetch_catalog(URL, tmp_path, shop.client(), sleep=noop)
    facts = import_products(project, catalog, ["apibites-sardina"], shop.client(), sleep=noop)
    assert any("1.234,50 €" in f.text for f in facts)


def test_reimport_updates_facts_but_keeps_their_ids(project, tmp_path):
    first = Shop([product(price="5.50")])
    catalog = fetch_catalog(URL, tmp_path / "a", first.client(), sleep=noop)
    old = {f.id: f.text for f in import_products(project, catalog, ["apibites-sardina"], first.client(), sleep=noop)}
    second = Shop([product(price="6.00")])
    catalog = fetch_catalog(URL, tmp_path / "b", second.client(), sleep=noop)
    new = {f.id: f.text for f in import_products(project, catalog, ["apibites-sardina"], second.client(), sleep=noop)}
    assert old.keys() == new.keys() and any("6,00 €" in t for t in new.values())
    assert len([m for m in project.media() if m.kind == "product"]) == 2  # photos are not imported twice


def test_unknown_handle_is_explained(project, tmp_path):
    shop = Shop()
    catalog = fetch_catalog(URL, tmp_path, shop.client(), sleep=noop)
    with pytest.raises(ShopifyError, match="ne-postoji"):
        import_products(project, catalog, ["ne-postoji"], shop.client(), sleep=noop)


def label(project) -> MediaItem:
    item = MediaItem(id="M09", kind="product", file="inputs/products/label.png", sha256="b" * 64,
                     source_url=None, license_note=None, width=10, height=10, is_label=True)
    project.save_media([item])
    return item


def test_proposed_facts_wait_for_confirmation(project):
    label(project)
    [fact] = add_proposed(project, [ProposedFact(text="Sastav: valerijana", media_id="M09", language="sl")])
    assert fact.source_type == "label" and not fact.usable
    assert confirm_fact(project, fact.id).usable and project.facts()[0].usable


def test_same_proposed_fact_is_not_added_twice(project):
    label(project)
    proposed = [ProposedFact(text="Sastav: valerijana", media_id="M09", language="sl")]
    add_proposed(project, proposed)
    add_proposed(project, proposed)
    assert len(project.facts()) == 1


def test_proposed_fact_must_point_to_known_media(project):
    with pytest.raises(ValueError):
        add_proposed(project, [ProposedFact(text="x", media_id="M99", language="hr")])


def test_user_facts_are_usable_and_numbered(project):
    first = add_user_fact(project, "Apikumstvo pokriva hranu psa.", "https://www.apipet.eu/pages/apikumstvo")
    second = add_user_fact(project, "Šest pasa traži kuma.", None)
    assert (first.id, second.id) == ("F01", "F02") and first.usable and second.usable
    assert first.source_type == "page" and second.source_type == "user"


def test_failed_photo_downloads_are_reported_and_retryable(project, tmp_path):
    shop = Shop()
    catalog = fetch_catalog(URL, tmp_path, shop.client(), sleep=noop)
    original = shop.handler

    def cdn_down(request):
        return httpx.Response(502) if request.url.host == "cdn.shopify.com" else original(request)

    shop.handler = cdn_down
    with pytest.raises(ShopifyError, match="2 fotografij"):
        import_products(project, catalog, ["apibites-sardina"], shop.client(), sleep=noop)
    assert any("5,50 €" in f.text for f in project.facts())
    shop.handler = original
    import_products(project, catalog, ["apibites-sardina"], shop.client(), sleep=noop)
    assert len([m for m in project.media() if m.kind == "product"]) == 2
