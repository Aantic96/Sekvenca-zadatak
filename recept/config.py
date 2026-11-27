"""Settings from config.toml. A missing file means defaults."""

import tomllib
from pathlib import Path

from pydantic import Field, ValidationError

from recept.models import Model

DISEASE_STEMS = [
    "liječ", "izliječ", "ozdrav", "sprječav", "spriječ", "terapij",
    "bolest", "anksio", "artrit", "alergij", "upal",
]


class ConfigError(Exception):
    pass


class Config(Model):
    model: str = "sonnet"
    timeout_s: int = Field(default=240, gt=0)
    max_image_px: int = Field(default=1200, gt=0)
    port: int = Field(default=8000, gt=0, lt=65536)
    projects_dir: str = "projects"
    disease_stems: list[str] = Field(default_factory=lambda: list(DISEASE_STEMS))


def load_config(path: Path) -> Config:
    if not path.exists():
        return Config()
    try:
        return Config(**tomllib.loads(path.read_text(encoding="utf-8")))
    except (tomllib.TOMLDecodeError, ValidationError) as error:
        raise ConfigError(f"Datoteka {path.name} nije ispravna: {error}") from error
