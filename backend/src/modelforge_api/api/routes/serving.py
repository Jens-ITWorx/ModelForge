from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Any

import anyio
from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.orm import Session
from starlette.types import Send

from modelforge_api.api.authorization import (
    BODY_SCOPED_CAPABILITY,
    Admin,
    require_viewer,
    required_capability_for_request,
)
from modelforge_api.api.routes.agent import AgentIdentity
from modelforge_api.db import get_session
from modelforge_api.domain.openai_chat import (
    ChatCompletion,
    ChatCompletionChoice,
    ChatCompletionRequest,
    ChatResponseMessage,
    ChatToolCall,
    ChatUsage,
    ModelCard,
    ModelList,
)
from modelforge_api.domain.projects import ProjectConnectivityResponse
from modelforge_api.domain.serving import (
    AgentServingJobCancellationAck,
    AgentServingJobCancellationCheck,
    AgentServingJobCancellationStatus,
    AgentServingJobChunk,
    AgentServingJobComplete,
    AgentServingJobFailure,
    AgentServingJobLease,
    AgentServingStateAck,
    AgentServingStateReport,
    AssistantConnectivityResponse,
    AssistantInvokeRequest,
    AssistantInvokeResponse,
    CapabilityDeploymentResponse,
    CapabilityExperimentCreate,
    CapabilityExperimentResponse,
    CapabilityPromotionCreate,
    CoResidencyEvidenceCreate,
    CoResidencyEvidenceResponse,
    EmbeddingInvokeRequest,
    EmbeddingInvokeResponse,
    GatewayRequestResponse,
    OCRInvokeRequest,
    OCRInvokeResponse,
    OpenAIEmbeddingItem,
    OpenAIEmbeddingRequest,
    OpenAIEmbeddingResponse,
    OpenAIUsage,
    PlacementPlanRequest,
    PlacementPlanResponse,
    ProductionApprovalCreate,
    ProductionApprovalResponse,
    ProjectFitEvidenceCreate,
    ProjectFitEvidenceResponse,
    ProjectIntegrationResponse,
    RerankingInvokeRequest,
    RerankingInvokeResponse,
    ResidencyPolicyUpdate,
    SchedulerBudgetResponse,
    SchedulerMetricsResponse,
    SchedulerPolicyResponse,
    SchedulerPolicyUpdate,
    ServiceClientCreate,
    ServiceClientCreated,
    ServiceClientResponse,
    ServiceCredentialResponse,
    ServiceCredentialRevoke,
    ServiceCredentialRotate,
    SpeechTranscriptionInvokeRequest,
    SpeechTranscriptionInvokeResponse,
    StableEmbeddingInvokeResponse,
    VisionEmbeddingInvokeRequest,
    VisionEmbeddingInvokeResponse,
)
from modelforge_api.persistence.models import ServiceClient
from modelforge_api.services.audit import AuditContext, AuditWriter
from modelforge_api.services.chat_capabilities import chat_capability
from modelforge_api.services.manifest_registry import ManifestRegistry, get_manifest_registry
from modelforge_api.services.serving import (
    CapabilityAuthenticationEvidence,
    ServingError,
    ServingService,
)
from modelforge_api.services.transient_payloads import RedisPayloadStore
from modelforge_api.settings import Settings, get_settings

router = APIRouter(tags=["capability-serving"])


@lru_cache
def payload_store() -> RedisPayloadStore:
    return RedisPayloadStore(get_settings().redis_url)


def get_serving_service(
    # Request scope: the session closes after the response is sent, so a streamed chat answer
    # keeps it for as long as its generator runs (FastAPI's default, pinned here on purpose).
    session: Annotated[Session, Depends(get_session, scope="request")],
    settings: Annotated[Settings, Depends(get_settings)],
    manifests: Annotated[ManifestRegistry, Depends(get_manifest_registry)],
) -> ServingService:
    return ServingService(session, settings, manifests, payload_store())


Service = Annotated[ServingService, Depends(get_serving_service)]


def _authenticate_capability_client(
    request: Request,
    service: ServingService,
    authorization: str | None,
    capability: str,
) -> ServiceClient:
    evidence = getattr(request.state, "capability_authentication", None)
    if isinstance(evidence, CapabilityAuthenticationEvidence):
        return service.reuse_authentication(evidence, authorization, capability)
    return service.authenticate(authorization, capability)


