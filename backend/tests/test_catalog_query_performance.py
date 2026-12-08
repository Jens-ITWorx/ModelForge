from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from modelforge_api.api.routes.catalog import capability_estate, model_installation_rationale
from modelforge_api.domain.schemas import (
    CapabilityEstateResponse,
    InstallationDependencyResponse,
    ModelInstallationRationaleResponse,
)
from modelforge_api.persistence.models import (
    ArtifactSet,
    Base,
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
from modelforge_api.services.manifest_registry import ManifestRegistry


def _catalog_session() -> tuple[Engine, Session, dict[str, UUID]]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = Session(engine)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    ids: dict[str, UUID] = {}

    models: dict[str, Model] = {}
    revisions: dict[str, ModelRevision] = {}
    artifact_sets: dict[str, ArtifactSet] = {}
    for key, display_name in (("model-z", "Zulu model"), ("model-a", "Alpha model"), ("model-b", "Beta model")):
        model = Model(
            key=key,
            display_name=display_name,
            upstream_provider="huggingface",
            upstream_source=f"itworx/{key}",
        )
        session.add(model)
        session.flush()
        revision = ModelRevision(
            model_id=model.id,
            upstream_revision="main",
            resolved_commit_sha=("a" if key == "model-a" else "b" if key == "model-b" else "c") * 40,
        )
        session.add(revision)
        session.flush()
        models[key] = model
        revisions[key] = revision
        ids[key] = model.id

        if key != "model-z":
            artifact_set = ArtifactSet(
                revision_id=revision.id,
                snapshot_id=uuid4(),
                variant_key="full",
                label=f"{display_name} full set",
                selection_reason="installed local test fixture",
                selected_paths=["weights.safetensors"],
                total_size_bytes=1000 if key == "model-a" else 2000,
                file_count=1,
                availability="local",
                status="complete",
                completeness="complete",
                security_status="verified",
                license_status="approved",
                immutable_at=now,
            )
            session.add(artifact_set)
            session.flush()
            artifact_sets[key] = artifact_set

    capability_manifests = {
        item.capability: item for item in ManifestRegistry().capabilities()
    }
    contracts: dict[str, CapabilityContract] = {}
    for capability_key in ("rag.embedding", "vision.embedding", "speech.transcription"):
        manifest = capability_manifests[capability_key]
        capability = Capability(key=capability_key, description=manifest.description)
        session.add(capability)
        session.flush()
        contract = CapabilityContract(
            capability_id=capability.id,
            version=manifest.version,
            input_schema=manifest.input_schema,
            output_schema=manifest.output_schema,
            contract=manifest.model_dump(mode="json"),
            upgrade_class=manifest.upgrade_class.value,
        )
        session.add(contract)
        session.flush()
        contracts[capability_key] = contract
        ids[f"contract:{capability_key}"] = contract.id

    profiles: list[RuntimeProfile] = []
    for profile_ix, key in enumerate(("model-a", "model-b")):
        profile = RuntimeProfile(
            name=f"profile-{key}",
            runtime_type="vllm",
            runtime_version="1.0",
            artifact_sha256=("d" if profile_ix == 0 else "e") * 64,
            fingerprint=("f" if profile_ix == 0 else "1") * 64,
        )
        session.add(profile)
        session.flush()
        profiles.append(profile)

    deployments: dict[str, CapabilityDeployment] = {}
    deployment_specs = (
        ("alpha-rag-prod", "model-a", "rag.embedding", profiles[0], True, "stable", "ready", 1),
        ("alpha-rag-lab", "model-a", "rag.embedding", profiles[0], False, "lab", "lab_ready", 2),
        ("alpha-vision", "model-a", "vision.embedding", profiles[0], False, "lab", "lab_ready", 3),
        ("beta-rag", "model-b", "rag.embedding", profiles[1], False, "lab", "lab_ready", 4),
        ("beta-speech", "model-b", "speech.transcription", profiles[1], False, "lab", "lab_ready", 5),
    )
    for name, model_key, capability_key, profile, production, channel, status, seconds in deployment_specs:
        deployment = CapabilityDeployment(
            capability_contract_id=contracts[capability_key].id,
            deployment_candidate_id=uuid4(),
            artifact_set_id=artifact_sets[model_key].id,
            runtime_profile_id=profile.id,
            compute_node_id=uuid4(),
            accelerator_id=uuid4(),
            channel=channel,
            status=status,
            production=production,
            health_status="ready_on_demand",
            config_fingerprint=(f"{seconds:02x}" * 32),
            provenance={"fixture": name},
            created_at=now.replace(second=seconds),
        )
        session.add(deployment)
        session.flush()
        deployments[name] = deployment
        ids[f"deployment:{name}"] = deployment.id
        ids[f"node:{name}"] = deployment.compute_node_id

    first_rag = deployments["alpha-rag-prod"]
    vision = deployments["alpha-vision"]
    speech = deployments["beta-speech"]
    for deployment in deployments.values():
        session.add(
            CapabilityResourceEnvelope(
                capability_deployment_id=deployment.id,
                runtime_probe_id=uuid4(),
                accelerator_kind="gpu",
                accelerator_uuid=f"gpu-{deployment.id}",
                environment_fingerprint="a" * 64,
                concurrency=1,
                batch_size=1,
                max_sequence_length=512,
                baseline_vram_bytes=100,
                resident_vram_bytes=200,
                peak_vram_bytes=300,
                required_vram_bytes=400,
                cold_load_time_ms=10.0,
                inference_latency_ms=20.0,
                evidence={"fixture": True},
                immutable_at=now,
            )
        )
    for ix, (deployment, status) in enumerate(
        ((first_rag, "passed"), (first_rag, "failed"), (vision, "passed"), (speech, "passed"))
    ):
        evaluation = CapabilityEvaluationRun(
            suite_id=uuid4(),
            capability_deployment_id=deployment.id,
            status=status,
            metric_values={},
            case_results=[],
            resource_metrics={},
            environment_fingerprint="b" * 64,
            evidence_digest=f"{ix:064x}",
            evidence={"fixture": True},
            started_at=now.replace(second=ix),
            completed_at=now.replace(second=ix),
            # Equal times exercise the old ORDER BY created_at DESC LIMIT 1 behavior.
            created_at=now if deployment is first_rag else now.replace(second=ix),
        )
        session.add(evaluation)
        session.flush()
        ids[f"evaluation:{ix}"] = evaluation.id

    projects = [
        Project(key="alpha-project", name="Alpha", description="active consumer"),
        Project(key="beta-project", name="Beta", description="deprecated consumer"),
        Project(key="gamma-project", name="Gamma", description="second active consumer"),
    ]
    session.add_all(projects)
    session.flush()
    project_by_key = {item.key: item for item in projects}
    bindings = [
        ProjectBinding(
            project_id=project_by_key["alpha-project"].id,
            capability_contract_id=contracts["rag.embedding"].id,
            channel="stable",
            priority="interactive",
        ),
        ProjectBinding(
            project_id=project_by_key["beta-project"].id,
            capability_contract_id=contracts["rag.embedding"].id,
            channel="lab",
            priority="background",
            deprecated_at=now,
        ),
        ProjectBinding(
            project_id=project_by_key["gamma-project"].id,
            capability_contract_id=contracts["vision.embedding"].id,
            channel="lab",
            priority="interactive",
        ),
    ]
    session.add_all(bindings)
    session.flush()
    session.add_all(
        [
            ServiceClient(
                name="alpha-client",
                status="active",
                allowed_capabilities=["rag.embedding"],
                project_binding_id=bindings[0].id,
            ),
            ServiceClient(
                name="deprecated-client",
                status="active",
                allowed_capabilities=["rag.embedding"],
                project_binding_id=bindings[1].id,
            ),
            ServiceClient(
                name="inactive-client",
                status="disabled",
                allowed_capabilities=["vision.embedding"],
                project_binding_id=bindings[2].id,
            ),
        ]
    )
    fit_evidence = [
        ProjectFitEvidence(
                project_binding_id=bindings[0].id,
                capability_deployment_id=first_rag.id,
                environment="shadow",
                recommendation="keep_lab",
                evidence_class="project_fit",
                engineering_integration="partial",
                production_validation="not_validated",
                production_action="no_change",
                case_count=1,
                metric_values={},
                critical_errors=0,
                blockers=[],
                evidence_digest="c" * 64,
                evidence={"fixture": True},
        ),
        ProjectFitEvidence(
                project_binding_id=bindings[2].id,
                capability_deployment_id=vision.id,
                environment="lab",
                recommendation="keep_lab",
                evidence_class="project_fit",
                engineering_integration="partial",
                production_validation="not_validated",
                production_action="no_change",
                case_count=1,
                metric_values={},
                critical_errors=0,
                blockers=[],
                evidence_digest="d" * 64,
                evidence={"fixture": True},
        ),
    ]
    session.add_all(fit_evidence)
    session.flush()
    ids["fit:rag"] = fit_evidence[0].id
    ids["fit:vision"] = fit_evidence[1].id
    session.add(
        ResidencyAllocation(
            capability_deployment_id=first_rag.id,
            compute_node_id=first_rag.compute_node_id,
            accelerator_id=first_rag.accelerator_id,
            state="cold",
            last_used_at=now,
        )
    )
    session.commit()
    session.close()
    return engine, Session(engine), ids


def _count_selects[T](engine: Engine, call: Callable[[], T]) -> tuple[T, int]:
    statements: list[str] = []

    def count(
        _conn: Any,
        _cursor: Any,
        statement: str,
        _params: Any,
        _context: Any,
        _many: bool,
    ) -> None:
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        response = call()
    finally:
        event.remove(engine, "before_cursor_execute", count)
    return response, len(statements)


def test_capability_estate_uses_batched_reads_for_deployed_capabilities() -> None:
    engine, session, ids = _catalog_session()
    try:
        latest_rag_evaluation = session.scalar(
            select(CapabilityEvaluationRun)
            .where(
                CapabilityEvaluationRun.capability_deployment_id
                == ids["deployment:alpha-rag-prod"]
            )
            .order_by(CapabilityEvaluationRun.created_at.desc())
            .limit(1)
        )
        assert latest_rag_evaluation is not None
        result, reads = _count_selects(
            engine,
            lambda: capability_estate(ManifestRegistry(), session),
        )

        assert reads == 8
        deployment_facts = {
            "rag.embedding": (
                "alpha-rag-prod",
                "Alpha model",
                "a" * 40,
                "ready",
                latest_rag_evaluation.status,
            ),
            "vision.embedding": (
                "alpha-vision",
                "Alpha model",
                "a" * 40,
                "lab_ready",
                "passed",
            ),
            "speech.transcription": (
                "beta-speech",
                "Beta model",
                "b" * 40,
                "lab_ready",
                "passed",
            ),
        }
        expected = []
        for manifest in ManifestRegistry().capabilities():
            facts = deployment_facts.get(manifest.capability)
            deployment_name, model_name, revision, state, evaluation_state = facts or (
                None,
                None,
                None,
                "blocked" if manifest.estate.stability == "blocked" else "not_deployed",
                "not_evaluated",
            )
            expected.append(
                CapabilityEstateResponse(
                    capability=manifest.capability,
                    version=manifest.version,
                    category=manifest.estate.category,
                    purpose=manifest.estate.purpose,
                    declared_stability=manifest.estate.stability,
                    operational_state=state,
                    current_deployment_id=(
                        ids[f"deployment:{deployment_name}"] if deployment_name else None
                    ),
                    model=model_name,
                    revision=revision,
                    runtime="vllm" if deployment_name else None,
                    node=str(ids[f"node:{deployment_name}"]) if deployment_name else None,
                    resource_class=manifest.estate.resource_class,
                    measured_required_vram_bytes=400 if deployment_name else None,
                    consumers=manifest.estate.consumers,
                    privacy_class=manifest.privacy.classification,
                    evaluation_type=manifest.estate.evaluation_type,
                    evaluation_state=evaluation_state,
                ).model_dump(mode="json")
            )
        assert [item.model_dump(mode="json") for item in result] == expected
    finally:
        session.close()
        engine.dispose()


def test_installation_rationale_uses_batched_reads_across_models_and_dependencies() -> None:
    engine, session, ids = _catalog_session()
    try:
        result, reads = _count_selects(engine, lambda: model_installation_rationale(session))

        assert reads == 9
        expected_alpha_dependencies = [
            InstallationDependencyResponse(
                capability="rag.embedding",
                version=1,
                deployment_id=ids["deployment:alpha-rag-prod"],
                channel="stable",
                production=True,
                project_consumers=["alpha-project"],
                active_project_consumers=["alpha-project", "beta-project"],
                project_fit_evidence_ids=[ids["fit:rag"]],
                evaluation_run_ids=[ids["evaluation:0"], ids["evaluation:1"]],
                last_used_at=datetime.fromisoformat("2026-01-01T00:00:00"),
            ),
            InstallationDependencyResponse(
                capability="rag.embedding",
                version=1,
                deployment_id=ids["deployment:alpha-rag-lab"],
                channel="lab",
                production=False,
                project_consumers=["alpha-project"],
                active_project_consumers=["alpha-project", "beta-project"],
                project_fit_evidence_ids=[ids["fit:rag"]],
                evaluation_run_ids=[],
                last_used_at=None,
            ),
            InstallationDependencyResponse(
                capability="vision.embedding",
                version=1,
                deployment_id=ids["deployment:alpha-vision"],
                channel="lab",
                production=False,
                project_consumers=["gamma-project"],
                active_project_consumers=[],
                project_fit_evidence_ids=[ids["fit:vision"]],
                evaluation_run_ids=[ids["evaluation:2"]],
                last_used_at=None,
            ),
        ]
        expected_beta_dependencies = [
            InstallationDependencyResponse(
                capability="rag.embedding",
                version=1,
                deployment_id=ids["deployment:beta-rag"],
                channel="lab",
                production=False,
                project_consumers=["alpha-project"],
                active_project_consumers=["alpha-project", "beta-project"],
                project_fit_evidence_ids=[ids["fit:rag"]],
                evaluation_run_ids=[],
                last_used_at=None,
            ),
            InstallationDependencyResponse(
                capability="speech.transcription",
                version=1,
                deployment_id=ids["deployment:beta-speech"],
                channel="lab",
                production=False,
                project_consumers=[],
                active_project_consumers=[],
                project_fit_evidence_ids=[],
                evaluation_run_ids=[ids["evaluation:3"]],
                last_used_at=None,
            ),
        ]
        expected = [
            ModelInstallationRationaleResponse(
                model_id=ids["model-a"],
                display_name="Alpha model",
                upstream_source="itworx/model-a",
                installed=True,
                installed_bytes=1000,
                dependencies=expected_alpha_dependencies,
                can_delete=False,
                deletion_blockers=[
                    "capability_deployment_dependency",
                    "production_dependency",
                ],
            ),
            ModelInstallationRationaleResponse(
                model_id=ids["model-b"],
                display_name="Beta model",
                upstream_source="itworx/model-b",
                installed=True,
                installed_bytes=2000,
                dependencies=expected_beta_dependencies,
                can_delete=False,
                deletion_blockers=["capability_deployment_dependency"],
            ),
            ModelInstallationRationaleResponse(
                model_id=ids["model-z"],
                display_name="Zulu model",
                upstream_source="itworx/model-z",
                installed=False,
                installed_bytes=0,
                dependencies=[],
                can_delete=False,
                deletion_blockers=[],
            ),
        ]
        assert [item.model_dump(mode="json") for item in result] == [
            item.model_dump(mode="json") for item in expected
        ]
    finally:
        session.close()
        engine.dispose()
