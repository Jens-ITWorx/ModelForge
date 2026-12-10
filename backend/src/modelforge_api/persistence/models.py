from __future__ import annotations

import json
import re
import sys
import uuid
from datetime import datetime
from functools import lru_cache
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    and_,
    event,
    func,
    insert,
    inspect,
    select,
    update,
)
from sqlalchemy import (
    text as sa_text,
)
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
)
from sqlalchemy.sql import visitors
from sqlalchemy.sql.dml import Delete, Insert, Update
from sqlalchemy.sql.elements import TextClause

from modelforge_api.domain.audit import (
    AUDIT_CHAIN_SINGLETON_ID,
    AUDIT_CURRENT_HASH_FORMAT,
    AUDIT_EMPTY_LEGACY_PREFIX_SEAL,
    canonical_audit_payload_text_and_hash,
)
from modelforge_api.persistence.audit_postgres import POSTGRES_APPEND_AUDIT_SQL


class Base(DeclarativeBase):
    pass


class SecretSlotState(Base):
    __tablename__ = "platform_secret_state"
    __table_args__ = (CheckConstraint("singleton_id = 1", name="ck_secret_state_singleton"), CheckConstraint("revision >= 0", name="ck_secret_state_revision"))
    singleton_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    initialized: Mapped[bool] = mapped_column(Boolean, nullable=False)


@event.listens_for(SecretSlotState.__table__, "after_create")
def _seed_secret_slot_state(_table: Any, connection: Connection, **_kwargs: Any) -> None:
    connection.execute(insert(SecretSlotState).values(singleton_id=1, revision=0, initialized=False))


class SecretSlotVersion(Base):
    __tablename__ = "platform_secret_versions"
    __table_args__ = (CheckConstraint("version > 0", name="ck_secret_version_positive"),)
    version: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    key_id: Mapped[str] = mapped_column(String(64), nullable=False)
    secret_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    secret_nonce: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SecretSlotTest(Base):
    __tablename__ = "platform_secret_tests"
    version: Mapped[int] = mapped_column(ForeignKey("platform_secret_versions.version", ondelete="RESTRICT"), primary_key=True)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    tested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)


class SecretSlotActivation(Base):
    __tablename__ = "platform_secret_activations"
    __table_args__ = (CheckConstraint("singleton_id = 1", name="ck_secret_activation_singleton"),)
    singleton_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[int] = mapped_column(ForeignKey("platform_secret_versions.version", ondelete="RESTRICT"), nullable=False)
    activated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ManagedOperatorState(Base):
    __tablename__ = "managed_operator_state"
    __table_args__ = (
        CheckConstraint("singleton_id = 1", name="ck_managed_operator_singleton"),
        CheckConstraint("revision >= 0", name="ck_managed_operator_revision"),
    )
    singleton_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


@event.listens_for(ManagedOperatorState.__table__, "after_create")
def _seed_managed_operator_state(_table: Any, connection: Connection, **_kwargs: Any) -> None:
    connection.execute(insert(ManagedOperatorState).values(singleton_id=1, revision=0))


class ManagedOperatorIdentity(Base):
    __tablename__ = "managed_operator_identities"
    __table_args__ = (
        CheckConstraint("role IN ('viewer','operator','admin')", name="ck_managed_operator_role"),
        CheckConstraint("version >= 1", name="ck_managed_operator_version"),
    )
    slug: Mapped[str] = mapped_column(String(63), primary_key=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ManagedOperatorCredential(Base):
    __tablename__ = "managed_operator_credentials"
    __table_args__ = (
        Index("uq_managed_operator_current", "identity_slug", unique=True,
              postgresql_where=sa_text("revoked_at IS NULL AND superseded_at IS NULL"),
              sqlite_where=sa_text("revoked_at IS NULL AND superseded_at IS NULL")),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    identity_slug: Mapped[str] = mapped_column(
        ForeignKey("managed_operator_identities.slug", ondelete="RESTRICT"), index=True,
    )
    token_sha256: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ManagedOperatorCredentialActivation(Base):
    """Rebuildable admission evidence, deliberately cleared by supported recovery."""
    __tablename__ = "managed_operator_credential_activations"
    credential_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("managed_operator_credentials.id", ondelete="RESTRICT"), primary_key=True,
    )
    activated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ConfigurationState(Base):
    __tablename__ = "configuration_state"
    __table_args__ = (CheckConstraint("id = 1"), CheckConstraint("revision >= 0"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    overrides: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class ConfigurationRevision(Base):
    __tablename__ = "configuration_revisions"

    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    previous_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actor: Mapped[str] = mapped_column(String(255), nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(255), nullable=False)
    overrides: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    preview_digest: Mapped[str] = mapped_column(String(64), nullable=False)


_PROTECTED_AUDIT_TABLES = frozenset({"audit_events", "audit_chain_heads"})


def _base_dml_table_names(table: Any) -> frozenset[str]:
    """Resolve aliases/annotations/from containers to stable underlying SQL table names."""

    names: set[str] = set()
    seen: set[int] = set()

    def visit(candidate: Any) -> None:
        identity = id(candidate)
        if identity in seen:
            return
        seen.add(identity)
        children: list[Any] = []
        for attribute in ("original", "element", "left", "right"):
            child = getattr(candidate, attribute, None)
            if child is not None and child is not candidate:
                children.append(child)
        if children:
            for child in children:
                visit(child)
            return
        name = getattr(candidate, "name", None)
        if isinstance(name, str):
            names.add(name.strip('"`[]').lower())

    visit(table)
    return frozenset(names)


def _sql_tokens(sql: str) -> list[tuple[str, str]]:
    """Tokenize executable SQL while discarding comments and string/dollar literals."""

    tokens: list[tuple[str, str]] = []
    index = 0
    length = len(sql)
    while index < length:
        character = sql[index]
        if character.isspace():
            index += 1
            continue
        if sql.startswith("--", index):
            newline = sql.find("\n", index + 2)
            index = length if newline < 0 else newline + 1
            continue
        if sql.startswith("/*", index):
            depth = 1
            index += 2
            while index < length and depth:
                if sql.startswith("/*", index):
                    depth += 1
                    index += 2
                elif sql.startswith("*/", index):
                    depth -= 1
                    index += 2
                else:
                    index += 1
            continue
        unicode_escape_identifier = False
        if (
            character in {"u", "U"}
            and index + 2 < length
            and sql[index + 1] == "&"
            and sql[index + 2] in {"'", '"'}
        ):
            index += 2
            character = sql[index]
            unicode_escape_identifier = character == '"'
        if character == "'":
            index += 1
            while index < length:
                if sql[index] == "'":
                    if index + 1 < length and sql[index + 1] == "'":
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if character == "$":
            delimiter_match = re.match(r"\$[A-Za-z_][A-Za-z0-9_]*\$|\$\$", sql[index:])
            if delimiter_match is not None:
                delimiter = delimiter_match.group(0)
                end = sql.find(delimiter, index + len(delimiter))
                index = length if end < 0 else end + len(delimiter)
                continue
        if character in {'"', "`", "["}:
            closing = "]" if character == "[" else character
            doubled = closing + closing
            index += 1
            value: list[str] = []
            while index < length:
                if sql.startswith(doubled, index):
                    value.append(closing)
                    index += 2
                    continue
                if sql[index] == closing:
                    index += 1
                    break
                value.append(sql[index])
                index += 1
            identifier = "".join(value)
            if unicode_escape_identifier:
                custom_escape = re.match(
                    r"\s+UESCAPE\s+'(.)'", sql[index:], flags=re.IGNORECASE
                )
                escape = custom_escape.group(1) if custom_escape is not None else "\\"
                identifier = _decode_postgres_unicode_identifier(identifier, escape)
            tokens.append(("identifier", identifier.lower()))
            continue
        if character.isalpha() or character == "_":
            end = index + 1
            while end < length and (sql[end].isalnum() or sql[end] in {"_", "$"}):
                end += 1
            tokens.append(("word", sql[index:end].lower()))
            index = end
            continue
        if character == ".":
            tokens.append(("dot", character))
        elif character == "(":
            tokens.append(("lparen", character))
        elif character == ",":
            tokens.append(("comma", character))
        index += 1
    return tokens


def _decode_postgres_unicode_identifier(value: str, escape: str) -> str:
    """Decode PostgreSQL U& identifier escapes sufficiently to classify protected names."""

    decoded: list[str] = []
    index = 0
    while index < len(value):
        if value[index] != escape:
            decoded.append(value[index])
            index += 1
            continue
        if index + 1 < len(value) and value[index + 1] == escape:
            decoded.append(escape)
            index += 2
            continue
        width = 4
        start = index + 1
        if start < len(value) and value[start] == "+":
            width = 6
            start += 1
        candidate = value[start : start + width]
        if len(candidate) != width or re.fullmatch(r"[0-9A-Fa-f]+", candidate) is None:
            # Malformed U& SQL is rejected by PostgreSQL. Preserve the escape so classification
            # cannot accidentally turn some other spelling into a protected identifier.
            decoded.append(escape)
            index += 1
            continue
        decoded.append(chr(int(candidate, 16)))
        index = start + width
    return "".join(decoded)


def _qualified_target(tokens: list[tuple[str, str]], index: int) -> str | None:
    if index < len(tokens) and tokens[index] == ("word", "only"):
        index += 1
    if (
        index + 1 < len(tokens)
        and tokens[index] == ("word", "if")
        and tokens[index + 1] == ("word", "exists")
    ):
        index += 2
    if index >= len(tokens) or tokens[index][0] not in {"word", "identifier"}:
        return None
    target = tokens[index][1]
    index += 1
    while (
        index + 1 < len(tokens)
        and tokens[index][0] == "dot"
        and tokens[index + 1][0] in {"word", "identifier"}
    ):
        target = tokens[index + 1][1]
        index += 2
    return target


# Classification is a pure function of the SQL text. Driver SQL repeats (parameters travel
# separately), so a bounded cache keeps the per-query audit guard off the hot path without
# changing what it decides. Exceptions are never cached.
@lru_cache(maxsize=4096)
def _textual_audit_dml_targets(sql: str) -> frozenset[str]:
    tokens = _sql_tokens(sql)
    words = [value for kind, value in tokens if kind == "word"]
    if words and words[0] in {"call", "do"}:
        # Procedural SQL can hide dynamic DML in a dollar/string literal. Ordinary application
        # sessions have no legitimate reason to run an opaque stored-program mutation.
        return _PROTECTED_AUDIT_TABLES
    if words and words[0] in {"alter", "create", "drop"} and any(
        word in {"function", "procedure", "rule", "trigger"} for word in words[1:5]
    ):
        return _PROTECTED_AUDIT_TABLES
    if words and words[0] == "select":
        safe_functions = {
            "acldefault",
            "aclexplode",
            "array_to_string",
            "cast",
            "coalesce",
            "count",
            "current_database",
            "distinct",
            "exists",
            "has_database_privilege",
            "has_function_privilege",
            "has_schema_privilege",
            "has_table_privilege",
            "max",
            "min",
            "pg_get_function_identity_arguments",
            "pg_get_userbyid",
            "pg_advisory_xact_lock",
            "pg_has_role",
            "sum",
            "to_regprocedure",
        }
        grouping_keywords = {
            "as",
            "case",
            "else",
            "filter",
            "in",
            "not",
            "on",
            "or",
            "over",
            "then",
            "values",
            "when",
        }
        for index, token in enumerate(tokens[:-1]):
            if token[0] not in {"word", "identifier"} or tokens[index + 1][0] != "lparen":
                continue
            function_name = token[1]
            if (
                function_name not in safe_functions
                and function_name not in grouping_keywords
                and function_name != "append_event_v2"
            ):
                # An unknown top-level raw function can conceal audit mutation. SQLAlchemy
                # expression queries are not TextClause/driver SQL and are classified structurally.
                return _PROTECTED_AUDIT_TABLES
    targets: set[str] = set()
    for index, token in enumerate(tokens):
        target_index: int | None = None
        if token == ("word", "update"):
            target_index = index + 1
        elif token == ("word", "delete"):
            if index + 1 < len(tokens) and tokens[index + 1] == ("word", "from"):
                target_index = index + 2
        elif token == ("word", "insert"):
            candidate = index + 1
            if candidate < len(tokens) and tokens[candidate] == ("word", "or"):
                candidate += 2
            if candidate < len(tokens) and tokens[candidate] == ("word", "into"):
                target_index = candidate + 1
        elif token in {
            ("word", "merge"),
            ("word", "replace"),
        }:
            if index + 1 < len(tokens) and tokens[index + 1] == ("word", "into"):
                target_index = index + 2
        elif token == ("word", "truncate"):
            target_index = index + 1
            if target_index < len(tokens) and tokens[target_index] == ("word", "table"):
                target_index += 1
        elif token in {("word", "alter"), ("word", "drop")}:
            if index + 1 < len(tokens) and tokens[index + 1] == ("word", "table"):
                target_index = index + 2
        elif token == ("word", "create"):
            candidate = index + 1
            if candidate + 1 < len(tokens) and tokens[candidate] == ("word", "or"):
                candidate += 2
            if candidate < len(tokens) and tokens[candidate] == ("word", "table"):
                target_index = candidate + 1
        elif token == ("word", "copy"):
            target_index = index + 1
        if target_index is not None:
            target = _qualified_target(tokens, target_index)
            if target in _PROTECTED_AUDIT_TABLES:
                targets.add(target)
            if token in {("word", "truncate"), ("word", "drop")}:
                targets.update(
                    value
                    for _kind, value in tokens[target_index:]
                    if value in _PROTECTED_AUDIT_TABLES
                )
    if words and words[0] in {"alter", "create", "drop", "truncate", "delete"}:
        # Multi-target DDL/DELETE and RENAME forms may place the protected name after the first
        # syntactic target. Seeing it anywhere in those statement classes is fail-closed.
        targets.update(value for _kind, value in tokens if value in _PROTECTED_AUDIT_TABLES)
    return frozenset(targets)


@lru_cache(maxsize=4096)
def _leading_sql_token(sql: str) -> tuple[str, str] | None:
    tokens = _sql_tokens(sql)
    return tokens[0] if tokens else None


def _protected_audit_dml_targets(statement: Any) -> frozenset[str]:
    targets: set[str] = set()
    for element in visitors.iterate(statement):
        if isinstance(element, Insert | Update | Delete):
            targets.update(
                _base_dml_table_names(getattr(element, "table", None))
                & _PROTECTED_AUDIT_TABLES
            )
    if isinstance(statement, TextClause):
        targets.update(_textual_audit_dml_targets(statement.text))
    return frozenset(targets)


class IdMixin:
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Model(Base, IdMixin, TimestampMixin):
    __tablename__ = "models"
    __table_args__ = (UniqueConstraint("upstream_source", name="uq_models_upstream_source"),)

    key: Mapped[str] = mapped_column(String(128), unique=True)
    display_name: Mapped[str] = mapped_column(String(255))
    upstream_provider: Mapped[str] = mapped_column(String(64))
    upstream_source: Mapped[str] = mapped_column(String(255))
    source_type: Mapped[str] = mapped_column(String(32), default="huggingface")
    upstream_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    local_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    interpretation_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    description: Mapped[str | None] = mapped_column(Text)
    family: Mapped[str | None] = mapped_column(String(128))
    modalities: Mapped[list[str]] = mapped_column(JSON, default=list)
    parameter_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    license_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    lifecycle: Mapped[str] = mapped_column(String(32), default="discovered")
    deprecated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    revisions: Mapped[list[ModelRevision]] = relationship(back_populates="model")


class ModelRevision(Base, IdMixin, TimestampMixin):
    __tablename__ = "model_revisions"
    __table_args__ = (
        UniqueConstraint("model_id", "resolved_commit_sha", name="uq_revision_model_commit"),
        CheckConstraint("length(resolved_commit_sha) >= 40", name="ck_revision_commit_length"),
    )

    model_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("models.id", ondelete="RESTRICT"), index=True
    )
    upstream_revision: Mapped[str] = mapped_column(String(255))
    resolved_commit_sha: Mapped[str] = mapped_column(String(64))
    metadata_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    immutable_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deprecated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    model: Mapped[Model] = relationship(back_populates="revisions")
    artifacts: Mapped[list[ModelArtifact]] = relationship(back_populates="revision")


class ModelArtifact(Base, IdMixin, TimestampMixin):
    __tablename__ = "model_artifacts"
    __table_args__ = (
        UniqueConstraint("revision_id", "sha256", name="uq_artifact_revision_digest"),
        UniqueConstraint("id", "revision_id", name="uq_artifact_id_revision"),
        CheckConstraint("length(sha256) = 64", name="ck_artifact_sha256_length"),
        CheckConstraint("size_bytes >= 0", name="ck_artifact_size_nonnegative"),
    )

    revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_revisions.id", ondelete="RESTRICT"), index=True
    )
    filename: Mapped[str] = mapped_column(String(512))
    artifact_type: Mapped[str] = mapped_column(String(64))
    serialization_format: Mapped[str] = mapped_column(String(64))
    storage_uri: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    security_status: Mapped[str] = mapped_column(String(32), default="unverified")
    license_status: Mapped[str] = mapped_column(String(32), default="unknown")
    status: Mapped[str] = mapped_column(String(32), default="remote")
    verification_details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    quarantined: Mapped[bool] = mapped_column(Boolean, default=True)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    immutable_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deprecated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    revision: Mapped[ModelRevision] = relationship(back_populates="artifacts")
    derived_artifacts: Mapped[list[DerivedArtifact]] = relationship(
        secondary="derived_artifact_sources", back_populates="source_artifacts"
    )
    locations: Mapped[list[ArtifactLocation]] = relationship(back_populates="artifact")


class DerivedArtifact(Base, IdMixin, TimestampMixin):
    __tablename__ = "derived_artifacts"
    __table_args__ = (
        UniqueConstraint("sha256", name="uq_derived_artifact_digest"),
        UniqueConstraint("id", "revision_id", name="uq_derived_id_revision"),
        ForeignKeyConstraint(
            ["source_artifact_id", "revision_id"],
            ["model_artifacts.id", "model_artifacts.revision_id"],
            name="fk_derived_source_revision",
            ondelete="RESTRICT",
        ),
        CheckConstraint("length(sha256) = 64", name="ck_derived_sha256_length"),
    )

    source_artifact_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    revision_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    filename: Mapped[str] = mapped_column(String(512))
    artifact_type: Mapped[str] = mapped_column(String(64))
    transformation_type: Mapped[str] = mapped_column(String(64), default="conversion")
    storage_uri: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    quantization: Mapped[str | None] = mapped_column(String(64))
    derivation_tool: Mapped[str] = mapped_column(String(128))
    derivation_tool_version: Mapped[str] = mapped_column(String(128))
    derivation_arguments: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    environment_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(32), default="remote")
    verification_details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_by_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    immutable_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deprecated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    source_artifacts: Mapped[list[ModelArtifact]] = relationship(
        secondary="derived_artifact_sources", back_populates="derived_artifacts"
    )
    locations: Mapped[list[ArtifactLocation]] = relationship(back_populates="derived_artifact")


class DerivedArtifactSource(Base):
    __tablename__ = "derived_artifact_sources"
    __table_args__ = (
        UniqueConstraint(
            "derived_artifact_id", "source_artifact_id", name="uq_derived_artifact_source"
        ),
    )

    derived_artifact_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("derived_artifacts.id", ondelete="RESTRICT"), primary_key=True
    )
    source_artifact_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_artifacts.id", ondelete="RESTRICT"), primary_key=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, default=0)
    source_sha256: Mapped[str] = mapped_column(String(64))


