import asyncio
import math
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from typing import Any, cast

import structlog
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from modelforge_api import __version__
from modelforge_api.api.authorization import (
    AccessBoundary,
    Principal,
    access_boundary_for_request,
    authenticate_operator_token,
    operator_token_from_headers,
    request_body_limit_bytes,
    required_capability_for_request,
)
from modelforge_api.api.request_limits import RequestBodyLimitMiddleware
from modelforge_api.api.routes import (
    acquisition,
    agent,
    audit_timeline,
    catalog,
    configuration,
    evaluation,
    external_creative,
    external_creative_cpu,
    hardware,
    health,
    identity,
    lab,
    lifecycle,
    migrations,
    model_updates,
    observability,
    operator_login,
    portfolio,
    projects,
    recovery,
    registry,
    runtime,
    selected_model_comparison,
    selected_replacement,
    serving,
    update_preflight,
)
from modelforge_api.db import engine, get_session
from modelforge_api.domain.observability import is_routine_poll, metrics, route_class
from modelforge_api.domain.release import build_identity
from modelforge_api.services.alert_notifications import AlertNotificationError
from modelforge_api.services.configuration_changes import ConfigurationError
from modelforge_api.services.evaluation import EvaluationError
from modelforge_api.services.hardware_polling import HardwarePollingService
from modelforge_api.services.lifecycle import LifecycleError, LifecycleService
from modelforge_api.services.manifest_registry import ManifestRegistry
from modelforge_api.services.migration_engine import (
    MigrationEngineError,
    MigrationEngineService,
)
from modelforge_api.services.model_update_polling import ModelUpdatePollingService
from modelforge_api.services.node_agent import (
    AgentProtocolError,
    NodeAgentService,
    NodeAuthenticationEvidence,
)
from modelforge_api.services.node_decommission import NodeDecommissionError
from modelforge_api.services.node_liveness import NodeLivenessPollingService
from modelforge_api.services.observability import ObservabilityError, ObservabilityService
from modelforge_api.services.observability_polling import ObservabilityPollingService
from modelforge_api.services.operator_identities import (
    ManagedIdentityError,
    authenticate_managed_operator,
)
from modelforge_api.services.project_registry import sync_project_registry
from modelforge_api.services.recovery import RecoveryError, RecoveryService
from modelforge_api.services.registry import RegistryError, seed_candidate_registry
from modelforge_api.services.secret_slots import SecretSlotError
from modelforge_api.services.serving import (
    CapabilityAuthenticationEvidence,
    ServingError,
    ServingService,
)
from modelforge_api.services.serving_reconciliation import ServingReconciliationService
from modelforge_api.services.startup_validation import enforce_startup
from modelforge_api.settings import Settings, get_settings

settings = get_settings()
structlog.configure(
    processors=[structlog.processors.JSONRenderer()], cache_logger_on_first_use=True
)
logger = structlog.get_logger()


