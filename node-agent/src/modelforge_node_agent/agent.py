from __future__ import annotations

import asyncio
import logging
import threading
import time
from datetime import UTC, datetime
from typing import Any

import httpx
from modelforge_api.domain.agent_protocol import (
    AGENT_PROTOCOL_CAPABILITIES,
    AGENT_PROTOCOL_VERSION,
    AgentMetadata,
    EnrollmentRequest,
    HeartbeatRequest,
    InventoryNvidiaPayload,
    InventoryReport,
    TelemetryReport,
)
from modelforge_api.domain.hardware import HostInventory, NvidiaCollection
from modelforge_api.hardware.collectors import (
    NodeIdentityProvider,
    SystemHostCollector,
    build_nvml_collector,
)

from modelforge_node_agent import __version__
from modelforge_node_agent.acquisition import AcquisitionFailure, ArtifactAcquirer
from modelforge_node_agent.preflight import (
    AgentObservationError,
    AgentStartupError,
    nvidia_required,
    validate_nvidia_collection,
)
from modelforge_node_agent.settings import AgentSettings
from modelforge_node_agent.state import AgentPersistentState, AgentStateStore
from modelforge_node_agent.transport import AgentTransport

logger = logging.getLogger(__name__)


def describe_failure(error: BaseException) -> str:
    """A bounded, non-secret description an operator can act on.

    `type(error).__name__` alone cannot distinguish a revoked credential from a DNS failure, which
    is exactly the question an operator asks when an agent stops publishing. The status code, the
    method and the path answer it. The response body and the credential never appear: the body can
    echo request content and the credential is the secret itself.
    """

    if isinstance(error, AgentObservationError):
        return str(error.problem)
    if isinstance(error, httpx.HTTPStatusError):
        request = error.request
        return (
            f"{type(error).__name__} {error.response.status_code} "
            f"on {request.method} {request.url.path}"
        )
    if isinstance(error, httpx.RequestError):
        # A transport error raised before the request was attached has no request to describe.
        try:
            request = error.request
        except RuntimeError:
            return type(error).__name__
        return f"{type(error).__name__} on {request.method} {request.url.path}"
    return type(error).__name__


