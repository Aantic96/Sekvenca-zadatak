"""A stand-in for the `claude` command, so tests never use anyone's plan."""

import json
import subprocess


def result_line(structured=None, *, is_error=False, text="", subtype="success", tokens=(10, 5)):
    event = {
        "type": "result",
        "subtype": subtype,
        "is_error": is_error,
        "result": text,
        "usage": {"input_tokens": tokens[0], "cache_read_input_tokens": 0,
                  "cache_creation_input_tokens": 0, "output_tokens": tokens[1]},
    }
    if structured is not None:
        event["structured_output"] = structured
    return json.dumps(event)


class FakeRun:
    """Answers each call with the next scripted reply: a dict, a stdout string, or an exception."""

    def __init__(self, *replies, returncode=0, stderr=""):
        self.replies = list(replies)
        self.returncode, self.stderr = returncode, stderr
        self.calls, self.args, self.kwargs, self.inputs = 0, None, None, []

    def __call__(self, args, **kwargs):
        self.calls += 1
        self.args, self.kwargs = args, kwargs
        self.inputs.append(kwargs.get("input"))
        reply = self.replies[min(self.calls, len(self.replies)) - 1]
        if isinstance(reply, BaseException):
            raise reply
        stdout = reply if isinstance(reply, str) else "\n".join(
            [json.dumps({"type": "system", "subtype": "init"}), result_line(reply)]
        )
        return subprocess.CompletedProcess(args, self.returncode, stdout, self.stderr)

    @property
    def message(self) -> dict:
        return json.loads(self.inputs[-1])["message"]


def status_run(auth: dict | None, version="2.1.332 (Claude Code)"):
    """Fake for preflight: answers `claude --version` and `claude auth status`."""

    def run(args, **kwargs):
        if args[1:] == ["--version"]:
            return subprocess.CompletedProcess(args, 0, version, "")
        if auth is None:
            return subprocess.CompletedProcess(args, 1, "", "Not logged in")
        return subprocess.CompletedProcess(args, 0, json.dumps(auth), "")

    return run
