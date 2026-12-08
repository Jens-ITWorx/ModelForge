"""Deployment-owned, hash-only human identities; independent of machine credentials."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, ValidationError


class OperatorIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    credential_id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
    subject: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._@-]{0,127}$")
    role: Literal["viewer", "operator", "admin"]
    token_sha256: str = Field(pattern=r"^[0-9a-f]{64}$", repr=False)
    expires_at: AwareDatetime


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate identity field")
        result[key] = value
    return result


@lru_cache(maxsize=8)
def parse_operator_identities(document: str) -> tuple[OperatorIdentity, ...]:
    """Bound and validate once per deployment snapshot; never echo rejected input."""
    try:
        if len(document) > 65_536:
            raise ValueError("Identity document too large")
        payload = json.loads(document, object_pairs_hook=_unique_object)
        if not isinstance(payload, list) or not 1 <= len(payload) <= 100:
            raise ValueError("Identity list required")
        identities = TypeAdapter(tuple[OperatorIdentity, ...]).validate_python(payload)
        identifiers: set[str] = set()
        digests: set[str] = set()
        roles: dict[str, str] = {}
        for identity in identities:
            if (
                identity.subject == "legacy-operator"
                or identity.credential_id in identifiers
                or identity.token_sha256 in digests
                or roles.get(identity.subject, identity.role) != identity.role
            ):
                raise ValueError("Ambiguous identity configuration")
            identifiers.add(identity.credential_id)
            digests.add(identity.token_sha256)
            roles[identity.subject] = identity.role
        return identities
    except (ValueError, TypeError, ValidationError, RecursionError) as exc:
        raise ValueError("Invalid operator identities; use the documented hash-only format") from exc
