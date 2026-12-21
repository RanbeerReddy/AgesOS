import asyncio
import logging
import re
import time
import uuid
from dataclasses import dataclass

from aegisos.config import settings

logger = logging.getLogger(__name__)

_SUPERVISOR_RE = re.compile(
    r"^\[supervisor\] exit_code=(-?\d+) signal=(\d+) user_cpu_s=([0-9.]+) sys_cpu_s=([0-9.]+) max_rss_kb=(\d+)$"
)


class SandboxError(Exception):
    pass


@dataclass(frozen=True)
class SandboxResult:
    stdout: str
    stderr: str
    exit_code: int | None
    timed_out: bool
    execution_duration: float
    cpu_time: float | None
    peak_memory: int | None
    output_truncated: bool = False


def _parse_supervisor_metrics(stderr: str) -> tuple[str, float | None, int | None]:
    lines = stderr.splitlines()
    for idx in range(len(lines) - 1, -1, -1):
        match = _SUPERVISOR_RE.match(lines[idx].strip())
        if match:
            cpu_time = float(match.group(3)) + float(match.group(4))
            peak_memory = int(match.group(5))
            cleaned = "\n".join(lines[:idx] + lines[idx + 1 :])
            return cleaned, cpu_time, peak_memory
    return stderr, None, None


class SandboxRunner:
    def __init__(
        self,
        image: str | None = None,
        cpus: str | None = None,
        memory: str | None = None,
        pids_limit: int | None = None,
        timeout: float | None = None,
        tmpfs_size: str | None = None,
        max_output_bytes: int | None = None,
    ) -> None:
        self.image = image or settings.sandbox_image
        self.cpus = cpus or settings.sandbox_cpus
        self.memory = memory or settings.sandbox_memory
        self.pids_limit = settings.sandbox_pids_limit if pids_limit is None else pids_limit
        self.timeout = settings.sandbox_timeout_seconds if timeout is None else timeout
        self.tmpfs_size = tmpfs_size or settings.sandbox_tmpfs_size
        self.max_output_bytes = (
            settings.sandbox_max_output_bytes
            if max_output_bytes is None
            else max_output_bytes
        )

    def _create_args(self, container_name: str) -> list[str]:
        return [
            "docker",
            "create",
            "--name",
            container_name,
            "--pull=never",
            "--interactive",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            f"--cpus={self.cpus}",
            f"--memory={self.memory}",
            f"--memory-swap={self.memory}",
            f"--pids-limit={self.pids_limit}",
            f"--tmpfs=/tmp:rw,noexec,nosuid,size={self.tmpfs_size}",
            "--user=10001:10001",
            self.image,
        ]

    async def _run_docker_cmd(self, *args: str) -> tuple[int, str, str]:
        try:
            proc = await asyncio.create_subprocess_exec(
                "docker",
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise SandboxError("Docker CLI is not available") from exc
        stdout_b, stderr_b = await proc.communicate()
        return (
            proc.returncode or 0,
            stdout_b.decode("utf-8", errors="replace"),
            stderr_b.decode("utf-8", errors="replace"),
        )

    async def _kill_container(self, container_name: str) -> None:
        try:
            await self._run_docker_cmd("kill", container_name)
        except Exception as exc:
            logger.warning("Failed to kill sandbox container %s: %s", container_name, exc)

    async def _remove_container(self, container_name: str) -> None:
        try:
            await self._run_docker_cmd("rm", "-f", container_name)
        except Exception as exc:
            logger.warning("Failed to remove sandbox container %s: %s", container_name, exc)

    async def _read_bounded(
        self, stream: asyncio.StreamReader | None, container_name: str
    ) -> tuple[bytes, bool]:
        if stream is None:
            return b"", False
        data = bytearray()
        truncated = False
        while True:
            chunk = await stream.read(4096)
            if not chunk:
                break
            remaining = self.max_output_bytes - len(data)
            if remaining <= 0:
                truncated = True
                await self._kill_container(container_name)
                break
            if len(chunk) > remaining:
                data.extend(chunk[:remaining])
                truncated = True
                await self._kill_container(container_name)
                break
            data.extend(chunk)
        return bytes(data), truncated

    async def run(self, code: str) -> SandboxResult:
        container_name = f"aegisos-sb-{uuid.uuid4().hex}"
        create_args = self._create_args(container_name)
        start_time = time.monotonic()

        try:
            create_proc = await asyncio.create_subprocess_exec(
                *create_args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise SandboxError("Docker CLI is not available") from exc

        _, create_stderr_b = await create_proc.communicate()
        if create_proc.returncode != 0:
            err_msg = create_stderr_b.decode("utf-8", errors="replace").strip()
            lower_err = err_msg.lower()
            if "no such image" in lower_err or "unable to find image" in lower_err:
                raise SandboxError(f"Sandbox image '{self.image}' is not available")
            raise SandboxError(f"Failed to create sandbox container: {err_msg}")

        timed_out = False
        output_truncated = False
        stdout_b = b""
        stderr_b = b""
        exit_code: int | None = None
        proc: asyncio.subprocess.Process | None = None

        try:
            proc = await asyncio.create_subprocess_exec(
                "docker",
                "start",
                "-a",
                "-i",
                container_name,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            async def _communicate() -> tuple[bytes, bytes, bool, bool]:
                assert proc is not None
                if proc.stdin is not None:
                    proc.stdin.write(code.encode("utf-8"))
                    await proc.stdin.drain()
                    proc.stdin.close()
                out_task = asyncio.create_task(
                    self._read_bounded(proc.stdout, container_name)
                )
                err_task = asyncio.create_task(
                    self._read_bounded(proc.stderr, container_name)
                )
                (out_data, out_trunc), (err_data, err_trunc) = await asyncio.gather(
                    out_task, err_task
                )
                await proc.wait()
                return out_data, err_data, out_trunc, err_trunc

            try:
                stdout_b, stderr_b, out_trunc, err_trunc = await asyncio.wait_for(
                    _communicate(), timeout=self.timeout
                )
                output_truncated = out_trunc or err_trunc
                exit_code = proc.returncode
            except TimeoutError:
                timed_out = True
                await self._kill_container(container_name)
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
                exit_code = proc.returncode
        except asyncio.CancelledError:
            await asyncio.shield(self._kill_container(container_name))
            if proc is not None and proc.returncode is None:
                proc.kill()
                await asyncio.shield(proc.wait())
            raise
        finally:
            await asyncio.shield(self._remove_container(container_name))

        duration = time.monotonic() - start_time
        stdout = stdout_b.decode("utf-8", errors="replace")
        raw_stderr = stderr_b.decode("utf-8", errors="replace")
        stderr, cpu_time, peak_memory = _parse_supervisor_metrics(raw_stderr)

        return SandboxResult(
            stdout=stdout,
            stderr=stderr,
            exit_code=exit_code,
            timed_out=timed_out,
            execution_duration=duration,
            cpu_time=cpu_time,
            peak_memory=peak_memory,
            output_truncated=output_truncated,
        )


default_sandbox_runner = SandboxRunner()
