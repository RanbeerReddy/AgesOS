import asyncio
import time
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

import aegisos.recovery.engine as engine_mod
from aegisos.checkpoint.manager import (
    CHECKPOINT_SCHEMA_VERSION,
    load_latest_checkpoint as real_load_latest_checkpoint,
    save_checkpoint,
)
from aegisos.database.models import Checkpoint, ExecutionStatus
from aegisos.database.operations import create_agent, create_execution, get_execution
from aegisos.database.session import create_db_engine, init_db
from aegisos.llm.provider import LLMResponse
from aegisos.recovery.engine import (
    CheckpointNotFoundError,
    InvalidCheckpointError,
    RecoveryConflictError,
    RecoveryEngine,
    RecoveryNotFoundError,
    get_recovery_executor,
)
from aegisos.runtime.lifecycle import pause_agent, start_agent
from aegisos.runtime.manager import AgentRuntimeManager
from aegisos.runtime.react import ReActExecutor
from aegisos.tools.registry import EffectClass


def _pending_state(op_id: str = "op-1") -> dict[str, Any]:
    return {
        "schema_version": CHECKPOINT_SCHEMA_VERSION,
        "messages": [{"role": "user", "content": "run side effect"}],
        "iterations_completed": 1,
        "last_step": "intent_persisted",
        "deadline_epoch": time.time() + 60,
        "last_tool_call": None,
        "pending_operation": {
            "operation_id": op_id,
            "tool_name": "execute_python",
            "effect_class": EffectClass.NON_IDEMPOTENT.value,
        },
    }


