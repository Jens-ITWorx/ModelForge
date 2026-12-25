#!/usr/bin/env python3
"""Qualify a chat capability: run its cases through the gateway and record the evaluation run.

Generalizes scripts/assistant_qualification_eval.py. Reads a case file
(config/evaluation/chat/<capability>.json), derives the immutable `llm` suite from it (one suite
case per case id), sends each case once to `POST /v1/chat/completions` with `model` set to the
capability key, samples authoritative GPU telemetry while they run and records one capability
evaluation run in the shape the production approval gate checks (`case_key` per case, aggregate
`task_success`, `latency_ms`, `peak_vram_bytes`, the probe's environment fingerprint, the exact
deployment). A case passes when the call completes without error within its `max_latency_ms`
(default 180 s), answers with content or a tool call and, when it expects a tool call, returns a
well-formed one. There are no retries and no thresholds beyond the suite's own. Without --execute
it only checks that the deployment, its candidate and the runtime probe are the expected ones and
changes nothing; --emit-suite prints the suite definition and sends nothing.

Credentials come only from the environment (MODELFORGE_PROJECT_KEY for the chat calls,
MODELFORGE_OPERATOR_TOKEN to read and record evaluation data), never from arguments. Output holds
identifiers, stable codes, metrics and output digests, never credentials, prompts or model text.
Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Self
from urllib.parse import urlsplit

KEY_ENV = "MODELFORGE_PROJECT_KEY"
OPERATOR_ENV = "MODELFORGE_OPERATOR_TOKEN"
CHAT_PATH = "/v1/chat/completions"
SUITES_PATH = "/api/v1/capability-evaluation-suites"
RUNS_PATH = "/api/v1/capability-evaluation-runs"
DEPLOYMENTS_PATH = "/api/v1/capability-deployments"
DEFAULT_MAX_LATENCY_MS = 180_000.0
PEAK_VRAM_THRESHOLD_BYTES = 17171480576.0
MIN_CASES = 3
TELEMETRY_MAX_AGE_SECONDS = 15
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
REQUEST_TIMEOUT_SECONDS = 200
ERROR_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
CAPABILITY_KEY = re.compile(r"^([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+)@([1-9][0-9]*)$")
CASE_FIELDS = {"id", "messages", "tools", "expect_tool_call", "max_latency_ms"}
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


class Refused(Exception):
    """Nothing was sent or recorded. Carries only a stable code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Options:
    deployment_id: str
    probe_id: str
    source_commit: str
    execute: bool = False


@dataclass(frozen=True)
class Outcome:
    exit_code: int
    summary: dict[str, Any]


# method, path, payload, secret, kind ("client" or "operator")
ControlPlane = Callable[[str, str, Any, str, str], Any]


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def read_secret(environ: Mapping[str, str], name: str, code: str) -> str:
    value = environ.get(name, "").strip()
    if not value or any(character.isspace() for character in value):
        raise Refused(code)
    return value


def read_key(environ: Mapping[str, str]) -> str:
    return read_secret(environ, KEY_ENV, "PROJECT_KEY_MISSING")


def validate_base_url(url: str) -> str:
    parts = urlsplit(url)
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or parts.path not in {"", "/"}
    ):
        raise Refused("BASE_URL_INVALID")
    if parts.scheme == "http" and parts.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise Refused("BASE_URL_NOT_PRIVATE")
    return url.rstrip("/")


