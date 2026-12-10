from collections import defaultdict
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session, aliased, selectinload

from modelforge_api.api.authorization import require_viewer
from modelforge_api.api.routes.agent import get_ollama_estate_service
from modelforge_api.db import get_session
from modelforge_api.domain.contracts import ProjectBindingManifest
from modelforge_api.domain.ollama_estate import SharedOllamaEstateResponse
from modelforge_api.domain.schemas import (
    CapabilityContractResponse,
    CapabilityEstateResponse,
    InstallationDependencyResponse,
    ModelInstallationRationaleResponse,
    ProjectBindingResponse,
    ProjectResponse,
)
from modelforge_api.persistence.models import (
    ArtifactSet,
    Capability,
    CapabilityContract,
    CapabilityDeployment,
    CapabilityEvaluationRun,
    CapabilityResourceEnvelope,
    Model,
    ModelRevision,
    Project,
    ProjectBinding,
    ProjectFitEvidence,
    ResidencyAllocation,
    RuntimeProfile,
    ServiceClient,
)
from modelforge_api.services.manifest_registry import ManifestRegistry, get_manifest_registry
from modelforge_api.services.ollama_estate import OllamaEstateService

router = APIRouter(
    prefix="/api/v1", tags=["registry"], dependencies=[Depends(require_viewer)]
)


@router.get("/capabilities", response_model=list[CapabilityContractResponse])
def list_capabilities(
    registry: ManifestRegistry = Depends(get_manifest_registry),
    session: Session = Depends(get_session),
) -> list[CapabilityContractResponse]:
    manifests = registry.capabilities()
    identities = {(item.capability, item.version) for item in manifests}
    stable_by_contract: dict[tuple[str, int], CapabilityDeployment] = {}
    if identities:
        stable_rows = session.execute(
            select(Capability.key, CapabilityContract.version, CapabilityDeployment)
            .join(
                CapabilityContract,
                CapabilityContract.id == CapabilityDeployment.capability_contract_id,
            )
            .join(Capability, Capability.id == CapabilityContract.capability_id)
            .where(
                tuple_(Capability.key, CapabilityContract.version).in_(identities),
                CapabilityDeployment.status == "stable",
                CapabilityDeployment.production.is_(True),
            )
        )
        for key, version, deployment in stable_rows:
            identity = (key, version)
            if identity in stable_by_contract:
                raise ValueError(f"multiple stable deployments for {key}@{version}")
            stable_by_contract[identity] = deployment
    responses = []
    for contract in manifests:
        stable = stable_by_contract.get((contract.capability, contract.version))
        responses.append(
            CapabilityContractResponse(
                key=contract.capability,
                version=contract.version,
                description=contract.description,
                contract=contract,
                stable_deployment=(
                    {
                        "id": str(stable.id),
                        "status": stable.status,
                        "health": stable.health_status,
                        "production": stable.production,
                    }
                    if stable
                    else None
                ),
            )
        )
    return responses