@pytest.mark.asyncio
async def test_rec01_concurrent_abort_and_confirm_completed_only_one_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'rec01.db'}"
    eng = create_db_engine(db_url)
    sf = async_sessionmaker(eng, expire_on_commit=False)
    mgr = AgentRuntimeManager()

    try:
        await init_db(eng)
        async with sf() as session:
            agent = await create_agent(session, name="rec01-agent")
            await start_agent(session, agent.id, mgr)
            ex = await create_execution(session, agent.id, "uncertain-task")
            ex.status = ExecutionStatus.RUNNING.value
            await session.commit()
            exec_id = ex.id

        await save_checkpoint(sf, exec_id, 1, _pending_state())

        arrived = 0
        both_loaded = asyncio.Event()

        async def synced_load_latest_checkpoint(session: Any, eid: int) -> Any:
            nonlocal arrived
            cp = await real_load_latest_checkpoint(session, eid)
            arrived += 1
            if arrived == 2:
                both_loaded.set()
            try:
                await asyncio.wait_for(both_loaded.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                pass  # the other call is blocked, e.g. by a lock; carry on
            return cp

        monkeypatch.setattr(
            engine_mod, "load_latest_checkpoint", synced_load_latest_checkpoint
        )

        rec = RecoveryEngine()
        results = await asyncio.wait_for(
            asyncio.gather(
                rec.resolve_uncertain(sf, exec_id, "abort"),
                rec.resolve_uncertain(
                    sf, exec_id, "confirm_completed", output="Manual OK"
                ),
                return_exceptions=True,
            ),
            timeout=5.0,
        )

        successes = [r for r in results if isinstance(r, tuple)]
        conflicts = [r for r in results if isinstance(r, RecoveryConflictError)]
        assert len(successes) == 1, f"Expected 1 success, got {len(successes)}: {results}"
        assert len(conflicts) == 1, (
            f"Expected 1 RecoveryConflictError, got {len(conflicts)}: {results}"
        )
    finally:
        await eng.dispose()


@pytest.mark.asyncio
async def test_rec02_concurrent_authorize_retry_only_one_recovers(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'rec02.db'}"
    eng = create_db_engine(db_url)
    sf = async_sessionmaker(eng, expire_on_commit=False)
    mgr = AgentRuntimeManager()

    try:
        await init_db(eng)
        async with sf() as session:
            agent = await create_agent(session, name="rec02-agent")
            await start_agent(session, agent.id, mgr)
            ex = await create_execution(session, agent.id, "retry-race")
            ex.status = ExecutionStatus.RUNNING.value
            await session.commit()
            exec_id = ex.id

        await save_checkpoint(sf, exec_id, 1, _pending_state())

        started = asyncio.Event()
        release = asyncio.Event()

        class _SlowResumeExecutor(ReActExecutor):
            async def resume(self, **kwargs: Any) -> str:
                started.set()
                await asyncio.wait_for(release.wait(), timeout=2.0)
                return "recovered-ok"

        class _NoopProvider:
            async def chat(self, messages: Any, tools: Any = None) -> LLMResponse:
                return LLMResponse(content="ok")

        slow_exec = _SlowResumeExecutor(provider=_NoopProvider())
        rec = RecoveryEngine()

        t1 = asyncio.create_task(
            rec.resolve_uncertain(
                sf,
                exec_id,
                "authorize_retry",
                executor=slow_exec,
                acknowledge_uncertainty=True,
            )
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)

        with pytest.raises(RecoveryConflictError, match="already active"):
            await asyncio.wait_for(
                rec.recover(sf, exec_id, slow_exec),
                timeout=2.0,
            )

        release.set()
        res_exec, step = await asyncio.wait_for(t1, timeout=2.0)
        assert res_exec.status == ExecutionStatus.COMPLETED.value
        assert res_exec.task_output == "recovered-ok"
        assert step == 2
    finally:
        await eng.dispose()


@pytest.mark.asyncio
async def test_rec03_repeated_resolve_uncertain_rejected(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'rec03.db'}"
    eng = create_db_engine(db_url)
    sf = async_sessionmaker(eng, expire_on_commit=False)
    mgr = AgentRuntimeManager()

    try:
        await init_db(eng)
        async with sf() as session:
            agent = await create_agent(session, name="rec03-agent")
            await start_agent(session, agent.id, mgr)
            ex1 = await create_execution(session, agent.id, "task-1")
            ex1.status = ExecutionStatus.RUNNING.value
            ex2 = await create_execution(session, agent.id, "task-2")
            ex2.status = ExecutionStatus.RUNNING.value
            await session.commit()
            id1, id2 = ex1.id, ex2.id

        await save_checkpoint(sf, id1, 1, _pending_state("op-1"))
        await save_checkpoint(sf, id2, 1, _pending_state("op-2"))

        rec = RecoveryEngine()
        await rec.resolve_uncertain(sf, id1, "confirm_completed", output="Done")
        with pytest.raises(RecoveryConflictError, match="already"):
            await rec.resolve_uncertain(sf, id1, "abort")

        await rec.resolve_uncertain(sf, id2, "abort")
        with pytest.raises(RecoveryConflictError, match="already"):
            await rec.resolve_uncertain(sf, id2, "confirm_completed", output="Late")
    finally:
        await eng.dispose()


@pytest.mark.asyncio
async def test_rec04_checkpoint_save_failure_after_confirm_completed_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Records current behaviour, not confirmed correct behaviour:
    # confirm_completed commits Execution.status=COMPLETED before calling save_checkpoint,
    # leaving DB status and latest checkpoint out of sync if save_checkpoint fails.
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'rec04.db'}"
    eng = create_db_engine(db_url)
    sf = async_sessionmaker(eng, expire_on_commit=False)
    mgr = AgentRuntimeManager()

    try:
        await init_db(eng)
        async with sf() as session:
            agent = await create_agent(session, name="rec04-agent")
            await start_agent(session, agent.id, mgr)
            ex = await create_execution(session, agent.id, "cp-fail")
            ex.status = ExecutionStatus.RUNNING.value
            await session.commit()
            exec_id = ex.id

        await save_checkpoint(sf, exec_id, 1, _pending_state("op-cp-fail"))

        async def failing_save_checkpoint(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("disk full")

        monkeypatch.setattr(engine_mod, "save_checkpoint", failing_save_checkpoint)

        rec = RecoveryEngine()
        with pytest.raises(RuntimeError, match="disk full"):
            await rec.resolve_uncertain(
                sf, exec_id, "confirm_completed", output="Manual OK"
            )

        async with sf() as session:
            row = await get_execution(session, exec_id)
            assert row is not None
            assert row.status == ExecutionStatus.COMPLETED.value
            assert row.task_output == "Manual OK"
            cp = await real_load_latest_checkpoint(session, exec_id)
            assert cp is not None
            assert cp.step_number == 1
            assert cp.state["pending_operation"] is not None

        with pytest.raises(RecoveryConflictError, match="already"):
            await rec.resolve_uncertain(
                sf, exec_id, "confirm_completed", output="Manual OK"
            )
    finally:
        await eng.dispose()


@pytest.mark.asyncio
async def test_rec05_cancel_mid_recovery_and_process_crash_budget(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'rec05.db'}"
    eng = create_db_engine(db_url)
    sf = async_sessionmaker(eng, expire_on_commit=False)
    mgr = AgentRuntimeManager()

    try:
        await init_db(eng)
        async with sf() as session:
            agent = await create_agent(session, name="rec05-agent")
            await start_agent(session, agent.id, mgr)
            ex_cancel = await create_execution(session, agent.id, "cancel-rec")
            ex_cancel.status = ExecutionStatus.RUNNING.value
            ex_crash = await create_execution(session, agent.id, "crash-rec")
            ex_crash.status = ExecutionStatus.RUNNING.value
            await session.commit()
            cancel_id, crash_id = ex_cancel.id, ex_crash.id

        safe_state = {
            "schema_version": CHECKPOINT_SCHEMA_VERSION,
            "messages": [{"role": "user", "content": "hi"}],
            "iterations_completed": 0,
            "last_step": "initialized",
            "deadline_epoch": time.time() + 60,
            "last_tool_call": None,
            "pending_operation": None,
        }
        await save_checkpoint(sf, cancel_id, 1, safe_state)
        await save_checkpoint(
            sf, crash_id, 2, {**safe_state, "iterations_completed": 2}
        )

        started = asyncio.Event()
        never_finish = asyncio.Event()

        class _NoopProvider:
            async def chat(self, messages: Any, tools: Any = None) -> LLMResponse:
                return LLMResponse(content="ok")

        class _BlockingExecutor(ReActExecutor):
            async def resume(self, **kwargs: Any) -> str:
                started.set()
                await asyncio.wait_for(never_finish.wait(), timeout=5.0)
                return "unreachable"

        rec = RecoveryEngine()
        assert rec.cancel(cancel_id) is False

        rec_task = asyncio.create_task(
            rec.recover(sf, cancel_id, _BlockingExecutor(provider=_NoopProvider()))
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)
        assert rec.cancel(cancel_id) is True

        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(rec_task, timeout=2.0)

        async with sf() as session:
            row = await get_execution(session, cancel_id)
            assert row is not None
            assert row.status == ExecutionStatus.CANCELLED.value

        with pytest.raises(RecoveryConflictError, match="cannot recover"):
            await rec.recover(sf, cancel_id, ReActExecutor(provider=_NoopProvider()))

        # Process crash leaves RUNNING status; fresh RecoveryEngine hits ReActExecutor budget.
        fresh_rec = RecoveryEngine()
        crash_row, _ = await fresh_rec.recover(
            sf, crash_id, ReActExecutor(provider=_NoopProvider(), max_iterations=2)
        )
        assert crash_row.status == ExecutionStatus.FAILED.value
        assert "maximum reasoning iterations" in (crash_row.task_output or "")
    finally:
        await eng.dispose()


@pytest.mark.asyncio
async def test_rec06_missing_and_corrupt_checkpoints_in_recover_and_resolve(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'rec06.db'}"
    eng = create_db_engine(db_url)
    sf = async_sessionmaker(eng, expire_on_commit=False)
    mgr = AgentRuntimeManager()

    try:
        await init_db(eng)
        async with sf() as session:
            agent = await create_agent(session, name="rec06-agent")
            await start_agent(session, agent.id, mgr)
            no_cp = await create_execution(session, agent.id, "no-cp")
            no_cp.status = ExecutionStatus.RUNNING.value
            bad_cp = await create_execution(session, agent.id, "bad-cp")
            bad_cp.status = ExecutionStatus.RUNNING.value
            await session.commit()
            session.add(
                Checkpoint(
                    execution_id=bad_cp.id,
                    step_number=0,
                    state={"schema_version": 99},
                )
            )
            await session.commit()
            no_cp_id, bad_cp_id = no_cp.id, bad_cp.id

        class _NoopProvider:
            async def chat(self, messages: Any, tools: Any = None) -> LLMResponse:
                return LLMResponse(content="ok")

        dummy_exec = ReActExecutor(provider=_NoopProvider())
        rec = RecoveryEngine()

        with pytest.raises(RecoveryNotFoundError):
            await rec.recover(sf, 999999, dummy_exec)
        with pytest.raises(RecoveryNotFoundError):
            await rec.resolve_uncertain(sf, 999999, "abort")

        with pytest.raises(CheckpointNotFoundError):
            await rec.recover(sf, no_cp_id, dummy_exec)
        with pytest.raises(CheckpointNotFoundError):
            await rec.resolve_uncertain(sf, no_cp_id, "abort")

        with pytest.raises(InvalidCheckpointError):
            await rec.recover(sf, bad_cp_id, dummy_exec)
        with pytest.raises(InvalidCheckpointError):
            await rec.resolve_uncertain(sf, bad_cp_id, "abort")
    finally:
        await eng.dispose()


@pytest.mark.asyncio
async def test_rec07_resolve_uncertain_invalid_inputs_and_guards(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'rec07.db'}"
    eng = create_db_engine(db_url)
    sf = async_sessionmaker(eng, expire_on_commit=False)
    mgr = AgentRuntimeManager()

    try:
        await init_db(eng)
        async with sf() as session:
            agent = await create_agent(session, name="rec07-agent")
            await start_agent(session, agent.id, mgr)
            ex_none = await create_execution(session, agent.id, "no-pending")
            ex_none.status = ExecutionStatus.RUNNING.value
            ex_pure = await create_execution(session, agent.id, "pure-pending")
            ex_pure.status = ExecutionStatus.RUNNING.value
            ex_retry = await create_execution(session, agent.id, "retry-guard")
            ex_retry.status = ExecutionStatus.RUNNING.value
            await session.commit()
            id_none, id_pure, id_retry, agent_id = (
                ex_none.id,
                ex_pure.id,
                ex_retry.id,
                agent.id,
            )

        base_state = {
            "schema_version": CHECKPOINT_SCHEMA_VERSION,
            "messages": [{"role": "user", "content": "hi"}],
            "iterations_completed": 1,
            "last_step": "s1",
            "deadline_epoch": time.time() + 60,
            "last_tool_call": None,
            "pending_operation": None,
        }
        await save_checkpoint(sf, id_none, 1, base_state)
        await save_checkpoint(
            sf,
            id_pure,
            1,
            {
                **base_state,
                "pending_operation": {
                    "operation_id": "op-pure",
                    "tool_name": "calculator",
                    "effect_class": EffectClass.PURE.value,
                },
            },
        )
        await save_checkpoint(sf, id_retry, 1, _pending_state("op-retry"))

        rec = RecoveryEngine()

        with pytest.raises(RecoveryConflictError, match="Unsupported resolution action"):
            await rec.resolve_uncertain(sf, id_retry, "skip")

        with pytest.raises(RecoveryConflictError, match="no unresolved non-idempotent"):
            await rec.resolve_uncertain(sf, id_none, "abort")

        with pytest.raises(RecoveryConflictError, match="no unresolved non-idempotent"):
            await rec.resolve_uncertain(sf, id_pure, "abort")

        with pytest.raises(RecoveryConflictError, match="acknowledge uncertainty"):
            await rec.resolve_uncertain(
                sf, id_retry, "authorize_retry", acknowledge_uncertainty=False
            )

        async with sf() as session:
            await pause_agent(session, agent_id, mgr)

        with pytest.raises(RecoveryConflictError, match="not running"):
            await rec.resolve_uncertain(
                sf, id_retry, "authorize_retry", acknowledge_uncertainty=True
            )
    finally:
        await eng.dispose()


@pytest.mark.asyncio
async def test_rec08_abort_and_confirm_completed_state_and_checkpoints(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'rec08.db'}"
    eng = create_db_engine(db_url)
    sf = async_sessionmaker(eng, expire_on_commit=False)
    mgr = AgentRuntimeManager()

    try:
        await init_db(eng)
        async with sf() as session:
            agent = await create_agent(session, name="rec08-agent")
            await start_agent(session, agent.id, mgr)
            ex_abort = await create_execution(session, agent.id, "abort-me")
            ex_abort.status = ExecutionStatus.RUNNING.value
            ex_def = await create_execution(session, agent.id, "confirm-default")
            ex_def.status = ExecutionStatus.RUNNING.value
            ex_cust = await create_execution(session, agent.id, "confirm-custom")
            ex_cust.status = ExecutionStatus.RUNNING.value
            await session.commit()
            id_abort, id_def, id_cust = ex_abort.id, ex_def.id, ex_cust.id

        await save_checkpoint(sf, id_abort, 1, _pending_state("op-a"))
        await save_checkpoint(sf, id_def, 1, _pending_state("op-d"))
        await save_checkpoint(sf, id_cust, 1, _pending_state("op-c"))

        rec = RecoveryEngine()

        aborted, step_a = await rec.resolve_uncertain(sf, id_abort, "abort")
        assert step_a == 2
        assert aborted.status == ExecutionStatus.CANCELLED.value
        assert aborted.task_output == "Aborted by operator resolution"

        conf_def, step_d = await rec.resolve_uncertain(
            sf, id_def, "confirm_completed"
        )
        assert step_d == 2
        assert conf_def.status == ExecutionStatus.COMPLETED.value
        assert conf_def.task_output == "Confirmed completed by operator"

        conf_cust, step_c = await rec.resolve_uncertain(
            sf, id_cust, "confirm_completed", output="Custom OK"
        )
        assert step_c == 2
        assert conf_cust.task_output == "Custom OK"

        async with sf() as session:
            cp_a = await real_load_latest_checkpoint(session, id_abort)
            assert cp_a is not None
            assert cp_a.step_number == 2
            assert cp_a.state["last_step"] == "operator_aborted"
            assert cp_a.state["pending_operation"] is None

            cp_d = await real_load_latest_checkpoint(session, id_def)
            assert cp_d is not None
            assert cp_d.step_number == 2
            assert cp_d.state["iterations_completed"] == 2
            assert cp_d.state["messages"][-1] == {
                "role": "tool",
                "content": "Confirmed completed by operator",
            }
            assert cp_d.state["pending_operation"] is None

            cp_c = await real_load_latest_checkpoint(session, id_cust)
            assert cp_c is not None
            assert cp_c.state["messages"][-1] == {
                "role": "tool",
                "content": "Custom OK",
            }
    finally:
        await eng.dispose()


@pytest.mark.asyncio
async def test_rec09_default_executor_fallback_and_deleted_row_edge_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'rec09.db'}"
    eng = create_db_engine(db_url)
    sf = async_sessionmaker(eng, expire_on_commit=False)
    mgr = AgentRuntimeManager()

    try:
        await init_db(eng)
        async with sf() as session:
            agent = await create_agent(session, name="rec09-agent")
            await start_agent(session, agent.id, mgr)
            ex_default = await create_execution(session, agent.id, "default-exec")
            ex_default.status = ExecutionStatus.RUNNING.value
            ex_del_ok = await create_execution(session, agent.id, "del-ok")
            ex_del_ok.status = ExecutionStatus.RUNNING.value
            ex_del_err = await create_execution(session, agent.id, "del-err")
            ex_del_err.status = ExecutionStatus.RUNNING.value
            await session.commit()
            id_def, id_del_ok, id_del_err = ex_default.id, ex_del_ok.id, ex_del_err.id

        safe_state = {
            "schema_version": CHECKPOINT_SCHEMA_VERSION,
            "messages": [{"role": "user", "content": "hi"}],
            "iterations_completed": 0,
            "last_step": "initialized",
            "deadline_epoch": time.time() + 60,
            "last_tool_call": None,
            "pending_operation": None,
        }
        await save_checkpoint(sf, id_def, 1, _pending_state("op-def"))
        await save_checkpoint(sf, id_del_ok, 1, safe_state)
        await save_checkpoint(sf, id_del_err, 1, safe_state)

        class _FakeOllama:
            async def chat(self, messages: Any, tools: Any = None) -> LLMResponse:
                return LLMResponse(content="mocked-ollama-ok")

        monkeypatch.setattr(engine_mod, "OllamaProvider", _FakeOllama)
        default_exec = get_recovery_executor()
        assert isinstance(default_exec, ReActExecutor)

        monkeypatch.setattr(
            engine_mod,
            "get_recovery_executor",
            lambda: ReActExecutor(
                provider=_FakeOllama(), checkpoint_session_factory=sf
            ),
        )
        rec = RecoveryEngine()
        res_exec, _ = await rec.resolve_uncertain(
            sf,
            id_def,
            "authorize_retry",
            executor=None,
            acknowledge_uncertainty=True,
        )
        assert res_exec.status == ExecutionStatus.COMPLETED.value
        assert res_exec.task_output == "mocked-ollama-ok"

        real_get_execution = engine_mod.get_execution

        class _HideRowOnSuccessExecutor(ReActExecutor):
            async def resume(self, **kwargs: Any) -> str:
                async def _missing(session: Any, eid: int) -> None:
                    return None

                monkeypatch.setattr(engine_mod, "get_execution", _missing)
                return "done"

        with pytest.raises(RecoveryNotFoundError):
            await rec.recover(
                sf, id_del_ok, _HideRowOnSuccessExecutor(provider=_FakeOllama())
            )
        assert id_del_ok not in rec._active_executions

        monkeypatch.setattr(engine_mod, "get_execution", real_get_execution)

        class _HideRowOnErrorExecutor(ReActExecutor):
            async def resume(self, **kwargs: Any) -> str:
                async def _missing(session: Any, eid: int) -> None:
                    return None

                monkeypatch.setattr(engine_mod, "get_execution", _missing)
                raise RuntimeError("boom")

        with pytest.raises(RecoveryNotFoundError):
            await rec.recover(
                sf, id_del_err, _HideRowOnErrorExecutor(provider=_FakeOllama())
            )
        assert id_del_err not in rec._active_executions
    finally:
        await eng.dispose()


