from __future__ import annotations

from typing import Any

import httpx


class AgentTransport:
    def __init__(self, base_url: str, timeout: float, verify: bool) -> None:
        self.client = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout, verify=verify)

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        credential: str | None = None,
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {credential}"} if credential else {}
        response = self.client.request(method, path, json=payload, headers=headers)
        response.raise_for_status()
        decoded = response.json()
        return dict(decoded) if isinstance(decoded, dict) else {}

    def enroll(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/api/v1/agent/enroll", payload)

    def heartbeat(self, payload: dict[str, Any], credential: str) -> dict[str, Any]:
        return self._request("POST", "/api/v1/agent/heartbeat", payload, credential)

    def inventory(self, payload: dict[str, Any], credential: str) -> dict[str, Any]:
        return self._request("PUT", "/api/v1/agent/inventory", payload, credential)

    def telemetry(self, payload: dict[str, Any], credential: str) -> dict[str, Any]:
        return self._request("PUT", "/api/v1/agent/telemetry", payload, credential)

    def next_artifact_job(self, credential: str) -> dict[str, Any] | None:
        response = self._request("GET", "/api/v1/agent/artifact-jobs/next", credential=credential)
        return response or None

    def artifact_progress(
        self, job_id: str, payload: dict[str, Any], credential: str
    ) -> dict[str, Any]:
        return self._request(
            "POST", f"/api/v1/agent/artifact-jobs/{job_id}/progress", payload, credential
        )

    def artifact_complete(
        self, job_id: str, payload: dict[str, Any], credential: str
    ) -> dict[str, Any]:
        return self._request(
            "POST", f"/api/v1/agent/artifact-jobs/{job_id}/complete", payload, credential
        )

    def artifact_fail(
        self, job_id: str, payload: dict[str, Any], credential: str
    ) -> dict[str, Any]:
        return self._request(
            "POST", f"/api/v1/agent/artifact-jobs/{job_id}/fail", payload, credential
        )

    def close(self) -> None:
        self.client.close()
