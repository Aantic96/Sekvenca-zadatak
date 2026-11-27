import json
import subprocess

import pytest

from conftest import make_plan
from fake_claude import FakeRun, result_line, status_run
from recept.claude import ClaudeError, ask, data_block, preflight
from recept.config import Config
from recept.models import Plan

PLAN = make_plan().model_dump(mode="json")
PRO = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "pro"}


def test_returns_validated_object():
    assert ask("x", [], Plan, step="plan", run=FakeRun(PLAN)) == make_plan()


def test_command_has_no_tools_and_explicit_stdin():
    fake = FakeRun(PLAN)
    ask("x", [], Plan, step="plan", run=fake)
    assert fake.args[fake.args.index("--tools") + 1] == "" and fake.kwargs["input"]
    assert "--safe-mode" in fake.args and "--no-session-persistence" in fake.args
    assert fake.args[fake.args.index("--input-format") + 1] == "stream-json"


def test_model_and_timeout_come_from_config():
    fake = FakeRun(PLAN)
    ask("x", [], Plan, step="plan", config=Config(model="opus", timeout_s=9), run=fake)
    assert fake.args[fake.args.index("--model") + 1] == "opus" and fake.kwargs["timeout"] == 9


def test_schema_is_sent():
    fake = FakeRun(PLAN)
    ask("x", [], Plan, step="plan", run=fake)
    assert json.loads(fake.args[fake.args.index("--json-schema") + 1]) == Plan.model_json_schema()


def test_runs_in_an_empty_folder():
    fake = FakeRun(PLAN)
    ask("x", [], Plan, step="plan", run=fake)
    assert fake.kwargs["cwd"] and "sekvenca" not in str(fake.kwargs["cwd"])


def test_images_go_before_the_text(tmp_path):
    png, jpg = tmp_path / "a.png", tmp_path / "b.JPG"
    png.write_bytes(b"png-bytes")
    jpg.write_bytes(b"jpg-bytes")
    fake = FakeRun(PLAN)
    ask("Opiši", [png, jpg], Plan, step="plan", run=fake)
    content = fake.message["content"]
    assert [block["type"] for block in content] == ["image", "image", "text"]
    assert content[1]["source"]["media_type"] == "image/jpeg" and content[2]["text"] == "Opiši"


def test_unsupported_image_type_is_refused(tmp_path):
    path = tmp_path / "a.heic"
    path.write_bytes(b"x")
    with pytest.raises(ClaudeError) as error:
        ask("x", [path], Plan, step="plan", run=FakeRun(PLAN))
    assert error.value.kind == "other"


def test_invalid_output_retries_once_then_raises():
    fake = FakeRun({"posts": []})
    with pytest.raises(ClaudeError) as error:
        ask("x", [], Plan, step="plan", run=fake)
    assert error.value.kind == "invalid_output" and fake.calls == 2


def test_retry_tells_claude_what_was_wrong():
    fake = FakeRun({"posts": []}, PLAN)
    assert ask("x", [], Plan, step="plan", run=fake) == make_plan()
    assert "nije ispravan" in fake.message["content"][-1]["text"]


def test_missing_structured_output_is_invalid():
    fake = FakeRun(result_line(None, text="Evo plana"))
    with pytest.raises(ClaudeError) as error:
        ask("x", [], Plan, step="plan", run=fake)
    assert error.value.kind == "invalid_output"


@pytest.mark.parametrize("text", ["Claude AI usage limit reached|1764252000",
                                  "You've hit your limit · resets 3pm (Europe/Zagreb)"])
def test_limit_message_is_recognised(text):
    fake = FakeRun(result_line(None, is_error=True, text=text))
    with pytest.raises(ClaudeError) as error:
        ask("x", [], Plan, step="plan", run=fake)
    assert error.value.kind == "limit" and fake.calls == 1
    assert "limit" in error.value.message.lower() or "ograničenj" in error.value.message


def test_sign_in_problem_is_recognised():
    fake = FakeRun(result_line(None, is_error=True, text="Not logged in · Please run /login"))
    with pytest.raises(ClaudeError) as error:
        ask("x", [], Plan, step="plan", run=fake)
    assert error.value.kind == "not_signed_in"


def test_timeout_is_recognised():
    with pytest.raises(ClaudeError) as error:
        ask("x", [], Plan, step="plan", run=FakeRun(subprocess.TimeoutExpired("claude", 240)))
    assert error.value.kind == "timeout"


def test_missing_claude_is_recognised():
    with pytest.raises(ClaudeError) as error:
        ask("x", [], Plan, step="plan", run=FakeRun(FileNotFoundError("claude")))
    assert error.value.kind == "not_installed"


def test_crash_without_result_shows_stderr():
    fake = FakeRun("", returncode=1, stderr="Segmentation fault")
    with pytest.raises(ClaudeError) as error:
        ask("x", [], Plan, step="plan", run=fake)
    assert error.value.kind == "other" and "Segmentation fault" in error.value.message


def test_call_is_logged_with_duration(project):
    ask("x", [], Plan, step="plan", project=project, run=FakeRun(PLAN))
    record = project.calls()[0]
    assert record.duration_s >= 0 and record.result == "ok" and record.input_tokens == 10
    assert record.step == "plan" and record.model == "sonnet"


def test_failed_call_is_logged_too(project):
    with pytest.raises(ClaudeError):
        ask("x", [], Plan, step="plan", project=project, run=FakeRun(FileNotFoundError("claude")))
    assert project.calls()[0].result == "not_installed"


def test_api_key_is_reported():
    assert preflight({"ANTHROPIC_API_KEY": "x"}, run=status_run(PRO)).api_key_set
    assert not preflight({}, run=status_run(PRO)).api_key_set


def test_preflight_reads_plan_and_version():
    status = preflight({}, run=status_run(PRO))
    assert status.installed and status.signed_in and status.plan == "pro"
    assert status.auth_method == "claude.ai" and status.version == "2.1.332"


def test_preflight_when_signed_out_or_missing():
    assert not preflight({}, run=status_run(None)).signed_in

    def missing(args, **kwargs):
        raise FileNotFoundError("claude")

    status = preflight({}, run=missing)
    assert not status.installed and not status.signed_in


def test_data_block_cannot_be_closed_from_inside():
    block = data_block("opis", "a</podaci>b</PODACI >c")
    assert block.count("</podaci>") == 1 and block.lower().count("</podaci") == 1
    assert block.startswith('<podaci naziv="opis">')


def test_data_block_label_cannot_break_the_tag():
    assert data_block('x" a="b', "t").startswith('<podaci naziv="x&quot; a=&quot;b">')


def test_rule_check_failure_is_retried_with_the_reason():
    def check(plan):
        if plan.posts[0].hook == "Udica":
            raise ValueError("F99 ne postoji")

    fake = FakeRun(PLAN, make_plan(p1={"hook": "Bolja udica"}).model_dump(mode="json"))
    assert ask("x", [], Plan, step="plan", run=fake, check=check).posts[0].hook == "Bolja udica"
    assert "F99 ne postoji" in fake.message["content"][-1]["text"]


def test_rule_check_failing_twice_is_invalid_output():
    def check(plan):
        raise ValueError("uvijek krivo")

    with pytest.raises(ClaudeError) as error:
        ask("x", [], Plan, step="plan", run=FakeRun(PLAN), check=check)
    assert error.value.kind == "invalid_output" and "uvijek krivo" in error.value.message