def load_cases(path: Path, capability: str) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        raise Refused("CASES_UNREADABLE") from None
    if not isinstance(document, dict) or document.get("capability") != capability:
        raise Refused("CASES_CAPABILITY_MISMATCH")
    if not CAPABILITY_KEY.fullmatch(capability):
        raise Refused("CASES_CAPABILITY_MISMATCH")
    cases = document.get("cases")
    if not isinstance(cases, list) or len(cases) < MIN_CASES:
        raise Refused("CASES_TOO_FEW")
    ids = [case.get("id") if isinstance(case, dict) else None for case in cases]
    if (
        not all(isinstance(item, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,127}", item) for item in ids)
        or len(set(ids)) != len(ids)
    ):
        raise Refused("CASES_INVALID")
    for case in cases:
        if not set(case) <= CASE_FIELDS or not case.get("messages"):
            raise Refused("CASES_INVALID")
        if case.get("expect_tool_call") and not case.get("tools"):
            raise Refused("CASES_INVALID")
    return document


def _digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def case_limit(case: dict[str, Any]) -> float:
    return float(case.get("max_latency_ms", DEFAULT_MAX_LATENCY_MS))


def suite_key(capability: str) -> str:
    name, _, version = capability.partition("@")
    return f"chat-{name.replace('.', '-')}-v{version}"


def suite_definition(document: dict[str, Any]) -> dict[str, Any]:
    """The immutable `llm` suite for a case file: one suite case per case id."""
    capability = document["capability"]
    name, _, version = capability.partition("@")
    cases = document["cases"]
    content = _digest(document)
    return {
        "capability": name,
        "contract_version": int(version),
        "key": suite_key(capability),
        "evaluation_type": "llm",
        # The revision follows the case file: an edited file is a new suite revision under the
        # same key (a fixed revision would collide with the earlier definition), and the same
        # file registers idempotently.
        "revision": "cases-" + content[:12],
        "dataset_revision": "cases-" + content[:16],
        "metrics": [
            {"name": "task_success", "direction": "higher_is_better", "unit": "ratio", "minimum": 0, "maximum": 1},
            {"name": "latency_ms", "direction": "lower_is_better", "unit": "ms", "minimum": 0},
            {"name": "peak_vram_bytes", "direction": "lower_is_better", "unit": "bytes", "minimum": 0},
        ],
        "thresholds": {
            "task_success": 1.0,
            "latency_ms": max(case_limit(case) for case in cases),
            "peak_vram_bytes": PEAK_VRAM_THRESHOLD_BYTES,
        },
        "cases": [
            {
                "key": case["id"],
                "fixture_ref": f"modelforge-chat-cases://{capability}/{case['id']}",
                "fixture_sha256": _digest(case),
                "ground_truth": {
                    "expect_tool_call": bool(case.get("expect_tool_call")),
                    "max_latency_ms": case_limit(case),
                },
                "labels": ["local", "chat", "tool-call" if case.get("expect_tool_call") else "text"],
                "critical": True,
            }
            for case in cases
        ],
    }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def control_plane(base_url: str, ca_file: Path | None) -> ControlPlane:
    import ssl

    context = ssl.create_default_context(cafile=str(ca_file) if ca_file else None)
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=context),
        _NoRedirect(),
    )

    def call(method: str, path: str, payload: Any, secret: str, kind: str) -> Any:
        headers = {"Accept": "application/json"}
        if kind == "client":
            headers["Authorization"] = f"Bearer {secret}"
        else:
            headers["X-ModelForge-Admin-Token"] = secret
        data = None
        if payload is not None:
            data = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(  # noqa: S310 - scheme validated in validate_base_url
            base_url + path, data=data, headers=headers, method=method
        )
        with opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError("response too large")
        return json.loads(raw)

    return call


def error_code(error: Exception) -> str:
    if isinstance(error, urllib.error.HTTPError):
        code = None
        try:
            detail = json.loads(error.read(65536))
            if isinstance(detail, dict):
                code = detail.get("code") or (detail.get("error") or {}).get("code")
        except (OSError, ValueError, AttributeError):
            code = None
        return code if isinstance(code, str) and ERROR_CODE.fullmatch(code) else f"HTTP_{error.code}"
    return "TRANSPORT_ERROR"


_CALL_ERRORS = (urllib.error.URLError, OSError, ValueError, TypeError)


def well_formed_tool_call(call: Any) -> bool:
    if not isinstance(call, dict):
        return False
    function = call.get("function")
    if not isinstance(call.get("id"), str) or not call["id"] or not isinstance(function, dict):
        return False
    if not isinstance(function.get("name"), str) or not function["name"]:
        return False
    arguments = function.get("arguments")
    if not isinstance(arguments, str):
        return False
    try:
        return isinstance(json.loads(arguments), dict)
    except ValueError:
        return False


