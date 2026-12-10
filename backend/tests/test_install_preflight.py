import importlib.util
import json
import socket
import sys
from pathlib import Path

import pytest

from modelforge_api.services import startup_validation

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("install_preflight", ROOT / "scripts/preflight.py")
assert spec and spec.loader
preflight = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = preflight
spec.loader.exec_module(preflight)


def test_published_ports_must_bind_and_are_released() -> None:
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        port = str(occupied.getsockname()[1])
        (blocked,) = preflight.check_ports([("web", "127.0.0.1", port)], required=True)
        assert not blocked.ok and blocked.fatal
    first, second = preflight.check_ports(
        [("api", "127.0.0.1", port), ("web", "127.0.0.1", port)], required=True
    )
    assert first.ok and not second.ok
    (available,) = preflight.check_ports([("web", "127.0.0.1", port)], required=True)
    assert available.ok


def test_production_uses_only_composed_api_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").touch()
    (tmp_path / ".env.example").touch()
    monkeypatch.setattr(preflight, "ROOT", tmp_path)
    monkeypatch.setenv("MODELFORGE_ENV", "development")
    monkeypatch.setenv("MODELFORGE_MIGRATION_DATABASE_URL", "owner-only")
    monkeypatch.setenv("MODELFORGE_OPERATOR_API_KEY", "host-only" * 6)
    monkeypatch.setattr(
        startup_validation,
        "_validate_writable_root",
        lambda *_: pytest.fail("host preflight probed container storage"),
    )
    environment = {
        "MODELFORGE_ENV": "production",
        "MODELFORGE_DATABASE_URL": "postgresql://modelforge_runtime:fixture@postgres/modelforge",
        "MODELFORGE_REDIS_URL": "redis://redis:6379/0",
        "MODELFORGE_BACKUP_ENCRYPTION_KEY": "aGVsbG8=",
        "MODELFORGE_CORS_ORIGINS": "https://console.example.test",
    }

    def render(*args: str, timeout: int) -> tuple[int, str]:
        assert timeout > 0
        assert str(tmp_path / "docker-compose.production.yml") in args
        assert str(tmp_path / ".env") in args
        return 0, json.dumps({"services": {"api": {"environment": environment}}})

    monkeypatch.setattr(preflight, "run", render)
    checks = preflight.check_configuration(True)
    assert "MODELFORGE_OPERATOR_API_KEY" in {item.name for item in checks if not item.ok}
    assert "MODELFORGE_MIGRATION_DATABASE_URL" not in {item.name for item in checks}

    environment.update(
        MODELFORGE_OPERATOR_API_KEY="generated-test-key" * 3,
        MODELFORGE_BACKUP_ENCRYPTION_KEY="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
    )
    assert all(item.ok for item in preflight.check_configuration(True))


def test_failed_compose_render_keeps_values_out_of_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (".env", ".env.example"):
        (tmp_path / name).touch()
    monkeypatch.setattr(preflight, "ROOT", tmp_path)
    monkeypatch.setattr(preflight, "run", lambda *_, **__: (1, "sensitive-fixture"))
    checks = preflight.check_configuration(True)
    assert checks[-1].fatal and not checks[-1].ok
    assert "sensitive-fixture" not in repr(checks)