class StorageRoot(Base, IdMixin, TimestampMixin):
    __tablename__ = "storage_roots"
    __table_args__ = (
        UniqueConstraint("compute_node_id", "path", name="uq_storage_root_node_path"),
        CheckConstraint("reserve_bytes >= 0", name="ck_storage_root_reserve_bytes"),
        CheckConstraint(
            "reserve_percent >= 0 AND reserve_percent <= 100",
            name="ck_storage_root_reserve_percent",
        ),
    )

    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(128))
    purpose: Mapped[str] = mapped_column(String(64), default="model_artifacts")
    path: Mapped[str] = mapped_column(Text)
    agent_path: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="unknown")
    writable: Mapped[bool] = mapped_column(Boolean, default=False)
    capacity_bytes: Mapped[int | None] = mapped_column(BigInteger)
    free_bytes: Mapped[int | None] = mapped_column(BigInteger)
    reserve_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    reserve_percent: Mapped[int] = mapped_column(Integer, default=10)
    capacity_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    validation_details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    deprecated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    locations: Mapped[list[ArtifactLocation]] = relationship(back_populates="storage_root")


class ArtifactLocation(Base, IdMixin, TimestampMixin):
    __tablename__ = "artifact_locations"
    __table_args__ = (
        CheckConstraint(
            "(artifact_id IS NOT NULL AND derived_artifact_id IS NULL) OR "
            "(artifact_id IS NULL AND derived_artifact_id IS NOT NULL)",
            name="ck_artifact_location_one_owner",
        ),
        UniqueConstraint("storage_root_id", "relative_path", name="uq_storage_root_relative_path"),
    )

    artifact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("model_artifacts.id", ondelete="RESTRICT"), index=True
    )
    derived_artifact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("derived_artifacts.id", ondelete="RESTRICT"), index=True
    )
    storage_root_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("storage_roots.id", ondelete="RESTRICT"), index=True
    )
    relative_path: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="unknown")
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    observed_sha256: Mapped[str | None] = mapped_column(String(64))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    artifact: Mapped[ModelArtifact | None] = relationship(back_populates="locations")
    derived_artifact: Mapped[DerivedArtifact | None] = relationship(back_populates="locations")
    storage_root: Mapped[StorageRoot] = relationship(back_populates="locations")


class UpstreamSnapshot(Base, IdMixin):
    __tablename__ = "upstream_snapshots"
    __table_args__ = (
        CheckConstraint("length(resolved_commit_sha) >= 40", name="ck_snapshot_commit_length"),
    )

    model_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("models.id", ondelete="RESTRICT"), index=True
    )
    provider: Mapped[str] = mapped_column(String(64), default="huggingface")
    repository_id: Mapped[str] = mapped_column(String(255), index=True)
    requested_revision: Mapped[str] = mapped_column(String(255), default="main")
    resolved_commit_sha: Mapped[str] = mapped_column(String(64), index=True)
    access_state: Mapped[str] = mapped_column(String(32), default="public")
    metadata_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    card_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    security_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    stale_after: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class UpstreamFile(Base, IdMixin):
    __tablename__ = "upstream_files"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "path", name="uq_upstream_file_snapshot_path"),
        CheckConstraint("size_bytes IS NULL OR size_bytes >= 0", name="ck_upstream_file_size"),
    )

    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("upstream_snapshots.id", ondelete="RESTRICT"), index=True
    )
    path: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    blob_id: Mapped[str | None] = mapped_column(String(128))
    upstream_sha256: Mapped[str | None] = mapped_column(String(64))
    file_format: Mapped[str] = mapped_column(String(64), default="unknown")
    role: Mapped[str] = mapped_column(String(64), default="other")
    risk_flags: Mapped[list[str]] = mapped_column(JSON, default=list)
    metadata_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ArtifactSet(Base, IdMixin, TimestampMixin):
    __tablename__ = "artifact_sets"
    __table_args__ = (
        UniqueConstraint("revision_id", "variant_key", name="uq_artifact_set_revision_variant"),
        CheckConstraint("total_size_bytes >= 0", name="ck_artifact_set_size"),
    )

    revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_revisions.id", ondelete="RESTRICT"), index=True
    )
    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("upstream_snapshots.id", ondelete="RESTRICT"), index=True
    )
    variant_key: Mapped[str] = mapped_column(String(128))
    label: Mapped[str] = mapped_column(String(255))
    selection_reason: Mapped[str] = mapped_column(Text)
    selected_paths: Mapped[list[str]] = mapped_column(JSON, default=list)
    total_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    file_count: Mapped[int] = mapped_column(Integer, default=0)
    availability: Mapped[str] = mapped_column(String(32), default="remote")
    status: Mapped[str] = mapped_column(String(32), default="remote")
    completeness: Mapped[str] = mapped_column(String(32), default="planned")
    security_status: Mapped[str] = mapped_column(String(32), default="unverified")
    license_status: Mapped[str] = mapped_column(String(32), default="unknown")
    immutable_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DownloadPlan(Base, IdMixin, TimestampMixin):
    __tablename__ = "download_plans"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_download_plan_idempotency"),
        CheckConstraint("total_size_bytes >= 0", name="ck_download_plan_size"),
    )

    artifact_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("artifact_sets.id", ondelete="RESTRICT"), index=True
    )
    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    storage_root_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("storage_roots.id", ondelete="RESTRICT"), index=True
    )
    repository_id: Mapped[str] = mapped_column(String(255))
    resolved_commit_sha: Mapped[str] = mapped_column(String(64))
    total_size_bytes: Mapped[int] = mapped_column(BigInteger)
    file_count: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), default="ready")
    idempotency_key: Mapped[str] = mapped_column(String(64))
    preflight: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    immutable_payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    planned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    immutable_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DownloadPlanFile(Base, IdMixin):
    __tablename__ = "download_plan_files"
    __table_args__ = (
        UniqueConstraint("plan_id", "path", name="uq_download_plan_file_path"),
        UniqueConstraint("plan_id", "ordinal", name="uq_download_plan_file_ordinal"),
    )

    plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("download_plans.id", ondelete="RESTRICT"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    upstream_sha256: Mapped[str | None] = mapped_column(String(64))
    file_format: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(64))
    risk_flags: Mapped[list[str]] = mapped_column(JSON, default=list)


class ArtifactJob(Base, IdMixin, TimestampMixin):
    __tablename__ = "artifact_jobs"
    __table_args__ = (
        UniqueConstraint("plan_id", name="uq_artifact_job_plan"),
        UniqueConstraint("idempotency_key", name="uq_artifact_job_idempotency"),
    )

    plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("download_plans.id", ondelete="RESTRICT"), index=True
    )
    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    storage_root_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("storage_roots.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    idempotency_key: Mapped[str] = mapped_column(String(64))
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    lease_token_hash: Mapped[str | None] = mapped_column(String(64))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    progress_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    total_bytes: Mapped[int] = mapped_column(BigInteger)
    current_file: Mapped[str | None] = mapped_column(Text)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    quarantine_relative_path: Mapped[str | None] = mapped_column(Text)
    promoted_relative_path: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ArtifactJobAttempt(Base, IdMixin):
    __tablename__ = "artifact_job_attempts"

    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("artifact_jobs.id", ondelete="RESTRICT"), index=True
    )
    attempt: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ArtifactInspection(Base, IdMixin):
    __tablename__ = "artifact_inspections"

    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("artifact_jobs.id", ondelete="RESTRICT"), index=True
    )
    file_path: Mapped[str] = mapped_column(Text)
    inspection_type: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str] = mapped_column(String(32))
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ArtifactSetMember(Base):
    __tablename__ = "artifact_set_members"

    artifact_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("artifact_sets.id", ondelete="RESTRICT"), primary_key=True
    )
    artifact_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_artifacts.id", ondelete="RESTRICT"), primary_key=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    required: Mapped[bool] = mapped_column(Boolean, default=True)


class RuntimeEnvironment(Base, IdMixin):
    __tablename__ = "runtime_environments"
    __table_args__ = (UniqueConstraint("fingerprint", name="uq_runtime_environment_fingerprint"),)

    name: Mapped[str] = mapped_column(String(255))
    adapter: Mapped[str] = mapped_column(String(64), index=True)
    runtime_version: Mapped[str] = mapped_column(String(128))
    image_repository: Mapped[str] = mapped_column(String(255))
    image_digest: Mapped[str] = mapped_column(String(71))
    python_version: Mapped[str] = mapped_column(String(64))
    cuda_runtime_version: Mapped[str | None] = mapped_column(String(64))
    package_versions: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    supported_model_types: Mapped[list[str]] = mapped_column(JSON, default=list)
    supported_formats: Mapped[list[str]] = mapped_column(JSON, default=list)
    supported_modalities: Mapped[list[str]] = mapped_column(JSON, default=list)
    network_policy: Mapped[str] = mapped_column(String(64), default="offline_control_plane_only")
    fingerprint: Mapped[str] = mapped_column(String(64))
    immutable_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RuntimeProfile(Base, IdMixin, TimestampMixin):
    __tablename__ = "runtime_profiles"
    __table_args__ = (
        UniqueConstraint("fingerprint", name="uq_runtime_profile_fingerprint"),
        CheckConstraint("length(artifact_sha256) = 64", name="ck_runtime_artifact_sha256_length"),
    )

    name: Mapped[str] = mapped_column(String(255))
    runtime_environment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("runtime_environments.id", ondelete="RESTRICT"), index=True
    )
    artifact_set_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("artifact_sets.id", ondelete="RESTRICT"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    runtime_type: Mapped[str] = mapped_column(String(32))
    runtime_version: Mapped[str] = mapped_column(String(128))
    runtime_image_digest: Mapped[str | None] = mapped_column(String(71))
    artifact_sha256: Mapped[str] = mapped_column(String(64), index=True)
    quantization: Mapped[str | None] = mapped_column(String(64))
    context_policy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    concurrency: Mapped[int] = mapped_column(Integer, default=1)
    gpu_memory_policy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    launch_arguments: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    environment_constraints: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    trust_remote_code: Mapped[bool] = mapped_column(Boolean, default=False)
    network_egress: Mapped[bool] = mapped_column(Boolean, default=False)
    dtype: Mapped[str | None] = mapped_column(String(32))
    modality: Mapped[str | None] = mapped_column(String(32))
    device_policy: Mapped[str] = mapped_column(String(32), default="cuda_required")
    health_contract: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    profile_config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    fingerprint: Mapped[str] = mapped_column(String(64))
    immutable_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RuntimeCompatibilityAssessment(Base, IdMixin):
    __tablename__ = "runtime_compatibility_assessments"

    artifact_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("artifact_sets.id", ondelete="RESTRICT"), index=True
    )
    runtime_profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runtime_profiles.id", ondelete="RESTRICT"), index=True
    )
    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    adapter: Mapped[str] = mapped_column(String(64))
    runtime_version: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(32), index=True)
    static_result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    blockers: Mapped[list[str]] = mapped_column(JSON, default=list)
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    required_approvals: Mapped[list[str]] = mapped_column(JSON, default=list)
    hardware_facts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    artifact_facts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    environment_fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    stale_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExecutionApproval(Base, IdMixin):
    __tablename__ = "execution_approvals"

    artifact_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("artifact_sets.id", ondelete="RESTRICT"), index=True
    )
    scope: Mapped[str] = mapped_column(String(32), default="lab_execution")
    status: Mapped[str] = mapped_column(String(32), default="approved", index=True)
    evidence_fingerprint: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    approved_by: Mapped[str] = mapped_column(String(255))
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RuntimeProbe(Base, IdMixin, TimestampMixin):
    __tablename__ = "runtime_probes"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_runtime_probe_idempotency"),)

    artifact_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("artifact_sets.id", ondelete="RESTRICT"), index=True
    )
    runtime_profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runtime_profiles.id", ondelete="RESTRICT"), index=True
    )
    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    compatibility_assessment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runtime_compatibility_assessments.id", ondelete="RESTRICT"), index=True
    )
    execution_approval_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("execution_approvals.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    phase: Mapped[str | None] = mapped_column(String(64))
    probe_input: Mapped[str] = mapped_column(Text)
    idempotency_key: Mapped[str] = mapped_column(String(64))
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    lease_token_hash: Mapped[str | None] = mapped_column(String(64))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    load_result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    health_result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    inference_result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    unload_result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    measured_resources: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    runtime_facts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    environment_fingerprint: Mapped[str] = mapped_column(String(64))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_message: Mapped[str | None] = mapped_column(Text)
    logs_reference: Mapped[str | None] = mapped_column(String(512))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RuntimeProbeMetric(Base, IdMixin):
    __tablename__ = "runtime_probe_metrics"

    runtime_probe_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runtime_probes.id", ondelete="RESTRICT"), index=True
    )
    phase: Mapped[str] = mapped_column(String(64))
    measurement_type: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(64), default="nvml")
    values: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DeploymentCandidate(Base, IdMixin):
    __tablename__ = "deployment_candidates"
    __table_args__ = (UniqueConstraint("runtime_probe_id", name="uq_deployment_candidate_probe"),)

    artifact_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("artifact_sets.id", ondelete="RESTRICT"), index=True
    )
    runtime_profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runtime_profiles.id", ondelete="RESTRICT"), index=True
    )
    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    compatibility_assessment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runtime_compatibility_assessments.id", ondelete="RESTRICT")
    )
    runtime_probe_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runtime_probes.id", ondelete="RESTRICT"), index=True
    )
    channel: Mapped[str] = mapped_column(String(32), default="lab")
    status: Mapped[str] = mapped_column(String(32), default="lab_ready", index=True)
    production: Mapped[bool] = mapped_column(Boolean, default=False)
    health_contract: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    measured_resources: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Capability(Base, IdMixin, TimestampMixin):
    __tablename__ = "capabilities"

    key: Mapped[str] = mapped_column(String(128), unique=True)
    description: Mapped[str] = mapped_column(Text)
    deprecated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    contracts: Mapped[list[CapabilityContract]] = relationship(back_populates="capability")


class CapabilityContract(Base, IdMixin, TimestampMixin):
    __tablename__ = "capability_contracts"
    __table_args__ = (
        UniqueConstraint("capability_id", "version", name="uq_capability_contract_version"),
        CheckConstraint("serving_generation >= 0", name="ck_capability_serving_generation"),
    )

    capability_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capabilities.id", ondelete="RESTRICT"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    serving_generation: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    input_schema: Mapped[dict[str, Any]] = mapped_column(JSON)
    output_schema: Mapped[dict[str, Any]] = mapped_column(JSON)
    contract: Mapped[dict[str, Any]] = mapped_column(JSON)
    upgrade_class: Mapped[str] = mapped_column(String(32))
    immutable_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deprecated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    capability: Mapped[Capability] = relationship(back_populates="contracts")


class Project(Base, IdMixin, TimestampMixin):
    __tablename__ = "projects"

    key: Mapped[str] = mapped_column(String(128), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    bindings: Mapped[list[ProjectBinding]] = relationship(back_populates="project")


class PortfolioRepositoryObservation(Base, IdMixin, TimestampMixin):
    """Latest source inventory state, optionally linked to a ModelForge project identity."""

    __tablename__ = "portfolio_repository_observations"
    __table_args__ = (
        UniqueConstraint(
            "source_system", "external_repository_id", name="uq_portfolio_repo_external_id"
        ),
        UniqueConstraint("source_system", "project_key", name="uq_portfolio_source_project_key"),
        UniqueConstraint("project_id", name="uq_portfolio_repository_project_id"),
        CheckConstraint("length(head_sha) = 40", name="ck_portfolio_repo_head_sha_length"),
        CheckConstraint(
            "pending_head_sha IS NULL OR length(pending_head_sha) = 40",
            name="ck_portfolio_repo_pending_sha_length",
        ),
        CheckConstraint(
            "classification IN ('local_model', 'hosted_model', 'gateway', 'mixed', "
            "'model_management', 'runtime_observer', 'non_ai', 'unknown')",
            name="ck_portfolio_repo_classification",
        ),
    )

    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True, nullable=True
    )
    project_key: Mapped[str | None] = mapped_column(String(128))
    source_system: Mapped[str] = mapped_column(String(16))
    external_repository_id: Mapped[str] = mapped_column(String(128))
    slug: Mapped[str] = mapped_column(String(255))
    default_branch: Mapped[str] = mapped_column(String(255))
    head_sha: Mapped[str] = mapped_column(String(40))
    classification: Mapped[str] = mapped_column(String(32))
    code_evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    runtime_evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    source_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_snapshot_id: Mapped[str] = mapped_column(String(128))
    source_snapshot_digest: Mapped[str] = mapped_column(String(64))
    pending_head_sha: Mapped[str | None] = mapped_column(String(40))
    pending_default_branch: Mapped[str | None] = mapped_column(String(255))
    pending_project_key: Mapped[str | None] = mapped_column(String(128))
    pending_classification: Mapped[str | None] = mapped_column(String(32))
    pending_code_evidence: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    pending_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pending_snapshot_id: Mapped[str | None] = mapped_column(String(128))
    pending_snapshot_digest: Mapped[str | None] = mapped_column(String(64))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    stale_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PortfolioReconciliationRun(Base, IdMixin, TimestampMixin):
    """Idempotency ledger for exact replay and conflict detection of source snapshots."""

    __tablename__ = "portfolio_reconciliation_runs"
    __table_args__ = (
        UniqueConstraint("source_system", "snapshot_id", name="uq_portfolio_snapshot_identity"),
        CheckConstraint("length(payload_digest) = 64", name="ck_portfolio_snapshot_digest_length"),
        CheckConstraint(
            "projects_created >= 0 AND repositories_created >= 0 "
            "AND repositories_updated >= 0 AND stale_observations >= 0 "
            "AND repositories_marked_stale >= 0 AND runtime_observations_updated >= 0 "
            "AND head_changes_review_required >= 0 AND head_changes_accepted >= 0",
            name="ck_portfolio_snapshot_counts_nonnegative",
        ),
    )

    source_system: Mapped[str] = mapped_column(String(16))
    snapshot_id: Mapped[str] = mapped_column(String(128))
    payload_digest: Mapped[str] = mapped_column(String(64))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    complete: Mapped[bool] = mapped_column(Boolean, default=False)
    stale_snapshot: Mapped[bool] = mapped_column(Boolean, default=False)
    projects_created: Mapped[int] = mapped_column(Integer, default=0)
    repositories_created: Mapped[int] = mapped_column(Integer, default=0)
    repositories_updated: Mapped[int] = mapped_column(Integer, default=0)
    stale_observations: Mapped[int] = mapped_column(Integer, default=0)
    repositories_marked_stale: Mapped[int] = mapped_column(Integer, default=0)
    runtime_observations_updated: Mapped[int] = mapped_column(Integer, default=0)
    head_changes_review_required: Mapped[int] = mapped_column(Integer, default=0)
    head_changes_accepted: Mapped[int] = mapped_column(Integer, default=0)


class ProjectBinding(Base, IdMixin, TimestampMixin):
    __tablename__ = "project_bindings"
    __table_args__ = (
        UniqueConstraint(
            "project_id", "capability_contract_id", "channel", name="uq_project_binding"
        ),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    capability_contract_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_contracts.id", ondelete="RESTRICT"), index=True
    )
    channel: Mapped[str] = mapped_column(String(32))
    priority: Mapped[str] = mapped_column(String(32))
    optional: Mapped[bool] = mapped_column(Boolean, default=False)
    fallback_policy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    migration_support: Mapped[str] = mapped_column(String(32), default="none")
    slo: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    benchmark_requirements: Mapped[list[str]] = mapped_column(JSON, default=list)
    deprecated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped[Project] = relationship(back_populates="bindings")