def _case(
    key: str, status: str, latency_ms: float, *, digest: str = EMPTY_SHA256, code: str | None = None
) -> dict[str, Any]:
    return {
        "case_key": key,
        "metrics": {"task_success": 1.0 if status == "passed" else 0.0, "latency_ms": latency_ms},
        "output_sha256": digest,
        "status": status,
        "error_code": code,
    }


def evaluate_response(case: dict[str, Any], response: dict[str, Any], latency_ms: float) -> dict[str, Any]:
    key = str(case["id"])
    choices = response.get("choices")
    message = choices[0].get("message") if isinstance(choices, list) and choices else None
    if not isinstance(message, dict):
        return _case(key, "failed", latency_ms, code="MALFORMED_RESPONSE")
    content = message.get("content")
    calls = message.get("tool_calls")
    text = content if isinstance(content, str) else ""
    digest = _digest([text, calls])
    if not math.isfinite(latency_ms) or latency_ms <= 0:
        return _case(key, "failed", latency_ms, digest=digest, code="LATENCY_INVALID")
    if latency_ms > case_limit(case):
        return _case(key, "failed", latency_ms, digest=digest, code="LATENCY_EXCEEDED")
    if case.get("expect_tool_call"):
        if not isinstance(calls, list) or not calls or not all(map(well_formed_tool_call, calls)):
            return _case(key, "failed", latency_ms, digest=digest, code="TOOL_CALL_MISSING")
    elif not text.strip() and not calls:
        return _case(key, "failed", latency_ms, digest=digest, code="EMPTY_ANSWER")
    return _case(key, "passed", latency_ms, digest=digest)


def request_body(capability: str, case: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {"model": capability, "messages": case["messages"], "stream": False}
    if case.get("tools"):
        body["tools"] = case["tools"]
    return body


def run_case(call: ControlPlane, client: str, capability: str, case: dict[str, Any]) -> dict[str, Any]:
    started = time.monotonic()
    try:
        response = call("POST", CHAT_PATH, request_body(capability, case), client, "client")
    except _CALL_ERRORS as error:
        elapsed = (time.monotonic() - started) * 1000
        return _case(str(case["id"]), "error", max(elapsed, 0.001), code=error_code(error))
    latency = (time.monotonic() - started) * 1000
    if not isinstance(response, dict):
        return _case(str(case["id"]), "failed", latency, code="MALFORMED_RESPONSE")
    return evaluate_response(case, response, latency)


def preflight(
    call: ControlPlane, operator: str, capability: str, options: Options
) -> tuple[dict[str, Any], dict[str, Any]]:
    name, _, version = capability.partition("@")
    deployments = call("GET", DEPLOYMENTS_PATH, None, operator, "operator")
    deployment = next((item for item in deployments if item.get("id") == options.deployment_id), None)
    if (
        not deployment
        or deployment.get("capability") != name
        or deployment.get("contract_version") != int(version)
        or deployment.get("status") in {"retired", "rejected", "deprecated"}
    ):
        raise Refused("DEPLOYMENT_MISMATCH")
    candidate = call(
        "GET",
        f"/api/v1/deployment-candidates/{deployment.get('deployment_candidate_id')}",
        None,
        operator,
        "operator",
    )
    if candidate.get("runtime_probe_id") != options.probe_id:
        raise Refused("PROBE_NOT_OF_CANDIDATE")
    probe = call("GET", f"/api/v1/runtime-probes/{options.probe_id}", None, operator, "operator")
    measured = probe.get("measured_resources") or {}
    if (
        probe.get("status") != "completed"
        or not re.fullmatch(r"[a-f0-9]{64}", str(probe.get("environment_fingerprint", "")))
        or not all(
            isinstance(measured.get(field), int) and measured[field] > 0
            for field in ("peak_vram_bytes", "baseline_vram_bytes", "loaded_vram_bytes")
        )
    ):
        raise Refused("PROBE_NOT_COMPLETED")
    return deployment, probe


class _Telemetry:
    """Samples authoritative GPU telemetry while the cases run; per-call peaks do not exist."""

    def __init__(
        self, call: ControlPlane, operator: str, accelerator_id: str, interval: float
    ) -> None:
        self.call, self.operator, self.accelerator_id = call, operator, accelerator_id
        self.interval = interval
        self.samples: dict[tuple[str, int], dict[str, Any]] = {}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def sample(self) -> None:
        try:
            item = self.call(
                "GET",
                f"/api/v1/hardware/accelerators/{self.accelerator_id}",
                None,
                self.operator,
                "operator",
            )
            telemetry = item.get("telemetry") or {}
            value = (telemetry.get("used_vram_bytes") or {}).get("value")
            observed = telemetry.get("observed_at")
            if not observed or not isinstance(value, int) or value <= 0:
                return
            age = (datetime.now(UTC) - datetime.fromisoformat(observed)).total_seconds()
            if age <= TELEMETRY_MAX_AGE_SECONDS:
                self.samples[(observed, value)] = {
                    "accelerator_id": self.accelerator_id,
                    "observed_at": observed,
                    "used_vram_bytes": value,
                }
        except (*_CALL_ERRORS, AttributeError):
            return  # A missing sample fails the run below; a passing run needs at least one.

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.sample()
            self._stop.wait(self.interval)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=REQUEST_TIMEOUT_SECONDS)
        self.sample()


