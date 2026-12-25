"""The chat qualification case files: shape, naming and tool coverage per contract."""

from __future__ import annotations

import importlib.util
import json
import sys
import urllib.error
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from modelforge_api.domain.capability_evaluation import (
    CapabilityEvaluationRunCreate,
    CapabilityEvaluationSuiteCreate,
)
from modelforge_api.persistence.models import Base, Capability, CapabilityContract
from modelforge_api.services.capability_evaluation import CapabilityEvaluationService

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "config" / "evaluation" / "chat"
CAPABILITIES = ROOT / "config" / "capabilities"
KEYS = ["assistant.fast.v1", "assistant.general.v2", "assistant.creative.v1", "assistant.code.v1"]
TOOL_CAPABLE = {"assistant.fast.v1", "assistant.general.v2", "assistant.code.v1"}

SCRIPT = ROOT / "scripts" / "chat_qualification_eval.py"
spec = importlib.util.spec_from_file_location("chat_qualification_eval", SCRIPT)
assert spec and spec.loader
runner = importlib.util.module_from_spec(spec)
sys.modules["chat_qualification_eval"] = runner
spec.loader.exec_module(runner)


def load(stem: str) -> dict[str, Any]:
    return json.loads((CASES / f"{stem}.json").read_text("utf-8"))  # type: ignore[no-any-return]


def test_exactly_the_four_chat_case_files_exist() -> None:
    assert sorted(path.stem for path in CASES.glob("*.json")) == sorted(KEYS)


@pytest.mark.parametrize("stem", KEYS)
def test_case_file_shape(stem: str) -> None:
    document = load(stem)
    name, _, version = stem.rpartition(".v")
    assert document["capability"] == f"{name}@{version}"
    cases = document["cases"]
    assert len(cases) >= 3
    ids = [case["id"] for case in cases]
    assert len(set(ids)) == len(ids)
    for case in cases:
        assert case["messages"] and all(
            message["role"] in {"system", "user", "assistant", "tool"} for message in case["messages"]
        )
        assert all(isinstance(message.get("content"), str) for message in case["messages"])
        assert set(case) <= {"id", "messages", "tools", "expect_tool_call", "max_latency_ms"}
        if case.get("expect_tool_call"):
            assert case["tools"]


@pytest.mark.parametrize("stem", KEYS)
def test_tool_cases_match_the_contract(stem: str) -> None:
    cases = load(stem)["cases"]
    tool_cases = [case for case in cases if case.get("expect_tool_call")]
    manifest = yaml.safe_load((CAPABILITIES / f"{stem}.yaml").read_text("utf-8"))
    declares_tools = "tool_call" in manifest["modalities"]["output"]
    assert declares_tools == (stem in TOOL_CAPABLE)
    if declares_tools:
        assert tool_cases
    else:
        assert not tool_cases and not any("tools" in case for case in cases)


def test_general_reuses_the_eight_comparison_shapes() -> None:
    ids = {case["id"] for case in load("assistant.general.v2")["cases"]}
    assert len(ids) >= 8
    assert {"netops-config", "example-mesh-actions-json", "tool-call"} <= ids


def test_cases_name_no_concrete_model() -> None:
    text = "".join((CASES / f"{stem}.json").read_text("utf-8").lower() for stem in KEYS)
    for name in ("gemma", "qwen", "llama", "mistral", "ollama"):
        assert name not in text


# ---------------------------------------------------------------- the runner


def completion(content: str | None, tool_calls: Any = None) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {"choices": [{"index": 0, "message": message, "finish_reason": "stop"}]}


GOOD_CALL = [
    {"id": "call_1", "type": "function", "function": {"name": "f", "arguments": '{"a": 1}'}}
]
DEPLOYMENT_ID = "4007cf05-9e8d-4081-9ddd-ca85827bfdb3"
CANDIDATE_ID = "17f8910e-89cc-40b6-9717-c1bb48d7cf71"
ACCELERATOR_ID = "d3333e43-a80d-4595-bdca-a69c2d622182"
PROBE_ID = "fa7bd82b-bae8-4893-8ddf-1a037d5eba50"
SUITE_ID = "9d3f5c0e-6a4b-4c5e-8a43-0c5f2f9a1b11"
CLIENT = "client-secret-value"
OPERATOR = "operator-secret-value"


