"""Register a protected local staging receipt without granting runtime execution."""

from __future__ import annotations

import argparse
import json
import uuid
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from modelforge_api.db import build_engine
from modelforge_api.services.ollama_import import LocalOllamaImport, OllamaImportService
from modelforge_api.services.registry import RegistryConflict


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mounted-root", type=Path, required=True)
    parser.add_argument("--storage-root-id", type=uuid.UUID, required=True)
    parser.add_argument("--manifest-digest", required=True)
    parser.add_argument("--model-key", required=True)
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--provider", required=True)
    parser.add_argument("--license-identifier", required=True)
    args = parser.parse_args()
    try:
        request = LocalOllamaImport(
            storage_root_id=args.storage_root_id,
            manifest_digest=args.manifest_digest,
            model_key=args.model_key,
            display_name=args.display_name,
            provider=args.provider,
            license_identifier=args.license_identifier,
        )
        with Session(build_engine()) as session:
            result = OllamaImportService(session, args.mounted_root).import_set(request)
        print(json.dumps(result))
    except (RegistryConflict, ValidationError, ValueError, KeyError, OSError, SQLAlchemyError):
        print(json.dumps({"status": "failed", "code": "LOCAL_ARTIFACT_IMPORT_FAILED"}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
