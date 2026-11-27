"""The fact list: the only things posts may claim."""

from datetime import date

from recept.models import Fact, ProposedFact
from recept.project import Project


def next_fact_id(facts: list[Fact]) -> str:
    number = max((int(fact.id[1:]) for fact in facts if fact.id[1:].isdigit()), default=0) + 1
    return f"F{number:02d}"


def add_user_fact(project: Project, text: str, source_url: str | None) -> Fact:
    """A fact the user typed or pasted. Entering it counts as confirming it."""
    facts = project.facts()
    fact = Fact(id=next_fact_id(facts), text=text.strip(), kind="verified",
                source_type="page" if source_url else "user", source=source_url or "unos korisnika",
                checked_on=date.today(), confirmed_by_user=True)
    project.save_facts([*facts, fact])
    return fact


def add_proposed(project: Project, proposed: list[ProposedFact]) -> list[Fact]:
    """Facts Claude read from labels or screenshots. They stay unusable until the user confirms them."""
    media = {item.id: item for item in project.media()}
    facts, result = project.facts(), []
    for item in proposed:
        if item.media_id not in media:
            raise ValueError(f"Nepoznata slika {item.media_id}.")
        source = media[item.media_id]
        existing = next((f for f in facts if f.text == item.text and f.source == source.file), None)
        if existing is None:
            existing = Fact(id=next_fact_id(facts), text=item.text, kind="verified",
                            source_type="label" if source.is_label else "screenshot", source=source.file,
                            checked_on=date.today(), product_handle=source.product_handle)
            facts.append(existing)
        result.append(existing)
    project.save_facts(facts)
    return result


def confirm_fact(project: Project, fact_id: str) -> Fact:
    facts = project.facts()
    for index, fact in enumerate(facts):
        if fact.id == fact_id:
            facts[index] = fact.model_copy(update={"confirmed_by_user": True})
            project.save_facts(facts)
            return facts[index]
    raise KeyError(fact_id)
