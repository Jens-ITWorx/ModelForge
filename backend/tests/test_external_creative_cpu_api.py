from __future__ import annotations

from fastapi.routing import APIRoute

from modelforge_api.api.authorization import (
    AccessBoundary,
    access_boundary_for_request,
    required_capability_for_request,
)
from modelforge_api.api.routes.external_creative_cpu import creative_cpu_client, router


def api_routes() -> list[APIRoute]:
    return [route for route in router.routes if isinstance(route, APIRoute)]


def test_completion_readback_is_registered_as_capability_scoped_get() -> None:
    routes = [route for route in api_routes() if route.path.endswith("/completion")]
    assert any("GET" in route.methods for route in routes)
    path = "/api/v1/capabilities/creative.cpu.resource@1/allocations/123/completion"
    assert required_capability_for_request("GET", path) == "creative.cpu.resource@1"


def test_every_consumer_route_requires_the_exact_cpu_capability_dependency() -> None:
    consumer = [route for route in api_routes() if route.path.startswith("/api/v1/capabilities/")]
    assert {route.path for route in consumer} == {
        "/api/v1/capabilities/creative.cpu.resource@1/allocations",
        "/api/v1/capabilities/creative.cpu.resource@1/allocations/lookup",
        "/api/v1/capabilities/creative.cpu.resource@1/allocations/{allocation_id}",
        "/api/v1/capabilities/creative.cpu.resource@1/allocations/{allocation_id}/heartbeat",
        "/api/v1/capabilities/creative.cpu.resource@1/allocations/{allocation_id}/uncertain",
        "/api/v1/capabilities/creative.cpu.resource@1/allocations/{allocation_id}/completion",
        "/api/v1/capabilities/creative.cpu.resource@1/allocations/{allocation_id}/release",
    }
    for route in consumer:
        dependencies = {dependency.call for dependency in route.dependant.dependencies}
        assert creative_cpu_client in dependencies


def test_cpu_routes_are_explicitly_classified_without_broad_gpu_scope() -> None:
    examples = (
        ("POST", "/api/v1/capabilities/creative.cpu.resource@1/allocations"),
        ("GET", "/api/v1/capabilities/creative.cpu.resource@1/allocations/lookup"),
        (
            "POST",
            "/api/v1/capabilities/creative.cpu.resource@1/allocations/123/heartbeat",
        ),
        (
            "POST",
            "/api/v1/capabilities/creative.cpu.resource@1/allocations/123/completion",
        ),
    )
    for method, path in examples:
        assert access_boundary_for_request(method, path) is AccessBoundary.CAPABILITY_CLIENT
        assert required_capability_for_request(method, path) == "creative.cpu.resource@1"
    assert required_capability_for_request(
        "POST", "/api/v1/capabilities/creative.resource@1/allocations"
    ) == "creative.resource@1"


def test_operator_routes_are_separate_from_consumer_routes() -> None:
    operator_paths = {
        route.path for route in api_routes() if route.path.startswith("/api/v1/operator/")
    }
    assert operator_paths == {
        "/api/v1/operator/creative-cpu-resource/pools",
        "/api/v1/operator/creative-cpu-resource/resources",
        "/api/v1/operator/creative-cpu-resource/allocations",
        "/api/v1/operator/creative-cpu-resource/allocations/{allocation_id}/reconcile",
    }