def fast_document() -> dict[str, Any]:
    return runner.load_cases(CASES / "assistant.fast.v1.json", "assistant.fast@1")


class FakeControlPlane:
    def __init__(self, document: dict[str, Any], *, answer: str = "Een antwoord.") -> None:
        self.document = document
        self.answer = answer
        self.calls: list[tuple[str, str, Any, str, str]] = []
        self.suite_posts: list[dict[str, Any]] = []
        self.run_posts: list[dict[str, Any]] = []
        self.fail_chat: Exception | None = None

    def __call__(self, method: str, path: str, payload: Any, secret: str, kind: str) -> Any:
        self.calls.append((method, path, payload, secret, kind))
        if path == "/v1/chat/completions":
            if self.fail_chat:
                raise self.fail_chat
            case = next(
                item for item in self.document["cases"] if item["messages"] == payload["messages"]
            )
            if case.get("expect_tool_call"):
                return completion(None, GOOD_CALL)
            return completion(self.answer)
        if path == runner.DEPLOYMENTS_PATH:
            name, _, version = self.document["capability"].partition("@")
            return [
                {
                    "id": DEPLOYMENT_ID,
                    "capability": name,
                    "contract_version": int(version),
                    "status": "candidate",
                    "deployment_candidate_id": CANDIDATE_ID,
                    "accelerator_id": ACCELERATOR_ID,
                }
            ]
        if path == f"/api/v1/deployment-candidates/{CANDIDATE_ID}":
            return {"runtime_probe_id": PROBE_ID}
        if path == f"/api/v1/runtime-probes/{PROBE_ID}":
            return {
                "status": "completed",
                "environment_fingerprint": "a" * 64,
                "measured_resources": {
                    "peak_vram_bytes": 9_000_000_000,
                    "baseline_vram_bytes": 1_000_000_000,
                    "loaded_vram_bytes": 8_000_000_000,
                },
            }
        if path == f"/api/v1/hardware/accelerators/{ACCELERATOR_ID}":
            return {
                "telemetry": {
                    "used_vram_bytes": {"value": 9_500_000_000},
                    "observed_at": datetime.now(UTC).isoformat(),
                }
            }
        if path == runner.SUITES_PATH and method == "POST":
            self.suite_posts.append(payload)
            return {"id": SUITE_ID}
        if path == runner.RUNS_PATH and method == "POST":
            self.run_posts.append(payload)
            return {"id": "run-1", "evidence_digest": "b" * 64}
        raise AssertionError(path)


def run(control: FakeControlPlane, *, execute: bool = True) -> Any:
    options = runner.Options(DEPLOYMENT_ID, PROBE_ID, "abc123", execute)
    return runner.qualify(
        control, CLIENT, OPERATOR, control.document, options, sample_seconds=0.01
    )


def test_runner_passes_a_plain_answer_and_a_well_formed_tool_call() -> None:
    plain = {"id": "a", "messages": [{"role": "user", "content": "hoi"}]}
    tool = {**plain, "id": "b", "expect_tool_call": True, "tools": [{"type": "function"}]}
    assert runner.evaluate_response(plain, completion("Hallo"), 10.0)["status"] == "passed"
    assert runner.evaluate_response(tool, completion(None, GOOD_CALL), 10.0)["status"] == "passed"


@pytest.mark.parametrize(
    "calls",
    [
        None,
        [{"id": "", "type": "function", "function": {"name": "f", "arguments": "{}"}}],
        [{"id": "c", "type": "function", "function": {"name": "f", "arguments": {"a": 1}}}],
        [{"id": "c", "type": "function", "function": {"name": "f", "arguments": "not json"}}],
    ],
)
def test_runner_fails_a_tool_case_without_a_well_formed_call(calls: Any) -> None:
    case = {"id": "b", "messages": [], "expect_tool_call": True, "tools": [{}]}
    assert runner.evaluate_response(case, completion("tekst", calls), 10.0)["status"] == "failed"


