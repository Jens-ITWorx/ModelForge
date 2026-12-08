"""Persisted, capability-only onboarding; readiness is derived from observed gateway use."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from modelforge_api.domain.projects import (
    ProjectCreate,
    ProjectRequirementCreate,
    ProjectRequirementResponse,
    ProjectServingModelResponse,
    ProjectWorkspaceResponse,
)
from modelforge_api.persistence.models import (
    ArtifactSet,
    Capability,
    CapabilityContract,
    GatewayRequest,
    Model,
    ModelRevision,
    Project,
    ProjectBinding,
    ProjectOnboarding,
    ServiceClient,
)
from modelforge_api.services.serving import ServingError, ServingService, _aware, _now


class ProjectService:
    def __init__(self, serving: ServingService) -> None:
        self.serving = serving
        self.session = serving.session
        self.audit = serving.audit

    def _project(self, key: str) -> Project:
        project = self.session.scalar(select(Project).where(Project.key == key))
        if project is None:
            raise ServingError(404, "PROJECT_NOT_FOUND", "project was not found")
        return project

    def create(self, request: ProjectCreate) -> ProjectWorkspaceResponse:
        if any(not label or len(label) > 64 for label in request.labels):
            raise ServingError(422, "PROJECT_LABEL_INVALID", "labels must contain 1 to 64 characters")
        try:
            project = Project(key=request.key, name=request.name, description=request.description)
            self.session.add(project)
            self.session.flush()
            self.session.add(ProjectOnboarding(
                project_id=project.id, owner=request.owner, environment=request.environment,
                labels=sorted(set(request.labels)), created_at=_now(),
            ))
            self.audit.write("PROJECT_CREATED", "project", str(project.id), {
                "project_key": project.key, "environment": request.environment,
            })
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise ServingError(409, "PROJECT_EXISTS", "project slug already exists") from exc
        return self.detail(project.key)

    def bind(self, key: str, request: ProjectRequirementCreate) -> ProjectWorkspaceResponse:
        project = self._project(key)
        if not project.active:
            raise ServingError(409, "PROJECT_INACTIVE", "project is inactive")
        capability, version = request.capability.rsplit("@", 1)
        contract = self.serving.repo.contract(capability, int(version))
        if contract is None:
            # Only reviewed versioned manifests can materialize a missing contract.
            self.serving.ensure_contract(capability, int(version))
            contract = self.serving.repo.contract(capability, int(version))
        if contract is None or contract.deprecated_at:
            raise ServingError(409, "CAPABILITY_UNAVAILABLE", "capability contract is unavailable")
        if contract.upgrade_class == "requires_reindex" and request.migration_support != "reindex":
            raise ServingError(422, "REINDEX_SUPPORT_REQUIRED", "this contract requires explicit reindex support")
        if contract.upgrade_class == "schema_breaking" and request.migration_support != "schema":
            raise ServingError(422, "SCHEMA_SUPPORT_REQUIRED", "this contract requires explicit schema migration support")
        try:
            binding = ProjectBinding(
                project_id=project.id, capability_contract_id=contract.id, channel="stable",
                priority=request.priority, migration_support=request.migration_support,
            )
            self.session.add(binding)
            self.session.flush()
            self.audit.write("PROJECT_REQUIREMENT_BOUND", "project_binding", str(binding.id), {
                "project_key": key, "capability": request.capability, "channel": "stable",
                "migration_support": request.migration_support,
            })
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise ServingError(409, "PROJECT_BINDING_EXISTS", "this capability is already bound") from exc
        return self.detail(key)

    def list(
        self, limit: int | None = None, after_key: str | None = None
    ) -> list[ProjectWorkspaceResponse]:
        statement = select(Project).options(selectinload(Project.bindings))
        if after_key is not None:
            statement = statement.where(Project.key > after_key)
        if limit is not None:
            statement = statement.limit(limit)
        projects = list(self.session.scalars(statement.order_by(Project.key)))
        if not projects:
            return []

        onboarding_by_project = {
            item.project_id: item
            for item in self.session.scalars(
                select(ProjectOnboarding).where(
                    ProjectOnboarding.project_id.in_([project.id for project in projects])
                )
            )
        }
        return [
            self._workspace_response(
                project,
                onboarding_by_project.get(project.id),
                sorted(project.bindings, key=lambda binding: (binding.created_at, binding.id.hex)),
            )
            for project in projects
        ]

    def detail(self, key: str) -> ProjectWorkspaceResponse:
        project = self._project(key)
        metadata = self.session.get(ProjectOnboarding, project.id)
        bindings = list(self.session.scalars(select(ProjectBinding).where(
            ProjectBinding.project_id == project.id,
        ).order_by(ProjectBinding.created_at, ProjectBinding.id)))
        return self._workspace_response(project, metadata, bindings)

    def _workspace_response(
        self,
        project: Project,
        metadata: ProjectOnboarding | None,
        bindings: Iterable[ProjectBinding],
    ) -> ProjectWorkspaceResponse:
        requirements: list[ProjectRequirementResponse] = []
        clients = []
        now = _now()
        freshness = now - timedelta(hours=24)
        for binding in bindings:
            contract = self.session.get(CapabilityContract, binding.capability_contract_id)
            capability = self.session.get(Capability, contract.capability_id) if contract else None
            if contract is None or capability is None:
                raise ServingError(409, "PROJECT_CONTRACT_MISSING", "binding contract is unavailable")
            deployment = self.serving.repo.stable_deployment(contract.id)
            residency = self.serving.repo.residency(deployment.id) if deployment else None
            health = self.serving._health_status(deployment, residency) if deployment and residency else "unavailable"

            artifact_set = self.session.get(ArtifactSet, deployment.artifact_set_id) if deployment else None
            revision = self.session.get(ModelRevision, artifact_set.revision_id) if artifact_set else None
            model = self.session.get(Model, revision.model_id) if revision else None
            serving_model = None
            if deployment and artifact_set and revision and model:
                serving_model = ProjectServingModelResponse(
                    deployment_id=deployment.id,
                    artifact_set_id=artifact_set.id,
                    model_id=model.id,
                    model_key=model.key,
                    display_name=model.display_name,
                    upstream_source=model.upstream_source,
                    revision_id=revision.id,
                    upstream_revision=revision.upstream_revision,
                    resolved_commit_sha=revision.resolved_commit_sha,
                    runtime_profile_id=deployment.runtime_profile_id,
                    compute_node_id=deployment.compute_node_id,
                    channel=deployment.channel,
                    production=deployment.production,
                    artifact_availability=artifact_set.availability,
                )

            connection_times = []
            successes: list[GatewayRequest] = []
            has_credential = False
            for client in self.session.scalars(select(ServiceClient).where(
                ServiceClient.project_binding_id == binding.id,
            ).order_by(ServiceClient.created_at)):
                credential = self.serving.repo.active_credential(client.id)
                clients.append(self.serving.client_response(client, credential))
                if (credential is None or client.status != "active" or client.disabled_at
                    or credential.expires_at and _aware(credential.expires_at) <= now):
                    continue
                has_credential = True
                if credential.last_used_at and _aware(credential.last_used_at) >= freshness:
                    connection_times.append(_aware(credential.last_used_at))
                if deployment:
                    success = self.session.scalar(select(GatewayRequest).where(
                        GatewayRequest.service_client_id == client.id,
                        GatewayRequest.capability_deployment_id == deployment.id,
                        GatewayRequest.status == "completed",
                        GatewayRequest.decision_evidence["service_credential_id"].as_string() == str(credential.id),
                        GatewayRequest.created_at >= max(freshness, _aware(credential.created_at)),
                    ).order_by(GatewayRequest.created_at.desc()).limit(1))
                    if success:
                        successes.append(success)
            latest = max(successes, key=lambda item: _aware(item.created_at)) if successes else None
            blockers = []
            if not project.active or binding.deprecated_at or contract.deprecated_at:
                blockers.append("Project, binding or contract is inactive.")
            if binding.channel != "stable":
                blockers.append("This planning binding requires its separate experiment workflow.")
            if not deployment or health not in {"healthy", "ready_on_demand"}:
                blockers.append("No healthy stable deployment is available.")
            if deployment and serving_model is None:
                blockers.append("Stable deployment model provenance is incomplete.")
            if not has_credential:
                blockers.append("Issue an active scoped credential.")
            if not connection_times:
                blockers.append("Verify the credential through the gateway (evidence expires after 24 hours).")
            if latest is None:
                blockers.append("Complete a capability request with the current credential and deployment.")
            requirements.append(ProjectRequirementResponse(
                id=binding.id, capability=f"{capability.key}@{contract.version}",
                channel=binding.channel, priority=binding.priority,
                migration_support=binding.migration_support, deprecated=bool(binding.deprecated_at),
                deployment_id=deployment.id if deployment else None, deployment_health=health,
                serving_model=serving_model, credential_ready=has_credential,
                connectivity_checked_at=max(connection_times) if connection_times else None,
                capability_checked_at=latest.created_at if latest else None,
                capability_check_request_id=str(latest.request_id) if latest else None,
                state="ready" if not blockers else "needs_attention", blockers=blockers,
            ))
        return ProjectWorkspaceResponse(
            id=project.id, key=project.key, name=project.name, description=project.description,
            active=project.active, owner=metadata.owner if metadata else None,
            environment=metadata.environment if metadata else None,
            labels=metadata.labels if metadata else [], source="operator" if metadata else "manifest",
            # Engineering readiness cannot grant a production lifecycle approval.
            production_eligible=None,
            state="ready" if requirements and all(item.state == "ready" for item in requirements) else "needs_attention",
            requirements=requirements, clients=clients,
        )
