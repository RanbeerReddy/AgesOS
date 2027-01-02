"""Extended REST API routes for AI Providers, Native Runtime, and Capability Grants."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from aegisos.api.routes import require_operator
from aegisos.database.operations import upsert_agent_permissions
from aegisos.database.session import async_session_factory
from aegisos.llm.base import LLMProviderError
from aegisos.llm.provider import OllamaProvider, recommended_local_models
from aegisos.llm.router import provider_manager
from aegisos.native.gateway import native_gateway
from aegisos.native.ipc import NativeIpcError
from aegisos.security.capabilities import Capability, capability_manager
from aegisos.security.policy import PolicyDecision
from aegisos.security.secrets import secret_store
from aegisos.tools.builtin import default_tool_registry

extended_router = APIRouter()


class SelectProviderRequest(BaseModel):
    provider: str = Field(min_length=1)
    model: str | None = None
    privacy_local_only: bool | None = None
    auto_fallback: bool | None = None


class ConfigureNimRequest(BaseModel):
    api_key: str | None = None
    base_url: str | None = None
    model: str | None = None


class PullOllamaModelRequest(BaseModel):
    model: str = Field(min_length=1)


class IssueCapabilityRequest(BaseModel):
    agent_id: int = Field(gt=0)
    capabilities: list[Capability] = Field(min_length=1)
    allowed_paths: list[str] = Field(default_factory=list)
    ttl_seconds: int = Field(default=300, gt=0, le=86400)
    single_use: bool = False
    approved: bool = True
    reason: str = ""


@extended_router.get("/ai/providers")
async def get_ai_providers() -> dict[str, Any]:
    providers = await provider_manager.health_all()
    return {
        "active_provider": provider_manager.active_provider_name,
        "privacy_local_only": provider_manager.privacy_local_only,
        "auto_fallback": provider_manager.auto_fallback,
        "providers": providers,
        "recommended_local_models": recommended_local_models(),
    }


@extended_router.post("/ai/providers/select")
async def select_ai_provider(body: SelectProviderRequest) -> dict[str, Any]:
    if body.privacy_local_only is not None:
        provider_manager.privacy_local_only = body.privacy_local_only
    if body.auto_fallback is not None:
        provider_manager.auto_fallback = body.auto_fallback
    try:
        provider_manager.set_active_provider(body.provider, model=body.model)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except LLMProviderError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {
        "active_provider": provider_manager.active_provider_name,
        "privacy_local_only": provider_manager.privacy_local_only,
        "auto_fallback": provider_manager.auto_fallback,
    }


@extended_router.get("/ai/providers/{provider_name}/models")
async def list_provider_models(provider_name: str) -> dict[str, Any]:
    try:
        models = await provider_manager.list_models(provider_name)
        return {"provider": provider_name, "models": models}
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except LLMProviderError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@extended_router.post("/ai/providers/nvidia_nim/configure")
async def configure_nvidia_nim(
    body: ConfigureNimRequest,
    _: None = Depends(require_operator),
) -> dict[str, Any]:
    if body.api_key is not None and body.api_key.strip():
        secret_store.set_secret("nvidia_nim_api_key", body.api_key.strip())
    nim = provider_manager.get("nvidia_nim")
    if body.base_url and hasattr(nim, "base_url"):
        setattr(nim, "base_url", body.base_url.rstrip("/"))
    if body.model and hasattr(nim, "model"):
        setattr(nim, "model", body.model)
    health = await nim.health_check()
    return {
        "configured": health.configured,
        "healthy": health.healthy,
        "message": health.message,
        "base_url": health.endpoint,
        "model": health.active_model,
    }


@extended_router.post("/ai/providers/ollama/pull")
async def pull_ollama_model(
    body: PullOllamaModelRequest,
    _: None = Depends(require_operator),
) -> dict[str, Any]:
    prov = provider_manager.get("ollama")
    if not isinstance(prov, OllamaProvider):
        raise HTTPException(status_code=500, detail="Ollama provider not configured")
    last_status: dict[str, Any] = {"status": "started"}
    try:
        async for progress in prov.pull_model(body.model):
            last_status = progress
    except LLMProviderError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return {"model": body.model, "result": last_status}


@extended_router.get("/native/health")
async def get_native_health() -> dict[str, Any]:
    return await native_gateway.health_check()


@extended_router.get("/native/system")
async def get_native_system() -> dict[str, Any]:
    grant = capability_manager.issue_grant(
        agent_id=0,
        capabilities=[Capability.SYSTEM_MONITOR],
        ttl_seconds=30,
        single_use=False,
        approved=True,
        reason="system_dashboard_telemetry",
    )
    try:
        metrics = await native_gateway.call(
            "system.monitor",
            {},
            capability_grant=grant.to_ipc_payload(),
            timeout_seconds=3.0,
        )
        info = await native_gateway.call(
            "system.info",
            {},
            capability_grant=grant.to_ipc_payload(),
            timeout_seconds=3.0,
        )
        return {"connected": True, "metrics": metrics, "info": info}
    except NativeIpcError as exc:
        return {"connected": False, "error": exc.message, "error_code": exc.code}


@extended_router.get("/native/processes")
async def get_native_processes(limit: int = Query(default=40, ge=1, le=200)) -> dict[str, Any]:
    grant = capability_manager.issue_grant(
        agent_id=0,
        capabilities=[Capability.PROCESS_LIST],
        ttl_seconds=30,
        single_use=True,
        approved=True,
        reason="process_dashboard",
    )
    try:
        data = await native_gateway.call(
            "process.list",
            {"limit": limit},
            capability_grant=grant.to_ipc_payload(),
            timeout_seconds=3.0,
        )
        return {"connected": True, **data}
    except NativeIpcError as exc:
        return {"connected": False, "processes": [], "count": 0, "error": exc.message}


@extended_router.get("/security/capabilities")
async def list_capabilities(
    agent_id: int | None = Query(default=None),
    grant_status: str | None = Query(default=None, alias="status"),
) -> dict[str, Any]:
    return {
        "grants": capability_manager.list_grants(agent_id=agent_id, status=grant_status)
    }


@extended_router.post("/security/capabilities")
async def issue_capability(
    body: IssueCapabilityRequest,
    _: None = Depends(require_operator),
) -> dict[str, Any]:
    grant = capability_manager.issue_grant(
        agent_id=body.agent_id,
        capabilities=body.capabilities,
        allowed_paths=body.allowed_paths,
        ttl_seconds=body.ttl_seconds,
        single_use=body.single_use,
        approved=body.approved,
        reason=body.reason,
    )
    return {
        "grant_id": grant.grant_id,
        "agent_id": grant.agent_id,
        "capabilities": [c.value for c in grant.capabilities],
        "risk_level": grant.risk_level.value,
        "expires_at": grant.expires_at,
        "status": grant.status(),
    }


@extended_router.post("/security/capabilities/{grant_id}/revoke")
async def revoke_capability(
    grant_id: str,
    _: None = Depends(require_operator),
) -> dict[str, Any]:
    revoked = capability_manager.revoke_grant(grant_id)
    if not revoked:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grant not found")
    if native_gateway.is_connected:
        try:
            await native_gateway.call(
                "security.revoke_grant",
                {"grant_id": grant_id},
                timeout_seconds=2.0,
            )
        except NativeIpcError:
            pass
    return {"grant_id": grant_id, "revoked": True}


class AgentPermissionsRequest(BaseModel):
    permissions: dict[str, PolicyDecision]


@extended_router.get("/agents/{agent_id}/permissions")
async def get_agent_permissions(agent_id: int) -> dict[str, Any]:
    return {
        "agent_id": agent_id,
        "permissions": default_tool_registry._policy_engine.get_agent_permissions(agent_id),
        "available_tools": [
            t["function"]["name"] for t in default_tool_registry.list_tools()
        ],
    }


@extended_router.post("/agents/{agent_id}/permissions")
async def set_agent_permissions(
    agent_id: int,
    body: AgentPermissionsRequest,
    _: None = Depends(require_operator),
) -> dict[str, Any]:
    for tool_name, decision in body.permissions.items():
        default_tool_registry._policy_engine.set_permission(agent_id, tool_name, decision)
    async with async_session_factory() as session:
        await upsert_agent_permissions(
            session,
            agent_id,
            {k: v.value for k, v in body.permissions.items()},
        )
    return {
        "agent_id": agent_id,
        "permissions": default_tool_registry._policy_engine.get_agent_permissions(agent_id),
    }
