"""Native Windows 11 tools wired through ToolRegistry, PolicyEngine, and NativeGateway."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from aegisos.native.gateway import NativeGateway, native_gateway
from aegisos.security.capabilities import Capability, capability_manager
from aegisos.tools.registry import EffectClass, RiskLevel, ToolDefinition, ToolRegistry


class NativeSearchFilesArgs(BaseModel):
    root: str = Field(min_length=1)
    pattern: str = Field(default="*.py", min_length=1)
    recursive: bool = True


class NativeCreateFileArgs(BaseModel):
    path: str = Field(min_length=1)
    content: str
    overwrite: bool = True


class NativeSystemMonitorArgs(BaseModel):
    pass


def register_native_tools(
    registry: ToolRegistry,
    gateway: NativeGateway | None = None,
) -> ToolRegistry:
    gw = gateway or native_gateway

    async def _search_files(args: NativeSearchFilesArgs) -> str:
        grant = capability_manager.issue_grant(
            agent_id=0,
            capabilities=[Capability.FILESYSTEM_READ],
            allowed_paths=[args.root],
            ttl_seconds=60,
            single_use=True,
            approved=True,
            reason="native_search_files",
        )
        data = await gw.call(
            "filesystem.search_files",
            {
                "root": args.root,
                "pattern": args.pattern,
                "recursive": args.recursive,
            },
            capability_grant=grant.to_ipc_payload(),
        )
        return json.dumps(data)

    async def _create_file(args: NativeCreateFileArgs) -> str:
        parent = str(Path(args.path).parent)
        grant = capability_manager.issue_grant(
            agent_id=0,
            capabilities=[Capability.FILESYSTEM_WRITE],
            allowed_paths=[parent],
            ttl_seconds=60,
            single_use=True,
            approved=True,
            reason="native_create_file",
        )
        data = await gw.call(
            "filesystem.create_file",
            {
                "path": args.path,
                "content": args.content,
                "overwrite": args.overwrite,
            },
            capability_grant=grant.to_ipc_payload(),
        )
        return json.dumps(data)

    async def _system_monitor(_args: NativeSystemMonitorArgs) -> str:
        grant = capability_manager.issue_grant(
            agent_id=0,
            capabilities=[Capability.SYSTEM_MONITOR],
            ttl_seconds=30,
            single_use=True,
            approved=True,
            reason="native_system_monitor",
        )
        data = await gw.call(
            "system.monitor",
            {},
            capability_grant=grant.to_ipc_payload(),
        )
        return json.dumps(data)

    registry.register(
        ToolDefinition(
            name="native_search_files",
            description="Search files inside an approved Windows directory via the C++20 runtime.",
            args_schema=NativeSearchFilesArgs,
            handler=_search_files,
            risk_level=RiskLevel.READ,
            effect_class=EffectClass.PURE,
        )
    )
    registry.register(
        ToolDefinition(
            name="native_create_file",
            description="Create a file inside an approved Windows directory via the C++20 runtime.",
            args_schema=NativeCreateFileArgs,
            handler=_create_file,
            risk_level=RiskLevel.WRITE,
            effect_class=EffectClass.IDEMPOTENT,
        )
    )
    registry.register(
        ToolDefinition(
            name="native_system_monitor",
            description="Collect real Windows 11 CPU, RAM, disk, battery, and network metrics.",
            args_schema=NativeSystemMonitorArgs,
            handler=_system_monitor,
            risk_level=RiskLevel.READ,
            effect_class=EffectClass.PURE,
        )
    )
    return registry