class ProjectOnboarding(Base):
    __tablename__ = "project_onboarding"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), primary_key=True
    )
    owner: Mapped[str] = mapped_column(String(128))
    environment: Mapped[str] = mapped_column(String(32))
    labels: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ComputeNode(Base, IdMixin, TimestampMixin):
    __tablename__ = "compute_nodes"

    key: Mapped[str] = mapped_column(String(128), unique=True)
    hostname: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(255), default="")
    identity_source: Mapped[str] = mapped_column(String(32), default="unknown")
    os_name: Mapped[str | None] = mapped_column(String(128))
    os_version: Mapped[str | None] = mapped_column(Text)
    architecture: Mapped[str | None] = mapped_column(String(128))
    kernel_version: Mapped[str | None] = mapped_column(String(255))
    cpu_model: Mapped[str | None] = mapped_column(String(255))
    logical_cpu_count: Mapped[int | None] = mapped_column(Integer)
    physical_core_count: Mapped[int | None] = mapped_column(Integer)
    total_ram_bytes: Mapped[int | None] = mapped_column(BigInteger)
    agent_version: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="unknown")
    status_reason: Mapped[str | None] = mapped_column(Text)
    hardware_fingerprint: Mapped[str | None] = mapped_column(String(64), index=True)
    inventory: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    inventory_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    role: Mapped[str | None] = mapped_column(String(64))
    labels: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    production_eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    lab_eligible: Mapped[bool] = mapped_column(Boolean, default=True)
    benchmark_eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    observation_source: Mapped[str] = mapped_column(String(32), default="local_control_plane")
    liveness_state: Mapped[str] = mapped_column(String(32), default="offline")
    agent_protocol_version: Mapped[int | None] = mapped_column(Integer)
    agent_capabilities: Mapped[list[str]] = mapped_column(JSON, default=list)
    agent_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_inventory_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_inventory_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_telemetry_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_telemetry_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_connection_error: Mapped[str | None] = mapped_column(Text)
    inventory_sequence: Mapped[int] = mapped_column(BigInteger, default=0)
    telemetry_sequence: Mapped[int] = mapped_column(BigInteger, default=0)
    generation: Mapped[int] = mapped_column(BigInteger, default=1, server_default="1")
    decommissioned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    decommission_reason: Mapped[str | None] = mapped_column(Text)
    decommissioned_by: Mapped[str | None] = mapped_column(String(255))
    accelerators: Mapped[list[Accelerator]] = relationship(back_populates="node")
    credentials: Mapped[list[NodeCredential]] = relationship(back_populates="node")

    __mapper_args__ = {"version_id_col": generation}  # noqa: RUF012


class Accelerator(Base, IdMixin, TimestampMixin):
    __tablename__ = "accelerators"
    __table_args__ = (
        UniqueConstraint("compute_node_id", "device_uuid", name="uq_node_accelerator_uuid"),
    )

    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    device_index: Mapped[int] = mapped_column(Integer)
    device_uuid: Mapped[str] = mapped_column(String(255))
    pci_bus_id: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    vendor: Mapped[str] = mapped_column(String(64), default="NVIDIA")
    architecture: Mapped[str | None] = mapped_column(String(64))
    compute_capability_major: Mapped[int | None] = mapped_column(Integer)
    compute_capability_minor: Mapped[int | None] = mapped_column(Integer)
    total_vram_bytes: Mapped[int | None] = mapped_column(BigInteger)
    memory_total_mb: Mapped[int | None] = mapped_column(Integer)
    driver_version: Mapped[str | None] = mapped_column(String(64))
    cuda_version: Mapped[str | None] = mapped_column(String(64))
    mig_mode_current: Mapped[bool | None] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(32), default="active")
    status_reason: Mapped[str | None] = mapped_column(Text)
    inventory_source: Mapped[str] = mapped_column(String(32), default="nvidia_nvml")
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    inventory_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    capabilities: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    node: Mapped[ComputeNode] = relationship(back_populates="accelerators")


class HostTelemetryLatest(Base, IdMixin):
    __tablename__ = "host_telemetry_latest"
    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="CASCADE"), unique=True, index=True
    )
    available_ram_bytes: Mapped[int | None] = mapped_column(BigInteger)
    availability: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AcceleratorTelemetryLatest(Base, IdMixin):
    __tablename__ = "accelerator_telemetry_latest"
    accelerator_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accelerators.id", ondelete="CASCADE"), unique=True, index=True
    )
    used_vram_bytes: Mapped[int | None] = mapped_column(BigInteger)
    free_vram_bytes: Mapped[int | None] = mapped_column(BigInteger)
    gpu_utilization_percent: Mapped[int | None] = mapped_column(Integer)
    memory_utilization_percent: Mapped[int | None] = mapped_column(Integer)
    temperature_c: Mapped[int | None] = mapped_column(Integer)
    power_draw_w: Mapped[float | None] = mapped_column()
    power_limit_w: Mapped[float | None] = mapped_column()
    graphics_clock_mhz: Mapped[int | None] = mapped_column(Integer)
    memory_clock_mhz: Mapped[int | None] = mapped_column(Integer)
    fan_speed_percent: Mapped[int | None] = mapped_column(Integer)
    performance_state: Mapped[str | None] = mapped_column(String(32))
    availability: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StorageVolumeState(Base, IdMixin):
    __tablename__ = "storage_volume_states"
    __table_args__ = (
        UniqueConstraint("compute_node_id", "purpose", "path", name="uq_node_storage_path"),
    )
    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="CASCADE"), index=True
    )
    purpose: Mapped[str] = mapped_column(String(64))
    path: Mapped[str] = mapped_column(Text)
    total_bytes: Mapped[int | None] = mapped_column(BigInteger)
    used_bytes: Mapped[int | None] = mapped_column(BigInteger)
    free_bytes: Mapped[int | None] = mapped_column(BigInteger)
    availability: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class HardwareInventoryRun(Base, IdMixin):
    __tablename__ = "hardware_inventory_runs"
    compute_node_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(64), default="local_collectors")
    fingerprint: Mapped[str | None] = mapped_column(String(64), index=True)
    summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    observation_sequence: Mapped[int | None] = mapped_column(BigInteger)
    observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NodeEnrollment(Base, IdMixin):
    __tablename__ = "node_enrollments"
    __table_args__ = (
        CheckConstraint("scope = 'node.enroll'", name="ck_node_enrollment_scope"),
    )

    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scope: Mapped[str] = mapped_column(String(64), default="node.enroll")
    requested_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    enrolled_node_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="SET NULL"), index=True
    )


class NodeCredential(Base, IdMixin):
    __tablename__ = "node_credentials"
    __table_args__ = (
        CheckConstraint("scope = 'node.publish'", name="ck_node_credential_scope"),
        Index(
            "uq_active_node_credential",
            "compute_node_id",
            unique=True,
            postgresql_where=sa_text("revoked_at IS NULL"),
            sqlite_where=sa_text("revoked_at IS NULL"),
        ),
    )

    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="CASCADE"), index=True
    )
    secret_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scope: Mapped[str] = mapped_column(String(64), default="node.publish")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    node: Mapped[ComputeNode] = relationship(back_populates="credentials")


class NodeDecommissionOperation(Base, IdMixin):
    __tablename__ = "node_decommission_operations"
    __table_args__ = (
        UniqueConstraint("compute_node_id", name="uq_node_decommission_node"),
        UniqueConstraint("idempotency_key", name="uq_node_decommission_idempotency"),
        CheckConstraint("expected_generation >= 1", name="ck_node_decommission_generation"),
    )

    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    persisted_identity: Mapped[str] = mapped_column(String(128), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    expected_generation: Mapped[int] = mapped_column(BigInteger)
    preview_digest: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    operator: Mapped[str] = mapped_column(String(255))
    previous_state: Mapped[dict[str, Any]] = mapped_column(JSON)
    cleanup_summary: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(32), default="completed", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decommissioned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Deployment(Base, IdMixin, TimestampMixin):
    __tablename__ = "deployments"
    __table_args__ = (
        CheckConstraint(
            "(artifact_id IS NOT NULL) <> (derived_artifact_id IS NOT NULL)",
            name="ck_deployment_exactly_one_artifact",
        ),
        ForeignKeyConstraint(
            ["artifact_id", "revision_id"],
            ["model_artifacts.id", "model_artifacts.revision_id"],
            name="fk_deployment_source_artifact_revision",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["derived_artifact_id", "revision_id"],
            ["derived_artifacts.id", "derived_artifacts.revision_id"],
            name="fk_deployment_derived_artifact_revision",
            ondelete="RESTRICT",
        ),
    )

    name: Mapped[str] = mapped_column(String(255), unique=True)
    revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_revisions.id", ondelete="RESTRICT"), index=True
    )
    artifact_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True, nullable=True)
    derived_artifact_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True, nullable=True)
    runtime_profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runtime_profiles.id", ondelete="RESTRICT"), index=True
    )
    compute_node_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT")
    )
    channel: Mapped[str] = mapped_column(String(32), default="candidate")
    status: Mapped[str] = mapped_column(String(32), default="draft")
    residency_policy: Mapped[str] = mapped_column(String(32), default="load_on_demand")
    capability_contract_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    rollback_deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("deployments.id", ondelete="RESTRICT")
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ResourceEnvelope(Base, IdMixin, TimestampMixin):
    __tablename__ = "resource_envelopes"
    deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("deployments.id", ondelete="RESTRICT"), index=True
    )
    accelerator_kind: Mapped[str] = mapped_column(String(255))
    profile: Mapped[dict[str, Any]] = mapped_column(JSON)
    measured_by_benchmark_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)


class GpuLease(Base, IdMixin):
    __tablename__ = "gpu_leases"
    accelerator_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accelerators.id", ondelete="RESTRICT"), index=True
    )
    deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("deployments.id", ondelete="RESTRICT"), index=True
    )
    priority: Mapped[str] = mapped_column(String(32))
    reserved_vram_mb: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(32), default="requested")
    exclusive: Mapped[bool] = mapped_column(Boolean, default=False)
    acquired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BenchmarkSuite(Base, IdMixin, TimestampMixin):
    __tablename__ = "benchmark_suites"
    __table_args__ = (UniqueConstraint("key", "revision", name="uq_benchmark_suite_revision"),)
    key: Mapped[str] = mapped_column(String(255))
    revision: Mapped[str] = mapped_column(String(128))
    capability_contract_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_contracts.id", ondelete="RESTRICT")
    )
    dataset_revision: Mapped[str] = mapped_column(String(255))
    definition: Mapped[dict[str, Any]] = mapped_column(JSON)
    immutable_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BenchmarkRun(Base, IdMixin):
    __tablename__ = "benchmark_runs"
    __table_args__ = (
        UniqueConstraint(
            "actor_subject", "idempotency_key", name="uq_benchmark_runs_actor_idempotency"
        ),
        CheckConstraint(
            "(actor_subject IS NULL AND idempotency_key IS NULL AND "
            "request_fingerprint IS NULL AND capability_deployment_id IS NULL) OR "
            "(actor_subject IS NOT NULL AND idempotency_key IS NOT NULL AND "
            "request_fingerprint IS NOT NULL AND capability_deployment_id IS NOT NULL)",
            name="ck_benchmark_runs_operator_identity",
        ),
    )
    deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("deployments.id", ondelete="RESTRICT"), index=True, nullable=True
    )
    capability_deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT")
    )
    target_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    actor_subject: Mapped[str | None] = mapped_column(String(255))
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    suite_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("benchmark_suites.id", ondelete="RESTRICT"), index=True
    )
    model_revision_sha: Mapped[str] = mapped_column(String(64))
    artifact_sha256: Mapped[str] = mapped_column(String(64), index=True)
    runtime_type: Mapped[str] = mapped_column(String(32))
    runtime_version: Mapped[str] = mapped_column(String(128))
    runtime_image_digest: Mapped[str | None] = mapped_column(String(71))
    launch_arguments: Mapped[dict[str, Any]] = mapped_column(JSON)
    suite_revision: Mapped[str] = mapped_column(String(128))
    dataset_revision: Mapped[str] = mapped_column(String(255))
    environment_fingerprint: Mapped[dict[str, Any]] = mapped_column(JSON)
    environment_digest: Mapped[str] = mapped_column(String(64), index=True)
    seed: Mapped[int | None] = mapped_column(Integer)
    results: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(32))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    comparable: Mapped[bool] = mapped_column(Boolean, default=True)
    stale_reason: Mapped[str | None] = mapped_column(Text)
    cancellation_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    generation: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)

    __mapper_args__ = {"version_id_col": generation}  # noqa: RUF012


class Experiment(Base, IdMixin, TimestampMixin):
    __tablename__ = "experiments"
    name: Mapped[str] = mapped_column(String(255))
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT")
    )
    definition: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(32), default="draft")