def interactive_api_enabled_for(environment: str) -> bool:
    """Keep schema explorers off deployed/test surfaces unless development is explicit."""

    return environment == "development"


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Configuration and schema compatibility are checked before anything else runs. In production a
    # problem here stops the process; elsewhere it is logged, because finding out at startup rather
    # than at first use is the point either way.
    identity = build_identity(
        source_commit=settings.build_commit,
        built_at=settings.build_timestamp,
        image_digest=settings.build_image_digest,
    )
    logger.info("modelforge_starting", **identity.as_dict(), environment=settings.env)
    validation = enforce_startup(settings, engine)
    for problem in validation.problems:
        logger.error(
            "startup_configuration_problem",
            code=str(problem.code),
            setting=problem.setting,
            detail=problem.message,
        )
    for problem in validation.warnings:
        logger.warning(
            "startup_configuration_warning",
            code=str(problem.code),
            setting=problem.setting,
            detail=problem.message,
        )

    if settings.lifecycle_reconciliation_enabled:
        with Session(engine) as session:
            lifecycle_service = LifecycleService(session)
            lifecycle_service.ensure_defaults()
            reconciled = lifecycle_service.reconcile_incomplete()
            if reconciled:
                logger.warning("lifecycle_operations_reconciled", count=reconciled)
    if settings.migration_reconciliation_enabled:
        with Session(engine) as session:
            migration_service = MigrationEngineService(session)
            migration_service.ensure_defaults()
            pending_migrations = migration_service.pending_reconciliation_count()
            if pending_migrations:
                # External state is deliberately never guessed during startup. An operator or
                # adapter must report observed truth through the reconciliation endpoint.
                logger.warning(
                    "migration_cutovers_require_reconciliation", count=pending_migrations
                )
    if settings.recovery_reconciliation_enabled:
        with Session(engine) as session:
            recovery_service = RecoveryService(session, settings, "control_plane", "startup")
            recovery_service.ensure_defaults()
            interrupted_backups = recovery_service.reconcile_interrupted_backups()
            interrupted_restores = recovery_service.reconcile_interrupted_restores()
            if interrupted_backups or interrupted_restores:
                # An interrupted backup is never restore eligible and an interrupted restore is
                # never silently resumed; both surface for explicit operator review.
                logger.warning(
                    "recovery_operations_reconciled",
                    interrupted_backups=interrupted_backups,
                    interrupted_restores=interrupted_restores,
                )
    if settings.registry_seed_on_startup:
        with Session(engine) as session:
            manifests = ManifestRegistry(settings.config_root)
            seed_candidate_registry(session, manifests)
            sync_result = sync_project_registry(session, manifests)
            if sync_result.unavailable_contracts:
                logger.warning(
                    "project_bindings_waiting_for_contracts",
                    bindings=sync_result.unavailable_contracts,
                )
            if sync_result.unavailable_bindings:
                logger.warning(
                    "project_bindings_unavailable_for_declared_stability",
                    bindings=[
                        {
                            "project": item.project_key,
                            "capability": f"{item.capability}@{item.contract_version}",
                            "declared_stability": item.declared_stability,
                        }
                        for item in sync_result.unavailable_bindings
                    ],
                )
    poller = HardwarePollingService(settings)
    hardware_task = (
        asyncio.create_task(poller.run()) if settings.hardware_refresh_on_startup else None
    )
    liveness = NodeLivenessPollingService(settings)
    liveness_task = (
        asyncio.create_task(liveness.run()) if settings.node_liveness_monitor_enabled else None
    )
    serving_reconciliation = ServingReconciliationService(settings, engine)
    serving_task = (
        asyncio.create_task(serving_reconciliation.run())
        if settings.serving_reconciliation_enabled
        else None
    )
    observability_poller = ObservabilityPollingService(settings, engine)
    if settings.observability_monitor_enabled or settings.alert_notifications_enabled:
        with Session(engine) as session:
            ObservabilityService(session, settings).ensure_defaults()
    observability_task = (
        asyncio.create_task(observability_poller.run())
        if settings.observability_monitor_enabled or settings.alert_notifications_enabled
        else None
    )
    model_update_poller = ModelUpdatePollingService(settings, engine)
    model_update_task = (
        asyncio.create_task(model_update_poller.run())
        if settings.env == "production" and settings.model_update_monitor_enabled
        else None
    )
    yield
    if model_update_task:
        model_update_poller.stop()
        await model_update_task
    if observability_task:
        observability_poller.stop()
        await observability_task
    if serving_task:
        serving_reconciliation.stop()
        await serving_task
    if liveness_task:
        liveness.stop()
        await liveness_task
    if hardware_task:
        poller.stop()
        await hardware_task


interactive_api_enabled = interactive_api_enabled_for(settings.env)
app = FastAPI(
    title="ITWorx ModelForge API",
    version=__version__,
    description="Local AI ModelOps and GPU control-plane API",
    lifespan=lifespan,
    docs_url="/docs" if interactive_api_enabled else None,
    redoc_url="/redoc" if interactive_api_enabled else None,
    openapi_url="/openapi.json" if interactive_api_enabled else None,
)
app.include_router(operator_login.router)
app.include_router(health.router)
app.include_router(lifecycle.router)
app.include_router(migrations.router)
app.include_router(observability.router)
app.include_router(recovery.router)
app.include_router(agent.router)
app.include_router(audit_timeline.router)
app.include_router(hardware.router)
app.include_router(catalog.router)
app.include_router(configuration.router)
app.include_router(identity.router)
app.include_router(portfolio.router)
app.include_router(projects.router)
app.include_router(registry.router)
app.include_router(acquisition.router)
app.include_router(model_updates.router)
app.include_router(selected_model_comparison.router)
app.include_router(selected_replacement.router)
app.include_router(runtime.router)
app.include_router(lab.router)
app.include_router(serving.router)
app.include_router(external_creative.router)
app.include_router(external_creative_cpu.router)
app.include_router(evaluation.router)
app.include_router(update_preflight.router)


@app.exception_handler(ConfigurationError)
async def configuration_error(request: Request, exc: ConfigurationError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"error": {
        "code": exc.code, "message": exc.message,
        "correlation_id": getattr(request.state, "correlation_id", "unknown"), "details": {},
    }})