class NodeAgent:
    def __init__(
        self,
        settings: AgentSettings,
        transport: Any = None,
        host_collector: Any = None,
        accelerator_collector: Any = None,
        state_store: AgentStateStore | None = None,
    ) -> None:
        self.settings = settings
        self.transport = transport or AgentTransport(
            settings.control_plane_url,
            settings.request_timeout_seconds,
            settings.tls_verify,
        )
        identity = NodeIdentityProvider(
            settings.identity_file,
            settings.identity,
            force_persisted=settings.identity_mode == "persisted",
        )
        self.host_collector = host_collector or SystemHostCollector(
            identity,
            {
                "model_cache": settings.model_cache_path,
                "artifacts": settings.artifact_path,
                "quarantine": settings.quarantine_path,
            },
        )
        self.accelerator_collector = accelerator_collector or build_nvml_collector()
        self.state_store = state_store or AgentStateStore(
            settings.state_file, settings.credential_file
        )
        self.state: AgentPersistentState = self.state_store.load()
        self.credential = self.state_store.credential()
        self.started_at = datetime.now(UTC)
        self._stop = asyncio.Event()
        # The publication loop and the artifact loop run in separate worker threads and both
        # need a credential. Without this lock they can enrol concurrently and burn one
        # single-use token on two node identities for the same hardware.
        self._enrollment_lock = threading.Lock()
        self._preflight_passed = False
        # The heartbeat only proves liveness for this node's identity. Collecting the whole host
        # (disk usage of every storage root, platform probes) every few seconds just to read the
        # identity key is wasted work: reuse the key from the last full collection, which the
        # inventory and telemetry loops refresh.
        self._identity_key: str | None = None

    def collect_accelerators(self, *, startup: bool = False) -> NvidiaCollection:
        collection: NvidiaCollection = self.accelerator_collector.collect()
        validate_nvidia_collection(
            collection,
            required=nvidia_required(self.settings.accelerator_mode),
            startup=startup,
        )
        return collection

    def preflight(self) -> NvidiaCollection:
        """Validate the accelerator contract before enrollment or publication."""

        collection = self.collect_accelerators(startup=True)
        self._preflight_passed = True
        return collection

    def metadata(self) -> AgentMetadata:
        return AgentMetadata(
            agent_version=__version__,
            protocol_version=AGENT_PROTOCOL_VERSION,
            supported_capabilities=AGENT_PROTOCOL_CAPABILITIES,
            started_at=self.started_at,
        )

    def ensure_enrolled(self) -> None:
        if not self._preflight_passed:
            self.preflight()
        if self.credential:
            return
        with self._enrollment_lock:
            if self.credential:
                return
            token = self.settings.enrollment_token
            if token is None or not token.get_secret_value():
                raise RuntimeError("agent is not enrolled and no enrollment token was provided")
            host = self.host_collector.collect()
            response = self.transport.enroll(
                EnrollmentRequest(
                    enrollment_token=token.get_secret_value(),
                    identity_key=host.identity_key,
                    identity_source=host.identity_source,
                    hostname=host.hostname,
                    display_name=self.settings.display_name or host.display_name,
                    metadata=self.metadata(),
                ).model_dump(mode="json")
            )
            credential = str(response["node_credential"])
            self.state_store.save_credential(credential)
            self.credential = credential

    def enrolled_credential(self) -> str:
        self.ensure_enrolled()
        if self.credential is None:  # Defensive invariant for custom state stores.
            raise RuntimeError("enrollment did not produce a node credential")
        return self.credential

    def _collect_host(self) -> HostInventory:
        host = self.host_collector.collect()
        self._identity_key = host.identity_key
        return host

    def heartbeat_once(self, last_error: str | None = None) -> None:
        credential = self.enrolled_credential()
        identity_key = self._identity_key or self._collect_host().identity_key
        request = HeartbeatRequest(
            identity_key=identity_key,
            metadata=self.metadata(),
            observed_at=datetime.now(UTC),
            last_error=last_error,
        )
        self.transport.heartbeat(request.model_dump(mode="json"), credential)

    def inventory_once(self) -> None:
        nvidia = self.collect_accelerators() if self._preflight_passed else self.preflight()
        credential = self.enrolled_credential()
        host = self._collect_host()
        self.state.inventory_sequence += 1
        self.state_store.save(self.state)
        request = InventoryReport(
            identity_key=host.identity_key,
            protocol_version=AGENT_PROTOCOL_VERSION,
            sequence=self.state.inventory_sequence,
            observed_at=max(host.inventory_at, nvidia.observed_at),
            host=host,
            nvidia=InventoryNvidiaPayload(
                availability=nvidia.availability,
                reason=nvidia.reason,
                inventory=nvidia.inventory,
            ),
        )
        self.transport.inventory(request.model_dump(mode="json"), credential)

    def telemetry_once(self) -> None:
        nvidia = self.collect_accelerators() if self._preflight_passed else self.preflight()
        credential = self.enrolled_credential()
        host = self._collect_host()
        self.state.telemetry_sequence += 1
        self.state_store.save(self.state)
        request = TelemetryReport(
            identity_key=host.identity_key,
            protocol_version=AGENT_PROTOCOL_VERSION,
            sequence=self.state.telemetry_sequence,
            observed_at=max(host.inventory_at, nvidia.observed_at),
            available_ram_bytes=host.available_ram_bytes,
            storage=host.storage,
            accelerators=nvidia.telemetry,
        )
        self.transport.telemetry(request.model_dump(mode="json"), credential)

    async def run(self) -> None:
        if not self._preflight_passed:
            self.preflight()
        artifact_task = asyncio.create_task(self._artifact_loop())
        next_heartbeat = next_inventory = next_telemetry = 0.0
        backoff = 1
        last_error: str | None = None
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                try:
                    if now >= next_heartbeat:
                        await asyncio.to_thread(self.heartbeat_once, last_error)
                        next_heartbeat = now + self.settings.heartbeat_interval_seconds
                    if now >= next_inventory:
                        await asyncio.to_thread(self.inventory_once)
                        next_inventory = now + self.settings.inventory_interval_seconds
                    if now >= next_telemetry:
                        await asyncio.to_thread(self.telemetry_once)
                        next_telemetry = now + self.settings.telemetry_interval_seconds
                    backoff = 1
                    last_error = None
                    delay = (
                        min(
                            next_heartbeat,
                            next_inventory,
                            next_telemetry,
                        )
                        - time.monotonic()
                    )
                    delay = max(0.1, delay)
                except AgentStartupError:
                    raise
                except (httpx.HTTPError, OSError, RuntimeError, ValueError, KeyError) as exc:
                    last_error = describe_failure(exc)
                    logger.warning(
                        "control-plane publication failed; retrying: %s (backoff %ss)",
                        last_error,
                        backoff,
                    )
                    delay = backoff
                    backoff = min(backoff * 2, self.settings.max_backoff_seconds)
                try:
                    await asyncio.wait_for(self._stop.wait(), delay)
                except TimeoutError:
                    continue
        finally:
            self._stop.set()
            await artifact_task

    def artifact_once(self) -> bool:
        credential = self.enrolled_credential()
        if not hasattr(self.transport, "next_artifact_job"):
            return False
        lease = self.transport.next_artifact_job(credential)
        if not lease:
            return False
        acquirer = ArtifactAcquirer(self.settings, self.transport, credential)
        try:
            acquirer.execute(lease)
        except AcquisitionFailure as exc:
            acquirer.fail(lease, exc)
        except httpx.HTTPError as exc:
            acquirer.fail(
                lease,
                AcquisitionFailure(
                    "download_transport_error", type(exc).__name__, retryable=True
                ),
            )
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            acquirer.fail(
                lease,
                AcquisitionFailure("agent_execution_error", type(exc).__name__),
            )
        return True

    async def _artifact_loop(self) -> None:
        while not self._stop.is_set():
            try:
                worked = await asyncio.to_thread(self.artifact_once)
                delay = 0.1 if worked else self.settings.artifact_job_poll_interval_seconds
            except (httpx.HTTPError, OSError, RuntimeError, ValueError, KeyError) as exc:
                logger.warning("artifact-job poll failed; retrying: %s", describe_failure(exc))
                delay = self.settings.max_backoff_seconds
            try:
                await asyncio.wait_for(self._stop.wait(), delay)
            except TimeoutError:
                continue

    def stop(self) -> None:
        self._stop.set()

    def close(self) -> None:
        self.transport.close()