def test_runner_fails_empty_answers_and_slow_answers() -> None:
    case = {"id": "a", "messages": [], "max_latency_ms": 100}
    assert runner.evaluate_response(case, completion("  "), 10.0)["status"] == "failed"
    assert runner.evaluate_response(case, completion("ok"), 500.0)["status"] == "failed"


def test_runner_takes_secrets_from_the_environment_only() -> None:
    parsed = runner.parser().parse_args(["--capability", "assistant.fast@1", "--cases", "c.json"])
    assert not any("key" in name or "token" in name for name in vars(parsed))
    with pytest.raises(runner.Refused):
        runner.read_key({})
    assert runner.read_key({"MODELFORGE_PROJECT_KEY": " k "}) == "k"


def test_runner_refuses_a_cases_file_for_another_capability() -> None:
    path = CASES / "assistant.fast.v1.json"
    with pytest.raises(runner.Refused):
        runner.load_cases(path, "assistant.code@1")
    assert runner.load_cases(path, "assistant.fast@1")["capability"] == "assistant.fast@1"


@pytest.mark.parametrize("stem", KEYS)
def test_emitted_suite_is_accepted_by_the_real_validator(stem: str) -> None:
    document = load(stem)
    suite = runner.suite_definition(document)
    parsed = CapabilityEvaluationSuiteCreate.model_validate(suite)
    assert parsed.evaluation_type == "llm"
    assert len(parsed.cases) >= 3
    assert [case.key for case in parsed.cases] == [case["id"] for case in document["cases"]]
    assert parsed.capability + f"@{parsed.contract_version}" == document["capability"]
    assert {"task_success", "latency_ms", "peak_vram_bytes"} == set(suite["thresholds"])


@pytest.mark.parametrize("stem", KEYS)
def test_the_suite_is_created_by_the_real_service_from_the_manifest_contract(stem: str) -> None:
    document = load(stem)
    manifest = yaml.safe_load((CAPABILITIES / f"{stem}.yaml").read_text("utf-8"))
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        capability = Capability(key=manifest["capability"], description="chat")
        session.add(capability)
        session.flush()
        session.add(
            CapabilityContract(
                capability_id=capability.id,
                version=manifest["version"],
                input_schema={},
                output_schema={},
                contract=manifest,
                upgrade_class="behavioral",
            )
        )
        session.commit()
        suite = CapabilityEvaluationService(session).create_suite(
            CapabilityEvaluationSuiteCreate.model_validate(runner.suite_definition(document))
        )
    assert {case.key for case in suite.cases} == {case["id"] for case in document["cases"]}


def test_an_edited_case_file_registers_as_a_new_suite_revision() -> None:
    stem = "assistant.general.v2"
    document = load(stem)
    edited = json.loads(json.dumps(document))
    edited["cases"][0]["messages"][-1]["content"] += " Antwoord in een zin."
    original, changed = runner.suite_definition(document), runner.suite_definition(edited)
    assert original["key"] == changed["key"]
    assert original["revision"] != changed["revision"]
    assert runner.suite_definition(document)["revision"] == original["revision"]
    manifest = yaml.safe_load((CAPABILITIES / f"{stem}.yaml").read_text("utf-8"))
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        capability = Capability(key=manifest["capability"], description="chat")
        session.add(capability)
        session.flush()
        session.add(
            CapabilityContract(
                capability_id=capability.id,
                version=manifest["version"],
                input_schema={},
                output_schema={},
                contract=manifest,
                upgrade_class="behavioral",
            )
        )
        session.commit()
        service = CapabilityEvaluationService(session)
        first = service.create_suite(CapabilityEvaluationSuiteCreate.model_validate(original))
        second = service.create_suite(CapabilityEvaluationSuiteCreate.model_validate(changed))
    assert first.id != second.id