@app.exception_handler(ManagedIdentityError)
async def managed_identity_error(request: Request, exc: ManagedIdentityError) -> JSONResponse:
    return _authentication_error(exc.status_code, exc.code, exc.message,
                                 getattr(request.state, "correlation_id", "unknown"))


@app.exception_handler(SecretSlotError)
async def secret_slot_error(request: Request, exc: SecretSlotError) -> JSONResponse:
    return _authentication_error(exc.status_code, exc.code, exc.message,
                                 getattr(request.state, "correlation_id", "unknown"))


@app.exception_handler(LifecycleError)
async def lifecycle_error(request: Request, exc: LifecycleError) -> JSONResponse:
    correlation_id = getattr(request.state, "correlation_id", "unknown")
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "correlation_id": correlation_id,
            }
        },
    )


@app.exception_handler(MigrationEngineError)
async def migration_engine_error(request: Request, exc: MigrationEngineError) -> JSONResponse:
    correlation_id = getattr(request.state, "correlation_id", "unknown")
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "correlation_id": correlation_id,
                "details": {},
            }
        },
    )


@app.exception_handler(RecoveryError)
async def recovery_error(request: Request, exc: RecoveryError) -> JSONResponse:
    correlation_id = getattr(request.state, "correlation_id", "unknown")
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "correlation_id": correlation_id,
                "details": exc.details,
            }
        },
    )


@app.exception_handler(ObservabilityError)
async def observability_error(request: Request, exc: ObservabilityError) -> JSONResponse:
    correlation_id = getattr(request.state, "correlation_id", "unknown")
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "correlation_id": correlation_id,
                "details": {},
            }
        },
    )


@app.exception_handler(AlertNotificationError)
async def alert_notification_error(
    request: Request, exc: AlertNotificationError
) -> JSONResponse:
    correlation_id = getattr(request.state, "correlation_id", "unknown")
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "correlation_id": correlation_id,
                "details": {},
            }
        },
    )


@contextmanager
def _authentication_session(application: FastAPI) -> Iterator[Session]:
    """Use a test/application session override when present, otherwise a short owned session."""

    override = application.dependency_overrides.get(get_session)
    if override is None:
        with Session(engine) as session:
            yield session
        return

    provided = override()
    if isinstance(provided, Session):
        yield provided
        return
    iterator = iter(cast(Any, provided))
    session = next(iterator)
    if not isinstance(session, Session):
        raise TypeError("get_session override did not provide a SQLAlchemy Session")
    try:
        yield session
    finally:
        with suppress(StopIteration):
            next(iterator)


def _authenticate_node_before_body(
    application: FastAPI,
    request_settings: Settings,
    authorization: str | None,
) -> NodeAuthenticationEvidence:
    service_override = application.dependency_overrides.get(agent.get_agent_service)
    if service_override is not None:
        service = service_override()
        if not isinstance(service, NodeAgentService):
            raise TypeError("node authentication service override has an invalid type")
        _identity, evidence = service.authenticate_with_evidence(authorization)
        service.session.commit()
        return evidence


    with _authentication_session(application) as session:
        service = NodeAgentService(session, request_settings)
        _identity, evidence = service.authenticate_with_evidence(authorization)
        session.commit()
        return evidence


def _authenticate_managed_before_body(application: FastAPI, token: str) -> Principal:
    with _authentication_session(application) as session:
        principal = authenticate_managed_operator(session, token)
        session.commit()
        return principal


def _authenticate_capability_before_body(
    application: FastAPI,
    request_settings: Settings,
    authorization: str | None,
    capability: str,
) -> CapabilityAuthenticationEvidence:
    service_override = application.dependency_overrides.get(serving.get_serving_service)
    if service_override is not None:
        service = service_override()
        if not isinstance(service, ServingService):
            raise TypeError("capability authentication service override has an invalid type")
        _client, evidence = service.authenticate_with_evidence(authorization, capability)
        return evidence

    with _authentication_session(application) as session:
        service = ServingService(
            session,
            request_settings,
            ManifestRegistry(request_settings.config_root),
            None,
        )
        _client, evidence = service.authenticate_with_evidence(authorization, capability)
        return evidence


def _authentication_error(
    status_code: int,
    code: str,
    message: str,
    correlation_id: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "correlation_id": correlation_id,
                "details": details or {},
            }
        },
    )