def qualify(
    call: ControlPlane,
    client: str,
    operator: str,
    document: dict[str, Any],
    options: Options,
    *,
    sample_seconds: float = 1.0,
) -> Outcome:
    capability = document["capability"]
    suite = suite_definition(document)
    try:
        deployment, probe = preflight(call, operator, capability, options)
    except Refused as refused:
        return Outcome(2, {"outcome": "refused", "error_code": refused.code})
    except _CALL_ERRORS as error:
        return Outcome(2, {"outcome": "refused", "error_code": error_code(error)})
    identity = {
        "capability": capability,
        "suite_key": suite["key"],
        "capability_deployment_id": deployment["id"],
        "runtime_probe_id": options.probe_id,
        "thresholds": suite["thresholds"],
    }
    if not options.execute:
        return Outcome(0, {"outcome": "preflight_passed", **identity})
    try:
        recorded_suite = call("POST", SUITES_PATH, suite, operator, "operator")
        suite_id = recorded_suite["id"]
    except (*_CALL_ERRORS, KeyError):
        return Outcome(2, {"outcome": "refused", "error_code": "SUITE_NOT_RECORDED"})

    started_at = utc_now()
    cases: list[dict[str, Any]] = []
    with _Telemetry(call, operator, deployment["accelerator_id"], sample_seconds) as telemetry:
        for case in document["cases"]:
            cases.append(run_case(call, client, capability, case))
    samples = list(telemetry.samples.values())
    measured = probe["measured_resources"]
    metrics = {
        "task_success": sum(item["status"] == "passed" for item in cases) / len(cases),
        "latency_ms": max(item["metrics"]["latency_ms"] for item in cases),
        "peak_vram_bytes": float(
            max(measured["peak_vram_bytes"], *(item["used_vram_bytes"] for item in samples), 0)
        ),
    }
    thresholds = suite["thresholds"]
    threshold_failures = sorted(
        name
        for name, failed in (
            ("task_success", metrics["task_success"] < thresholds["task_success"]),
            ("latency_ms", metrics["latency_ms"] > thresholds["latency_ms"]),
            ("peak_vram_bytes", metrics["peak_vram_bytes"] > thresholds["peak_vram_bytes"]),
        )
        if failed
    )
    passed = not threshold_failures and bool(samples)
    summary: dict[str, Any] = {
        "outcome": "passed" if passed else "failed",
        **identity,
        "suite_id": suite_id,
        "metrics": metrics,
        "threshold_failures": threshold_failures,
        "telemetry_samples": len(samples),
        "cases": [
            {
                "case_key": item["case_key"],
                "status": item["status"],
                "error_code": item["error_code"],
                "latency_ms": item["metrics"]["latency_ms"],
                "output_sha256": item["output_sha256"],
            }
            for item in cases
        ],
    }
    body = {
        "suite_id": suite_id,
        "capability_deployment_id": deployment["id"],
        "status": "completed" if passed else "failed",
        "metrics": metrics,
        "cases": cases,
        "resource_metrics": {
            "peak_vram_bytes": metrics["peak_vram_bytes"],
            "probe_baseline_vram_bytes": measured["baseline_vram_bytes"],
            "probe_loaded_vram_bytes": measured["loaded_vram_bytes"],
        },
        "environment_fingerprint": probe["environment_fingerprint"],
        "evidence": {
            "source": "actual_local_capability_gateway",
            "runtime_probe_id": options.probe_id,
            "source_commit": options.source_commit,
            "resource_sampling_scope": "maximum of exact runtime-probe peak and fresh authoritative "
            "NVML telemetry sampled during qualification; per-call worker peak is unavailable",
            "gpu_samples": samples,
            "payload_persisted": False,
            "content_logged": False,
        },
        "started_at": started_at,
        "completed_at": utc_now(),
    }
    try:
        run = call("POST", RUNS_PATH, body, operator, "operator")
    except _CALL_ERRORS:
        summary.update(outcome="failed", run_recorded=False, error_code="RUN_NOT_RECORDED")
        return Outcome(1, summary)
    summary.update(
        run_recorded=True,
        evaluation_run_id=run.get("id"),
        evidence_digest=run.get("evidence_digest"),
    )
    return Outcome(0 if passed else 1, summary)


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    value.add_argument("--base-url", help="gateway origin; https or loopback")
    value.add_argument("--ca-file", type=Path, help="private CA bundle for the gateway")
    value.add_argument("--capability", required=True, help="for example assistant.general@2")
    value.add_argument("--cases", type=Path, required=True, help="case file for that capability")
    value.add_argument("--deployment-id", help="the capability deployment under test")
    value.add_argument("--probe-id", help="the deployment candidate's completed runtime probe")
    value.add_argument("--source-commit", default="unknown", help="recorded in the run's evidence")
    value.add_argument("--emit-suite", action="store_true", help="print the suite definition and exit")
    value.add_argument("--output", type=Path, help="write the JSON result here as well")
    value.add_argument("--execute", action="store_true", help="run the cases and record the run")
    return value


