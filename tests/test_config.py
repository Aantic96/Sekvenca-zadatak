import pytest

from recept.config import Config, ConfigError, load_config


def test_missing_file_gives_defaults(tmp_path):
    config = load_config(tmp_path / "config.toml")
    assert config == Config() and config.model == "sonnet" and config.timeout_s == 240
    assert config.max_image_px == 1200 and "liječ" in config.disease_stems


def test_file_overrides_defaults(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('model = "opus"\n', encoding="utf-8")
    assert load_config(path).model == "opus" and load_config(path).timeout_s == 240


@pytest.mark.parametrize("text", ["model = ", 'modle = "opus"', "timeout_s = 0"])
def test_bad_file_is_explained(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match="config.toml"):
        load_config(path)


def test_example_file_matches_defaults():
    from pathlib import Path

    assert load_config(Path(__file__).parent.parent / "config.example.toml") == Config()
