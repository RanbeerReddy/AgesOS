import asyncio
import subprocess
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from aegisos.database.models import AuditLog
from aegisos.database.session import create_db_engine, init_db
from aegisos.runtime import sandbox as sandbox_module
from aegisos.runtime.sandbox import SandboxError, SandboxResult, SandboxRunner
from aegisos.security.policy import (
    ApprovalRequest,
    AuditPersistenceError,
    ExecutionContext,
    PermissionDeniedError,
    PolicyEngine,
)
from aegisos.tools import builtin as builtin_module
from aegisos.tools import registry as registry_module
from aegisos.tools.builtin import create_default_registry


class _FakeStdin:
    def write(self, data: bytes) -> None:
        pass

    async def drain(self) -> None:
        pass

    def close(self) -> None:
        pass


class _FakeStream:
    def __init__(self, data: bytes, delay: float = 0.0) -> None:
        self._data = data
        self._offset = 0
        self._delay = delay

    async def read(self, n: int = 4096) -> bytes:
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._offset >= len(self._data):
            return b""
        chunk = self._data[self._offset : self._offset + n]
        self._offset += len(chunk)
        return chunk


class _FakeProcess:
    def __init__(
        self,
        returncode: int = 0,
        stdout: bytes = b"",
        stderr: bytes = b"",
        delay: float = 0.0,
    ) -> None:
        self.returncode: int | None = returncode
        self.stdin = _FakeStdin()
        self.stdout = _FakeStream(stdout, delay=delay)
        self.stderr = _FakeStream(stderr, delay=delay)
        self.killed = False
        self._delay = delay

    async def communicate(self) -> tuple[bytes, bytes]:
        if self._delay:
            await asyncio.sleep(self._delay)
        return self.stdout._data, self.stderr._data

    async def wait(self) -> int:
        if self.returncode is None:
            self.returncode = -9
        return self.returncode

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