class Recommendation(Base, IdMixin):
    __tablename__ = "recommendations"
    project_binding_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_bindings.id", ondelete="RESTRICT"), index=True
    )
    current_deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("deployments.id", ondelete="RESTRICT")
    )
    candidate_deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("deployments.id", ondelete="RESTRICT")
    )
    upgrade_class: Mapped[str] = mapped_column(String(32))
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON)
    blockers: Mapped[list[str]] = mapped_column(JSON, default=list)
    confidence: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Migration(Base, IdMixin, TimestampMixin):
    __tablename__ = "migrations"
    project_binding_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_bindings.id", ondelete="RESTRICT"), index=True
    )
    source_deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("deployments.id", ondelete="RESTRICT")
    )
    target_deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("deployments.id", ondelete="RESTRICT")
    )
    upgrade_class: Mapped[str] = mapped_column(String(32))
    current_index_ref: Mapped[str] = mapped_column(Text)
    shadow_index_ref: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="planned")
    progress: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    validation_evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    rollback_retain_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    promoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rolled_back_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Promotion(Base, IdMixin):
    __tablename__ = "promotions"
    deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("deployments.id", ondelete="RESTRICT"), index=True
    )
    previous_deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("deployments.id", ondelete="RESTRICT")
    )
    project_binding_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_bindings.id", ondelete="RESTRICT"), index=True
    )
    recommendation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("recommendations.id", ondelete="RESTRICT")
    )
    migration_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("migrations.id", ondelete="RESTRICT")
    )
    benchmark_run_ids: Mapped[list[str]] = mapped_column(JSON)
    approved_by: Mapped[str] = mapped_column(String(255))
    approval_reason: Mapped[str] = mapped_column(Text)
    promoted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ProductionExecutionApproval(Base, IdMixin):
    __tablename__ = "production_execution_approvals"
    __table_args__ = (
        UniqueConstraint("evidence_fingerprint", name="uq_production_approval_fingerprint"),
    )

    deployment_candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("deployment_candidates.id", ondelete="RESTRICT"), index=True
    )
    capability_contract_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_contracts.id", ondelete="RESTRICT"), index=True
    )
    artifact_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("artifact_sets.id", ondelete="RESTRICT"), index=True
    )
    runtime_profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runtime_profiles.id", ondelete="RESTRICT"), index=True
    )
    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    deployment_config: Mapped[dict[str, Any]] = mapped_column(JSON)
    supply_chain_evidence: Mapped[dict[str, Any]] = mapped_column(JSON)
    evidence_fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="approved", index=True)
    approved_by: Mapped[str] = mapped_column(String(255))
    reason: Mapped[str] = mapped_column(Text)
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EmbeddingSpace(Base, IdMixin):
    __tablename__ = "embedding_spaces"
    __table_args__ = (UniqueConstraint("identity_digest", name="uq_embedding_space_digest"),)

    capability_contract_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_contracts.id", ondelete="RESTRICT"), index=True
    )
    artifact_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("artifact_sets.id", ondelete="RESTRICT"), index=True
    )
    runtime_profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runtime_profiles.id", ondelete="RESTRICT"), index=True
    )
    identity_digest: Mapped[str] = mapped_column(String(64))
    dimension: Mapped[int] = mapped_column(Integer)
    normalized: Mapped[bool] = mapped_column(Boolean)
    migration_class: Mapped[str] = mapped_column(String(32), default="requires_reindex")
    identity_facts: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class CapabilityDeployment(Base, IdMixin, TimestampMixin):
    __tablename__ = "capability_deployments"
    __table_args__ = (
        UniqueConstraint("config_fingerprint", name="uq_capability_deployment_fingerprint"),
    )

    capability_contract_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_contracts.id", ondelete="RESTRICT"), index=True
    )
    deployment_candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("deployment_candidates.id", ondelete="RESTRICT"), index=True
    )
    production_approval_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("production_execution_approvals.id", ondelete="RESTRICT"), index=True
    )
    execution_approval_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("execution_approvals.id", ondelete="RESTRICT"), index=True
    )
    embedding_space_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("embedding_spaces.id", ondelete="RESTRICT"), index=True
    )
    artifact_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("artifact_sets.id", ondelete="RESTRICT"), index=True
    )
    runtime_profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runtime_profiles.id", ondelete="RESTRICT"), index=True
    )
    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    accelerator_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accelerators.id", ondelete="RESTRICT"), index=True
    )
    channel: Mapped[str] = mapped_column(String(32), default="stable", index=True)
    status: Mapped[str] = mapped_column(String(32), default="approved", index=True)
    production: Mapped[bool] = mapped_column(Boolean, default=False)
    health_status: Mapped[str] = mapped_column(String(32), default="ready_on_demand")
    routing_weight: Mapped[int] = mapped_column(Integer, default=100)
    fallback_policy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    residency_policy: Mapped[str] = mapped_column(String(32), default="keep_warm")
    keep_warm_seconds: Mapped[int] = mapped_column(Integer, default=900)
    max_concurrency: Mapped[int] = mapped_column(Integer, default=1)
    max_queue_depth: Mapped[int] = mapped_column(Integer, default=16)
    config_fingerprint: Mapped[str] = mapped_column(String(64))
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON)
    rollback_policy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    promoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    draining_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deprecated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CapabilityExperimentRoute(Base, IdMixin, TimestampMixin):
    """Opaque capability-first route to one non-production deployment."""

    __tablename__ = "capability_experiment_routes"

    route_key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    capability_contract_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_contracts.id", ondelete="RESTRICT"), index=True
    )
    capability_deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)
    purpose: Mapped[str] = mapped_column(Text)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class CapabilityResourceEnvelope(Base, IdMixin, TimestampMixin):
    __tablename__ = "capability_resource_envelopes"
    __table_args__ = (
        UniqueConstraint("capability_deployment_id", name="uq_capability_resource_envelope"),
    )

    capability_deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT"), index=True
    )
    runtime_probe_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runtime_probes.id", ondelete="RESTRICT"), index=True
    )
    accelerator_kind: Mapped[str] = mapped_column(String(255))
    accelerator_uuid: Mapped[str] = mapped_column(String(255))
    environment_fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    concurrency: Mapped[int] = mapped_column(Integer)
    batch_size: Mapped[int] = mapped_column(Integer)
    max_sequence_length: Mapped[int] = mapped_column(Integer)
    baseline_vram_bytes: Mapped[int] = mapped_column(BigInteger)
    resident_vram_bytes: Mapped[int] = mapped_column(BigInteger)
    peak_vram_bytes: Mapped[int] = mapped_column(BigInteger)
    required_vram_bytes: Mapped[int] = mapped_column(BigInteger)
    cold_load_time_ms: Mapped[float] = mapped_column()
    inference_latency_ms: Mapped[float] = mapped_column()
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    stale_reason: Mapped[str | None] = mapped_column(Text)
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ServiceClient(Base, IdMixin, TimestampMixin):
    __tablename__ = "service_clients"

    name: Mapped[str] = mapped_column(String(255), unique=True)
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)
    allowed_capabilities: Mapped[list[str]] = mapped_column(JSON, default=list)
    requests_per_minute: Mapped[int] = mapped_column(Integer, default=60)
    max_concurrent_requests: Mapped[int] = mapped_column(Integer, default=1)
    workload_priority: Mapped[str] = mapped_column(String(32), default="production")
    project_binding_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("project_bindings.id", ondelete="RESTRICT"), index=True
    )
    integration_environment: Mapped[str | None] = mapped_column(String(32))
    purpose: Mapped[str | None] = mapped_column(Text)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ServiceCredential(Base, IdMixin):
    __tablename__ = "service_credentials"
    __table_args__ = (
        Index(
            "uq_active_service_client_credential",
            "service_client_id",
            unique=True,
            postgresql_where=sa_text("revoked_at IS NULL AND superseded_at IS NULL"),
            sqlite_where=sa_text("revoked_at IS NULL AND superseded_at IS NULL"),
        ),
    )

    service_client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("service_clients.id", ondelete="CASCADE"), index=True
    )
    secret_hash: Mapped[str] = mapped_column(String(64), unique=True)
    secret_prefix: Mapped[str] = mapped_column(String(16))
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExternalCreativeAllocation(Base, IdMixin):
    """A service-client-owned reservation for a creative workload run outside ModelForge."""

    __tablename__ = "external_creative_allocations"
    __table_args__ = (
        UniqueConstraint(
            "service_client_id", "idempotency_key", name="uq_external_creative_idempotency"
        ),
        CheckConstraint("required_vram_bytes > 0", name="ck_external_creative_vram_positive"),
        CheckConstraint("ttl_seconds >= 30 AND ttl_seconds <= 3600", name="ck_external_creative_ttl"),
    )

    service_client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("service_clients.id", ondelete="RESTRICT"), index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    accelerator_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accelerators.id", ondelete="RESTRICT"), index=True
    )
    request_id: Mapped[str] = mapped_column(String(128), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_sha256: Mapped[str] = mapped_column(String(64))
    workload: Mapped[str] = mapped_column(String(32))
    resource_ref: Mapped[str] = mapped_column(String(255))
    provider_resource_id: Mapped[str] = mapped_column(String(128))
    required_vram_bytes: Mapped[int] = mapped_column(BigInteger)
    priority: Mapped[str] = mapped_column(String(32))
    ttl_seconds: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(32), index=True)
    decision_code: Mapped[str] = mapped_column(String(64))
    decision_evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    required_actions: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    acquired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    uncertain_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExternalCreativeResource(Base, IdMixin):
    __tablename__ = "external_creative_resources"
    __table_args__ = (
        UniqueConstraint("project_id", "resource_ref", "workload", "provider_resource_id",
                         name="uq_external_creative_resource_binding"),
        CheckConstraint("configured_vram_bytes > 0", name="ck_external_resource_vram_positive"),
        Index("ix_external_creative_resources_project", "project_id", "approved"),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"))
    resource_ref: Mapped[str] = mapped_column(String(255))
    workload: Mapped[str] = mapped_column(String(32))
    provider_resource_id: Mapped[str] = mapped_column(String(128))
    approved: Mapped[bool] = mapped_column(Boolean, server_default="false")
    configured_vram_bytes: Mapped[int] = mapped_column(BigInteger)
    measured_peak_vram_bytes: Mapped[int | None] = mapped_column(BigInteger)
    measurement_count: Mapped[int] = mapped_column(Integer, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExternalCreativeActionAttestation(Base, IdMixin):
    __tablename__ = "external_creative_action_attestations"
    __table_args__ = (
        UniqueConstraint("allocation_id", "action", name="uq_external_creative_action_attestation"),
        CheckConstraint("before_vram_bytes >= 0 AND after_vram_bytes >= 0",
                        name="ck_external_action_vram_nonnegative"),
    )
    allocation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("external_creative_allocations.id", ondelete="RESTRICT"))
    action: Mapped[str] = mapped_column(String(64))
    before_vram_bytes: Mapped[int] = mapped_column(BigInteger)
    after_vram_bytes: Mapped[int] = mapped_column(BigInteger)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    validated: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExternalCreativeProfileObservation(Base, IdMixin):
    __tablename__ = "external_creative_profile_observations"
    __table_args__ = (
        UniqueConstraint("allocation_id", name="uq_external_creative_profile_observation_allocation"),
        CheckConstraint("observed_peak_vram_bytes > 0 AND reserved_vram_bytes > 0",
                        name="ck_external_profile_vram_positive"),
        CheckConstraint("duration_ms >= 0 AND duration_ms <= 604800000",
                        name="ck_external_profile_duration"),
    )
    allocation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("external_creative_allocations.id", ondelete="RESTRICT"))
    resource_ref: Mapped[str] = mapped_column(String(255))
    provider_resource_id: Mapped[str] = mapped_column(String(128))
    workload: Mapped[str] = mapped_column(String(32))
    observed_peak_vram_bytes: Mapped[int] = mapped_column(BigInteger)
    reserved_vram_bytes: Mapped[int] = mapped_column(BigInteger)
    duration_ms: Mapped[int] = mapped_column(BigInteger)
    outcome: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExternalCreativeCpuPool(Base, IdMixin):
    __tablename__ = "external_creative_cpu_pools"
    __table_args__ = (
        UniqueConstraint(
            "compute_node_id", "environment", name="uq_external_creative_cpu_pool_node_env"
        ),
        CheckConstraint(
            "allocatable_cpu_millicores > 0", name="ck_external_creative_cpu_pool_cpu_positive"
        ),
        CheckConstraint(
            "allocatable_ram_bytes > 0", name="ck_external_creative_cpu_pool_ram_positive"
        ),
        CheckConstraint(
            "max_ttl_seconds >= 30 AND max_ttl_seconds <= 3600",
            name="ck_external_creative_cpu_pool_ttl",
        ),
    )

    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    environment: Mapped[str] = mapped_column(String(32))
    approved: Mapped[bool] = mapped_column(Boolean, server_default="false")
    allocatable_cpu_millicores: Mapped[int] = mapped_column(BigInteger)
    allocatable_ram_bytes: Mapped[int] = mapped_column(BigInteger)
    max_ttl_seconds: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ExternalCreativeCpuResource(Base, IdMixin):
    __tablename__ = "external_creative_cpu_resources"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "resource_ref",
            "workload",
            "provider_resource_id",
            name="uq_external_creative_cpu_resource_binding",
        ),
        Index("ix_external_creative_cpu_resources_project", "project_id", "approved"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    pool_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("external_creative_cpu_pools.id", ondelete="RESTRICT"), index=True
    )
    resource_ref: Mapped[str] = mapped_column(String(255))
    workload: Mapped[str] = mapped_column(String(32))
    provider_resource_id: Mapped[str] = mapped_column(String(128))
    approved: Mapped[bool] = mapped_column(Boolean, server_default="false")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ExternalCreativeCpuAllocation(Base, IdMixin):
    __tablename__ = "external_creative_cpu_allocations"
    __table_args__ = (
        UniqueConstraint(
            "service_client_id",
            "idempotency_key",
            name="uq_external_creative_cpu_allocation_idempotency",
        ),
        UniqueConstraint(
            "service_client_id",
            "provider_execution_id",
            name="uq_external_creative_cpu_provider_execution",
        ),
        CheckConstraint(
            "requested_cpu_millicores > 0", name="ck_external_creative_cpu_request_cpu_positive"
        ),
        CheckConstraint(
            "requested_ram_bytes > 0", name="ck_external_creative_cpu_request_ram_positive"
        ),
        CheckConstraint(
            "ttl_seconds >= 30 AND ttl_seconds <= 3600",
            name="ck_external_creative_cpu_request_ttl",
        ),
    )

    service_client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("service_clients.id", ondelete="RESTRICT"), index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    pool_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("external_creative_cpu_pools.id", ondelete="RESTRICT"), index=True
    )
    resource_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("external_creative_cpu_resources.id", ondelete="RESTRICT"), index=True
    )
    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    request_id: Mapped[str] = mapped_column(String(128), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_sha256: Mapped[str] = mapped_column(String(64))
    installation_id: Mapped[str] = mapped_column(String(120))
    provider_execution_id: Mapped[str] = mapped_column(String(128))
    workload: Mapped[str] = mapped_column(String(32))
    resource_ref: Mapped[str] = mapped_column(String(255))
    provider_resource_id: Mapped[str] = mapped_column(String(128))
    requested_cpu_millicores: Mapped[int] = mapped_column(BigInteger)
    requested_ram_bytes: Mapped[int] = mapped_column(BigInteger)
    priority: Mapped[str] = mapped_column(String(32))
    ttl_seconds: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(32), index=True)
    decision_code: Mapped[str] = mapped_column(String(64))
    decision_evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    acquired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    uncertain_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExternalCreativeCpuCompletion(Base, IdMixin):
    __tablename__ = "external_creative_cpu_completions"
    __table_args__ = (
        UniqueConstraint(
            "allocation_id", name="uq_external_creative_cpu_completion_allocation"
        ),
        CheckConstraint(
            "observed_peak_ram_bytes > 0", name="ck_external_creative_cpu_peak_ram_positive"
        ),
    )

    allocation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("external_creative_cpu_allocations.id", ondelete="RESTRICT"), index=True
    )
    request_id: Mapped[str] = mapped_column(String(128))
    provider_execution_id: Mapped[str] = mapped_column(String(128))
    tool: Mapped[str] = mapped_column(String(32))
    tool_version: Mapped[str] = mapped_column(String(128))
    runtime: Mapped[str] = mapped_column(String(32), default="native", server_default="native")
    python_version: Mapped[str | None] = mapped_column(String(64))
    pytorch_version: Mapped[str | None] = mapped_column(String(64))
    execution_device: Mapped[str | None] = mapped_column(String(16))
    model_id: Mapped[str | None] = mapped_column(String(128))
    model_revision: Mapped[str | None] = mapped_column(String(128))
    model_artifact_sha256: Mapped[str | None] = mapped_column(String(64))
    command_sha256: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str] = mapped_column(String(16))
    exit_code: Mapped[int] = mapped_column(Integer)
    input_sha256: Mapped[str] = mapped_column(String(64))
    output_sha256: Mapped[str | None] = mapped_column(String(64))
    observed_peak_ram_bytes: Mapped[int] = mapped_column(BigInteger)
    evidence_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ResidencyAllocation(Base, IdMixin, TimestampMixin):
    __tablename__ = "residency_allocations"
    __table_args__ = (UniqueConstraint("capability_deployment_id", name="uq_residency_deployment"),)

    capability_deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT"), index=True
    )
    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    accelerator_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accelerators.id", ondelete="RESTRICT"), index=True
    )
    state: Mapped[str] = mapped_column(String(32), default="cold", index=True)
    worker_instance_id: Mapped[str | None] = mapped_column(String(255))
    load_count: Mapped[int] = mapped_column(Integer, default=0)
    active_requests: Mapped[int] = mapped_column(Integer, default=0)
    measured_resident_vram_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    external_baseline_vram_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    health: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    resident_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    transition_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_message: Mapped[str | None] = mapped_column(Text)
    generation: Mapped[int] = mapped_column(BigInteger, default=1)
    transition_reason: Mapped[str | None] = mapped_column(String(64))


class ServingGpuLease(Base, IdMixin):
    __tablename__ = "serving_gpu_leases"

    accelerator_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accelerators.id", ondelete="RESTRICT"), index=True
    )
    capability_deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT"), index=True
    )
    request_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    reserved_vram_bytes: Mapped[int] = mapped_column(BigInteger)
    priority: Mapped[str] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    owner: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    acquired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    lease_type: Mapped[str] = mapped_column(String(32), default="request_execution")
    materialized_vram_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    serving_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("serving_jobs.id", ondelete="SET NULL"), index=True
    )
    generation: Mapped[int] = mapped_column(BigInteger, default=1)


class GatewayRequest(Base, IdMixin):
    __tablename__ = "gateway_requests"

    request_id: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True, index=True)
    service_client_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("service_clients.id", ondelete="SET NULL"), index=True
    )
    capability_key: Mapped[str] = mapped_column(String(128), index=True)
    capability_version: Mapped[int] = mapped_column(Integer)
    capability_deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="SET NULL"), index=True
    )
    compute_node_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[str] = mapped_column(String(32), index=True)
    priority: Mapped[str] = mapped_column(String(32))
    input_sha256: Mapped[str] = mapped_column(String(64))
    input_count: Mapped[int] = mapped_column(Integer)
    cold: Mapped[bool | None] = mapped_column(Boolean)
    queue_time_ms: Mapped[float | None] = mapped_column()
    load_time_ms: Mapped[float | None] = mapped_column()
    inference_time_ms: Mapped[float | None] = mapped_column()
    total_latency_ms: Mapped[float | None] = mapped_column()
    failure_code: Mapped[str | None] = mapped_column(String(64))
    decision_evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ServingJob(Base, IdMixin, TimestampMixin):
    __tablename__ = "serving_jobs"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_serving_job_idempotency"),)

    capability_deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT"), index=True
    )
    compute_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    gateway_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("gateway_requests.id", ondelete="SET NULL"), index=True
    )
    lab_execution_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("lab_execution_runs.id", ondelete="SET NULL"), index=True
    )
    operation: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    priority: Mapped[str] = mapped_column(String(32), default="production")
    idempotency_key: Mapped[str] = mapped_column(String(64))
    payload_reference: Mapped[str | None] = mapped_column(String(128))
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    lease_token_hash: Mapped[str | None] = mapped_column(String(64))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result_reference: Mapped[str | None] = mapped_column(String(128))
    result_summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LabExecutionRun(Base, IdMixin, TimestampMixin):
    __tablename__ = "lab_execution_runs"
    __table_args__ = (
        UniqueConstraint("actor_subject", "idempotency_key", name="uq_lab_run_actor_idempotency"),
        CheckConstraint(
            "status IN ('accepted', 'preparing', 'queued', 'running', 'cancel_requested', "
            "'completed', 'failed', 'cancelled', 'interrupted')",
            name="ck_lab_execution_run_status",
        ),
        CheckConstraint("input_count BETWEEN 1 AND 8", name="ck_lab_execution_run_input_count"),
        CheckConstraint("timeout_seconds BETWEEN 5 AND 300", name="ck_lab_execution_run_timeout"),
        CheckConstraint(
            "queue_timeout_seconds BETWEEN 1 AND 60", name="ck_lab_execution_run_queue_timeout"
        ),
        CheckConstraint(
            "retention_seconds BETWEEN 60 AND 3600", name="ck_lab_execution_run_retention"
        ),
    )

    actor_subject: Mapped[str] = mapped_column(String(255), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), default="accepted", index=True)
    capability: Mapped[str] = mapped_column(String(128), default="rag.embedding@1")
    target_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    input_sha256: Mapped[str] = mapped_column(String(64))
    input_count: Mapped[int] = mapped_column(Integer)
    input_encoded_bytes: Mapped[int] = mapped_column(Integer)
    payload_reference: Mapped[str | None] = mapped_column(String(128))
    input_payload_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    gateway_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("gateway_requests.id", ondelete="RESTRICT"), unique=True, index=True
    )
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=60)
    queue_timeout_seconds: Mapped[int] = mapped_column(Integer, default=10)
    retention_seconds: Mapped[int] = mapped_column(Integer, default=300)
    output_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    worker_observations: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    failure_code: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dispatch_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancellation_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancellation_acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SchedulerPolicyRevision(Base, IdMixin):
    __tablename__ = "scheduler_policy_revisions"

    revision: Mapped[str] = mapped_column(String(64), unique=True)
    configuration: Mapped[dict[str, Any]] = mapped_column(JSON)
    active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SchedulerAcceleratorState(Base, IdMixin):
    __tablename__ = "scheduler_accelerator_states"

    accelerator_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accelerators.id", ondelete="CASCADE"), unique=True, index=True
    )
    pressure_state: Mapped[str] = mapped_column(String(16), default="NORMAL")
    recovery_candidate: Mapped[str | None] = mapped_column(String(16))
    recovery_candidate_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pressure_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PlacementPlanRecord(Base, IdMixin):
    __tablename__ = "placement_plans"

    capability_deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT"), index=True
    )
    request_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    policy_revision: Mapped[str] = mapped_column(String(64))
    verdict: Mapped[str] = mapped_column(String(32), index=True)
    reason_codes: Mapped[list[str]] = mapped_column(JSON)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON)
    evidence_fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class CoResidencyEvidence(Base, IdMixin):
    __tablename__ = "co_residency_evidence"
    __table_args__ = (
        UniqueConstraint("left_deployment_id", "right_deployment_id", name="uq_co_residency_pair"),
    )

    left_deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT"), index=True
    )
    right_deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(32), index=True)
    expected_combined_bytes: Mapped[int] = mapped_column(BigInteger)
    measured_combined_bytes: Mapped[int | None] = mapped_column(BigInteger)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    measured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SchedulerEviction(Base, IdMixin):
    __tablename__ = "scheduler_evictions"

    capability_deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT"), index=True
    )
    requested_deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="SET NULL"), index=True
    )
    reason_code: Mapped[str] = mapped_column(String(64), index=True)
    expected_reclaimed_bytes: Mapped[int] = mapped_column(BigInteger)
    actual_reclaimed_bytes: Mapped[int | None] = mapped_column(BigInteger)
    state: Mapped[str] = mapped_column(String(32), default="planned")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditEvent(Base, IdMixin):
    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint("hash_format IN ('v1', 'v2')", name="ck_audit_event_hash_format"),
        CheckConstraint(
            "((hash_format = 'v1' AND canonical_payload IS NULL) OR "
            "(hash_format = 'v2' AND canonical_payload IS NOT NULL))",
            name="ck_audit_event_canonical_payload",
        ),
    )
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(start=1), unique=True, index=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    correlation_id: Mapped[str] = mapped_column(String(64), index=True)
    actor_type: Mapped[str] = mapped_column(String(32))
    actor_id: Mapped[str] = mapped_column(String(255))
    action: Mapped[str] = mapped_column(String(128), index=True)
    resource_type: Mapped[str] = mapped_column(String(64))
    resource_id: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(32))
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    previous_event_hash: Mapped[str | None] = mapped_column(String(64))
    event_hash: Mapped[str] = mapped_column(String(64), unique=True)
    hash_format: Mapped[str] = mapped_column(String(16), nullable=False, default="v2")
    canonical_payload: Mapped[str | None] = mapped_column(Text)


class AuditChainHead(Base):
    """Durable singleton checkpoint for detecting truncated audit history.

    The row is deliberately not an append-only event: the canonical audit writer advances it in
    the same transaction as each event. Mapper-level writes are blocked below so ordinary domain
    code cannot make a detached checkpoint update; migrations and the writer use reviewed Core SQL.
    """

    __tablename__ = "audit_chain_heads"
    __table_args__ = (
        CheckConstraint("singleton_id = 1", name="ck_audit_chain_head_singleton"),
        CheckConstraint("event_count >= 0", name="ck_audit_chain_head_count"),
        CheckConstraint("last_sequence >= 0", name="ck_audit_chain_head_sequence"),
        CheckConstraint(
            "event_count = last_sequence",
            name="ck_audit_chain_head_count_sequence",
        ),
        CheckConstraint("v2_start_sequence >= 1", name="ck_audit_chain_head_cutover"),
        CheckConstraint(
            "legacy_prefix_count = v2_start_sequence - 1",
            name="ck_audit_chain_head_prefix_count",
        ),
        CheckConstraint(
            "legacy_prefix_count <= event_count",
            name="ck_audit_chain_head_prefix_within_chain",
        ),
        CheckConstraint("hash_format = 'v2'", name="ck_audit_chain_head_hash_format"),
        CheckConstraint(
            "length(legacy_prefix_seal) = 64",
            name="ck_audit_chain_head_prefix_seal",
        ),
        CheckConstraint(
            "((event_count = 0 AND last_sequence = 0 AND last_event_hash IS NULL) OR "
            "(event_count > 0 AND last_sequence > 0 AND last_event_hash IS NOT NULL))",
            name="ck_audit_chain_head_shape",
        ),
    )

    singleton_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    last_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    last_event_hash: Mapped[str | None] = mapped_column(String(64))
    hash_format: Mapped[str] = mapped_column(String(16), nullable=False)
    v2_start_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    legacy_prefix_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    legacy_prefix_seal: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


@event.listens_for(AuditChainHead.__table__, "after_create")
def _seed_empty_audit_checkpoint(target: Any, connection: Any, **_: Any) -> None:
    """Give metadata-created test/development databases the same singleton as the migration."""

    connection.execute(
        target.insert().values(
            singleton_id=AUDIT_CHAIN_SINGLETON_ID,
            event_count=0,
            last_sequence=0,
            last_event_hash=None,
            hash_format=AUDIT_CURRENT_HASH_FORMAT,
            v2_start_sequence=1,
            legacy_prefix_count=0,
            legacy_prefix_seal=AUDIT_EMPTY_LEGACY_PREFIX_SEAL,
        )
    )


