"""Native Windows 11 tools wired through ToolRegistry, PolicyEngine, and NativeGateway."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Literal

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


class NativePdfReadArgs(BaseModel):
    path: str = Field(min_length=1)
    max_pages: int = Field(default=5, gt=0, le=50)
    max_chars: int = Field(default=6000, gt=200, le=12000)


class NativePdfEditArgs(BaseModel):
    path: str = Field(min_length=1)
    action: Literal["add_text", "replace_text", "delete_pages", "extract_pages", "merge"]
    output_path: str | None = None
    page: int = Field(default=1, gt=0)
    text: str = ""
    search_text: str = ""
    x: float = 72.0
    y: float = 72.0
    font_size: float = Field(default=12.0, gt=4.0, le=72.0)
    pages: list[int] = Field(default_factory=list)
    merge_paths: list[str] = Field(default_factory=list)


class NativeListAgentsArgs(BaseModel):
    pass


class NativeDelegateTaskArgs(BaseModel):
    agent_name: str = Field(min_length=1)
    task_input: str = Field(min_length=1)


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

    async def _pdf_read(args: NativePdfReadArgs) -> str:
        import fitz

        parent = str(Path(args.path).parent)
        capability_manager.issue_grant(
            agent_id=0,
            capabilities=[Capability.FILESYSTEM_READ],
            allowed_paths=[parent],
            ttl_seconds=60,
            single_use=True,
            approved=True,
            reason="native_pdf_read",
        )

        def _extract() -> dict[str, Any]:
            doc = fitz.open(args.path)
            try:
                pages_out = []
                total_chars = 0
                truncated = False
                for idx in range(min(len(doc), args.max_pages)):
                    text = doc[idx].get_text()
                    remaining = args.max_chars - total_chars
                    if remaining <= 0:
                        truncated = True
                        break
                    if len(text) > remaining:
                        text = text[:remaining] + "\n...[truncated]"
                        truncated = True
                    pages_out.append({"page": idx + 1, "text": text})
                    total_chars += len(text)
                return {
                    "path": args.path,
                    "page_count": len(doc),
                    "truncated": truncated or len(doc) > args.max_pages,
                    "pages": pages_out,
                }
            finally:
                doc.close()

        result = await asyncio.to_thread(_extract)
        return json.dumps(result)

    async def _pdf_edit(args: NativePdfEditArgs) -> str:
        import fitz

        target_out = args.output_path or args.path
        capability_manager.issue_grant(
            agent_id=0,
            capabilities=[Capability.FILESYSTEM_WRITE],
            allowed_paths=[str(Path(args.path).parent), str(Path(target_out).parent)],
            ttl_seconds=60,
            single_use=True,
            approved=True,
            reason="native_pdf_edit",
        )

        def _apply() -> dict[str, Any]:
            doc = fitz.open(args.path)
            try:
                if args.action == "add_text":
                    if args.page < 1 or args.page > len(doc):
                        raise ValueError(f"Page {args.page} out of range (1..{len(doc)})")
                    page = doc[args.page - 1]
                    page.insert_text((args.x, args.y), args.text, fontsize=args.font_size)
                elif args.action == "replace_text":
                    if not args.search_text:
                        raise ValueError("search_text is required for replace_text")
                    replaced_count = 0
                    for p in doc:
                        rects = p.search_for(args.search_text)
                        for rect in rects:
                            p.add_redact_annot(rect, text=args.text, fontsize=args.font_size)
                            replaced_count += 1
                        if rects:
                            p.apply_redactions()
                elif args.action == "delete_pages":
                    for pnum in sorted(set(args.pages), reverse=True):
                        if 1 <= pnum <= len(doc):
                            doc.delete_page(pnum - 1)
                elif args.action == "extract_pages":
                    indices = [p - 1 for p in args.pages if 1 <= p <= len(doc)]
                    if not indices:
                        raise ValueError("No valid 1-based page numbers provided")
                    doc.select(indices)
                elif args.action == "merge":
                    for mp in args.merge_paths:
                        other = fitz.open(mp)
                        try:
                            doc.insert_pdf(other)
                        finally:
                            other.close()

                # PyMuPDF cannot save non-incremental directly over the same open path
                if Path(target_out).resolve() == Path(args.path).resolve():
                    tmp_out = str(Path(target_out).with_suffix(".tmp.pdf"))
                    doc.save(tmp_out)
                    doc.close()
                    Path(tmp_out).replace(target_out)
                    reopened = fitz.open(target_out)
                    final_pages = len(reopened)
                    reopened.close()
                else:
                    doc.save(target_out)
                    final_pages = len(doc)
                return {
                    "action": args.action,
                    "source": args.path,
                    "output_path": target_out,
                    "page_count": final_pages,
                    "saved": True,
                }
            finally:
                try:
                    doc.close()
                except Exception:
                    pass

        result = await asyncio.to_thread(_apply)
        return json.dumps(result)

    async def _list_agents(_args: NativeListAgentsArgs) -> str:
        from aegisos.database.operations import list_agents
        from aegisos.database.session import async_session_factory

        async with async_session_factory() as session:
            agents = await list_agents(session)
            return json.dumps(
                [
                    {
                        "id": a.id,
                        "name": a.name,
                        "description": a.description,
                        "status": a.status,
                    }
                    for a in agents
                ]
            )

    async def _delegate_task(args: NativeDelegateTaskArgs) -> str:
        from aegisos.database.operations import list_agents
        from aegisos.database.session import async_session_factory
        from aegisos.runtime.execution import get_execution_handler

        async with async_session_factory() as session:
            agents = await list_agents(session)
            target = next(
                (a for a in agents if a.name.lower() == args.agent_name.strip().lower()),
                None,
            )
            if target is None:
                return json.dumps({"error": f"Agent '{args.agent_name}' not found"})
            if target.status != "running":
                return json.dumps(
                    {"error": f"Agent '{target.name}' is {target.status}, must be running"}
                )
            handler = get_execution_handler()
            ex = await handler.execute(session, target.id, args.task_input)
            return json.dumps(
                {
                    "delegated_to": target.name,
                    "execution_id": ex.id,
                    "status": ex.status,
                    "output": ex.task_output,
                }
            )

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
    registry.register(
        ToolDefinition(
            name="native_pdf_read",
            description="Read text, page count, and metadata from a PDF file.",
            args_schema=NativePdfReadArgs,
            handler=_pdf_read,
            risk_level=RiskLevel.READ,
            effect_class=EffectClass.PURE,
        )
    )
    registry.register(
        ToolDefinition(
            name="native_pdf_edit",
            description="Edit a PDF file: add_text, replace_text, delete_pages, extract_pages, or merge.",
            args_schema=NativePdfEditArgs,
            handler=_pdf_edit,
            risk_level=RiskLevel.WRITE,
            effect_class=EffectClass.NON_IDEMPOTENT,
        )
    )
    registry.register(
        ToolDefinition(
            name="native_list_agents",
            description="List all registered AgesOS agents and their current status for coordination.",
            args_schema=NativeListAgentsArgs,
            handler=_list_agents,
            risk_level=RiskLevel.READ,
            effect_class=EffectClass.PURE,
        )
    )
    registry.register(
        ToolDefinition(
            name="native_delegate_task",
            description="Delegate a subtask to another running AgesOS agent by name (e.g. file-agent, python-agent, research-analyst).",
            args_schema=NativeDelegateTaskArgs,
            handler=_delegate_task,
            risk_level=RiskLevel.WRITE,
            effect_class=EffectClass.NON_IDEMPOTENT,
        )
    )
    return registry