@app.middleware("http")
async def correlation_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    started = time.perf_counter()
    correlation_id = request.headers.get("x-correlation-id") or str(uuid.uuid4())
    request.state.correlation_id = correlation_id
    boundary = access_boundary_for_request(
        request.method,
        request.url.path,
    )
    settings_provider = cast(
        Callable[[], Settings],
        request.app.dependency_overrides.get(get_settings, get_settings),
    )
    request_settings = settings_provider()
    request.state.request_body_limit_bytes = request_body_limit_bytes(
        request_settings,
        boundary,
    )
    response: Response | None = None
    if request.method == "POST" and request.url.path == "/api/v1/operator/login":
        request.state.request_body_limit_bytes = 8192
        try:
            await run_in_threadpool(operator_login.limit_login, request, request_settings)
        except HTTPException as exc:
            response = _authentication_error(
                exc.status_code, f"http_{exc.status_code}", str(exc.detail), correlation_id
            )
    if boundary is AccessBoundary.CONTROL_PLANE:
        try:
            operator_token = operator_token_from_headers(
                request.headers.get("x-modelforge-admin-token"),
                request.headers.get("authorization"),
            )
            if operator_token is not None and operator_token.startswith("mfopm_"):
                request.state.principal = await run_in_threadpool(
                    _authenticate_managed_before_body, request.app, operator_token,
                )
            else:
                request.state.principal = authenticate_operator_token(request_settings, operator_token)
        except ManagedIdentityError as exc:
            response = _authentication_error(exc.status_code, exc.code, exc.message, correlation_id)
        except SQLAlchemyError:
            response = _authentication_error(503, "MANAGED_AUTHENTICATION_UNAVAILABLE",
                                             "managed authentication backend is unavailable", correlation_id)
        except HTTPException as exc:
            response = _authentication_error(
                exc.status_code,
                f"http_{exc.status_code}",
                str(exc.detail),
                correlation_id,
            )
    elif boundary is AccessBoundary.NODE:
        try:
            request.state.node_authentication = await run_in_threadpool(
                _authenticate_node_before_body,
                request.app,
                request_settings,
                request.headers.get("authorization"),
            )
        except AgentProtocolError as exc:
            response = _authentication_error(
                exc.status_code,
                exc.code,
                str(exc),
                correlation_id,
            )
        except SQLAlchemyError:
            response = _authentication_error(
                503,
                "machine_authentication_unavailable",
                "node authentication backend is unavailable",
                correlation_id,
            )
    elif boundary is AccessBoundary.CAPABILITY_CLIENT:
        capability = required_capability_for_request(request.method, request.url.path)
        if capability is None:
            response = _authentication_error(
                503,
                "machine_authentication_unavailable",
                "capability authentication policy is unavailable",
                correlation_id,
            )
        else:
            try:
                request.state.capability_authentication = await run_in_threadpool(
                    _authenticate_capability_before_body,
                    request.app,
                    request_settings,
                    request.headers.get("authorization"),
                    capability,
                )
            except ServingError as exc:
                response = _authentication_error(
                    exc.status_code,
                    exc.code,
                    str(exc),
                    correlation_id,
                    exc.details,
                )
            except SQLAlchemyError:
                response = _authentication_error(
                    503,
                    "machine_authentication_unavailable",
                    "capability authentication backend is unavailable",
                    correlation_id,
                )
    if response is None:
        response = await call_next(request)
    duration_seconds = time.perf_counter() - started
    response.headers["x-correlation-id"] = correlation_id
    if boundary is AccessBoundary.CONTROL_PLANE or request.url.path == "/api/v1/operator/login":
        response.headers["Cache-Control"] = "no-store"
    body_error_status_code = getattr(
        request.state,
        "request_body_error_status_code",
        None,
    )
    effective_status_code = (
        body_error_status_code if isinstance(body_error_status_code, int) else response.status_code
    )
    labels = {
        "method": request.method,
        "route_class": route_class(request.url.path),
    }
    metrics.increment(
        "modelforge_api_requests_total",
        {**labels, "status_class": f"{effective_status_code // 100}xx"},
    )
    metrics.observe("modelforge_api_request_duration_seconds", labels, duration_seconds)
    if is_routine_poll(request.url.path, effective_status_code):
        # Counted and timed above; a log line per idle poll was most of the API's log volume.
        return response
    logger.info(
        "http_request",
        correlation_id=correlation_id,
        method=request.method,
        path=request.url.path,
        status_code=effective_status_code,
        duration_ms=duration_seconds * 1000,
    )
    return response