class ProjectEvaluationBinding(Base, IdMixin, TimestampMixin):
    """Typed adapter boundary between ModelForge and a project retrieval API."""

    __tablename__ = "project_evaluation_bindings"
    __table_args__ = (UniqueConstraint("project_id", name="uq_project_evaluation_binding"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    adapter_kind: Mapped[str] = mapped_column(String(64))
    endpoint: Mapped[str] = mapped_column(Text)
    current_target: Mapped[str] = mapped_column(String(128))
    shadow_target: Mapped[str | None] = mapped_column(String(128))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    configuration: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ProjectFitEvidence(Base, IdMixin):
    """Immutable project-local evidence; it never promotes a deployment."""

    __tablename__ = "project_fit_evidence"

    project_binding_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_bindings.id", ondelete="RESTRICT"), index=True
    )
    capability_deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="SET NULL"), index=True
    )
    environment: Mapped[str] = mapped_column(String(32))
    recommendation: Mapped[str] = mapped_column(String(32), index=True)
    evidence_class: Mapped[str] = mapped_column(String(32), index=True)
    engineering_integration: Mapped[str] = mapped_column(String(32))
    production_validation: Mapped[str] = mapped_column(String(48), index=True)
    production_action: Mapped[str] = mapped_column(String(32))
    case_count: Mapped[int] = mapped_column(Integer)
    metric_values: Mapped[dict[str, Any]] = mapped_column(JSON)
    critical_errors: Mapped[int] = mapped_column(Integer)
    blockers: Mapped[list[str]] = mapped_column(JSON)
    evidence_digest: Mapped[str] = mapped_column(String(64), unique=True)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class EmbeddingMigration(Base, IdMixin, TimestampMixin):
    """Control-plane record for an isolated, resumable project reindex."""

    __tablename__ = "embedding_migrations"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    source_embedding_space: Mapped[str] = mapped_column(String(255))
    target_embedding_space_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("embedding_spaces.id", ondelete="RESTRICT"), index=True
    )
    source_index_ref: Mapped[str] = mapped_column(Text)
    target_index_ref: Mapped[str] = mapped_column(Text, unique=True)
    corpus_revision: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(32), default="planned", index=True)
    total_chunks: Mapped[int] = mapped_column(Integer, default=0)
    completed_chunks: Mapped[int] = mapped_column(Integer, default=0)
    failed_chunks: Mapped[int] = mapped_column(Integer, default=0)
    retried_chunks: Mapped[int] = mapped_column(Integer, default=0)
    batch_size: Mapped[int] = mapped_column(Integer)
    concurrency: Mapped[int] = mapped_column(Integer)
    priority: Mapped[str] = mapped_column(String(32), default="background")
    preflight_evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    progress_evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    validation_evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    operational_metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    evaluation_eligibility: Mapped[bool] = mapped_column(Boolean, default=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EvaluationSuite(Base, IdMixin, TimestampMixin):
    __tablename__ = "evaluation_suites"
    __table_args__ = (UniqueConstraint("project_id", "key", name="uq_evaluation_suite_key"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    key: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)


class CapabilityEvaluationSuite(Base, IdMixin):
    """Immutable modality-specific suite definition; payload fixtures stay outside the DB."""

    __tablename__ = "capability_evaluation_suites"
    __table_args__ = (
        UniqueConstraint(
            "capability_contract_id", "key", "revision", name="uq_capability_eval_suite"
        ),
        UniqueConstraint("definition_digest", name="uq_capability_eval_definition_digest"),
    )

    capability_contract_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_contracts.id", ondelete="RESTRICT"), index=True
    )
    key: Mapped[str] = mapped_column(String(128))
    evaluation_type: Mapped[str] = mapped_column(String(32), index=True)
    revision: Mapped[str] = mapped_column(String(128))
    dataset_revision: Mapped[str] = mapped_column(String(128))
    definition_digest: Mapped[str] = mapped_column(String(64))
    metric_definitions: Mapped[dict[str, Any]] = mapped_column(JSON)
    case_definitions: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    thresholds: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class CapabilityEvaluationRun(Base, IdMixin):
    """Typed metric evidence for one exact capability deployment and suite."""

    __tablename__ = "capability_evaluation_runs"
    __table_args__ = (UniqueConstraint("evidence_digest", name="uq_capability_eval_evidence"),)

    suite_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_evaluation_suites.id", ondelete="RESTRICT"), index=True
    )
    capability_deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(32), index=True)
    metric_values: Mapped[dict[str, float]] = mapped_column(JSON)
    case_results: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    resource_metrics: Mapped[dict[str, float]] = mapped_column(JSON)
    environment_fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    evidence_digest: Mapped[str] = mapped_column(String(64))
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EvaluationSuiteRevision(Base, IdMixin):
    __tablename__ = "evaluation_suite_revisions"
    __table_args__ = (
        UniqueConstraint("suite_id", "revision", name="uq_evaluation_suite_revision"),
        UniqueConstraint("definition_digest", name="uq_evaluation_revision_digest"),
    )

    suite_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_suites.id", ondelete="RESTRICT"), index=True
    )
    revision: Mapped[str] = mapped_column(String(128))
    dataset_revision: Mapped[str] = mapped_column(String(128))
    definition_digest: Mapped[str] = mapped_column(String(64))
    metrics: Mapped[list[str]] = mapped_column(JSON)
    top_k: Mapped[int] = mapped_column(Integer)
    retrieval_settings: Mapped[dict[str, Any]] = mapped_column(JSON)
    thresholds: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class EvaluationCase(Base, IdMixin):
    __tablename__ = "evaluation_cases"
    __table_args__ = (
        UniqueConstraint("suite_revision_id", "case_key", name="uq_evaluation_case_key"),
    )

    suite_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_suite_revisions.id", ondelete="RESTRICT"), index=True
    )
    case_key: Mapped[str] = mapped_column(String(128))
    query: Mapped[str] = mapped_column(Text)
    relevant_chunk_ids: Mapped[list[str]] = mapped_column(JSON)
    relevant_document_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    relevance_grades: Mapped[dict[str, int]] = mapped_column(JSON, default=dict)
    label_provenance: Mapped[dict[str, Any]] = mapped_column(JSON)
    critical: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    review_status: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class EvaluationRun(Base, IdMixin):
    __tablename__ = "evaluation_runs"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    suite_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_suite_revisions.id", ondelete="RESTRICT"), index=True
    )
    target_kind: Mapped[str] = mapped_column(String(32))
    target_index_ref: Mapped[str] = mapped_column(Text)
    embedding_space_ref: Mapped[str] = mapped_column(String(255))
    capability_deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(32), default="planned", index=True)
    corpus_revision: Mapped[str] = mapped_column(String(128))
    retrieval_config_digest: Mapped[str] = mapped_column(String(64))
    environment_fingerprint: Mapped[dict[str, Any]] = mapped_column(JSON)
    environment_digest: Mapped[str] = mapped_column(String(64), index=True)
    expected_cases: Mapped[int] = mapped_column(Integer)
    completed_cases: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    aggregate_metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EvaluationCaseResult(Base, IdMixin):
    __tablename__ = "evaluation_case_results"
    __table_args__ = (UniqueConstraint("run_id", "case_id", name="uq_evaluation_case_result"),)

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_runs.id", ondelete="RESTRICT"), index=True
    )
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_cases.id", ondelete="RESTRICT"), index=True
    )
    ranked_results: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    relevant_results: Mapped[list[str]] = mapped_column(JSON)
    first_relevant_rank: Mapped[int | None] = mapped_column(Integer)
    metrics: Mapped[dict[str, float]] = mapped_column(JSON)
    latency_ms: Mapped[float] = mapped_column()
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RetrievalCandidatePool(Base, IdMixin):
    """Immutable IDs-and-scores-only retrieval input for a reranking comparison."""

    __tablename__ = "retrieval_candidate_pools"
    __table_args__ = (
        UniqueConstraint(
            "evaluation_case_id",
            "source_index_ref",
            "fingerprint",
            name="uq_candidate_pool_case_source_fingerprint",
        ),
        UniqueConstraint("fingerprint"),
        CheckConstraint(
            "candidate_count > 0 AND candidate_count <= 40", name="ck_candidate_pool_count"
        ),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    suite_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_suite_revisions.id", ondelete="RESTRICT"), index=True
    )
    evaluation_case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_cases.id", ondelete="RESTRICT"), index=True
    )
    source_embedding_space: Mapped[str] = mapped_column(String(255))
    source_index_ref: Mapped[str] = mapped_column(Text)
    corpus_revision: Mapped[str] = mapped_column(String(128))
    retrieval_config_digest: Mapped[str] = mapped_column(String(64))
    candidate_count: Mapped[int] = mapped_column(Integer)
    ordered_candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class RetrievalPipelineIdentity(Base, IdMixin):
    __tablename__ = "retrieval_pipeline_identities"
    __table_args__ = (
        UniqueConstraint("identity_digest"),
        CheckConstraint("candidate_k > 0 AND candidate_k <= 40", name="ck_pipeline_candidate_k"),
        CheckConstraint("output_k > 0 AND output_k <= candidate_k", name="ck_pipeline_output_k"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    embedding_space_ref: Mapped[str] = mapped_column(String(255))
    sparse_config_digest: Mapped[str] = mapped_column(String(64))
    fusion_config_digest: Mapped[str] = mapped_column(String(64))
    reranker_deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT"), index=True
    )
    reranker_config_digest: Mapped[str | None] = mapped_column(String(64))
    candidate_k: Mapped[int] = mapped_column(Integer)
    output_k: Mapped[int] = mapped_column(Integer)
    identity_digest: Mapped[str] = mapped_column(String(64), unique=True)
    configuration: Mapped[dict[str, Any]] = mapped_column(JSON)
    migration_class: Mapped[str] = mapped_column(String(32), default="transparent")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class RerankingEvaluationRun(Base, IdMixin):
    __tablename__ = "reranking_evaluation_runs"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    suite_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_suite_revisions.id", ondelete="RESTRICT"), index=True
    )
    pipeline_identity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("retrieval_pipeline_identities.id", ondelete="RESTRICT"), index=True
    )
    control_pipeline_identity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("retrieval_pipeline_identities.id", ondelete="RESTRICT")
    )
    reranker_deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(32), default="planned", index=True)
    corpus_revision: Mapped[str] = mapped_column(String(128))
    candidate_pool_set_fingerprint: Mapped[str] = mapped_column(String(64))
    environment_fingerprint: Mapped[dict[str, Any]] = mapped_column(JSON)
    environment_digest: Mapped[str] = mapped_column(String(64))
    expected_cases: Mapped[int] = mapped_column(Integer)
    completed_cases: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    aggregate_metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    latency_metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RerankingCaseResult(Base, IdMixin):
    __tablename__ = "reranking_case_results"
    __table_args__ = (UniqueConstraint("run_id", "case_id", name="uq_reranking_case_result"),)

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reranking_evaluation_runs.id", ondelete="RESTRICT"), index=True
    )
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_cases.id", ondelete="RESTRICT"), index=True
    )
    candidate_pool_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("retrieval_candidate_pools.id", ondelete="RESTRICT"), index=True
    )
    ranked_results: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    relevant_results: Mapped[list[str]] = mapped_column(JSON)
    first_relevant_rank: Mapped[int | None] = mapped_column(Integer)
    metrics: Mapped[dict[str, float]] = mapped_column(JSON)
    retrieval_latency_ms: Mapped[float] = mapped_column()
    rerank_latency_ms: Mapped[float] = mapped_column()
    total_latency_ms: Mapped[float] = mapped_column()
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DiscoveryCandidateAssessment(Base, IdMixin):
    __tablename__ = "discovery_candidate_assessments"

    model_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("models.id", ondelete="RESTRICT"), index=True
    )
    upstream_snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("upstream_snapshots.id", ondelete="RESTRICT"), index=True
    )
    candidate_key: Mapped[str] = mapped_column(String(128))
    repository_id: Mapped[str] = mapped_column(String(255))
    resolved_commit_sha: Mapped[str] = mapped_column(String(64))
    artifact_evidence: Mapped[dict[str, Any]] = mapped_column(JSON)
    security_state: Mapped[dict[str, Any]] = mapped_column(JSON)
    license_state: Mapped[dict[str, Any]] = mapped_column(JSON)
    gpu_fit: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(32), index=True)
    rationale: Mapped[str] = mapped_column(Text)
    evidence_fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class EvaluationComparison(Base, IdMixin):
    __tablename__ = "evaluation_comparisons"
    __table_args__ = (
        UniqueConstraint("baseline_run_id", "candidate_run_id", name="uq_evaluation_comparison"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    baseline_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_runs.id", ondelete="RESTRICT"), index=True
    )
    candidate_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_runs.id", ondelete="RESTRICT"), index=True
    )
    comparability: Mapped[str] = mapped_column(String(32))
    comparability_evidence: Mapped[dict[str, Any]] = mapped_column(JSON)
    metric_deltas: Mapped[dict[str, float]] = mapped_column(JSON)
    improved_cases: Mapped[int] = mapped_column(Integer)
    unchanged_cases: Mapped[int] = mapped_column(Integer)
    regressed_cases: Mapped[int] = mapped_column(Integer)
    critical_regressions: Mapped[int] = mapped_column(Integer)
    case_comparisons: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    promotion_eligibility: Mapped[str] = mapped_column(String(32))
    eligibility_evidence: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ModelComparison(Base, IdMixin):
    __tablename__ = "model_comparisons"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    capability_contract_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_contracts.id", ondelete="RESTRICT"), index=True
    )
    suite_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_suite_revisions.id", ondelete="RESTRICT"), index=True
    )
    current_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_runs.id", ondelete="RESTRICT")
    )
    title: Mapped[str] = mapped_column(String(255))
    candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    comparability: Mapped[str] = mapped_column(String(32))
    evidence_fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AdvisorPolicy(Base, IdMixin, TimestampMixin):
    __tablename__ = "advisor_policies"

    key: Mapped[str] = mapped_column(String(128), unique=True)
    required_evidence_level: Mapped[str] = mapped_column(String(8), default="A")
    critical_regression_hard_block: Mapped[bool] = mapped_column(Boolean, default=True)
    maximum_latency_p95_regression_ratio: Mapped[float] = mapped_column(default=1.0)
    minimum_metric_deltas: Mapped[dict[str, float]] = mapped_column(JSON, default=dict)
    require_verified_supply_chain: Mapped[bool] = mapped_column(Boolean, default=True)
    require_runtime_fit: Mapped[bool] = mapped_column(Boolean, default=True)
    rationale: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)


class AdvisorRecommendation(Base, IdMixin):
    __tablename__ = "advisor_recommendations"

    comparison_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_comparisons.id", ondelete="RESTRICT"), index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    capability_contract_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_contracts.id", ondelete="RESTRICT"), index=True
    )
    policy_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("advisor_policies.id", ondelete="RESTRICT")
    )
    candidate_key: Mapped[str] = mapped_column(String(128))
    current_deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT")
    )
    candidate_deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT")
    )
    current_embedding_space: Mapped[str] = mapped_column(String(255))
    candidate_embedding_space: Mapped[str | None] = mapped_column(String(255))
    target_kind: Mapped[str] = mapped_column(String(32), default="embedding_deployment")
    current_pipeline_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("retrieval_pipeline_identities.id", ondelete="RESTRICT")
    )
    candidate_pipeline_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("retrieval_pipeline_identities.id", ondelete="RESTRICT")
    )
    verdict: Mapped[str] = mapped_column(String(64), index=True)
    confidence: Mapped[str] = mapped_column(String(16))
    evidence_level: Mapped[str] = mapped_column(String(8))
    quality_deltas: Mapped[dict[str, float]] = mapped_column(JSON)
    latency_deltas: Mapped[dict[str, Any]] = mapped_column(JSON)
    resource_deltas: Mapped[dict[str, Any]] = mapped_column(JSON)
    migration_impact: Mapped[dict[str, Any]] = mapped_column(JSON)
    security_state: Mapped[dict[str, Any]] = mapped_column(JSON)
    key_improvements: Mapped[list[str]] = mapped_column(JSON)
    blockers: Mapped[list[str]] = mapped_column(JSON)
    policy_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    evidence_fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dismissed_by: Mapped[str | None] = mapped_column(String(255))
    dismissal_reason: Mapped[str | None] = mapped_column(Text)


Index("ix_deployments_channel_status", Deployment.channel, Deployment.status)
Index("ix_migrations_binding_status", Migration.project_binding_id, Migration.status)
Index(
    "ix_benchmark_runs_deployment_completed", BenchmarkRun.deployment_id, BenchmarkRun.completed_at
)
Index("ix_benchmark_runs_actor_subject", BenchmarkRun.actor_subject)
Index(
    "ix_benchmark_runs_capability_deployment_completed",
    BenchmarkRun.capability_deployment_id,
    BenchmarkRun.completed_at,
)
Index(
    "ix_capability_deployments_contract_channel_status",
    CapabilityDeployment.capability_contract_id,
    CapabilityDeployment.channel,
    CapabilityDeployment.status,
)
Index(
    "ix_serving_jobs_node_status_priority",
    ServingJob.compute_node_id,
    ServingJob.status,
    ServingJob.priority,
)
Index(
    "ix_gateway_requests_client_created",
    GatewayRequest.service_client_id,
    GatewayRequest.created_at,
)


class LifecycleSubject(Base, IdMixin, TimestampMixin):
    __tablename__ = "lifecycle_subjects"
    __table_args__ = (
        UniqueConstraint(
            "target_type", "target_ref", "environment", name="uq_lifecycle_subject_target"
        ),
        CheckConstraint("version >= 1", name="ck_lifecycle_subject_version"),
    )

    target_type: Mapped[str] = mapped_column(String(48), index=True)
    target_ref: Mapped[str] = mapped_column(String(255), index=True)
    environment: Mapped[str] = mapped_column(String(32), index=True)
    state: Mapped[str] = mapped_column(String(48), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    superseded_by_ref: Mapped[str | None] = mapped_column(String(255))


class LifecyclePolicyRevision(Base, IdMixin):
    __tablename__ = "lifecycle_policy_revisions"
    __table_args__ = (
        UniqueConstraint("key", "revision", name="uq_lifecycle_policy_revision"),
        UniqueConstraint("fingerprint", name="uq_lifecycle_policy_fingerprint"),
    )

    key: Mapped[str] = mapped_column(String(128), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    scope: Mapped[str] = mapped_column(String(48), index=True)
    requirements: Mapped[dict[str, Any]] = mapped_column(JSON)
    fingerprint: Mapped[str] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class LifecycleApprovalRequest(Base, IdMixin):
    __tablename__ = "lifecycle_approval_requests"
    __table_args__ = (CheckConstraint("version >= 1", name="ck_lifecycle_approval_version"),)

    policy_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lifecycle_policy_revisions.id", ondelete="RESTRICT"), index=True
    )
    subject_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("lifecycle_subjects.id", ondelete="RESTRICT"), index=True
    )
    target_type: Mapped[str] = mapped_column(String(48), index=True)
    target_ref: Mapped[str] = mapped_column(String(255), index=True)
    environment: Mapped[str] = mapped_column(String(32), index=True)
    requested_transition: Mapped[str] = mapped_column(String(48))
    evidence_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    evidence_fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    blockers: Mapped[list[str]] = mapped_column(JSON, default=list)
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    requested_by: Mapped[str] = mapped_column(String(255))
    approved_by: Mapped[str | None] = mapped_column(String(255))
    reason: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    stale_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class LifecycleApprovalEvidence(Base):
    __tablename__ = "lifecycle_approval_evidence"

    approval_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lifecycle_approval_requests.id", ondelete="RESTRICT"), primary_key=True
    )
    evidence_type: Mapped[str] = mapped_column(String(64), primary_key=True)
    evidence_ref: Mapped[str] = mapped_column(String(255), primary_key=True, index=True)
    evidence_digest: Mapped[str] = mapped_column(String(64))


