from datetime import date

import pytest
from pydantic import ValidationError

from conftest import make_brief, make_plan_post
from recept.models import Fact, Plan


def fact(**changes) -> Fact:
    data = dict(id="F01", text="x", kind="verified", source_type="product_import",
                source="https://test.example/products/a", checked_on=date(2026, 11, 25))
    return Fact(**(data | changes))


def test_imported_and_user_facts_are_usable():
    assert fact().usable
    assert fact(source_type="user").usable


@pytest.mark.parametrize("source_type", ["label", "screenshot", "page"])
def test_read_facts_need_confirmation(source_type):
    assert not fact(source_type=source_type).usable
    assert fact(source_type=source_type, confirmed_by_user=True).usable


def test_assumption_is_never_usable():
    assert not fact(kind="assumption", confirmed_by_user=True).usable


def test_plan_has_exactly_three_posts_in_order():
    with pytest.raises(ValidationError):
        Plan(posts=[make_plan_post(1), make_plan_post(2)])
    with pytest.raises(ValidationError):
        Plan(posts=[make_plan_post(1), make_plan_post(1), make_plan_post(3)])


def test_brief_takes_at_most_three_ideas():
    with pytest.raises(ValidationError):
        make_brief(ideas=["a", "b", "c", "d"])


def test_unknown_fields_are_refused():
    with pytest.raises(ValidationError):
        make_brief(surprise="x")