@router.get("/capability-estate", response_model=list[CapabilityEstateResponse])
def capability_estate(
    registry: ManifestRegistry = Depends(get_manifest_registry),
    session: Session = Depends(get_session),
) -> list[CapabilityEstateResponse]:
    manifests = registry.capabilities()
    contracts_by_identity: dict[tuple[str, int], CapabilityContract] = {}
    identities = [(item.capability, item.version) for item in manifests]
    if identities:
        for contract, capability_key in session.execute(
            select(CapabilityContract, Capability.key)
            .join(Capability, Capability.id == CapabilityContract.capability_id)
            .where(tuple_(Capability.key, CapabilityContract.version).in_(identities))
        ):
            contracts_by_identity[capability_key, contract.version] = contract

    contract_ids = [contract.id for contract in contracts_by_identity.values()]
    deployments_by_contract: dict[UUID, CapabilityDeployment] = {}
    if contract_ids:
        deployment_candidate = aliased(CapabilityDeployment)
        selected_deployment_id = (
            select(deployment_candidate.id)
            .where(
                deployment_candidate.capability_contract_id == CapabilityContract.id
            )
            .order_by(
                deployment_candidate.production.desc(),
                deployment_candidate.created_at.desc(),
            )
            .limit(1)
            .correlate(CapabilityContract)
            .scalar_subquery()
        )
        for selected_deployment in session.scalars(
            select(CapabilityDeployment)
            .join(
                CapabilityContract,
                CapabilityContract.id == CapabilityDeployment.capability_contract_id,
            )
            .where(
                CapabilityContract.id.in_(contract_ids),
                CapabilityDeployment.id == selected_deployment_id,
            )
        ):
            deployments_by_contract[selected_deployment.capability_contract_id] = selected_deployment

    deployments = list(deployments_by_contract.values())
    deployment_ids = [item.id for item in deployments]
    artifact_set_ids = list({item.artifact_set_id for item in deployments})
    artifact_sets = (
        session.scalars(select(ArtifactSet).where(ArtifactSet.id.in_(artifact_set_ids))).all()
        if artifact_set_ids
        else []
    )
    artifact_sets_by_id = {item.id: item for item in artifact_sets}
    revision_ids = list({item.revision_id for item in artifact_sets})
    revisions = (
        session.scalars(select(ModelRevision).where(ModelRevision.id.in_(revision_ids))).all()
        if revision_ids
        else []
    )
    revisions_by_id = {item.id: item for item in revisions}
    model_ids = list({item.model_id for item in revisions})
    models = (
        session.scalars(select(Model).where(Model.id.in_(model_ids))).all() if model_ids else []
    )
    models_by_id = {item.id: item for item in models}
    profile_ids = list({item.runtime_profile_id for item in deployments})
    profiles = (
        session.scalars(select(RuntimeProfile).where(RuntimeProfile.id.in_(profile_ids))).all()
        if profile_ids
        else []
    )
    profiles_by_id = {item.id: item for item in profiles}
    envelopes = (
        session.scalars(
            select(CapabilityResourceEnvelope).where(
                CapabilityResourceEnvelope.capability_deployment_id.in_(deployment_ids)
            )
        ).all()
        if deployment_ids
        else []
    )
    envelopes_by_deployment = {item.capability_deployment_id: item for item in envelopes}
    latest_evaluations: dict[UUID, CapabilityEvaluationRun] = {}
    if deployment_ids:
        evaluation_candidate = aliased(CapabilityEvaluationRun)
        latest_evaluation_id = (
            select(evaluation_candidate.id)
            .where(
                evaluation_candidate.capability_deployment_id == CapabilityDeployment.id
            )
            .order_by(evaluation_candidate.created_at.desc())
            .limit(1)
            .correlate(CapabilityDeployment)
            .scalar_subquery()
        )
        for evaluation in session.scalars(
            select(CapabilityEvaluationRun)
            .join(
                CapabilityDeployment,
                CapabilityDeployment.id == CapabilityEvaluationRun.capability_deployment_id,
            )
            .where(
                CapabilityDeployment.id.in_(deployment_ids),
                CapabilityEvaluationRun.id == latest_evaluation_id,
            )
        ):
            latest_evaluations[evaluation.capability_deployment_id] = evaluation

    responses: list[CapabilityEstateResponse] = []
    for manifest in manifests:
        contract = contracts_by_identity.get((manifest.capability, manifest.version))
        deployment = deployments_by_contract.get(contract.id) if contract else None
        artifact_set = artifact_sets_by_id.get(deployment.artifact_set_id) if deployment else None
        revision = revisions_by_id.get(artifact_set.revision_id) if artifact_set else None
        model = models_by_id.get(revision.model_id) if revision else None
        profile = profiles_by_id.get(deployment.runtime_profile_id) if deployment else None
        envelope = envelopes_by_deployment.get(deployment.id) if deployment else None
        latest_evaluation = latest_evaluations.get(deployment.id) if deployment else None
        operational_state = (
            deployment.status
            if deployment
            else ("blocked" if manifest.estate.stability == "blocked" else "not_deployed")
        )
        responses.append(
            CapabilityEstateResponse(
                capability=manifest.capability,
                version=manifest.version,
                category=manifest.estate.category,
                purpose=manifest.estate.purpose,
                declared_stability=manifest.estate.stability,
                operational_state=operational_state,
                current_deployment_id=deployment.id if deployment else None,
                model=model.display_name if model else None,
                revision=revision.resolved_commit_sha if revision else None,
                runtime=profile.runtime_type if profile else None,
                node=str(deployment.compute_node_id) if deployment else None,
                resource_class=manifest.estate.resource_class,
                measured_required_vram_bytes=envelope.required_vram_bytes if envelope else None,
                consumers=manifest.estate.consumers,
                privacy_class=manifest.privacy.classification,
                evaluation_type=manifest.estate.evaluation_type,
                evaluation_state=latest_evaluation.status if latest_evaluation else "not_evaluated",
            )
        )
    return responses


@router.get("/models/shared-ollama", response_model=SharedOllamaEstateResponse)
def shared_ollama_estate(
    estate: OllamaEstateService = Depends(get_ollama_estate_service),
) -> SharedOllamaEstateResponse:
    """Models applications call on the shared Ollama directly, outside the capability gateway."""
    return estate.estate()