class LifecyclePromotionPlan(Base, IdMixin):
    __tablename__ = "lifecycle_promotion_plans"
    __table_args__ = (
        UniqueConstraint("plan_fingerprint", name="uq_lifecycle_plan_fingerprint"),
        CheckConstraint("version >= 1", name="ck_lifecycle_plan_version"),
    )

    approval_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lifecycle_approval_requests.id", ondelete="RESTRICT"), index=True
    )
    subject_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lifecycle_subjects.id", ondelete="RESTRICT"), index=True
    )
    current_state: Mapped[str] = mapped_column(String(48))
    desired_state: Mapped[str] = mapped_column(String(48))
    migration_class: Mapped[str] = mapped_column(String(32), index=True)
    candidate_deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("capability_deployments.id", ondelete="RESTRICT"), index=True
    )
    rollback_target_ref: Mapped[str] = mapped_column(String(255))
    project_consumers: Mapped[list[str]] = mapped_column(JSON, default=list)
    affected_identities: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    impact_analysis: Mapped[dict[str, Any]] = mapped_column(JSON)
    migration_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("embedding_migrations.id", ondelete="RESTRICT"), index=True
    )
    canary_strategy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    drain_strategy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    health_gates: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    automatic_abort_conditions: Mapped[list[str]] = mapped_column(JSON, default=list)
    plan_fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[str] = mapped_column(String(255))
    approved_by: Mapped[str | None] = mapped_column(String(255))
    immutable_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class LifecycleRollbackSnapshot(Base, IdMixin):
    __tablename__ = "lifecycle_rollback_snapshots"
    __table_args__ = (
        UniqueConstraint("promotion_plan_id", name="uq_lifecycle_rollback_plan"),
        UniqueConstraint("snapshot_digest", name="uq_lifecycle_rollback_digest"),
    )

    promotion_plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lifecycle_promotion_plans.id", ondelete="RESTRICT"), index=True
    )
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    snapshot_digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class LifecycleOperation(Base, IdMixin):
    __tablename__ = "lifecycle_operations"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_lifecycle_operation_idempotency"),
        CheckConstraint("version >= 1", name="ck_lifecycle_operation_version"),
    )

    promotion_plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lifecycle_promotion_plans.id", ondelete="RESTRICT"), index=True
    )
    stage: Mapped[str] = mapped_column(String(32), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    expected_subject_version: Mapped[int] = mapped_column(Integer)
    requester: Mapped[str] = mapped_column(String(255))
    approver: Mapped[str] = mapped_column(String(255))
    executor: Mapped[str] = mapped_column(String(255))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    rollback_duration_ms: Mapped[float | None] = mapped_column()
    version: Mapped[int] = mapped_column(Integer, default=1)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LifecycleCanaryRun(Base, IdMixin):
    __tablename__ = "lifecycle_canary_runs"
    __table_args__ = (UniqueConstraint("operation_id", name="uq_lifecycle_canary_operation"),)

    operation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lifecycle_operations.id", ondelete="RESTRICT"), index=True
    )
    mode: Mapped[str] = mapped_column(String(48))
    traffic_percent: Mapped[int] = mapped_column(Integer, default=0)
    eligible_clients: Mapped[list[str]] = mapped_column(JSON, default=list)
    eligible_projects: Mapped[list[str]] = mapped_column(JSON, default=list)
    target_request_count: Mapped[int] = mapped_column(Integer)
    thresholds: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(48), index=True)
    request_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    latency_p95_ms: Mapped[float | None] = mapped_column()
    abort_trigger: Mapped[str | None] = mapped_column(String(64))
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RetentionPolicyRevision(Base, IdMixin):
    __tablename__ = "retention_policy_revisions"
    __table_args__ = (
        UniqueConstraint("key", "revision", name="uq_retention_policy_revision"),
        UniqueConstraint("fingerprint", name="uq_retention_policy_fingerprint"),
    )

    key: Mapped[str] = mapped_column(String(128), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    minimum_rollback_days: Mapped[int] = mapped_column(Integer)
    requirements: Mapped[dict[str, Any]] = mapped_column(JSON)
    fingerprint: Mapped[str] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class LifecycleRetentionRecord(Base, IdMixin):
    __tablename__ = "lifecycle_retention_records"
    __table_args__ = (
        UniqueConstraint("target_type", "target_ref", name="uq_lifecycle_retention_target"),
    )

    policy_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("retention_policy_revisions.id", ondelete="RESTRICT"), index=True
    )
    target_type: Mapped[str] = mapped_column(String(48), index=True)
    target_ref: Mapped[str] = mapped_column(String(255), index=True)
    state: Mapped[str] = mapped_column(String(32), index=True)
    retained_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    legal_hold: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LifecycleCleanupPlan(Base, IdMixin):
    __tablename__ = "lifecycle_cleanup_plans"

    target_type: Mapped[str] = mapped_column(String(48), index=True)
    target_ref: Mapped[str] = mapped_column(String(255), index=True)
    action: Mapped[str] = mapped_column(String(48))
    dependencies: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    dependency_digest: Mapped[str] = mapped_column(String(64))
    reclaimable_bytes: Mapped[int] = mapped_column(BigInteger)
    retention_state: Mapped[str] = mapped_column(String(32))
    blockers: Mapped[list[str]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(32), index=True)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MigrationValidationPolicyRevision(Base, IdMixin):
    __tablename__ = "migration_validation_policy_revisions"
    __table_args__ = (
        UniqueConstraint("key", "revision", name="uq_migration_validation_policy_revision"),
        UniqueConstraint("fingerprint", name="uq_migration_validation_policy_fingerprint"),
    )

    key: Mapped[str] = mapped_column(String(128), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    required_completeness: Mapped[float]
    allowed_failures: Mapped[int] = mapped_column(Integer)
    required_evaluation: Mapped[bool] = mapped_column(Boolean)
    critical_regressions_allowed: Mapped[int] = mapped_column(Integer)
    maximum_latency_regression_ratio: Mapped[float | None]
    require_project_fit: Mapped[bool] = mapped_column(Boolean)
    require_external_validation: Mapped[bool] = mapped_column(Boolean)
    require_security_approved: Mapped[bool] = mapped_column(Boolean)
    allow_isolated_lab_cutover: Mapped[bool] = mapped_column(Boolean, default=False)
    fingerprint: Mapped[str] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class MigrationPlan(Base, IdMixin, TimestampMixin):
    __tablename__ = "migration_plans"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_migration_plan_idempotency"),
        UniqueConstraint("plan_fingerprint", name="uq_migration_plan_fingerprint"),
        CheckConstraint("version >= 1", name="ck_migration_plan_version"),
        CheckConstraint("generation >= 1", name="ck_migration_plan_generation"),
        CheckConstraint(
            "completed_items >= 0 AND failed_items >= 0",
            name="ck_migration_plan_progress",
        ),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    project_binding_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_bindings.id", ondelete="RESTRICT"), index=True
    )
    capability_contract_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("capability_contracts.id", ondelete="RESTRICT"), index=True
    )
    migration_class: Mapped[str] = mapped_column(String(32), index=True)
    environment: Mapped[str] = mapped_column(String(32), index=True)
    adapter: Mapped[dict[str, Any]] = mapped_column(JSON)
    source_identity: Mapped[dict[str, Any]] = mapped_column(JSON)
    target_identity: Mapped[dict[str, Any]] = mapped_column(JSON)
    source_data_target: Mapped[str] = mapped_column(Text)
    target_shadow_target: Mapped[str] = mapped_column(Text, unique=True)
    source_space_ref: Mapped[str] = mapped_column(String(255))
    target_space_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("embedding_spaces.id", ondelete="RESTRICT"), index=True
    )
    corpus_revision: Mapped[str] = mapped_column(String(128), index=True)
    migration_policy_revision: Mapped[str] = mapped_column(String(128))
    validation_policy_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_validation_policy_revisions.id", ondelete="RESTRICT"), index=True
    )
    lifecycle_approval_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lifecycle_approval_requests.id", ondelete="RESTRICT"), index=True
    )
    promotion_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("lifecycle_promotion_plans.id", ondelete="RESTRICT"), index=True
    )
    rollback_target_ref: Mapped[str] = mapped_column(Text)
    total_expected_items: Mapped[int] = mapped_column(Integer)
    batch_size: Mapped[int] = mapped_column(Integer)
    max_in_flight_batches: Mapped[int] = mapped_column(Integer)
    concurrency: Mapped[int] = mapped_column(Integer)
    priority: Mapped[str] = mapped_column(String(32), default="BACKGROUND")
    target_storage: Mapped[dict[str, Any]] = mapped_column(JSON)
    shadow_policy: Mapped[dict[str, Any]] = mapped_column(JSON)
    cutover_policy: Mapped[dict[str, Any]] = mapped_column(JSON)
    rollback_retention_days: Mapped[int] = mapped_column(Integer)
    environment_fingerprint: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    created_by: Mapped[str] = mapped_column(String(255))
    irreversible: Mapped[bool] = mapped_column(Boolean, default=False)
    schema_steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    state: Mapped[str] = mapped_column(String(48), default="PLANNED", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    generation: Mapped[int] = mapped_column(BigInteger, default=1)
    plan_fingerprint: Mapped[str] = mapped_column(String(64))
    approval_fingerprint: Mapped[str] = mapped_column(String(64))
    completed_items: Mapped[int] = mapped_column(Integer, default=0)
    failed_items: Mapped[int] = mapped_column(Integer, default=0)
    retryable_items: Mapped[int] = mapped_column(Integer, default=0)
    permanent_failed_items: Mapped[int] = mapped_column(Integer, default=0)
    last_cursor: Mapped[str | None] = mapped_column(String(255))
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class MigrationBatchCheckpoint(Base, IdMixin):
    __tablename__ = "migration_batch_checkpoints"
    __table_args__ = (
        UniqueConstraint(
            "migration_plan_id", "batch_number", "generation", name="uq_migration_batch"
        ),
    )

    migration_plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_plans.id", ondelete="RESTRICT"), index=True
    )
    batch_number: Mapped[int] = mapped_column(Integer)
    generation: Mapped[int] = mapped_column(BigInteger)
    cursor_start: Mapped[str] = mapped_column(String(255))
    cursor_end: Mapped[str] = mapped_column(String(255))
    item_count: Mapped[int] = mapped_column(Integer)
    completed_items: Mapped[int] = mapped_column(Integer, default=0)
    failed_items: Mapped[int] = mapped_column(Integer, default=0)
    retryable_items: Mapped[int] = mapped_column(Integer, default=0)
    permanent_failed_items: Mapped[int] = mapped_column(Integer, default=0)
    item_fingerprint: Mapped[str] = mapped_column(String(64))
    result_fingerprint: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="PLANNED", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[float | None]
    error_code: Mapped[str | None] = mapped_column(String(64))
    bounded_errors: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MigrationValidationSnapshot(Base, IdMixin):
    __tablename__ = "migration_validation_snapshots"
    __table_args__ = (
        UniqueConstraint("snapshot_fingerprint", name="uq_migration_validation_snapshot"),
    )

    migration_plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_plans.id", ondelete="RESTRICT"), index=True
    )
    validation_policy_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_validation_policy_revisions.id", ondelete="RESTRICT"), index=True
    )
    generation: Mapped[int] = mapped_column(BigInteger)
    expected_count: Mapped[int] = mapped_column(Integer)
    actual_count: Mapped[int] = mapped_column(Integer)
    missing_count: Mapped[int] = mapped_column(Integer)
    duplicate_count: Mapped[int] = mapped_column(Integer)
    malformed_count: Mapped[int] = mapped_column(Integer)
    non_finite_count: Mapped[int] = mapped_column(Integer)
    wrong_dimension_count: Mapped[int] = mapped_column(Integer)
    content_hash_mismatch_count: Mapped[int] = mapped_column(Integer)
    wrong_space_count: Mapped[int] = mapped_column(Integer)
    index_schema_matches: Mapped[bool] = mapped_column(Boolean)
    distance_metric_matches: Mapped[bool] = mapped_column(Boolean)
    payload_integrity: Mapped[bool] = mapped_column(Boolean)
    target_fingerprint: Mapped[str] = mapped_column(String(64))
    evaluation_run_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    comparable: Mapped[bool] = mapped_column(Boolean)
    critical_regressions: Mapped[int] = mapped_column(Integer)
    latency_regression_ratio: Mapped[float | None]
    project_fit_eligible: Mapped[bool] = mapped_column(Boolean)
    external_validation_satisfied: Mapped[bool] = mapped_column(Boolean)
    security_approved: Mapped[bool] = mapped_column(Boolean)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    snapshot_fingerprint: Mapped[str] = mapped_column(String(64))
    passed: Mapped[bool] = mapped_column(Boolean, index=True)
    technical_cutover_eligible: Mapped[bool] = mapped_column(Boolean)
    project_promotion_eligible: Mapped[bool] = mapped_column(Boolean)
    blockers: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class MigrationShadowSession(Base, IdMixin):
    __tablename__ = "migration_shadow_sessions"

    migration_plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_plans.id", ondelete="RESTRICT"), index=True
    )
    generation: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(32), index=True)
    request_count: Mapped[int] = mapped_column(Integer)
    source_error_count: Mapped[int] = mapped_column(Integer)
    target_error_count: Mapped[int] = mapped_column(Integer)
    source_latency_p95_ms: Mapped[float]
    target_latency_p95_ms: Mapped[float]
    critical_regressions: Mapped[int] = mapped_column(Integer)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON)
    evidence_refs: Mapped[list[str]] = mapped_column(JSON, default=list)
    result_fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MigrationRollbackSnapshot(Base, IdMixin):
    __tablename__ = "migration_rollback_snapshots"
    __table_args__ = (
        UniqueConstraint("migration_plan_id", name="uq_migration_rollback_plan"),
        UniqueConstraint("snapshot_fingerprint", name="uq_migration_rollback_fingerprint"),
    )

    migration_plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_plans.id", ondelete="RESTRICT"), index=True
    )
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    snapshot_fingerprint: Mapped[str] = mapped_column(String(64))
    retain_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class MigrationCutoverOperation(Base, IdMixin):
    __tablename__ = "migration_cutover_operations"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_migration_cutover_idempotency"),)

    migration_plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_plans.id", ondelete="RESTRICT"), index=True
    )
    stage: Mapped[str] = mapped_column(String(32), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    generation: Mapped[int] = mapped_column(BigInteger)
    expected_plan_version: Mapped[int] = mapped_column(Integer)
    source_before: Mapped[str] = mapped_column(Text)
    target_after: Mapped[str] = mapped_column(Text)
    external_state_fingerprint: Mapped[str] = mapped_column(String(64))
    health_evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    switch_duration_ms: Mapped[float | None]
    rollback_duration_ms: Mapped[float | None]
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MigrationEvent(Base, IdMixin):
    __tablename__ = "migration_events"

    migration_plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_plans.id", ondelete="RESTRICT"), index=True
    )
    operation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("migration_cutover_operations.id", ondelete="RESTRICT"), index=True
    )
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    before_state: Mapped[str | None] = mapped_column(String(48))
    after_state: Mapped[str | None] = mapped_column(String(48))
    actor: Mapped[str] = mapped_column(String(255))
    policy_revision: Mapped[str] = mapped_column(String(128))
    evidence_refs: Mapped[list[str]] = mapped_column(JSON, default=list)
    reason: Mapped[str] = mapped_column(Text)
    source_identity: Mapped[dict[str, Any]] = mapped_column(JSON)
    target_identity: Mapped[dict[str, Any]] = mapped_column(JSON)
    generation: Mapped[int] = mapped_column(BigInteger)
    change_id: Mapped[str] = mapped_column(String(128), index=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class ArtifactLocationRemovalRecord(Base, IdMixin):
    __tablename__ = "artifact_location_removal_records"

    artifact_location_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("artifact_locations.id", ondelete="RESTRICT"), index=True
    )
    cleanup_plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lifecycle_cleanup_plans.id", ondelete="RESTRICT"), index=True
    )
    prior_status: Mapped[str] = mapped_column(String(32))
    prior_observed_sha256: Mapped[str | None] = mapped_column(String(64))
    prior_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    removed_by: Mapped[str] = mapped_column(String(255))
    removed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LifecycleEvent(Base, IdMixin):
    __tablename__ = "lifecycle_events"

    event_type: Mapped[str] = mapped_column(String(64), index=True)
    object_type: Mapped[str] = mapped_column(String(48), index=True)
    object_ref: Mapped[str] = mapped_column(String(255), index=True)
    from_state: Mapped[str | None] = mapped_column(String(48))
    to_state: Mapped[str | None] = mapped_column(String(48))
    actor: Mapped[str] = mapped_column(String(255))
    actor_role: Mapped[str] = mapped_column(String(32))
    policy_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("lifecycle_policy_revisions.id", ondelete="RESTRICT"), index=True
    )
    evidence_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    reason: Mapped[str] = mapped_column(Text)
    change_id: Mapped[str] = mapped_column(String(64), index=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


Index(
    "uq_capability_deployment_one_production_stable",
    CapabilityDeployment.capability_contract_id,
    unique=True,
    postgresql_where=(
        CapabilityDeployment.production.is_(True) & (CapabilityDeployment.status == "stable")
    ),
    sqlite_where=(
        CapabilityDeployment.production.is_(True) & (CapabilityDeployment.status == "stable")
    ),
)

Index(
    "uq_migration_one_production_active",
    MigrationPlan.project_id,
    MigrationPlan.capability_contract_id,
    unique=True,
    postgresql_where=(
        (MigrationPlan.environment == "PRODUCTION")
        & MigrationPlan.state.not_in(["CUTOVER_COMMITTED", "ROLLED_BACK", "FAILED", "CANCELLED"])
    ),
    sqlite_where=(
        (MigrationPlan.environment == "PRODUCTION")
        & MigrationPlan.state.not_in(["CUTOVER_COMMITTED", "ROLLED_BACK", "FAILED", "CANCELLED"])
    ),
)


@event.listens_for(AuditEvent, "before_insert", propagate=True)
def _prevent_noncanonical_audit_insert(*_: Any, **__: Any) -> None:
    raise ValueError("audit events are owned by the canonical audit writer")


@event.listens_for(AuditEvent, "before_update", propagate=True)
@event.listens_for(AuditEvent, "before_delete", propagate=True)
def _prevent_audit_mutation(*_: Any, **__: Any) -> None:
    raise ValueError("audit events are append-only")


@event.listens_for(AuditChainHead, "before_insert", propagate=True)
@event.listens_for(AuditChainHead, "before_update", propagate=True)
@event.listens_for(AuditChainHead, "before_delete", propagate=True)
def _prevent_detached_audit_checkpoint_mutation(*_: Any, **__: Any) -> None:
    raise ValueError("the audit checkpoint is owned by the canonical audit writer")


def _append_canonical_audit_event(
    session: Session,
    *,
    event_id: uuid.UUID,
    occurred_at: datetime,
    correlation_id: str,
    actor_type: str,
    actor_id: str,
    action: str,
    resource_type: str,
    resource_id: str | None,
    outcome: str,
    details: dict[str, Any],
    previous_event_hash: str | None,
    expected_event_count: int,
    expected_last_sequence: int,
    expected_last_event_hash: str | None,
    expected_hash_format: str,
    expected_v2_start_sequence: int,
    expected_legacy_prefix_count: int,
    expected_legacy_prefix_seal: str,
) -> AuditEvent:
    """Insert one canonical v2 event and advance the exact predecessor by CAS.

    This is an operation, not a transferable capability: callers can request only one canonical
    append. The function constructs both exact Core statements itself and never accepts arbitrary
    SQL, a delete operation, a checkpoint replacement or a reusable authorization marker.
    """

    if not isinstance(details, dict):
        raise TypeError("canonical audit details must be an object")
    if expected_event_count != expected_last_sequence:
        raise ValueError("canonical audit append requires a coherent predecessor count")
    if expected_hash_format != AUDIT_CURRENT_HASH_FORMAT:
        raise ValueError("canonical audit append requires the current hash format")
    if expected_legacy_prefix_count != expected_v2_start_sequence - 1:
        raise ValueError("canonical audit append requires a coherent legacy cutover")
    if previous_event_hash != expected_last_event_hash:
        raise ValueError("canonical audit append previous hash does not match the checkpoint")

    sequence = expected_last_sequence + 1
    connection = session.connection()
    current = connection.execute(
        select(
            AuditChainHead.event_count,
            AuditChainHead.last_sequence,
            AuditChainHead.last_event_hash,
            AuditChainHead.hash_format,
            AuditChainHead.v2_start_sequence,
            AuditChainHead.legacy_prefix_count,
            AuditChainHead.legacy_prefix_seal,
        ).where(AuditChainHead.singleton_id == AUDIT_CHAIN_SINGLETON_ID)
    ).one_or_none()
    expected_head = (
        expected_event_count,
        expected_last_sequence,
        expected_last_event_hash,
        expected_hash_format,
        expected_v2_start_sequence,
        expected_legacy_prefix_count,
        expected_legacy_prefix_seal,
    )
    if current is None or tuple(current) != expected_head:
        session.rollback()
        raise RuntimeError("audit checkpoint changed before canonical append")

    if connection.dialect.name == "postgresql":
        try:
            returned = connection.execute(
                sa_text(POSTGRES_APPEND_AUDIT_SQL),
                {
                    "event_id": str(event_id),
                    "occurred_at": occurred_at,
                    "correlation_id": correlation_id,
                    "actor_type": actor_type,
                    "actor_id": actor_id,
                    "action": action,
                    "resource_type": resource_type,
                    "resource_id": resource_id,
                    "outcome": outcome,
                    "details_json": json.dumps(details, sort_keys=True, separators=(",", ":")),
                    "expected_event_count": expected_event_count,
                    "expected_last_sequence": expected_last_sequence,
                    "expected_last_event_hash": expected_last_event_hash,
                    "expected_hash_format": expected_hash_format,
                    "expected_v2_start_sequence": expected_v2_start_sequence,
                    "expected_legacy_prefix_count": expected_legacy_prefix_count,
                    "expected_legacy_prefix_seal": expected_legacy_prefix_seal,
                },
            ).one()
            if (
                str(returned.event_id) != str(event_id)
                or int(returned.sequence) != sequence
            ):
                raise RuntimeError("PostgreSQL audit append returned an unexpected identity")
            session.get(AuditChainHead, AUDIT_CHAIN_SINGLETON_ID, populate_existing=True)
            audit_event = session.get(AuditEvent, event_id, populate_existing=True)
            if audit_event is None:
                raise RuntimeError("PostgreSQL canonical audit append could not be reloaded")
            return audit_event
        except Exception:
            session.rollback()
            raise

    payload, canonical_payload, event_hash = canonical_audit_payload_text_and_hash(
        correlation_id=correlation_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        outcome=outcome,
        details=details,
        previous_event_hash=previous_event_hash,
        hash_format=AUDIT_CURRENT_HASH_FORMAT,
        event_id=event_id,
        occurred_at=occurred_at,
    )

    canonical_statement: Any | None = None
    try:
        canonical_statement = insert(AuditEvent).values(
            id=event_id,
            occurred_at=occurred_at,
            hash_format=AUDIT_CURRENT_HASH_FORMAT,
            canonical_payload=canonical_payload,
            sequence=sequence,
            event_hash=event_hash,
            **payload,
        )
        connection.execute(canonical_statement)
        predicates = [
            AuditChainHead.singleton_id == AUDIT_CHAIN_SINGLETON_ID,
            AuditChainHead.event_count == expected_event_count,
            AuditChainHead.last_sequence == expected_last_sequence,
            AuditChainHead.hash_format == expected_hash_format,
            AuditChainHead.v2_start_sequence == expected_v2_start_sequence,
            AuditChainHead.legacy_prefix_count == expected_legacy_prefix_count,
            AuditChainHead.legacy_prefix_seal == expected_legacy_prefix_seal,
        ]
        if expected_last_event_hash is None:
            predicates.append(AuditChainHead.last_event_hash.is_(None))
        else:
            predicates.append(AuditChainHead.last_event_hash == expected_last_event_hash)
        canonical_statement = (
            update(AuditChainHead)
            .where(and_(*predicates))
            .values(
                event_count=expected_event_count + 1,
                last_sequence=sequence,
                last_event_hash=event_hash,
                updated_at=occurred_at,
            )
        )
        result = connection.execute(canonical_statement)
        if getattr(result, "rowcount", None) != 1:
            raise RuntimeError(
                "audit checkpoint compare-and-set failed; refusing a detached event append"
            )
        session.get(AuditChainHead, AUDIT_CHAIN_SINGLETON_ID, populate_existing=True)
        audit_event = session.get(AuditEvent, event_id, populate_existing=True)
        if audit_event is None:  # pragma: no cover - insert succeeded in this transaction
            raise RuntimeError("canonical audit insert could not be reloaded")
        return audit_event
    except Exception:
        session.rollback()
        raise


def _install_audit_dml_boundary() -> None:
    """Install the ordinary application Session/Connection audit-mutation boundary.

    The canonical operation has no closure containing a token, permit registry or helper that an
    importer can steal. Guards instead require the exact statement object that is currently owned
    by the canonical append frame and the expected Insert/Update operation type. Engines built by
    ``modelforge_api.db`` are guarded even without a Session; independently constructed Alembic or
    admin Engines remain outside this defense-in-depth layer. PostgreSQL permissions and triggers,
    not Python frame inspection, are the production authority.
    """

    from weakref import WeakKeyDictionary, ref

    from modelforge_api.persistence.runtime_engine import is_application_connection

    tracked: WeakKeyDictionary[Connection, Any] = WeakKeyDictionary()
    canonical_append_code = _append_canonical_audit_event.__code__

    def is_active_canonical_statement(
        statement: Any, targets: frozenset[str]
    ) -> bool:
        if targets == frozenset({"audit_events"}):
            expected_type: type[Any] = Insert
        elif targets == frozenset({"audit_chain_heads"}):
            expected_type = Update
        else:
            return False
        if not isinstance(statement, expected_type):
            return False
        frame: Any = sys._getframe(1)
        while frame is not None:
            if frame.f_code is canonical_append_code:
                return frame.f_locals.get("canonical_statement") is statement
            frame = frame.f_back
        return False

    def session_after_begin(
        session: Session, _transaction: Any, connection: Connection
    ) -> None:
        tracked[connection] = ref(session)

    def session_after_transaction_end(session: Session, transaction: Any) -> None:
        if transaction.parent is not None:
            return
        for connection, owner in list(tracked.items()):
            if owner() is session:
                tracked.pop(connection, None)

    def session_before_execute(execute_state: Any) -> None:
        targets = _protected_audit_dml_targets(execute_state.statement)
        if targets:
            names = ", ".join(sorted(targets))
            raise ValueError(f"audit DML for {names} is owned by the canonical audit writer")

    def connection_before_execute(
        connection: Connection,
        clauseelement: Any,
        _multiparams: Any,
        _params: Any,
        _execution_options: Any,
    ) -> None:
        targets = _protected_audit_dml_targets(clauseelement)
        if not targets or (
            connection not in tracked and not is_application_connection(connection)
        ):
            return
        if is_active_canonical_statement(clauseelement, targets):
            return
        names = ", ".join(sorted(targets))
        raise ValueError(f"audit DML for {names} is blocked on an application session connection")

    def connection_before_cursor_execute(
        connection: Connection,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        context: Any,
        _executemany: bool,
    ) -> None:
        invoked_statement = getattr(context, "invoked_statement", None)
        targets = _textual_audit_dml_targets(statement)
        if (
            targets
            and invoked_statement is not None
            and not isinstance(invoked_statement, TextClause)
            and _leading_sql_token(statement) == ("word", "select")
            and not _protected_audit_dml_targets(invoked_statement)
        ):
            # A compiled SQLAlchemy SELECT can contain arbitrary named SQL functions. The
            # procedural default-deny applies to raw TextClause/driver SQL; structured statements
            # are classified from their expression tree.
            return
        if not targets or (
            connection not in tracked and not is_application_connection(connection)
        ):
            return
        if is_active_canonical_statement(invoked_statement, targets):
            return
        names = ", ".join(sorted(targets))
        raise ValueError(f"raw audit DML for {names} is blocked on a session connection")

    def connection_after_cursor_execute(
        connection: Connection,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        context: Any,
        _executemany: bool,
    ) -> None:
        """Roll back protected SQL introduced by a later retval listener."""

        invoked_statement = getattr(context, "invoked_statement", None)
        targets = _textual_audit_dml_targets(statement)
        if (
            targets
            and invoked_statement is not None
            and not isinstance(invoked_statement, TextClause)
            and _leading_sql_token(statement) == ("word", "select")
            and not _protected_audit_dml_targets(invoked_statement)
        ):
            return
        if not targets or (
            connection not in tracked and not is_application_connection(connection)
        ):
            return
        if is_active_canonical_statement(invoked_statement, targets):
            return
        names = ", ".join(sorted(targets))
        connection.rollback()
        raise ValueError(
            f"executed audit DML for {names} was rolled back on an application connection"
        )

    event.listen(Session, "after_begin", session_after_begin)
    event.listen(Session, "after_transaction_end", session_after_transaction_end)
    event.listen(Session, "do_orm_execute", session_before_execute)
    event.listen(Engine, "before_execute", connection_before_execute)
    event.listen(Engine, "before_cursor_execute", connection_before_cursor_execute)
    event.listen(Engine, "after_cursor_execute", connection_after_cursor_execute)


_install_audit_dml_boundary()
del _install_audit_dml_boundary


@event.listens_for(LifecycleEvent, "before_update", propagate=True)
@event.listens_for(LifecycleEvent, "before_delete", propagate=True)
def _prevent_lifecycle_event_mutation(*_: Any, **__: Any) -> None:
    raise ValueError("lifecycle events are append-only")


class ServiceLevelIndicator(Base, IdMixin):
    __tablename__ = "service_level_indicators"

    key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    service: Mapped[str] = mapped_column(String(128), index=True)
    capability: Mapped[str | None] = mapped_column(String(128), index=True)
    measurement: Mapped[str] = mapped_column(String(32))
    valid_population: Mapped[dict[str, Any]] = mapped_column(JSON)
    success_condition: Mapped[dict[str, Any]] = mapped_column(JSON)
    default_window_seconds: Mapped[int] = mapped_column(Integer)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SLOPolicyRevision(Base, IdMixin):
    __tablename__ = "slo_policy_revisions"
    __table_args__ = (UniqueConstraint("key", "revision", name="uq_slo_policy_key_revision"),)

    key: Mapped[str] = mapped_column(String(128), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    sli_definition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("service_level_indicators.id", ondelete="RESTRICT"), index=True
    )
    objective: Mapped[float] = mapped_column()
    threshold_ms: Mapped[float | None] = mapped_column()
    rolling_window_seconds: Mapped[int] = mapped_column(Integer)
    minimum_sample_count: Mapped[int] = mapped_column(Integer)
    severity: Mapped[str] = mapped_column(String(16))
    environment: Mapped[str] = mapped_column(String(16), index=True)
    rationale: Mapped[str] = mapped_column(Text)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class SLOEvaluation(Base, IdMixin):
    __tablename__ = "slo_evaluations"
    __table_args__ = (UniqueConstraint("policy_id", "window_end", name="uq_slo_evaluation_window"),)

    policy_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("slo_policy_revisions.id", ondelete="RESTRICT"), index=True
    )
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    observed_value: Mapped[float | None] = mapped_column()
    sample_count: Mapped[int] = mapped_column(Integer)
    good_count: Mapped[int] = mapped_column(Integer)
    bad_count: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(32), index=True)
    freshness_seconds: Mapped[float | None] = mapped_column()
    allowed_bad: Mapped[float | None] = mapped_column()
    consumed_bad: Mapped[int | None] = mapped_column(Integer)
    remaining_bad: Mapped[float | None] = mapped_column()
    short_burn_rate: Mapped[float | None] = mapped_column()
    long_burn_rate: Mapped[float | None] = mapped_column()
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AlertRuleRevision(Base, IdMixin):
    __tablename__ = "alert_rule_revisions"
    __table_args__ = (UniqueConstraint("key", "revision", name="uq_alert_rule_key_revision"),)

    key: Mapped[str] = mapped_column(String(128), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    alert_type: Mapped[str] = mapped_column(String(64), index=True)
    signal: Mapped[str] = mapped_column(String(128))
    slo_policy_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("slo_policy_revisions.id", ondelete="RESTRICT"), index=True
    )
    condition: Mapped[dict[str, Any]] = mapped_column(JSON)
    pending_seconds: Mapped[int] = mapped_column(Integer)
    severity: Mapped[str] = mapped_column(String(16), index=True)
    labels: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    cooldown_seconds: Mapped[int] = mapped_column(Integer)
    recovery_condition: Mapped[dict[str, Any]] = mapped_column(JSON)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class OperationalAlert(Base, IdMixin):
    __tablename__ = "operational_alerts"

    rule_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("alert_rule_revisions.id", ondelete="RESTRICT"), index=True
    )
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    alert_type: Mapped[str] = mapped_column(String(64), index=True)
    severity: Mapped[str] = mapped_column(String(16), index=True)
    state: Mapped[str] = mapped_column(String(32), index=True)
    source: Mapped[str] = mapped_column(String(128))
    subject_type: Mapped[str] = mapped_column(String(64))
    subject_ref: Mapped[str] = mapped_column(String(255), index=True)
    summary: Mapped[str] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    firing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by: Mapped[str | None] = mapped_column(String(255))
    acknowledgement_reason: Mapped[str | None] = mapped_column(Text)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    suppressed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    occurrence_count: Mapped[int] = mapped_column(Integer, default=1)
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("operational_incidents.id", ondelete="SET NULL"), index=True
    )