def _finish(outcome: Outcome, output: Path | None) -> int:
    text = json.dumps(outcome.summary, sort_keys=True, indent=2)
    if output:
        output.write_text(text + "\n", "utf-8")
    print(text)
    return outcome.exit_code


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        document = load_cases(args.cases, args.capability)
        if args.emit_suite:
            return _finish(Outcome(0, suite_definition(document)), args.output)
        if not (args.base_url and args.deployment_id and args.probe_id):
            raise Refused("ARGUMENTS_MISSING")
        client = read_key(os.environ)
        operator = read_secret(os.environ, OPERATOR_ENV, "OPERATOR_TOKEN_MISSING")
        base_url = validate_base_url(args.base_url)
        outcome = qualify(
            control_plane(base_url, args.ca_file),
            client,
            operator,
            document,
            Options(args.deployment_id, args.probe_id, args.source_commit, args.execute),
        )
    except Refused as refused:
        outcome = Outcome(2, {"outcome": "refused", "error_code": refused.code})
    except Exception as error:  # noqa: BLE001 - messages could carry upstream text, so only the type leaves.
        # Requests may already have been sent, so this is not "refused": the result is unknown.
        outcome = Outcome(
            3, {"outcome": "internal_error", "error_code": "RUNNER_ERROR", "type": type(error).__name__}
        )
    return _finish(outcome, args.output)


if __name__ == "__main__":
    sys.exit(main())