@router.get(
    "/models/installation-rationale",
    response_model=list[ModelInstallationRationaleResponse],
)
def model_installation_rationale(
    session: Session = Depends(get_session),
) -> list[ModelInstallationRationaleResponse]:
    models = session.scalars(select(Model).order_by(Model.display_name)).all()
    installed_sets_by_model: dict[UUID, list[ArtifactSet]] = defaultdict(list)
    if models:
        for artifact_set, model_id in session.execute(
            select(ArtifactSet, ModelRevision.model_id)
            .join(ModelRevision, ModelRevision.id == ArtifactSet.revision_id)
            .join(Model, Model.id == ModelRevision.model_id)
            .where(ArtifactSet.availability == "local")
        ):
            installed_sets_by_model[model_id].append(artifact_set)

    installed_sets = [
        artifact_set
        for model in models
        for artifact_set in installed_sets_by_model.get(model.id, [])
    ]
    deployments_by_artifact_set: dict[UUID, list[CapabilityDeployment]] = defaultdict(list)
    if installed_sets:
        for deployment in session.scalars(
            select(CapabilityDeployment)
            .join(ArtifactSet, ArtifactSet.id == CapabilityDeployment.artifact_set_id)
            .join(ModelRevision, ModelRevision.id == ArtifactSet.revision_id)
            .join(Model, Model.id == ModelRevision.model_id)
            .where(ArtifactSet.availability == "local")
        ):
            deployments_by_artifact_set[deployment.artifact_set_id].append(deployment)

    contract_and_capability_by_deployment: dict[
        UUID, tuple[CapabilityContract, Capability]
    ] = {}
    if installed_sets:
        for deployment, contract, capability in session.execute(
            select(CapabilityDeployment, CapabilityContract, Capability)
            .join(ArtifactSet, ArtifactSet.id == CapabilityDeployment.artifact_set_id)
            .join(ModelRevision, ModelRevision.id == ArtifactSet.revision_id)
            .join(Model, Model.id == ModelRevision.model_id)
            .join(
                CapabilityContract,
                CapabilityContract.id == CapabilityDeployment.capability_contract_id,
            )
            .join(Capability, Capability.id == CapabilityContract.capability_id)
            .where(ArtifactSet.availability == "local")
        ):
            contract_and_capability_by_deployment[deployment.id] = (contract, capability)

    eligible_deployments = (
        select(
            CapabilityDeployment.id.label("deployment_id"),
            CapabilityDeployment.capability_contract_id.label("contract_id"),
        )
        .join(ArtifactSet, ArtifactSet.id == CapabilityDeployment.artifact_set_id)
        .join(ModelRevision, ModelRevision.id == ArtifactSet.revision_id)
        .join(Model, Model.id == ModelRevision.model_id)
        .join(
            CapabilityContract,
            CapabilityContract.id == CapabilityDeployment.capability_contract_id,
        )
        .join(Capability, Capability.id == CapabilityContract.capability_id)
        .where(ArtifactSet.availability == "local")
        .subquery()
    )
    eligible_contract_ids = select(eligible_deployments.c.contract_id).distinct()
    eligible_deployment_ids = select(eligible_deployments.c.deployment_id)

    project_consumers: dict[UUID, list[str]] = defaultdict(list)
    if installed_sets:
        for contract_id, project_key in session.execute(
            select(ProjectBinding.capability_contract_id, Project.key)
            .join(Project, Project.id == ProjectBinding.project_id)
            .where(
                ProjectBinding.capability_contract_id.in_(eligible_contract_ids),
                ProjectBinding.deprecated_at.is_(None),
            )
            .distinct()
        ):
            project_consumers[contract_id].append(project_key)

    active_project_consumers: dict[UUID, list[str]] = defaultdict(list)
    if installed_sets:
        for contract_id, project_key in session.execute(
            select(ProjectBinding.capability_contract_id, Project.key)
            .join(Project, Project.id == ProjectBinding.project_id)
            .join(ServiceClient, ServiceClient.project_binding_id == ProjectBinding.id)
            .where(
                ProjectBinding.capability_contract_id.in_(eligible_contract_ids),
                ServiceClient.status == "active",
            )
            .distinct()
        ):
            active_project_consumers[contract_id].append(project_key)

    fit_evidence_ids: dict[UUID, list[UUID]] = defaultdict(list)
    if installed_sets:
        for contract_id, evidence_id in session.execute(
            select(ProjectBinding.capability_contract_id, ProjectFitEvidence.id)
            .join(ProjectBinding, ProjectBinding.id == ProjectFitEvidence.project_binding_id)
            .where(ProjectBinding.capability_contract_id.in_(eligible_contract_ids))
        ):
            fit_evidence_ids[contract_id].append(evidence_id)

    evaluation_ids: dict[UUID, list[UUID]] = defaultdict(list)
    if installed_sets:
        for deployment_id, evaluation_id in session.execute(
            select(
                CapabilityEvaluationRun.capability_deployment_id,
                CapabilityEvaluationRun.id,
            ).where(
                CapabilityEvaluationRun.capability_deployment_id.in_(eligible_deployment_ids)
            )
        ):
            evaluation_ids[deployment_id].append(evaluation_id)

    residency_by_deployment = (
        {
            item.capability_deployment_id: item
            for item in session.scalars(
                select(ResidencyAllocation).where(
                    ResidencyAllocation.capability_deployment_id.in_(eligible_deployment_ids)
                )
            )
        }
        if installed_sets
        else {}
    )

    responses: list[ModelInstallationRationaleResponse] = []
    for model in models:
        model_installed_sets = installed_sets_by_model.get(model.id, [])
        dependencies: list[InstallationDependencyResponse] = []
        for artifact_set in model_installed_sets:
            for deployment in deployments_by_artifact_set.get(artifact_set.id, []):
                relation = contract_and_capability_by_deployment.get(deployment.id)
                if not relation:
                    continue
                contract, capability = relation
                residency = residency_by_deployment.get(deployment.id)
                dependencies.append(
                    InstallationDependencyResponse(
                        capability=capability.key,
                        version=contract.version,
                        deployment_id=deployment.id,
                        channel=deployment.channel,
                        production=deployment.production,
                        project_consumers=project_consumers.get(contract.id, []),
                        active_project_consumers=active_project_consumers.get(contract.id, []),
                        project_fit_evidence_ids=fit_evidence_ids.get(contract.id, []),
                        evaluation_run_ids=evaluation_ids.get(deployment.id, []),
                        last_used_at=residency.last_used_at if residency else None,
                    )
                )
        blockers = []
        if dependencies:
            blockers.append("capability_deployment_dependency")
        if any(item.production for item in dependencies):
            blockers.append("production_dependency")
        responses.append(
            ModelInstallationRationaleResponse(
                model_id=model.id,
                display_name=model.display_name,
                upstream_source=model.upstream_source,
                installed=bool(model_installed_sets),
                installed_bytes=sum(item.total_size_bytes for item in model_installed_sets),
                dependencies=dependencies,
                can_delete=bool(model_installed_sets) and not blockers,
                deletion_blockers=blockers,
            )
        )
    return responses


