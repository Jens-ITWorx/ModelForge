from __future__ import annotations

from typing import Any

import httpx


class RuntimeTransport:
    def __init__(self, base_url: str, timeout: float, verify: bool) -> None:
        self.client = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout, verify=verify)

    def _request(
        self,
        method: str,
        path: str,
        credential: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        response = self.client.request(
            method,
            path,
            json=payload,
            headers={"Authorization": f"Bearer {credential}"},
        )
        response.raise_for_status()
        if response.status_code == 204 or not response.content:
            return None
        decoded = response.json()
        return dict(decoded) if isinstance(decoded, dict) else None

    def next_probe(self, credential: str) -> dict[str, Any] | None:
        return self._request("GET", "/api/v1/agent/runtime-probes/next", credential)

    def progress(self, probe_id: str, credential: str, payload: dict[str, Any]) -> dict[str, Any]:
        return (
            self._request(
                "POST", f"/api/v1/agent/runtime-probes/{probe_id}/progress", credential, payload
            )
            or {}
        )

    def complete(self, probe_id: str, credential: str, payload: dict[str, Any]) -> dict[str, Any]:
        return (
            self._request(
                "POST", f"/api/v1/agent/runtime-probes/{probe_id}/complete", credential, payload
            )
            or {}
        )

    def fail(self, probe_id: str, credential: str, payload: dict[str, Any]) -> dict[str, Any]:
        return (
            self._request(
                "POST", f"/api/v1/agent/runtime-probes/{probe_id}/fail", credential, payload
            )
            or {}
        )

    def next_serving_job(
        self, credential: str, *, wait_seconds: float = 1.0
    ) -> dict[str, Any] | None:
        return self._request(
            "GET",
            f"/api/v1/agent/serving-jobs/next?wait_seconds={wait_seconds:.3f}",
            credential,
        )

    def complete_serving_job(
        self, job_id: str, credential: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        return (
            self._request(
                "POST", f"/api/v1/agent/serving-jobs/{job_id}/complete", credential, payload
            )
            or {}
        )

    def fail_serving_job(
        self, job_id: str, credential: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        return (
            self._request("POST", f"/api/v1/agent/serving-jobs/{job_id}/fail", credential, payload)
            or {}
        )

    def post_serving_job_chunk(
        self, job_id: str, credential: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        return (
            self._request(
                "POST", f"/api/v1/agent/serving-jobs/{job_id}/chunks", credential, payload
            )
            or {}
        )

    def check_serving_job_cancellation(
        self, job_id: str, credential: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        return (
            self._request(
                "POST",
                f"/api/v1/agent/serving-jobs/{job_id}/cancellation",
                credential,
                payload,
            )
            or {}
        )

    def acknowledge_serving_job_cancellation(
        self, job_id: str, credential: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        return (
            self._request(
                "POST",
                f"/api/v1/agent/serving-jobs/{job_id}/cancelled",
                credential,
                payload,
            )
            or {}
        )

    def report_serving_state(self, credential: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/api/v1/agent/serving-state", credential, payload) or {}

    def external_creative_demand(self, credential: str) -> dict[str, Any]:
        return self._request("GET", "/api/v1/agent/external-creative/demand", credential) or {}

    def report_ollama_inventory(self, credential: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("PUT", "/api/v1/agent/ollama-inventory", credential, payload) or {}

    def close(self) -> None:
        self.client.close()
