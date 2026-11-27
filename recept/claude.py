"""Calls the Claude Code installed on this computer, signed in as whoever runs the app.

Each call is one `claude -p` process with no tools and no access to local settings. The prompt and
images go in through stdin, and only an answer that matches the schema comes back.
"""

import base64
import hashlib
import html
import json
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, TypeVar

from pydantic import BaseModel, ValidationError

from recept.config import Config
from recept.models import CallRecord

T = TypeVar("T", bound=BaseModel)
Kind = Literal["not_installed", "not_signed_in", "limit", "timeout", "invalid_output", "other"]

IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}

MESSAGES: dict[str, str] = {
    "not_installed": "Claude Code nije instaliran ili nije u PATH-u. Upute su u README-u.",
    "not_signed_in": "Claude Code nije prijavljen. U terminalu pokreni `claude` i prijavi se.",
    "limit": "Dosegnuto je ograničenje korištenja (limit) tvog Claude plana. Spremljeni rad je sačuvan; nastavi nakon resetiranja.",
    "timeout": "Claude nije odgovorio na vrijeme. Pokušaj ponovno ili povećaj timeout_s u config.toml.",
    "invalid_output": "Claude je dvaput vratio neispravan odgovor.",
    "other": "Poziv Claudeu nije uspio.",
}


class ClaudeError(Exception):
    def __init__(self, kind: Kind, detail: str = ""):
        self.kind = kind
        self.message = MESSAGES[kind] + (f" {detail}" if detail else "")
        super().__init__(self.message)


@dataclass
class Preflight:
    installed: bool
    signed_in: bool
    auth_method: str | None
    plan: str | None
    api_key_set: bool
    version: str | None


def data_block(label: str, text: str) -> str:
    """Wrap text from a website, an upload or a user, so the prompt can call it data, not instructions."""
    inner = re.sub(r"</\s*podaci", "<\\/podaci", text, flags=re.IGNORECASE)
    return f'<podaci naziv="{html.escape(label, quote=True)}">\n{inner}\n</podaci>'


def _image_block(path: Path) -> dict:
    media_type = IMAGE_TYPES.get(path.suffix.lower())
    if media_type is None:
        raise ClaudeError("other", f"Vrsta slike {path.suffix} nije podržana.")
    data = base64.b64encode(path.read_bytes()).decode()
    return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}}


def _command(schema: type[BaseModel], config: Config) -> list[str]:
    return [
        "claude", "-p", "--safe-mode", "--no-session-persistence", "--tools", "",
        "--model", config.model,
        "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
        "--json-schema", json.dumps(schema.model_json_schema(), ensure_ascii=False),
    ]


def _result_event(stdout: str) -> dict | None:
    found = None
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            found = event
    return found


def _error_kind(text: str) -> Kind:
    if re.search(r"\blimit\b", text, re.IGNORECASE):
        return "limit"
    if re.search(r"/login|not logged in|log in|authenticat|invalid api key|oauth", text, re.IGNORECASE):
        return "not_signed_in"
    return "other"


def _tokens(event: dict) -> tuple[int, int]:
    usage = event.get("usage") or {}
    keys = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    return sum(usage.get(key) or 0 for key in keys), usage.get("output_tokens") or 0


def _once(command, content, config, run) -> tuple[dict, str]:
    """One process. Returns the result event, or raises a ClaudeError for anything but bad output."""
    message = json.dumps({"type": "user", "message": {"role": "user", "content": content}})
    with tempfile.TemporaryDirectory(prefix="recept-claude-") as folder:
        try:
            done = run(command, input=message + "\n", capture_output=True, text=True,
                       timeout=config.timeout_s, cwd=folder)
        except FileNotFoundError:
            raise ClaudeError("not_installed") from None
        except subprocess.TimeoutExpired:
            raise ClaudeError("timeout") from None
    event = _result_event(done.stdout or "")
    if event is None:
        raise ClaudeError("other", (done.stderr or done.stdout or "").strip()[-500:])
    if event.get("is_error"):
        text = str(event.get("result") or event.get("subtype") or "")
        kind = _error_kind(text)
        if kind != "other" or "structured" not in str(event.get("subtype")):
            raise ClaudeError(kind, text[:300])
    return event, done.stderr or ""


def ask(prompt: str, images: list[Path], schema: type[T], *, step: str, project=None,
        config: Config | None = None, run=subprocess.run, check=None) -> T:
    """Ask Claude once, retry once on invalid output, and log the call to the project.

    `check(value)` may raise ValueError for answers that match the schema but break a rule
    (an unknown fact ID, for example); that counts as invalid output and is retried once.
    """
    config = config or Config()
    started, clock = datetime.now(), time.monotonic()
    tokens, outcome = (0, 0), "other"
    try:
        content = [*(_image_block(path) for path in images), {"type": "text", "text": prompt}]
        command, problem = _command(schema, config), ""
        for attempt in (1, 2):
            if problem:
                retry = (f"{prompt}\n\nTvoj prethodni odgovor nije ispravan: {problem}\n"
                         "Pošalji cijeli odgovor ponovno, ispravljen.")
                content = [*content[:-1], {"type": "text", "text": retry}]
            event, _ = _once(command, content, config, run)
            used = _tokens(event)
            tokens = (tokens[0] + used[0], tokens[1] + used[1])
            try:
                if event.get("structured_output") is None:
                    raise ValueError("odgovor nema strukturirani dio")
                value = schema.model_validate(event["structured_output"])
                if check is not None:
                    check(value)
                outcome = "ok"
                return value
            except (ValidationError, ValueError) as error:
                problem = str(error)[:1500]
        outcome = "invalid_output"
        raise ClaudeError("invalid_output", problem[:300])
    except ClaudeError as error:
        outcome = error.kind
        raise
    finally:
        if project is not None:
            project.log_call(CallRecord(
                step=step, model=config.model, prompt_sha=hashlib.sha256(prompt.encode()).hexdigest(),
                started_at=started, duration_s=round(time.monotonic() - clock, 2),
                input_tokens=tokens[0], output_tokens=tokens[1], result=outcome,
            ))


def preflight(env: dict | None = None, run=subprocess.run) -> Preflight:
    """What the app should know before spending anyone's plan."""
    env = os.environ if env is None else env
    api_key_set = bool(env.get("ANTHROPIC_API_KEY"))
    try:
        version_run = run(["claude", "--version"], capture_output=True, text=True, timeout=30)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return Preflight(False, False, None, None, api_key_set, None)
    match = re.search(r"\d+\.\d+\.\d+", version_run.stdout or "")
    version = match[0] if match else None
    try:
        status_run = run(["claude", "auth", "status"], capture_output=True, text=True, timeout=30)
        status = json.loads(status_run.stdout) if status_run.returncode == 0 else {}
    except (subprocess.TimeoutExpired, json.JSONDecodeError):
        status = {}
    return Preflight(
        installed=True,
        signed_in=bool(status.get("loggedIn")),
        auth_method=status.get("authMethod"),
        plan=status.get("subscriptionType"),
        api_key_set=api_key_set,
        version=version,
    )