@router.get("/projects", response_model=list[ProjectResponse])
def list_projects(
    registry: ManifestRegistry = Depends(get_manifest_registry),
    session: Session = Depends(get_session),
) -> list[ProjectResponse]:
    declared = [
        ProjectResponse(
            **project.project.model_dump(),
            notes=project.notes,
            bindings=[
                ProjectBindingResponse(
                    capability=capability,
                    contract_version=binding.contract_version,
                    binding=binding,
                )
                for capability, binding in project.bindings.items()
            ],
        )
        for project in registry.projects()
    ]
    responses = {project.id: project for project in declared}
    projects = session.scalars(
        select(Project).options(selectinload(Project.bindings)).order_by(Project.key)
    ).all()
    contract_ids = {
        binding.capability_contract_id
        for project in projects
        for binding in project.bindings
        if binding.deprecated_at is None
    }
    contracts = (
        {
            item.id: item
            for item in session.scalars(
                select(CapabilityContract).where(CapabilityContract.id.in_(contract_ids))
            )
        }
        if contract_ids
        else {}
    )
    capability_ids = {item.capability_id for item in contracts.values()}
    capabilities = (
        {
            item.id: item
            for item in session.scalars(
                select(Capability).where(Capability.id.in_(capability_ids))
            )
        }
        if capability_ids
        else {}
    )
    for item in projects:
        bindings = []
        for binding in item.bindings:
            if binding.deprecated_at:
                continue
            contract = contracts.get(binding.capability_contract_id)
            capability = capabilities.get(contract.capability_id) if contract else None
            if not contract or not capability:
                continue
            bindings.append(ProjectBindingResponse(
                capability=capability.key, contract_version=contract.version,
                binding=ProjectBindingManifest.model_validate({
                    "contract_version": contract.version, "channel": binding.channel,
                    "priority": binding.priority, "optional": binding.optional,
                    "fallback": binding.fallback_policy, "migration_support": binding.migration_support,
                    "slo": binding.slo, "benchmark_suites": binding.benchmark_requirements,
                }),
            ))
        responses[item.key] = ProjectResponse(
            id=item.key, name=item.name, description=item.description, bindings=bindings,
            notes=responses[item.key].notes if item.key in responses else [],
        )
    return sorted(responses.values(), key=lambda item: item.id)