class AlertHistoryEvent(Base, IdMixin):
    __tablename__ = "alert_history_events"

    alert_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("operational_alerts.id", ondelete="RESTRICT"), index=True
    )
    from_state: Mapped[str | None] = mapped_column(String(32))
    to_state: Mapped[str] = mapped_column(String(32), index=True)
    actor: Mapped[str] = mapped_column(String(255))
    reason: Mapped[str] = mapped_column(Text)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class AlertNotificationDelivery(Base, IdMixin):
    __tablename__ = "alert_notification_deliveries"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_alert_notification_idempotency"),
        CheckConstraint(
            "event_kind IN ('FIRING', 'RESOLVED', 'TEST')",
            name="ck_alert_notification_event_kind",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'DISPATCHING', 'RETRY_WAIT', 'DELIVERED', 'FAILED', 'HELD_FOR_REVIEW')",
            name="ck_alert_notification_status",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_alert_notification_attempt_count"),
    )

    alert_history_event_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("alert_history_events.id", ondelete="RESTRICT"), index=True
    )
    route_key: Mapped[str] = mapped_column(String(64), default="default")
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    event_kind: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    severity: Mapped[str | None] = mapped_column(String(16), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    claim_token_hash: Mapped[str | None] = mapped_column(String(64))
    last_http_status: Mapped[int | None] = mapped_column(Integer)
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class MaintenanceWindow(Base, IdMixin):
    __tablename__ = "maintenance_windows"

    name: Mapped[str] = mapped_column(String(255))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    matcher: Mapped[dict[str, Any]] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OperationalIncident(Base, IdMixin):
    __tablename__ = "operational_incidents"

    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    title: Mapped[str] = mapped_column(String(255))
    state: Mapped[str] = mapped_column(String(32), index=True)
    severity: Mapped[str] = mapped_column(String(16))
    root_subject_type: Mapped[str] = mapped_column(String(64))
    root_subject_ref: Mapped[str] = mapped_column(String(255))
    correlation: Mapped[str] = mapped_column(String(32), default="UNKNOWN")
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IncidentTimelineEvent(Base, IdMixin):
    __tablename__ = "incident_timeline_events"

    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("operational_incidents.id", ondelete="RESTRICT"), index=True
    )
    alert_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("operational_alerts.id", ondelete="SET NULL"), index=True
    )
    event_type: Mapped[str] = mapped_column(String(64))
    relation: Mapped[str] = mapped_column(String(32), default="RELATED")
    summary: Mapped[str] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class CapacitySnapshot(Base, IdMixin):
    __tablename__ = "capacity_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "node_id", "accelerator_id", "observed_at", name="uq_capacity_observation"
        ),
    )

    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    node_name: Mapped[str] = mapped_column(String(255))
    accelerator_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accelerators.id", ondelete="RESTRICT"), index=True
    )
    gpu_total_bytes: Mapped[int | None] = mapped_column(BigInteger)
    gpu_observed_bytes: Mapped[int | None] = mapped_column(BigInteger)
    gpu_external_bytes: Mapped[int | None] = mapped_column(BigInteger)
    gpu_managed_resident_bytes: Mapped[int | None] = mapped_column(BigInteger)
    gpu_leased_bytes: Mapped[int | None] = mapped_column(BigInteger)
    gpu_reserve_bytes: Mapped[int | None] = mapped_column(BigInteger)
    gpu_schedulable_bytes: Mapped[int | None] = mapped_column(BigInteger)
    pressure_state: Mapped[str] = mapped_column(String(16))
    system_ram_total_bytes: Mapped[int | None] = mapped_column(BigInteger)
    system_ram_available_bytes: Mapped[int | None] = mapped_column(BigInteger)
    storage_total_bytes: Mapped[int | None] = mapped_column(BigInteger)
    storage_free_bytes: Mapped[int | None] = mapped_column(BigInteger)
    availability: Mapped[str] = mapped_column(String(32))
    freshness_seconds: Mapped[float] = mapped_column()


class CapacityAggregate(Base, IdMixin):
    __tablename__ = "capacity_aggregates"
    __table_args__ = (
        UniqueConstraint("node_id", "accelerator_id", "bucket_start", name="uq_capacity_bucket"),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compute_nodes.id", ondelete="RESTRICT"), index=True
    )
    accelerator_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accelerators.id", ondelete="RESTRICT"), index=True
    )
    bucket_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    bucket_seconds: Mapped[int] = mapped_column(Integer)
    sample_count: Mapped[int] = mapped_column(Integer)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RecoveryPolicyRevision(Base, IdMixin):
    __tablename__ = "recovery_policy_revisions"
    __table_args__ = (
        UniqueConstraint("key", "revision", name="uq_recovery_policy_key_revision"),
        CheckConstraint("retention_days >= 1", name="ck_recovery_policy_retention"),
        CheckConstraint(
            "minimum_verified_backups >= 1", name="ck_recovery_policy_minimum_verified"
        ),
    )

    key: Mapped[str] = mapped_column(String(128), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(255))
    asset_class: Mapped[str] = mapped_column(String(32), index=True)
    backup_method: Mapped[str] = mapped_column(String(48))
    retention_days: Mapped[int] = mapped_column(Integer)
    minimum_verified_backups: Mapped[int] = mapped_column(Integer)
    rpo_seconds: Mapped[int | None] = mapped_column(Integer)
    rto_target_seconds: Mapped[int | None] = mapped_column(Integer)
    restore_verification: Mapped[str] = mapped_column(String(32))
    encryption_required: Mapped[bool] = mapped_column(Boolean, default=False)
    external_dependency: Mapped[bool] = mapped_column(Boolean, default=False)
    rehydration_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    secret_class: Mapped[str | None] = mapped_column(String(32))
    rationale: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class RecoveryAssetRecord(Base, IdMixin):
    """The recovery asset inventory: one row per classified state source."""

    __tablename__ = "recovery_asset_records"

    key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    asset_class: Mapped[str] = mapped_column(String(32), index=True)
    owner: Mapped[str] = mapped_column(String(128))
    location: Mapped[str] = mapped_column(Text)
    backup_method: Mapped[str] = mapped_column(String(48))
    restore_method: Mapped[str] = mapped_column(Text)
    rebuild_method: Mapped[str | None] = mapped_column(Text)
    rpo_seconds: Mapped[int | None] = mapped_column(Integer)
    readiness: Mapped[str] = mapped_column(String(32), index=True)
    dependencies: Mapped[list[str]] = mapped_column(JSON, default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    policy_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recovery_policy_revisions.id", ondelete="RESTRICT"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    policy_revision: Mapped[RecoveryPolicyRevision] = relationship()


class BackupSet(Base, IdMixin):
    """Immutable recovery snapshot identity; only lifecycle fields may change after creation."""

    __tablename__ = "backup_sets"
    __table_args__ = (
        UniqueConstraint("backup_id", name="uq_backup_set_backup_id"),
        CheckConstraint("payload_bytes >= 0", name="ck_backup_set_payload_bytes"),
    )

    backup_id: Mapped[str] = mapped_column(String(64), index=True)
    state: Mapped[str] = mapped_column(String(32), index=True, default="PLANNED")
    policy_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recovery_policy_revisions.id", ondelete="RESTRICT"), index=True
    )
    modelforge_version: Mapped[str] = mapped_column(String(64))
    modelforge_commit: Mapped[str | None] = mapped_column(String(64))
    source_repository: Mapped[str | None] = mapped_column(Text)
    source_reference: Mapped[str | None] = mapped_column(String(255))
    schema_revision: Mapped[str | None] = mapped_column(String(64), index=True)
    environment_fingerprint: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    database_identity: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    destination_root: Mapped[str] = mapped_column(Text)
    payload_relative_path: Mapped[str | None] = mapped_column(Text)
    payload_sha256: Mapped[str | None] = mapped_column(String(64))
    manifest_relative_path: Mapped[str | None] = mapped_column(Text)
    manifest_sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    included_asset_classes: Mapped[list[str]] = mapped_column(JSON, default=list)
    excluded_asset_classes: Mapped[list[str]] = mapped_column(JSON, default=list)
    payload_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    encrypted: Mapped[bool] = mapped_column(Boolean, default=False)
    encryption_algorithm: Mapped[str | None] = mapped_column(String(64))
    encryption_key_id: Mapped[str | None] = mapped_column(String(128))
    verification_details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    milestone: Mapped[str | None] = mapped_column(String(64), index=True)
    legal_hold: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    reason: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(255))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    immutable_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    policy_revision: Mapped[RecoveryPolicyRevision] = relationship()
    entries: Mapped[list[BackupManifestEntry]] = relationship(
        back_populates="backup_set", order_by="BackupManifestEntry.object_name"
    )


