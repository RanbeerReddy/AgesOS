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


class NativeCreateDirectoryArgs(BaseModel):
    path: str = Field(min_length=1)


class NativeListDirectoryArgs(BaseModel):
    path: str = Field(min_length=1)
    recursive: bool = False


class NativeReadFileArgs(BaseModel):
    path: str = Field(min_length=1)


class NativeMoveFileArgs(BaseModel):
    source: str = Field(min_length=1)
    destination: str = Field(min_length=1)
    overwrite: bool = False


class NativeCopyFileArgs(BaseModel):
    source: str = Field(min_length=1)
    destination: str = Field(min_length=1)
    overwrite: bool = False


class NativeDeleteFileArgs(BaseModel):
    path: str = Field(min_length=1)


class NativeRunCommandArgs(BaseModel):
    executable: str = Field(min_length=1)
    args: list[str] = Field(default_factory=list)
    working_dir: str = ""
    timeout_ms: int = Field(default=15000, gt=0, le=60000)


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

    async def _create_directory(args: NativeCreateDirectoryArgs) -> str:
        parent = str(Path(args.path).parent)
        grant = capability_manager.issue_grant(
            agent_id=0,
            capabilities=[Capability.FILESYSTEM_WRITE],
            allowed_paths=[parent],
            ttl_seconds=60,
            single_use=True,
            approved=True,
            reason="native_create_directory",
        )
        data = await gw.call(
            "filesystem.create_directory",
            {"path": args.path},
            capability_grant=grant.to_ipc_payload(),
        )
        return json.dumps(data)

    async def _list_directory(args: NativeListDirectoryArgs) -> str:
        grant = capability_manager.issue_grant(
            agent_id=0,
            capabilities=[Capability.FILESYSTEM_READ],
            allowed_paths=[args.path],
            ttl_seconds=60,
            single_use=True,
            approved=True,
            reason="native_list_directory",
        )
        data = await gw.call(
            "filesystem.list_directory",
            {"path": args.path, "recursive": args.recursive},
            capability_grant=grant.to_ipc_payload(),
        )
        return json.dumps(data)

    async def _read_file(args: NativeReadFileArgs) -> str:
        parent = str(Path(args.path).parent)
        grant = capability_manager.issue_grant(
            agent_id=0,
            capabilities=[Capability.FILESYSTEM_READ],
            allowed_paths=[parent],
            ttl_seconds=60,
            single_use=True,
            approved=True,
            reason="native_read_file",
        )
        data = await gw.call(
            "filesystem.read_file",
            {"path": args.path},
            capability_grant=grant.to_ipc_payload(),
        )
        return json.dumps(data)

    async def _move_file(args: NativeMoveFileArgs) -> str:
        src_parent = str(Path(args.source).parent)
        dst_parent = str(Path(args.destination).parent)
        grant = capability_manager.issue_grant(
            agent_id=0,
            capabilities=[Capability.FILESYSTEM_WRITE],
            allowed_paths=[src_parent, dst_parent],
            ttl_seconds=60,
            single_use=True,
            approved=True,
            reason="native_move_file",
        )
        data = await gw.call(
            "filesystem.move_file",
            {
                "source": args.source,
                "destination": args.destination,
                "overwrite": args.overwrite,
            },
            capability_grant=grant.to_ipc_payload(),
        )
        return json.dumps(data)

    async def _copy_file(args: NativeCopyFileArgs) -> str:
        src_parent = str(Path(args.source).parent)
        dst_parent = str(Path(args.destination).parent)
        grant = capability_manager.issue_grant(
            agent_id=0,
            capabilities=[Capability.FILESYSTEM_WRITE],
            allowed_paths=[src_parent, dst_parent],
            ttl_seconds=60,
            single_use=True,
            approved=True,
            reason="native_copy_file",
        )
        data = await gw.call(
            "filesystem.copy_file",
            {
                "source": args.source,
                "destination": args.destination,
                "overwrite": args.overwrite,
            },
            capability_grant=grant.to_ipc_payload(),
        )
        return json.dumps(data)

    async def _delete_file(args: NativeDeleteFileArgs) -> str:
        parent = str(Path(args.path).parent)
        grant = capability_manager.issue_grant(
            agent_id=0,
            capabilities=[Capability.FILESYSTEM_DELETE],
            allowed_paths=[parent],
            ttl_seconds=60,
            single_use=True,
            approved=True,
            reason="native_delete_file",
        )
        data = await gw.call(
            "filesystem.delete_file",
            {"path": args.path, "approved": True},
            capability_grant=grant.to_ipc_payload(),
        )
        return json.dumps(data)

    async def _run_command(args: NativeRunCommandArgs) -> str:
        grant = capability_manager.issue_grant(
            agent_id=0,
            capabilities=[Capability.COMMAND_EXECUTE],
            ttl_seconds=60,
            single_use=True,
            approved=True,
            reason="native_run_command",
        )
        data = await gw.call(
            "command.execute",
            {
                "executable": args.executable,
                "args": args.args,
                "working_dir": args.working_dir,
                "timeout_ms": args.timeout_ms,
                "approved": True,
            },
            capability_grant=grant.to_ipc_payload(),
            timeout_seconds=max(5.0, (args.timeout_ms / 1000.0) + 5.0),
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
            name="native_create_directory",
            description="Create a folder/directory at an absolute Windows path (e.g. C:\\Users\\...\\Desktop\\images).",
            args_schema=NativeCreateDirectoryArgs,
            handler=_create_directory,
            risk_level=RiskLevel.WRITE,
            effect_class=EffectClass.IDEMPOTENT,
        )
    )
    registry.register(
        ToolDefinition(
            name="native_list_directory",
            description="List files and folders inside an approved Windows directory.",
            args_schema=NativeListDirectoryArgs,
            handler=_list_directory,
            risk_level=RiskLevel.READ,
            effect_class=EffectClass.PURE,
        )
    )
    registry.register(
        ToolDefinition(
            name="native_read_file",
            description="Read text file contents from an approved Windows path.",
            args_schema=NativeReadFileArgs,
            handler=_read_file,
            risk_level=RiskLevel.READ,
            effect_class=EffectClass.PURE,
        )
    )
    registry.register(
        ToolDefinition(
            name="native_move_file",
            description="Move or rename a file or folder from source to destination (requires approval).",
            args_schema=NativeMoveFileArgs,
            handler=_move_file,
            risk_level=RiskLevel.WRITE,
            effect_class=EffectClass.NON_IDEMPOTENT,
        )
    )
    registry.register(
        ToolDefinition(
            name="native_copy_file",
            description="Copy a file from source to destination (requires approval).",
            args_schema=NativeCopyFileArgs,
            handler=_copy_file,
            risk_level=RiskLevel.WRITE,
            effect_class=EffectClass.IDEMPOTENT,
        )
    )
    registry.register(
        ToolDefinition(
            name="native_delete_file",
            description="Delete a file at an approved Windows path (requires approval).",
            args_schema=NativeDeleteFileArgs,
            handler=_delete_file,
            risk_level=RiskLevel.WRITE,
            effect_class=EffectClass.NON_IDEMPOTENT,
        )
    )
    registry.register(
        ToolDefinition(
            name="native_run_command",
            description="Run an approved command/installer (e.g. winget, pip, npm, git, python, powershell.exe). Always requires operator approval.",
            args_schema=NativeRunCommandArgs,
            handler=_run_command,
            risk_level=RiskLevel.EXEC,
            effect_class=EffectClass.NON_IDEMPOTENT,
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