def _docker_available() -> bool:
    try:
        res = subprocess.run(
            ["docker", "info"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return res.returncode == 0
    except Exception:
        return False


def test_sandbox_success_failure_and_metrics(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []

    async def fake_exec(*args: str, **kwargs: Any) -> _FakeProcess:
        calls.append(args)
        if args[1] == "create":
            return _FakeProcess(returncode=0)
        if args[1] == "start":
            return _FakeProcess(
                returncode=0,
                stdout=b"30\n",
                stderr=b"[supervisor] exit_code=0 signal=0 user_cpu_s=0.010000 sys_cpu_s=0.005000 max_rss_kb=8192\n",
            )
        return _FakeProcess(returncode=0)

    monkeypatch.setattr(sandbox_module.asyncio, "create_subprocess_exec", fake_exec)
    runner = SandboxRunner()
    result = asyncio.run(runner.run("print(10 + 20)"))
    assert result.stdout == "30\n"
    assert result.stderr == ""
    assert result.exit_code == 0
    assert result.timed_out is False
    assert result.cpu_time == pytest.approx(0.015)
    assert result.peak_memory == 8192
    assert any(c[:2] == ("docker", "rm") for c in calls)
    create_cmd = calls[0]
    assert "--network=none" in create_cmd
    assert "--read-only" in create_cmd
    assert "--cap-drop=ALL" in create_cmd
    assert "--security-opt=no-new-privileges" in create_cmd
    assert "--pull=never" in create_cmd

    async def fail_exec(*args: str, **kwargs: Any) -> _FakeProcess:
        if args[1] == "start":
            return _FakeProcess(returncode=1, stderr=b"ZeroDivisionError\n")
        return _FakeProcess(returncode=0)

    monkeypatch.setattr(sandbox_module.asyncio, "create_subprocess_exec", fail_exec)
    fail_res = asyncio.run(runner.run("1 / 0"))
    assert fail_res.exit_code == 1
    assert "ZeroDivisionError" in fail_res.stderr
    assert fail_res.cpu_time is None
    assert fail_res.peak_memory is None


def test_sandbox_docker_unavailable_and_missing_image(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_docker(*args: str, **kwargs: Any) -> _FakeProcess:
        raise FileNotFoundError("docker")

    monkeypatch.setattr(sandbox_module.asyncio, "create_subprocess_exec", no_docker)
    runner = SandboxRunner()
    with pytest.raises(SandboxError, match="not available"):
        asyncio.run(runner.run("print(1)"))

    async def missing_image(*args: str, **kwargs: Any) -> _FakeProcess:
        return _FakeProcess(returncode=1, stderr=b"Error: No such image: aegisos-sandbox")

    monkeypatch.setattr(sandbox_module.asyncio, "create_subprocess_exec", missing_image)
    with pytest.raises(SandboxError, match="image"):
        asyncio.run(runner.run("print(1)"))


def test_sandbox_timeout_cancellation_and_truncation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    async def slow_exec(*args: str, **kwargs: Any) -> _FakeProcess:
        events.append(args[1])
        if args[1] == "start":
            proc = _FakeProcess(returncode=None, stdout=b"x", delay=1.0)
            return proc
        return _FakeProcess(returncode=0)

    monkeypatch.setattr(sandbox_module.asyncio, "create_subprocess_exec", slow_exec)
    runner = SandboxRunner(timeout=0.05)
    timeout_res = asyncio.run(runner.run("while True: pass"))
    assert timeout_res.timed_out is True
    assert "kill" in events
    assert "rm" in events

    events.clear()

    async def run_cancelled() -> None:
        task = asyncio.create_task(runner.run("while True: pass"))
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run_cancelled())
    assert "kill" in events
    assert "rm" in events

    events.clear()

    async def noisy_exec(*args: str, **kwargs: Any) -> _FakeProcess:
        events.append(args[1])
        if args[1] == "start":
            return _FakeProcess(returncode=0, stdout=b"A" * 10000)
        if args[1] == "rm":
            raise RuntimeError("cleanup boom")
        return _FakeProcess(returncode=0)

    monkeypatch.setattr(sandbox_module.asyncio, "create_subprocess_exec", noisy_exec)
    small_runner = SandboxRunner(max_output_bytes=128)
    trunc_res = asyncio.run(small_runner.run("print('A' * 10000)"))
    assert trunc_res.output_truncated is True
    assert len(trunc_res.stdout) == 128
    assert "kill" in events
    assert "rm" in events


def test_execute_python_policy_approval_and_audits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def run() -> None:
        test_engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        sandbox_calls: list[str] = []

        class _FakeRunner:
            async def run(self, code: str) -> SandboxResult:
                sandbox_calls.append(code)
                return SandboxResult(
                    stdout="30\n",
                    stderr="",
                    exit_code=0,
                    timed_out=False,
                    execution_duration=0.02,
                    cpu_time=0.01,
                    peak_memory=4096,
                )

        monkeypatch.setattr(builtin_module, "default_sandbox_runner", _FakeRunner())

        try:
            await init_db(test_engine)
            ctx = ExecutionContext(agent_id=1, execution_id=1)

            # Default empty policy -> DENY
            default_reg = create_default_registry(
                policy_engine=PolicyEngine({}),
                audit_session_factory=session_factory,
            )
            with pytest.raises(PermissionDeniedError):
                await default_reg.execute_tool(
                    "execute_python", {"code": "print(1)"}, ctx
                )

            # EXEC configured as ALLOW without approval callback -> DENY
            no_cb_reg = create_default_registry(
                policy_engine=PolicyEngine({"1": {"execute_python": "ALLOW"}}),
                approval_callback=None,
                audit_session_factory=session_factory,
            )
            with pytest.raises(PermissionDeniedError):
                await no_cb_reg.execute_tool(
                    "execute_python", {"code": "print(1)"}, ctx
                )
            assert sandbox_calls == []

            # Invalid arguments -> ValidationError & audited
            with pytest.raises(ValidationError):
                await no_cb_reg.execute_tool("execute_python", {"code": ""}, ctx)

            # Unknown tool -> KeyError & audited
            with pytest.raises(KeyError):
                await no_cb_reg.execute_tool("nope", {}, ctx)

            # Approved EXEC -> runs sandbox
            async def approve(req: ApprovalRequest) -> bool:
                return req.tool_name == "execute_python" and req.risk_level == "EXEC"

            approved_reg = create_default_registry(
                policy_engine=PolicyEngine({"1": {"execute_python": "ALLOW"}}),
                approval_callback=approve,
                audit_session_factory=session_factory,
            )
            out = await approved_reg.execute_tool(
                "execute_python", {"code": "print(10 + 20)"}, ctx
            )
            assert "30" in out
            assert sandbox_calls == ["print(10 + 20)"]

            # Audit failure prevents sandbox execution
            sandbox_calls.clear()

            async def broken_audit(*args: Any, **kwargs: Any) -> AuditLog:
                raise RuntimeError("db down")

            monkeypatch.setattr(registry_module, "create_audit_log", broken_audit)
            with pytest.raises(AuditPersistenceError):
                await approved_reg.execute_tool(
                    "execute_python", {"code": "print(1)"}, ctx
                )
            assert sandbox_calls == []

            async with session_factory() as session:
                logs = list(
                    (await session.execute(select(AuditLog).order_by(AuditLog.id)))
                    .scalars()
                    .all()
                )
            assert [(l.tool_name, l.decision, l.reason) for l in logs] == [
                ("execute_python", "DENY", "No permissions configured for agent"),
                (
                    "execute_python",
                    "DENY",
                    "Approval required but no approval callback configured",
                ),
                ("execute_python", "DENY", "Invalid tool arguments"),
                ("nope", "DENY", "Unknown tool"),
                ("execute_python", "ALLOW", "Approval granted"),
            ]
        finally:
            await test_engine.dispose()

    asyncio.run(run())


@pytest.mark.skipif(not _docker_available(), reason="Docker daemon is not running")
def test_real_docker_sandbox_isolation() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    build = subprocess.run(
        [
            "docker",
            "build",
            "-f",
            str(repo_root / "docker" / "Dockerfile.sandbox"),
            "-t",
            "aegisos-sandbox:latest",
            str(repo_root),
        ],
        capture_output=True,
        text=True,
    )
    assert build.returncode == 0, build.stderr

    async def run() -> None:
        runner = SandboxRunner(timeout=2.0)

        calc = await runner.run("print(10 + 20)")
        assert calc.exit_code == 0 and calc.stdout.strip() == "30"
        assert calc.cpu_time is not None and calc.peak_memory is not None

        non_root = await runner.run("import os; print(os.getuid())")
        assert non_root.exit_code == 0 and non_root.stdout.strip() != "0"

        ro = await runner.run(
            "try:\n open('/x', 'w').write('no')\n print('WRITABLE')\nexcept OSError:\n print('READONLY')"
        )
        assert ro.exit_code == 0 and ro.stdout.strip() == "READONLY"

        net = await runner.run(
            "import socket\ntry:\n socket.create_connection(('1.1.1.1', 80), timeout=1)\n print('NET')\nexcept OSError:\n print('OFFLINE')"
        )
        assert net.exit_code == 0 and net.stdout.strip() == "OFFLINE"

        timeout_res = await runner.run("import time; time.sleep(10)")
        assert timeout_res.timed_out is True

    asyncio.run(run())