def authenticate_rag_embedding_client(
    request: Request,
    service: Service,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> ServiceClient:
    return _authenticate_capability_client(request, service, authorization, "rag.embedding@1")


def authenticate_rag_reranking_client(
    request: Request,
    service: Service,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> ServiceClient:
    return _authenticate_capability_client(request, service, authorization, "rag.reranking@1")


def authenticate_document_ocr_client(
    request: Request,
    service: Service,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> ServiceClient:
    return _authenticate_capability_client(request, service, authorization, "document.ocr@1")


def authenticate_vision_embedding_client(
    request: Request,
    service: Service,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> ServiceClient:
    return _authenticate_capability_client(request, service, authorization, "vision.embedding@1")


def authenticate_speech_transcription_client(
    request: Request,
    service: Service,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> ServiceClient:
    return _authenticate_capability_client(
        request, service, authorization, "speech.transcription@1"
    )


RagEmbeddingClient = Annotated[ServiceClient, Depends(authenticate_rag_embedding_client)]
RagRerankingClient = Annotated[ServiceClient, Depends(authenticate_rag_reranking_client)]
DocumentOcrClient = Annotated[ServiceClient, Depends(authenticate_document_ocr_client)]
VisionEmbeddingClient = Annotated[ServiceClient, Depends(authenticate_vision_embedding_client)]
SpeechTranscriptionClient = Annotated[
    ServiceClient, Depends(authenticate_speech_transcription_client)
]


def authenticate_assistant_client(
    request: Request, service: Service,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> ServiceClient:
    return _authenticate_capability_client(request, service, authorization, "assistant.ops@1")


AssistantClient = Annotated[ServiceClient, Depends(authenticate_assistant_client)]


@router.get("/api/v1/capabilities/assistant.ops@1/check", response_model=AssistantConnectivityResponse)
def check_assistant_connectivity(request: Request, response: Response, service: Service, client: AssistantClient) -> AssistantConnectivityResponse:
    response.headers["Cache-Control"] = "no-store"
    service.audit.write("PROJECT_CONNECTIVITY_CHECKED", "service_client", str(client.id), {"capability": "assistant.ops@1"})
    service.session.commit()
    return AssistantConnectivityResponse(client_id=client.id, project_key=service.client_response(client).project_key,
                                         correlation_id=request.state.correlation_id, **service.assistant_readiness(client))


@router.post("/api/v1/capabilities/assistant.ops@1/invoke", response_model=AssistantInvokeResponse)
def invoke_assistant(request: AssistantInvokeRequest, service: Service, client: AssistantClient) -> AssistantInvokeResponse:
    return service.invoke_assistant(request, client)


def authenticate_check_client(
    request: Request,
    service: Service,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> ServiceClient:
    capability = required_capability_for_request(request.method, request.url.path)
    if capability is None:
        raise ServingError(403, "CAPABILITY_NOT_AUTHORIZED", "capability is not registered")
    return _authenticate_capability_client(request, service, authorization, capability)


@router.get(
    "/api/v1/capabilities/rag.embedding@1/check", response_model=ProjectConnectivityResponse
)
@router.get(
    "/api/v1/capabilities/rag.reranking@1/check", response_model=ProjectConnectivityResponse
)
@router.get("/api/v1/capabilities/document.ocr@1/check", response_model=ProjectConnectivityResponse)
@router.get(
    "/api/v1/capabilities/vision.embedding@1/check", response_model=ProjectConnectivityResponse
)
@router.get(
    "/api/v1/capabilities/speech.transcription@1/check", response_model=ProjectConnectivityResponse
)
def check_project_connectivity(
    request: Request,
    response: Response,
    service: Service,
    client: Annotated[ServiceClient, Depends(authenticate_check_client)],
) -> ProjectConnectivityResponse:
    response.headers["Cache-Control"] = "no-store"
    capability = required_capability_for_request(request.method, request.url.path)
    if capability is None:
        raise ServingError(403, "CAPABILITY_NOT_AUTHORIZED", "capability is not registered")
    service.audit = AuditWriter(
        service.session,
        context=AuditContext(
            "service_client",
            str(client.id),
            request.state.correlation_id,
        ),
    )
    service.audit.write(
        "PROJECT_CONNECTIVITY_CHECKED", "service_client", str(client.id), {"capability": capability}
    )
    service.session.commit()
    return ProjectConnectivityResponse(
        client_id=client.id,
        project_key=service.client_response(client).project_key,
        capability=capability,
        correlation_id=request.state.correlation_id,
    )


@router.post(
    "/api/v1/admin/deployment-candidates/{candidate_id}/production-approvals",
    response_model=ProductionApprovalResponse,
    status_code=status.HTTP_201_CREATED,
)
def approve_production(
    candidate_id: uuid.UUID,
    request: ProductionApprovalCreate,
    service: Service,
    _admin: Admin,
) -> ProductionApprovalResponse:
    return service.approve_production(candidate_id, request)


@router.get(
    "/api/v1/admin/production-approvals",
    response_model=list[ProductionApprovalResponse],
)
def production_approvals(service: Service, _admin: Admin) -> list[ProductionApprovalResponse]:
    return service.approvals()


@router.post(
    "/api/v1/admin/deployment-candidates/{candidate_id}/promote",
    response_model=CapabilityDeploymentResponse,
    status_code=status.HTTP_201_CREATED,
)
def promote_candidate(
    candidate_id: uuid.UUID,
    request: CapabilityPromotionCreate,
    service: Service,
    _admin: Admin,
) -> CapabilityDeploymentResponse:
    return service.promote(candidate_id, request)


@router.get(
    "/api/v1/capability-deployments",
    response_model=list[CapabilityDeploymentResponse],
    dependencies=[Depends(require_viewer)],
)
def capability_deployments(service: Service) -> list[CapabilityDeploymentResponse]:
    return service.deployments()


@router.post(
    "/api/v1/admin/deployment-candidates/{candidate_id}/experiments",
    response_model=CapabilityExperimentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_capability_experiment(
    candidate_id: uuid.UUID,
    request: CapabilityExperimentCreate,
    service: Service,
    _admin: Admin,
) -> CapabilityExperimentResponse:
    return service.create_experiment(candidate_id, request)


@router.get(
    "/api/v1/capability-experiments",
    response_model=list[CapabilityExperimentResponse],
    dependencies=[Depends(require_viewer)],
)
def capability_experiments(service: Service) -> list[CapabilityExperimentResponse]:
    return service.experiments()


@router.post(
    "/api/v1/admin/capability-experiments/{experiment_id}/deactivate",
    response_model=CapabilityExperimentResponse,
)
def deactivate_capability_experiment(
    experiment_id: uuid.UUID, service: Service, _admin: Admin
) -> CapabilityExperimentResponse:
    return service.deactivate_experiment(experiment_id)


@router.post(
    "/api/v1/admin/capability-deployments/{deployment_id}/unload",
    response_model=CapabilityDeploymentResponse,
)
def unload_deployment(
    deployment_id: uuid.UUID, service: Service, _admin: Admin
) -> CapabilityDeploymentResponse:
    return service.request_unload(deployment_id)


@router.post(
    "/api/v1/admin/capability-deployments/{deployment_id}/drain",
    response_model=CapabilityDeploymentResponse,
)
def drain_deployment(
    deployment_id: uuid.UUID, service: Service, _admin: Admin
) -> CapabilityDeploymentResponse:
    return service.request_unload(deployment_id, drain=True)


@router.post(
    "/api/v1/admin/service-clients",
    response_model=ServiceClientCreated,
    status_code=status.HTTP_201_CREATED,
)
def create_service_client(
    request: ServiceClientCreate,
    service: Service,
    _admin: Admin,
    response: Response,
    http_request: Request,
) -> ServiceClientCreated:
    response.headers["Cache-Control"] = "no-store"
    service.audit = AuditWriter(
        service.session,
        context=AuditContext(
            "operator",
            _admin.subject,
            http_request.state.correlation_id,
        ),
    )
    return service.create_client(request)


@router.get(
    "/api/v1/admin/service-clients/{client_id}/credentials",
    response_model=list[ServiceCredentialResponse],
)
def service_credential_history(
    client_id: uuid.UUID, service: Service, _admin: Admin
) -> list[ServiceCredentialResponse]:
    return service.credential_history(client_id)


@router.post(
    "/api/v1/admin/service-clients/{client_id}/credentials/rotate",
    response_model=ServiceClientCreated,
)
def rotate_project_credential(
    client_id: uuid.UUID,
    body: ServiceCredentialRotate,
    service: Service,
    principal: Admin,
    request: Request,
) -> ServiceClientCreated:
    service.audit = AuditWriter(
        service.session,
        context=AuditContext(
            "operator",
            principal.subject,
            request.state.correlation_id,
        ),
    )
    return service.rotate_client_credential(client_id, body)


@router.post(
    "/api/v1/admin/service-clients/{client_id}/credentials/revoke",
    response_model=ServiceClientResponse,
)
def revoke_project_credential(
    client_id: uuid.UUID,
    body: ServiceCredentialRevoke,
    service: Service,
    principal: Admin,
    request: Request,
) -> ServiceClientResponse:
    service.audit = AuditWriter(
        service.session,
        context=AuditContext(
            "operator",
            principal.subject,
            request.state.correlation_id,
        ),
    )
    return service.revoke_client_credential(client_id, body)


@router.get("/api/v1/admin/service-clients", response_model=list[ServiceClientResponse])
def service_clients(service: Service, _admin: Admin) -> list[ServiceClientResponse]:
    return service.clients()


@router.delete(
    "/api/v1/admin/service-clients/{client_id}/credential",
    response_model=ServiceClientResponse,
)
def revoke_service_credential(
    client_id: uuid.UUID, service: Service, _admin: Admin
) -> ServiceClientResponse:
    return service.revoke_client_credential(client_id)


@router.post(
    "/api/v1/admin/service-clients/{client_id}/credential/rotate",
    response_model=ServiceClientCreated,
)
def rotate_service_credential(
    client_id: uuid.UUID, service: Service, _admin: Admin, response: Response
) -> ServiceClientCreated:
    response.headers["Cache-Control"] = "no-store"
    return service.rotate_client_credential(client_id)


@router.get(
    "/api/v1/project-integrations",
    response_model=list[ProjectIntegrationResponse],
    dependencies=[Depends(require_viewer)],
)
def project_integrations(service: Service) -> list[ProjectIntegrationResponse]:
    return service.project_integrations()


@router.post(
    "/api/v1/admin/project-fit-evidence",
    response_model=ProjectFitEvidenceResponse,
    status_code=status.HTTP_201_CREATED,
)
def record_project_fit_evidence(
    request: ProjectFitEvidenceCreate, service: Service, _admin: Admin
) -> ProjectFitEvidenceResponse:
    return service.record_project_fit(request)


@router.get(
    "/api/v1/scheduler",
    response_model=list[SchedulerBudgetResponse],
    dependencies=[Depends(require_viewer)],
)
def scheduler_overview(service: Service) -> list[SchedulerBudgetResponse]:
    return service.scheduler_overview(commit=False, update_pressure=False)


@router.get(
    "/api/v1/scheduler/co-residency",
    response_model=list[CoResidencyEvidenceResponse],
    dependencies=[Depends(require_viewer)],
)
def co_residency_matrix(service: Service) -> list[CoResidencyEvidenceResponse]:
    return service.co_residency_matrix()


@router.post(
    "/api/v1/admin/scheduler/co-residency-evidence",
    response_model=CoResidencyEvidenceResponse,
    status_code=status.HTTP_201_CREATED,
)
def record_co_residency_evidence(
    request: CoResidencyEvidenceCreate, service: Service, _admin: Admin
) -> CoResidencyEvidenceResponse:
    return service.record_co_residency_evidence(request)


@router.get("/api/v1/admin/scheduler/policy", response_model=SchedulerPolicyResponse)
def scheduler_policy(service: Service, _admin: Admin) -> SchedulerPolicyResponse:
    return service.scheduler_policy()


@router.get("/api/v1/admin/scheduler/metrics", response_model=SchedulerMetricsResponse)
def scheduler_metrics(service: Service, _admin: Admin) -> SchedulerMetricsResponse:
    return service.scheduler_metrics()


@router.put("/api/v1/admin/scheduler/policy", response_model=SchedulerPolicyResponse)
def update_scheduler_policy(
    request: SchedulerPolicyUpdate, service: Service, _admin: Admin
) -> SchedulerPolicyResponse:
    return service.update_scheduler_policy(request)


@router.post(
    "/api/v1/admin/scheduler/placements/{deployment_id}/dry-run",
    response_model=PlacementPlanResponse,
)
def dry_run_placement(
    deployment_id: uuid.UUID,
    request: PlacementPlanRequest,
    service: Service,
    _admin: Admin,
) -> PlacementPlanResponse:
    return service.dry_run_placement(deployment_id, request)


@router.get(
    "/api/v1/admin/scheduler/placements",
    response_model=list[PlacementPlanResponse],
)
def placement_history(
    service: Service,
    _admin: Admin,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[PlacementPlanResponse]:
    return service.placement_history(limit)


@router.put(
    "/api/v1/admin/capability-deployments/{deployment_id}/residency-policy",
    response_model=CapabilityDeploymentResponse,
)
def update_residency_policy(
    deployment_id: uuid.UUID,
    request: ResidencyPolicyUpdate,
    service: Service,
    _admin: Admin,
) -> CapabilityDeploymentResponse:
    return service.update_residency_policy(deployment_id, request)


@router.get("/api/v1/gateway/requests", response_model=list[GatewayRequestResponse])
def gateway_requests(
    service: Service,
    _admin: Admin,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[GatewayRequestResponse]:
    return service.request_history(limit)


@router.get("/api/v1/admin/latency-traces", response_model=list[GatewayRequestResponse])
def latency_traces(
    service: Service,
    _admin: Admin,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[GatewayRequestResponse]:
    """Return bounded span summaries; request content and input digests are excluded."""
    return service.request_history(limit)


@router.post(
    "/api/v1/capabilities/rag.embedding@1/invoke",
    response_model=StableEmbeddingInvokeResponse,
)
def invoke_embedding(
    request: EmbeddingInvokeRequest,
    service: Service,
    client: RagEmbeddingClient,
) -> StableEmbeddingInvokeResponse:
    return StableEmbeddingInvokeResponse.model_validate(service.invoke(request, client))


@router.post(
    "/api/v1/capabilities/rag.reranking@1/invoke",
    response_model=RerankingInvokeResponse,
)
def invoke_reranking(
    request: RerankingInvokeRequest,
    service: Service,
    client: RagRerankingClient,
) -> RerankingInvokeResponse:
    return service.invoke_reranking(request, client)


@router.post(
    "/api/v1/capabilities/document.ocr@1/invoke",
    response_model=OCRInvokeResponse,
)
def invoke_ocr(
    request: OCRInvokeRequest,
    service: Service,
    client: DocumentOcrClient,
) -> OCRInvokeResponse:
    result, request_id, execution = service.invoke_modality(
        "document.ocr", request.model_dump(mode="json"), client
    )
    return OCRInvokeResponse(request_id=request_id, execution=execution, **result)


@router.post(
    "/api/v1/capabilities/vision.embedding@1/invoke",
    response_model=VisionEmbeddingInvokeResponse,
)
def invoke_vision_embedding(
    request: VisionEmbeddingInvokeRequest,
    service: Service,
    client: VisionEmbeddingClient,
) -> VisionEmbeddingInvokeResponse:
    result, request_id, execution = service.invoke_modality(
        "vision.embedding", request.model_dump(mode="json"), client
    )
    return VisionEmbeddingInvokeResponse(
        request_id=request_id,
        execution=execution,
        dimension=int(result["dimension"]),
        embedding_space_id=result["embedding_space_id"],
        data=result["vectors"],
    )


@router.post(
    "/api/v1/capabilities/speech.transcription@1/invoke",
    response_model=SpeechTranscriptionInvokeResponse,
)
def invoke_speech_transcription(
    request: SpeechTranscriptionInvokeRequest,
    service: Service,
    client: SpeechTranscriptionClient,
) -> SpeechTranscriptionInvokeResponse:
    result, request_id, execution = service.invoke_modality(
        "speech.transcription", request.model_dump(mode="json"), client
    )
    return SpeechTranscriptionInvokeResponse(
        request_id=request_id,
        execution=execution,
        **result,
    )


@router.post(
    "/api/v1/capability-experiments/{route_key}/invoke",
    response_model=EmbeddingInvokeResponse,
)
def invoke_embedding_experiment(
    route_key: str,
    request: EmbeddingInvokeRequest,
    service: Service,
    client: RagEmbeddingClient,
) -> EmbeddingInvokeResponse:
    route = service.repo.experiment_route(route_key)
    deployment = (
        service.repo.deployment(route.capability_deployment_id)
        if route and route.status == "active"
        else None
    )
    if not deployment:
        raise ServingError(404, "EXPERIMENT_NOT_FOUND", "capability experiment is unavailable")
    return service.invoke(
        request,
        client,
        deployment=deployment,
        experiment_route=route_key,
    )


@router.post("/v1/embeddings", response_model=OpenAIEmbeddingResponse)
def openai_embeddings(
    request: OpenAIEmbeddingRequest,
    service: Service,
    client: RagEmbeddingClient,
) -> OpenAIEmbeddingResponse:
    native = service.invoke(EmbeddingInvokeRequest(input=request.input), client)
    return OpenAIEmbeddingResponse(
        data=[
            OpenAIEmbeddingItem(index=index, embedding=embedding)
            for index, embedding in enumerate(native.data)
        ],
        usage=OpenAIUsage(
            prompt_tokens=native.usage.input_tokens,
            total_tokens=native.usage.input_tokens,
        ),
    )


@dataclass(frozen=True, slots=True)
class ChatCredential:
    """A credential proven project-bound before the body; the capability check comes later."""

    evidence: CapabilityAuthenticationEvidence
    authorization: str | None


def authenticate_chat_client(
    request: Request,
    service: Service,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> ChatCredential:
    evidence = getattr(request.state, "capability_authentication", None)
    if not isinstance(evidence, CapabilityAuthenticationEvidence):
        evidence = service.authenticate_with_evidence(authorization, BODY_SCOPED_CAPABILITY)[1]
    return ChatCredential(evidence, authorization)


ChatClient = Annotated[ChatCredential, Depends(authenticate_chat_client)]


@router.get("/v1/models", response_model=ModelList)
def openai_models(service: Service, credential: ChatClient) -> ModelList:
    client = service.authorize_chat_client(credential.evidence, credential.authorization)
    return ModelList(data=[ModelCard(id=key) for key in service.chat_models_for(client)])


_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def _provenance_headers(request_id: uuid.UUID, identity: dict[str, str]) -> dict[str, str]:
    """Which deployment answered; the concrete model key stays out of the response entirely."""

    return {
        "X-ModelForge-Request-Id": str(request_id),
        "X-ModelForge-Deployment": identity["deployment_id"],
        "X-ModelForge-Model-Revision": identity["model_revision"],
        "X-ModelForge-Artifact-Digest": identity["artifact_digest"],
    }


def _cold_load_header(cold: bool) -> dict[str, str]:
    """Whether this request waited for the model to load from disk."""

    return {"X-ModelForge-Cold-Load": "true" if cold else "false"}


class _ChatEventStream(StreamingResponse):
    """Server-sent events from a primed sync generator that is always closed.

    Starlette iterates a sync iterator in a threadpool but never closes it when the client
    leaves. Closing it here runs `stream_chat`'s cancellation (worker job cancelled, GPU lease
    and residency counter released) on every exit: completed, failed or disconnected. A `next()`
    already running in a thread is waited for (not abandoned), so the close never races it.
    """

    def __init__(self, first: bytes, frames: Iterator[bytes], headers: dict[str, str]) -> None:
        self._frames = frames
        super().__init__(
            self._relay(first, frames), media_type="text/event-stream", headers=headers
        )

    @staticmethod
    async def _relay(first: bytes, frames: Iterator[bytes]) -> AsyncIterator[bytes]:
        yield first
        while True:
            frame = await anyio.to_thread.run_sync(next, frames, None)
            if frame is None:
                return
            yield frame

    async def stream_response(self, send: Send) -> None:
        try:
            await super().stream_response(send)
        finally:
            close = getattr(self._frames, "close", None)
            if close is not None:
                with anyio.CancelScope(shield=True):
                    await anyio.to_thread.run_sync(close)


@router.post("/v1/chat/completions", response_model=ChatCompletion)
def openai_chat_completions(
    payload: ChatCompletionRequest,
    service: Service,
    credential: ChatClient,
) -> Response:
    capability = chat_capability(service.manifests, payload.model)
    if capability is None:
        # The caller's own `model` is not echoed: it may be a concrete model name.
        raise ServingError(404, "CAPABILITY_NOT_FOUND", "model is not a chat capability")
    client = service.authorize_chat(credential.evidence, credential.authorization, payload.model)
    payload.validate_for(capability)
    if payload.stream:
        opened: dict[str, Any] = {}

        def on_open(request_id: uuid.UUID, identity: dict[str, str]) -> None:
            opened["headers"] = _provenance_headers(request_id, identity)

        def on_cold(cold: bool) -> None:
            opened["cold"] = _cold_load_header(cold)

        frames = service.stream_chat(
            payload, client, capability, on_open=on_open, on_cold=on_cold
        )
        # Prime the generator: a failure before any output is still a plain HTTP error status.
        # (A capacity wait here can last up to gateway_queue_timeout_seconds with no bytes sent.)
        first = next(frames)
        try:
            # The load decision precedes every frame, so the cold-load header is known here;
            # it is omitted rather than guessed if it ever is not.
            return _ChatEventStream(
                first,
                frames,
                {**_SSE_HEADERS, **opened["headers"], **opened.get("cold", {})},
            )
        except BaseException:
            # The response never took the generator: close it here, or its GPU lease and
            # residency counter stay held until the lease expires.
            frames.close()  # type: ignore[attr-defined]
            raise
    result = service.invoke_chat(payload, client, capability)
    completion = ChatCompletion(
        id=f"chatcmpl-{result.request_id.hex}",
        created=int(time.time()),
        model=payload.model,
        choices=[
            ChatCompletionChoice(
                index=0,
                message=ChatResponseMessage(
                    content=result.content,
                    tool_calls=[ChatToolCall.model_validate(call) for call in result.tool_calls]
                    or None,
                ),
                finish_reason=result.finish_reason,
            )
        ],
        usage=ChatUsage(
            prompt_tokens=result.usage.input_tokens,
            completion_tokens=result.usage.output_tokens,
            total_tokens=result.usage.input_tokens + result.usage.output_tokens,
        ),
    )
    body = completion.model_dump(mode="json")
    if body["choices"][0]["message"]["tool_calls"] is None:
        del body["choices"][0]["message"]["tool_calls"]
    return JSONResponse(
        body,
        headers={
            **_provenance_headers(result.request_id, result.identity),
            **_cold_load_header(result.cold),
        },
    )


@router.get(
    "/api/v1/agent/serving-jobs/next",
    response_model=AgentServingJobLease | None,
)
def claim_serving_job(
    service: Service,
    identity: AgentIdentity,
    wait_seconds: Annotated[float, Query(ge=0.0, le=5.0)] = 0.0,
) -> AgentServingJobLease | None:
    _credential, node = identity
    return service.claim_next(node, wait_seconds=wait_seconds)


@router.post("/api/v1/agent/serving-jobs/{job_id}/complete")
def complete_serving_job(
    job_id: uuid.UUID,
    request: AgentServingJobComplete,
    service: Service,
    identity: AgentIdentity,
) -> dict[str, str]:
    _credential, node = identity
    service.complete_job(job_id, node, request)
    return {"status": "accepted"}


@router.post("/api/v1/agent/serving-jobs/{job_id}/fail")
def fail_serving_job(
    job_id: uuid.UUID,
    request: AgentServingJobFailure,
    service: Service,
    identity: AgentIdentity,
) -> dict[str, str]:
    _credential, node = identity
    service.fail_job(job_id, node, request)
    return {"status": "accepted"}


@router.post(
    "/api/v1/agent/serving-jobs/{job_id}/chunks",
    response_model=AgentServingJobCancellationStatus,
)
def append_serving_job_chunk(
    job_id: uuid.UUID,
    request: AgentServingJobChunk,
    service: Service,
    identity: AgentIdentity,
) -> AgentServingJobCancellationStatus:
    """Store one streamed delta; the answer says whether the job was cancelled meanwhile."""

    _credential, node = identity
    return service.append_job_chunk(job_id, node, request)


@router.post(
    "/api/v1/agent/serving-jobs/{job_id}/cancellation",
    response_model=AgentServingJobCancellationStatus,
)
def check_serving_job_cancellation(
    job_id: uuid.UUID,
    request: AgentServingJobCancellationCheck,
    service: Service,
    identity: AgentIdentity,
) -> AgentServingJobCancellationStatus:
    _credential, node = identity
    return service.check_lab_cancellation(job_id, node, request)


@router.post("/api/v1/agent/serving-jobs/{job_id}/cancelled")
def acknowledge_serving_job_cancellation(
    job_id: uuid.UUID,
    request: AgentServingJobCancellationAck,
    service: Service,
    identity: AgentIdentity,
) -> dict[str, str]:
    _credential, node = identity
    service.acknowledge_lab_cancellation(job_id, node, request)
    return {"status": "accepted"}


@router.post(
    "/api/v1/agent/serving-state",
    response_model=AgentServingStateAck,
)
def report_serving_state(
    request: AgentServingStateReport,
    service: Service,
    identity: AgentIdentity,
) -> AgentServingStateAck:
    _credential, node = identity
    return service.report_state(node, request)