@pytest.mark.asyncio
async def test_rec10_concurrent_abort_and_confirm_completed_separate_engines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'rec10.db'}"
    eng = create_db_engine(db_url)
    sf = async_sessionmaker(eng, expire_on_commit=False)
    mgr = AgentRuntimeManager()

    try:
        await init_db(eng)
        async with sf() as session:
            agent = await create_agent(session, name="rec10-agent")
            await start_agent(session, agent.id, mgr)
            ex = await create_execution(session, agent.id, "multi-engine-race")
            ex.status = ExecutionStatus.RUNNING.value
            await session.commit()
            exec_id = ex.id

        await save_checkpoint(sf, exec_id, 1, _pending_state())

        arrived = 0
        both_loaded = asyncio.Event()

        async def synced_load_latest_checkpoint(session: Any, eid: int) -> Any:
            nonlocal arrived
            cp = await real_load_latest_checkpoint(session, eid)
            arrived += 1
            if arrived == 2:
                both_loaded.set()
            try:
                await asyncio.wait_for(both_loaded.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                pass
            return cp

        monkeypatch.setattr(
            engine_mod, "load_latest_checkpoint", synced_load_latest_checkpoint
        )

        rec_a = RecoveryEngine()
        rec_b = RecoveryEngine()
        results = await asyncio.wait_for(
            asyncio.gather(
                rec_a.resolve_uncertain(sf, exec_id, "abort"),
                rec_b.resolve_uncertain(
                    sf, exec_id, "confirm_completed", output="Manual OK"
                ),
                return_exceptions=True,
            ),
            timeout=5.0,
        )

        successes = [r for r in results if isinstance(r, tuple)]
        conflicts = [r for r in results if isinstance(r, RecoveryConflictError)]
        assert len(successes) == 1, f"Expected 1 success, got {len(successes)}: {results}"
        assert len(conflicts) == 1, (
            f"Expected 1 RecoveryConflictError, got {len(conflicts)}: {results}"
        )
    finally:
        await eng.dispose()


@pytest.mark.asyncio
async def test_rec11_abort_while_recover_running_raises_conflict(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'rec11.db'}"
    eng = create_db_engine(db_url)
    sf = async_sessionmaker(eng, expire_on_commit=False)
    mgr = AgentRuntimeManager()

    try:
        await init_db(eng)
        async with sf() as session:
            agent = await create_agent(session, name="rec11-agent")
            await start_agent(session, agent.id, mgr)
            ex = await create_execution(session, agent.id, "recover-vs-abort")
            ex.status = ExecutionStatus.RUNNING.value
            await session.commit()
            exec_id = ex.id

        # Initial checkpoint has no pending_operation so recover() starts;
        # executor.resume() simulates saving a NON_IDEMPOTENT checkpoint mid-run.
        safe_state = {
            "schema_version": CHECKPOINT_SCHEMA_VERSION,
            "messages": [{"role": "user", "content": "hi"}],
            "iterations_completed": 0,
            "last_step": "initialized",
            "deadline_epoch": time.time() + 60,
            "last_tool_call": None,
            "pending_operation": None,
        }
        await save_checkpoint(sf, exec_id, 1, safe_state)

        started = asyncio.Event()
        release = asyncio.Event()

        class _NoopProvider:
            async def chat(self, messages: Any, tools: Any = None) -> LLMResponse:
                return LLMResponse(content="ok")

        class _SlowResumeExecutor(ReActExecutor):
            async def resume(self, **kwargs: Any) -> str:
                await save_checkpoint(sf, exec_id, 2, _pending_state("op-mid"))
                started.set()
                await asyncio.wait_for(release.wait(), timeout=2.0)
                return "recovered-ok"

        rec = RecoveryEngine()
        rec_task = asyncio.create_task(
            rec.recover(sf, exec_id, _SlowResumeExecutor(provider=_NoopProvider()))
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)

        try:
            with pytest.raises(RecoveryConflictError, match="already active"):
                await asyncio.wait_for(
                    rec.resolve_uncertain(sf, exec_id, "abort"),
                    timeout=2.0,
                )
        finally:
            release.set()
            await asyncio.wait_for(rec_task, timeout=2.0)
    finally:
        await eng.dispose()
