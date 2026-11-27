"""Start the app: `uv run recept`, then open the address it prints."""

from pathlib import Path

import uvicorn

from recept.config import ConfigError, load_config
from recept.web.app import create_app


def main() -> None:
    root = Path.cwd()
    try:
        config = load_config(root / "config.toml")
    except ConfigError as error:
        raise SystemExit(error) from None
    app = create_app(root / config.projects_dir, config)
    print(f"Recept radi na http://127.0.0.1:{config.port}  (zaustavi s Ctrl+C)")
    uvicorn.run(app, host="127.0.0.1", port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