# Starlette wraps user middleware in reverse registration order. Register CORS after the
# request limiter and correlation/authentication middleware so it remains outermost and decorates
# pre-body errors as well as responses produced by routing and exception handlers. The pure ASGI
# limiter stays outside BaseHTTPMiddleware so empty request frames cannot be normalized away before
# its progress counters observe them; authentication still runs before the first wrapped receive.
app.add_middleware(RequestBodyLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


MAX_ECHOED_INPUT_CHARACTERS = 200


def _renderable(value: object) -> object:
    """Render a rejected value so the error response can always be serialised.

    A body may legally contain values JSON cannot round-trip — `NaN` and `Infinity` are accepted by
    Python's parser but rejected by the serialiser — and echoing one raw made the error handler
    itself fail, turning a 422 into a server error. Rejected input is also unbounded by definition,
    so it is truncated rather than mirrored back in full.
    """

    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, str):
        return value[:MAX_ECHOED_INPUT_CHARACTERS]
    if isinstance(value, bytes):
        return value[:MAX_ECHOED_INPUT_CHARACTERS].decode("utf-8", "replace")
    if isinstance(value, list | tuple):
        return [_renderable(item) for item in value[:20]]
    if isinstance(value, dict):
        return {str(key): _renderable(item) for key, item in list(value.items())[:20]}
    if isinstance(value, bool | int | float | type(None)):
        return value
    return repr(value)[:MAX_ECHOED_INPUT_CHARACTERS]


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    correlation_id = getattr(request.state, "correlation_id", "unknown")
    errors = exc.errors()
    if request.url.path.startswith("/api/v1/selected-model-comparisons"):
        # Claim secrets, dataset content and arbitrary discriminator locations never echo.
        errors = [{"type": error["type"], "msg": "Invalid comparison request field"} for error in errors]
    elif request.url.path.startswith("/api/v1/lab/"):
        # Discriminator messages and locations can contain caller-controlled payload data.
        errors = [{"type": error["type"], "msg": "Invalid lab request field"} for error in errors]
    elif request.url.path.startswith("/api/v1/portfolio"):
        # Portfolio snapshots are intentionally secret-free; never echo body values or paths.
        errors = [{"type": error["type"], "msg": "Invalid portfolio request field"} for error in errors]
    if request.url.path == "/api/v1/operator/login":
        return _authentication_error(
            422, "request_validation_failed", "Invalid login request", correlation_id
        )
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "request_validation_failed",
                "message": "Request validation failed",
                "correlation_id": correlation_id,
                "details": {
                    "errors": [
                        {key: _renderable(value) for key, value in error.items()
                         if key != "ctx" and not (
                             (request.url.path.startswith("/api/v1/configuration/")
                              or request.url.path.startswith("/api/v1/operator/managed-identities"))
                             and key in {"input", "loc"}
                         ) and not (
                             request.url.path.startswith("/api/v1/portfolio")
                             and key in {"input", "loc"}
                         )}
                        for error in errors
                    ]
                },
            }
        },
    )


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
    correlation_id = getattr(request.state, "correlation_id", "unknown")
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": f"http_{exc.status_code}",
                "message": str(exc.detail),
                "correlation_id": correlation_id,
                "details": {},
            }
        },
    )


@app.exception_handler(AgentProtocolError)
async def agent_protocol_error(request: Request, exc: AgentProtocolError) -> JSONResponse:
    correlation_id = getattr(request.state, "correlation_id", "unknown")
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": str(exc),
                "correlation_id": correlation_id,
                "details": {},
            }
        },
    )


@app.exception_handler(NodeDecommissionError)
async def node_decommission_error(request: Request, exc: NodeDecommissionError) -> JSONResponse:
    correlation_id = getattr(request.state, "correlation_id", "unknown")
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "correlation_id": correlation_id,
                "details": exc.details,
            }
        },
    )


@app.exception_handler(RegistryError)
async def registry_error(request: Request, exc: RegistryError) -> JSONResponse:
    correlation_id = getattr(request.state, "correlation_id", "unknown")
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": str(exc),
                "correlation_id": correlation_id,
                "details": exc.details,
            }
        },
    )


@app.exception_handler(ServingError)
async def serving_error(request: Request, exc: ServingError) -> JSONResponse:
    correlation_id = getattr(request.state, "correlation_id", "unknown")
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": str(exc),
                "correlation_id": correlation_id,
                "details": exc.details,
            }
        },
    )


@app.exception_handler(EvaluationError)
async def evaluation_error(request: Request, exc: EvaluationError) -> JSONResponse:
    correlation_id = getattr(request.state, "correlation_id", "unknown")
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": str(exc),
                "correlation_id": correlation_id,
                "details": exc.details,
            }
        },
    )


@app.get("/")
def root() -> dict[str, str]:
    return {
        "name": "ITWorx ModelForge",
        "version": __version__,
        "docs": "/docs" if interactive_api_enabled else "disabled",
        "api": "/api/v1",
    }