class BackupManifestEntry(Base, IdMixin):
    __tablename__ = "backup_manifest_entries"
    __table_args__ = (
        UniqueConstraint("backup_set_id", "object_name", name="uq_backup_manifest_object"),
        CheckConstraint("length(sha256) = 64", name="ck_backup_manifest_sha256_length"),
        CheckConstraint("size_bytes >= 0", name="ck_backup_manifest_size"),
    )

    backup_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("backup_sets.id", ondelete="CASCADE"), index=True
    )
    logical_asset_type: Mapped[str] = mapped_column(String(64), index=True)
    object_name: Mapped[str] = mapped_column(String(255))
    relative_path: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    source_generation: Mapped[str] = mapped_column(String(128))
    schema_version: Mapped[str | None] = mapped_column(String(64))
    dependency_refs: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    backup_set: Mapped[BackupSet] = relationship(back_populates="entries")


class RestorePlan(Base, IdMixin):
    __tablename__ = "restore_plans"
    __table_args__ = (UniqueConstraint("fingerprint", name="uq_restore_plan_fingerprint"),)

    backup_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("backup_sets.id", ondelete="RESTRICT"), index=True
    )
    mode: Mapped[str] = mapped_column(String(32), index=True)
    state: Mapped[str] = mapped_column(String(32), index=True, default="DRAFT")
    target_environment: Mapped[str] = mapped_column(String(32), index=True)
    target_label: Mapped[str] = mapped_column(String(128))
    database_destination: Mapped[str] = mapped_column(Text)
    artifact_strategy: Mapped[str] = mapped_column(String(32))
    secret_strategy: Mapped[str] = mapped_column(String(32))
    node_strategy: Mapped[str] = mapped_column(String(32))
    expected_modelforge_version: Mapped[str | None] = mapped_column(String(64))
    preflight: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    validation_requirements: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    fingerprint: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    backup_set: Mapped[BackupSet] = relationship()


class RestoreOperation(Base, IdMixin):
    __tablename__ = "restore_operations"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_restore_operation_idempotency"),)

    plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("restore_plans.id", ondelete="RESTRICT"), index=True
    )
    backup_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("backup_sets.id", ondelete="RESTRICT"), index=True
    )
    state: Mapped[str] = mapped_column(String(48), index=True, default="PLANNED")
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    idempotency_key: Mapped[str] = mapped_column(String(64))
    preflight_result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    phase_durations: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    source_fingerprint: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    restored_fingerprint: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    fingerprint_diff: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    validation_result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    rpo_seconds: Mapped[float | None] = mapped_column()
    rto_seconds: Mapped[float | None] = mapped_column()
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    plan: Mapped[RestorePlan] = relationship()
    backup_set: Mapped[BackupSet] = relationship()


class RestoreOperationEvent(Base, IdMixin):
    """Append-only restore journal; a crashed restore is still readable after restart."""

    __tablename__ = "restore_operation_events"

    restore_operation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("restore_operations.id", ondelete="CASCADE"), index=True
    )
    from_state: Mapped[str | None] = mapped_column(String(48))
    to_state: Mapped[str] = mapped_column(String(48), index=True)
    phase: Mapped[str] = mapped_column(String(48))
    actor: Mapped[str] = mapped_column(String(255))
    reason: Mapped[str] = mapped_column(Text)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class ArtifactRecoveryOperation(Base, IdMixin):
    __tablename__ = "artifact_recovery_operations"

    restore_operation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("restore_operations.id", ondelete="SET NULL"), index=True
    )
    artifact_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("artifact_sets.id", ondelete="RESTRICT"), index=True
    )
    model_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_revisions.id", ondelete="RESTRICT"), index=True
    )
    recovery_class: Mapped[str] = mapped_column(String(32), index=True)
    state: Mapped[str] = mapped_column(String(32), index=True, default="PLANNED")
    upstream_repository: Mapped[str | None] = mapped_column(Text)
    upstream_commit_sha: Mapped[str | None] = mapped_column(String(64))
    target_storage_root_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("storage_roots.id", ondelete="RESTRICT"), index=True
    )
    expected_files: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    verified_files: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    bytes_total: Mapped[int] = mapped_column(BigInteger, default=0)
    bytes_recovered: Mapped[int] = mapped_column(BigInteger, default=0)
    download_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("download_plans.id", ondelete="SET NULL"), index=True
    )
    artifact_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("artifact_jobs.id", ondelete="SET NULL"), index=True
    )
    lineage: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    duration_seconds: Mapped[float | None] = mapped_column()
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(255))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


@event.listens_for(RestoreOperationEvent, "before_update", propagate=True)
@event.listens_for(RestoreOperationEvent, "before_delete", propagate=True)
def _prevent_restore_event_mutation(*_: Any, **__: Any) -> None:
    raise ValueError("restore operation events are append-only")


@event.listens_for(BackupManifestEntry, "before_update", propagate=True)
def _prevent_manifest_entry_mutation(*_: Any, **__: Any) -> None:
    raise ValueError("backup manifest entries are immutable once written")


@event.listens_for(MigrationEvent, "before_update", propagate=True)
@event.listens_for(MigrationEvent, "before_delete", propagate=True)
def _prevent_migration_event_mutation(*_: Any, **__: Any) -> None:
    raise ValueError("migration events are append-only")


IMMUTABLE_FIELDS: dict[type[Base], frozenset[str]] = {
    RecoveryPolicyRevision: frozenset(
        {
            "key",
            "revision",
            "asset_class",
            "backup_method",
            "retention_days",
            "minimum_verified_backups",
            "rpo_seconds",
            "rto_target_seconds",
            "restore_verification",
            "encryption_required",
            "external_dependency",
            "rehydration_allowed",
            "secret_class",
            "fingerprint",
            "created_by",
        }
    ),
    BackupSet: frozenset(
        {
            "backup_id",
            "policy_revision_id",
            "modelforge_version",
            "modelforge_commit",
            "source_repository",
            "source_reference",
            "schema_revision",
            "environment_fingerprint",
            "database_identity",
            "destination_root",
            "payload_relative_path",
            "payload_sha256",
            "manifest_relative_path",
            "manifest_sha256",
            "included_asset_classes",
            "excluded_asset_classes",
            "payload_bytes",
            "encrypted",
            "encryption_algorithm",
            "encryption_key_id",
            "created_by",
        }
    ),
    MigrationValidationPolicyRevision: frozenset(
        {
            "key",
            "revision",
            "required_completeness",
            "allowed_failures",
            "required_evaluation",
            "critical_regressions_allowed",
            "maximum_latency_regression_ratio",
            "require_project_fit",
            "require_external_validation",
            "require_security_approved",
            "allow_isolated_lab_cutover",
            "fingerprint",
            "created_by",
        }
    ),
    MigrationPlan: frozenset(
        {
            "project_id",
            "project_binding_id",
            "capability_contract_id",
            "migration_class",
            "environment",
            "adapter",
            "source_identity",
            "target_identity",
            "source_data_target",
            "target_shadow_target",
            "source_space_ref",
            "target_space_id",
            "corpus_revision",
            "migration_policy_revision",
            "validation_policy_revision_id",
            "lifecycle_approval_id",
            "promotion_plan_id",
            "rollback_target_ref",
            "total_expected_items",
            "batch_size",
            "max_in_flight_batches",
            "concurrency",
            "priority",
            "target_storage",
            "shadow_policy",
            "cutover_policy",
            "rollback_retention_days",
            "environment_fingerprint",
            "idempotency_key",
            "created_by",
            "irreversible",
            "schema_steps",
            "plan_fingerprint",
            "approval_fingerprint",
        }
    ),
    MigrationValidationSnapshot: frozenset(
        {
            "migration_plan_id",
            "validation_policy_revision_id",
            "generation",
            "expected_count",
            "actual_count",
            "missing_count",
            "duplicate_count",
            "malformed_count",
            "non_finite_count",
            "wrong_dimension_count",
            "content_hash_mismatch_count",
            "wrong_space_count",
            "index_schema_matches",
            "distance_metric_matches",
            "payload_integrity",
            "target_fingerprint",
            "evaluation_run_ids",
            "comparable",
            "critical_regressions",
            "latency_regression_ratio",
            "project_fit_eligible",
            "external_validation_satisfied",
            "security_approved",
            "evidence",
            "snapshot_fingerprint",
            "passed",
            "technical_cutover_eligible",
            "project_promotion_eligible",
            "blockers",
        }
    ),
    MigrationRollbackSnapshot: frozenset(
        {"migration_plan_id", "snapshot", "snapshot_fingerprint", "retain_until"}
    ),
    LifecyclePolicyRevision: frozenset(
        {"key", "revision", "scope", "requirements", "fingerprint", "created_by"}
    ),
    RetentionPolicyRevision: frozenset(
        {
            "key",
            "revision",
            "minimum_rollback_days",
            "requirements",
            "fingerprint",
            "created_by",
        }
    ),
    LifecycleRollbackSnapshot: frozenset({"promotion_plan_id", "snapshot", "snapshot_digest"}),
    LifecyclePromotionPlan: frozenset(
        {
            "approval_request_id",
            "subject_id",
            "current_state",
            "desired_state",
            "migration_class",
            "candidate_deployment_id",
            "rollback_target_ref",
            "project_consumers",
            "affected_identities",
            "impact_analysis",
            "migration_id",
            "canary_strategy",
            "drain_strategy",
            "health_gates",
            "automatic_abort_conditions",
            "plan_fingerprint",
            "created_by",
        }
    ),
    ModelRevision: frozenset(
        {"model_id", "upstream_revision", "resolved_commit_sha", "metadata_snapshot"}
    ),
    ModelArtifact: frozenset(
        {"revision_id", "filename", "artifact_type", "serialization_format", "sha256", "size_bytes"}
    ),
    DerivedArtifact: frozenset(
        {
            "source_artifact_id",
            "revision_id",
            "filename",
            "artifact_type",
            "transformation_type",
            "sha256",
            "size_bytes",
            "quantization",
            "derivation_tool",
            "derivation_tool_version",
            "derivation_arguments",
            "environment_snapshot",
        }
    ),
    RuntimeProfile: frozenset(
        {
            "runtime_environment_id",
            "artifact_set_id",
            "version",
            "runtime_type",
            "runtime_version",
            "runtime_image_digest",
            "artifact_sha256",
            "quantization",
            "context_policy",
            "concurrency",
            "gpu_memory_policy",
            "launch_arguments",
            "environment_constraints",
            "trust_remote_code",
            "network_egress",
            "dtype",
            "modality",
            "device_policy",
            "health_contract",
            "profile_config",
            "fingerprint",
        }
    ),
    RuntimeEnvironment: frozenset(
        {
            "adapter",
            "runtime_version",
            "image_repository",
            "image_digest",
            "python_version",
            "cuda_runtime_version",
            "package_versions",
            "supported_model_types",
            "supported_formats",
            "supported_modalities",
            "network_policy",
            "fingerprint",
        }
    ),
    CapabilityContract: frozenset(
        {"capability_id", "version", "input_schema", "output_schema", "contract", "upgrade_class"}
    ),
    ProductionExecutionApproval: frozenset(
        {
            "deployment_candidate_id",
            "capability_contract_id",
            "artifact_set_id",
            "runtime_profile_id",
            "compute_node_id",
            "deployment_config",
            "supply_chain_evidence",
            "evidence_fingerprint",
            "approved_by",
            "reason",
        }
    ),
    EmbeddingSpace: frozenset(
        {
            "capability_contract_id",
            "artifact_set_id",
            "runtime_profile_id",
            "identity_digest",
            "dimension",
            "normalized",
            "migration_class",
            "identity_facts",
        }
    ),
    CapabilityResourceEnvelope: frozenset(
        {
            "capability_deployment_id",
            "runtime_probe_id",
            "accelerator_kind",
            "accelerator_uuid",
            "environment_fingerprint",
            "concurrency",
            "batch_size",
            "max_sequence_length",
            "baseline_vram_bytes",
            "resident_vram_bytes",
            "peak_vram_bytes",
            "required_vram_bytes",
            "cold_load_time_ms",
            "inference_latency_ms",
            "evidence",
        }
    ),
    BenchmarkSuite: frozenset(
        {"key", "revision", "capability_contract_id", "dataset_revision", "definition"}
    ),
    EvaluationSuiteRevision: frozenset(
        {
            "suite_id",
            "revision",
            "dataset_revision",
            "definition_digest",
            "metrics",
            "top_k",
            "retrieval_settings",
            "thresholds",
        }
    ),
    EvaluationCase: frozenset(
        {
            "suite_revision_id",
            "case_key",
            "query",
            "relevant_chunk_ids",
            "relevant_document_ids",
            "relevance_grades",
            "label_provenance",
            "critical",
            "review_status",
        }
    ),
    RetrievalCandidatePool: frozenset(
        {
            "project_id",
            "suite_revision_id",
            "evaluation_case_id",
            "source_embedding_space",
            "source_index_ref",
            "corpus_revision",
            "retrieval_config_digest",
            "candidate_count",
            "ordered_candidates",
            "fingerprint",
        }
    ),
    RetrievalPipelineIdentity: frozenset(
        {
            "project_id",
            "embedding_space_ref",
            "sparse_config_digest",
            "fusion_config_digest",
            "reranker_deployment_id",
            "reranker_config_digest",
            "candidate_k",
            "output_k",
            "identity_digest",
            "configuration",
            "migration_class",
        }
    ),
    DiscoveryCandidateAssessment: frozenset(
        {
            "model_id",
            "upstream_snapshot_id",
            "candidate_key",
            "repository_id",
            "resolved_commit_sha",
            "artifact_evidence",
            "security_state",
            "license_state",
            "gpu_fit",
            "status",
            "rationale",
            "evidence_fingerprint",
        }
    ),
    ArtifactSet: frozenset(
        {
            "revision_id",
            "snapshot_id",
            "variant_key",
            "selected_paths",
            "total_size_bytes",
            "file_count",
        }
    ),
    DownloadPlan: frozenset(
        {
            "artifact_set_id",
            "compute_node_id",
            "storage_root_id",
            "repository_id",
            "resolved_commit_sha",
            "total_size_bytes",
            "file_count",
            "idempotency_key",
            "preflight",
            "immutable_payload",
            "planned_at",
            "expires_at",
        }
    ),
}


def _prevent_immutable_field_changes(_mapper: Any, _connection: Any, target: Base) -> None:
    if getattr(target, "immutable_at", None) is None:
        return
    state = inspect(target)
    sealing = state.attrs["immutable_at"].history
    if sealing.has_changes() and not any(value is not None for value in sealing.deleted):
        # This is the flush that seals the record. Records built across several flushes, such as
        # a backup set that is planned, written and only then stamped, must still be sealable.
        return
    changed = [
        name for name in IMMUTABLE_FIELDS[type(target)] if state.attrs[name].history.has_changes()
    ]
    if changed:
        raise ValueError(f"immutable approved fields cannot change: {', '.join(sorted(changed))}")


for _immutable_type in IMMUTABLE_FIELDS:
    event.listen(_immutable_type, "before_update", _prevent_immutable_field_changes)


class ModelUpdateWatch(Base, IdMixin):
    __tablename__ = "model_update_watches"
    __table_args__ = (UniqueConstraint("model_id", "upstream_ref", name="uq_model_watch_ref"),)
    model_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("models.id", ondelete="RESTRICT"))
    baseline_revision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_revisions.id", ondelete="RESTRICT"))
    baseline_commit_sha: Mapped[str] = mapped_column(String(64))
    upstream_ref: Mapped[str] = mapped_column(String(255))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    check_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    check_token: Mapped[uuid.UUID | None] = mapped_column(Uuid)


class ModelUpdateNotice(Base, IdMixin):
    __tablename__ = "model_update_notices"
    __table_args__ = (
        UniqueConstraint("watch_id", "candidate_commit_sha", name="uq_model_notice_commit"),
        CheckConstraint("status IN ('new', 'dismissed')", name="ck_model_notice_status"),
    )
    watch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_update_watches.id", ondelete="RESTRICT"))
    model_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("models.id", ondelete="RESTRICT"))
    baseline_commit_sha: Mapped[str] = mapped_column(String(64))
    candidate_revision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_revisions.id", ondelete="RESTRICT"))
    candidate_commit_sha: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="new")
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SelectedModelComparison(Base, IdMixin, TimestampMixin):
    """One explicitly delegated current/candidate comparison; no implicit replay."""

    __tablename__ = "selected_model_comparisons"
    __table_args__ = (
        UniqueConstraint("project_binding_id", "idempotency_key", name="uq_selected_comparison_key"),
        Index("uq_selected_comparison_active_binding", "project_binding_id", unique=True,
              postgresql_where=sa_text("status IN ('pending', 'running', 'cancel_requested')"),
              sqlite_where=sa_text("status IN ('pending', 'running', 'cancel_requested')")),
        CheckConstraint("status IN ('pending', 'running', 'cancel_requested', 'completed', 'failed', 'cancelled', 'interrupted')", name="ck_selected_comparison_status"),
        CheckConstraint("expected_cases BETWEEN 1 AND 100", name="ck_selected_comparison_cases"),
        CheckConstraint("current_completed_cases BETWEEN 0 AND expected_cases AND candidate_completed_cases BETWEEN 0 AND expected_cases", name="ck_selected_comparison_progress"),
        CheckConstraint("version > 0", name="ck_selected_comparison_version"),
        CheckConstraint("current_deployment_id <> candidate_deployment_id", name="ck_selected_comparison_distinct_targets"),
    )
    project_binding_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("project_bindings.id", ondelete="RESTRICT"))
    consumer_client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_clients.id", ondelete="RESTRICT"))
    suite_revision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evaluation_suite_revisions.id", ondelete="RESTRICT"))
    current_deployment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("capability_deployments.id", ondelete="RESTRICT"))
    candidate_deployment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("capability_deployments.id", ondelete="RESTRICT"))
    candidate_route_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("capability_experiment_routes.id", ondelete="RESTRICT"))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
    actor_id: Mapped[str] = mapped_column(String(128))
    pins: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(32), default="pending")
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    current_completed_cases: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    candidate_completed_cases: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    expected_cases: Mapped[int] = mapped_column(Integer)
    claim_token_hash: Mapped[str | None] = mapped_column(String(64))
    claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    result_digest: Mapped[str | None] = mapped_column(String(64))
    baseline_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("evaluation_runs.id", ondelete="RESTRICT"))
    candidate_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("evaluation_runs.id", ondelete="RESTRICT"))
    evaluation_comparison_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("evaluation_comparisons.id", ondelete="RESTRICT"))
