"""Data passed between the five steps. Everything saved to disk goes through these models."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Certainty = Literal["verified", "assumption"]
SourceType = Literal["product_import", "page", "label", "screenshot", "user"]
MediaKind = Literal["instagram", "product", "logo", "reference", "media", "font"]
Format = Literal["carousel", "reel", "single", "story"]
Layout = Literal["cover", "profile", "product", "photo_text", "meme", "cta"]
Background = Literal["bg", "accent", "ink", "photo_edge"]
Position = Literal["top", "middle", "bottom"]
Confidence = Literal["low", "medium", "high"]
CheckStatus = Literal["pass", "warn", "fail"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Fact(Model):
    id: str
    text: str
    kind: Certainty
    source_type: SourceType
    source: str
    checked_on: date
    confirmed_by_user: bool = False
    product_handle: str | None = None

    @property
    def usable(self) -> bool:
        """Posts may use a fact only if code imported it, or a person entered or confirmed it."""
        trusted = self.source_type in ("product_import", "user") or self.confirmed_by_user
        return self.kind == "verified" and trusted


class MediaItem(Model):
    id: str
    kind: MediaKind
    file: str
    sha256: str
    source_url: str | None
    license_note: str | None
    width: int | None
    height: int | None
    is_label: bool = False
    product_handle: str | None = None
    excluded: bool = False  # hidden from every step; the file and its entry are kept


class Brief(Model):
    brand_name: str
    instagram_url: str
    website_url: str
    why_brand: str
    audience: str
    goals: list[str]
    featured_products: list[str]
    ideas: list[str] = Field(max_length=3)
    inspiration: str
    avoid_phrases: list[str]
    font_head: str | None
    font_body: str | None


class Claim(Model):
    text: str
    kind: Certainty
    evidence: list[str]


class ProposedFact(Model):
    text: str
    media_id: str
    language: str


class Palette(Model):
    bg: str
    ink: str
    accent: str
    extra: list[str]


class Analysis(Model):
    tone: list[Claim]
    themes: list[Claim]
    visual_style: list[Claim]
    people_products: list[Claim]
    palette: Palette
    dos: list[str]
    donts: list[str]
    proposed_facts: list[ProposedFact]
    unavailable_sources: list[str]
    confidence: Confidence


class PlanPost(Model):
    id: int
    goal: str
    format: Format
    concept: str
    hook: str
    why_fits: str
    idea_source: Literal["user", "ai"]
    products: list[str]
    fact_ids: list[str]
    media_needed: list[str]


class Plan(Model):
    posts: list[PlanPost]

    @model_validator(mode="after")
    def three_posts_in_order(self):
        if [post.id for post in self.posts] != [1, 2, 3]:
            raise ValueError("plan needs exactly three posts with ids 1, 2 and 3, in order")
        return self


class Slide(Model):
    layout: Layout
    kicker: str
    headline: str
    body: str
    cta: str
    media_id: str | None
    background: Background
    fact_ids: list[str]
    alt_text: str


class Overlay(Model):
    start: float
    end: float
    text: str
    position: Position


class Reel(Model):
    clip_media_id: str
    overlays: list[Overlay]
    end_slide: Slide
    end_seconds: float = 2.5


class Post(Model):
    id: int
    format: Format
    goal: str
    reason: str
    slides: list[Slide]
    reel: Reel | None
    caption: str
    hashtags: list[str]
    fact_ids: list[str]


class CheckItem(Model):
    id: str
    source: Literal["code", "claude"]
    status: CheckStatus
    message: str
    post_id: int | None
    override_reason: str | None = None


class CheckReport(Model):
    items: list[CheckItem]


class CallRecord(Model):
    step: str
    model: str
    prompt_sha: str
    started_at: datetime
    duration_s: float
    input_tokens: int
    output_tokens: int
    result: str
