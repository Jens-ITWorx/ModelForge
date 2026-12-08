from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from modelforge_api.domain.contracts import CapabilityStability
from modelforge_api.persistence.models import (
    Capability,
    CapabilityContract,
    Project,
    ProjectBinding,
)
from modelforge_api.services.audit import AuditWriter
from modelforge_api.services.manifest_registry import ManifestRegistry


@dataclass(frozen=True)
class UnavailableProjectBinding:
    project_key: str
    capability: str
    contract_version: int
    declared_stability: CapabilityStability


@dataclass(frozen=True)
class ProjectRegistrySyncResult:
    projects_created: int
    bindings_created: int
    unavailable_contracts: tuple[str, ...]
    unavailable_bindings: tuple[UnavailableProjectBinding, ...]


def sync_project_registry(
    session: Session, manifests: ManifestRegistry
) -> ProjectRegistrySyncResult:
    """Materialize generic manifest projects against contracts that exist in the DB.

    A capability contract is lifecycle-owned and may not exist yet on a fresh control plane.
    Missing contracts are reported, never fabricated. Contracts declared planned or blocked also
    remain unbound and are reported with their declared stability. Existing bindings are
    operator-owned and are not overwritten or removed by startup reconciliation.
    """
    audit = AuditWriter(session, "system", "project-manifest-sync")
    projects_created = 0
    bindings_created = 0
    unavailable: list[str] = []
    unavailable_bindings: list[UnavailableProjectBinding] = []
    capability_stability = {
        (item.capability, item.version): item.estate.stability
        for item in manifests.capabilities()
    }
    for item in manifests.projects():
        project = session.scalar(select(Project).where(Project.key == item.project.id))
        if project is None:
            project = Project(
                key=item.project.id,
                name=item.project.name,
                description=item.project.description,
                active=True,
            )
            session.add(project)
            session.flush()
            audit.write(
                "PROJECT_MATERIALIZED",
                "project",
                str(project.id),
                {"project_key": project.key, "source": "versioned_manifest"},
            )
            projects_created += 1
        for capability_key, binding in item.bindings.items():
            contract = session.scalar(
                select(CapabilityContract)
                .join(Capability, Capability.id == CapabilityContract.capability_id)
                .where(
                    Capability.key == capability_key,
                    CapabilityContract.version == binding.contract_version,
                )
            )
            identity = f"{item.project.id}:{capability_key}@{binding.contract_version}"
            if contract is None:
                unavailable.append(identity)
                continue
            stability = capability_stability[(capability_key, binding.contract_version)]
            if stability in {"planned", "blocked"}:
                unavailable_bindings.append(
                    UnavailableProjectBinding(
                        project_key=item.project.id,
                        capability=capability_key,
                        contract_version=binding.contract_version,
                        declared_stability=stability,
                    )
                )
                continue
            existing = session.scalar(
                select(ProjectBinding).where(
                    ProjectBinding.project_id == project.id,
                    ProjectBinding.capability_contract_id == contract.id,
                    ProjectBinding.channel == binding.channel.value,
                )
            )
            if existing is not None:
                continue
            project_binding = ProjectBinding(
                project_id=project.id,
                capability_contract_id=contract.id,
                channel=binding.channel.value,
                priority=binding.priority.value,
                optional=binding.optional,
                fallback_policy=binding.fallback.model_dump(mode="json"),
                migration_support=binding.migration_support,
                slo=binding.slo.model_dump(mode="json"),
                benchmark_requirements=binding.benchmark_suites,
            )
            session.add(project_binding)
            session.flush()
            audit.write(
                "PROJECT_BINDING_MATERIALIZED",
                "project_binding",
                str(project_binding.id),
                {
                    "project_key": project.key,
                    "capability": f"{capability_key}@{binding.contract_version}",
                    "channel": binding.channel.value,
                },
            )
            bindings_created += 1
    session.commit()
    return ProjectRegistrySyncResult(
        projects_created=projects_created,
        bindings_created=bindings_created,
        unavailable_contracts=tuple(sorted(unavailable)),
        unavailable_bindings=tuple(
            sorted(
                unavailable_bindings,
                key=lambda entry: (
                    entry.project_key,
                    entry.capability,
                    entry.contract_version,
                ),
            )
        ),
    )