def test_a_passing_run_has_the_shape_the_approval_gate_checks() -> None:
    document = fast_document()
    control = FakeControlPlane(document)
    outcome = run(control)
    assert outcome.exit_code == 0 and outcome.summary["outcome"] == "passed"
    assert control.suite_posts == [runner.suite_definition(document)]
    body = control.run_posts[0]
    parsed = CapabilityEvaluationRunCreate.model_validate(body)
    assert str(parsed.suite_id) == SUITE_ID and str(parsed.capability_deployment_id) == DEPLOYMENT_ID
    assert body["status"] == "completed"
    suite_keys = {case["key"] for case in control.suite_posts[0]["cases"]}
    run_keys = [case["case_key"] for case in body["cases"]]
    assert set(run_keys) == suite_keys and len(run_keys) == len(set(run_keys)) >= 3
    assert set(body["metrics"]) == {"task_success", "latency_ms", "peak_vram_bytes"}
    assert body["metrics"]["task_success"] >= 1 and body["metrics"]["latency_ms"] > 0
    assert body["resource_metrics"]["peak_vram_bytes"] >= 9_500_000_000
    assert body["environment_fingerprint"] == "a" * 64
    assert all(item["status"] == "passed" for item in body["cases"])
    assert all(item["metrics"]["latency_ms"] > 0 for item in body["cases"])
    chat = [call for call in control.calls if call[1] == "/v1/chat/completions"]
    assert {call[2]["model"] for call in chat} == {"assistant.fast@1"}
    assert all(call[3] == CLIENT and call[4] == "client" for call in chat)
    assert "Een antwoord" not in json.dumps(outcome.summary) + json.dumps(body)


def test_a_failing_case_is_recorded_as_failed_without_a_retry() -> None:
    control = FakeControlPlane(fast_document(), answer="  ")
    outcome = run(control)
    assert outcome.exit_code == 1 and outcome.summary["outcome"] == "failed"
    chat = [call for call in control.calls if call[1] == "/v1/chat/completions"]
    assert len(chat) == len(control.document["cases"])
    body = control.run_posts[0]
    CapabilityEvaluationRunCreate.model_validate(body)
    assert body["status"] == "failed" and body["metrics"]["task_success"] < 1


def test_a_call_error_is_a_case_error_with_a_stable_code() -> None:
    control = FakeControlPlane(fast_document())
    control.fail_chat = urllib.error.URLError("refused")
    outcome = run(control)
    assert outcome.exit_code == 1
    assert {item["error_code"] for item in outcome.summary["cases"]} == {"TRANSPORT_ERROR"}
    assert all(item["status"] == "error" for item in control.run_posts[0]["cases"])


def test_without_execute_nothing_is_posted_and_nothing_is_invoked() -> None:
    control = FakeControlPlane(fast_document())
    outcome = run(control, execute=False)
    assert outcome.summary["outcome"] == "preflight_passed"
    assert not control.suite_posts and not control.run_posts
    assert not any(call[1] == "/v1/chat/completions" for call in control.calls)


def test_a_probe_that_is_not_the_candidates_is_refused() -> None:
    control = FakeControlPlane(fast_document())
    options = runner.Options(DEPLOYMENT_ID, "other-probe", "abc", True)
    outcome = runner.qualify(control, CLIENT, OPERATOR, control.document, options)
    assert outcome.exit_code == 2 and outcome.summary["error_code"] == "PROBE_NOT_OF_CANDIDATE"
    assert not control.suite_posts


def test_an_unexpected_error_is_an_internal_error_not_a_refusal(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("secret upstream text")

    monkeypatch.setenv("MODELFORGE_PROJECT_KEY", CLIENT)
    monkeypatch.setenv("MODELFORGE_OPERATOR_TOKEN", OPERATOR)
    monkeypatch.setattr(runner, "qualify", boom)
    code = runner.main(
        [
            "--base-url", "https://x.example", "--capability", "assistant.fast@1",
            "--cases", str(CASES / "assistant.fast.v1.json"),
            "--deployment-id", DEPLOYMENT_ID, "--probe-id", PROBE_ID,
        ]
    )  # fmt: skip
    out = json.loads(capsys.readouterr().out)
    assert code == 3 and out["outcome"] == "internal_error" and out["type"] == "RuntimeError"
    assert "secret" not in json.dumps(out)


def test_case_files_use_documentation_addresses_only() -> None:
    text = "".join((CASES / f"{stem}.json").read_text("utf-8") for stem in KEYS)
    assert "10.99." not in text and "192.0.2." in text
