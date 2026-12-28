import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw, Search, Ban, ChevronLeft, ChevronRight, ShieldCheck } from "lucide-react";
import {
  api,
  ApiError,
  formatDurationMs,
  formatTime,
} from "../api/client";
import {
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  Input,
  Select,
  StatusBadge,
} from "../components/ui";

const PAGE_SIZE = 20;

export function ExecutionsPage({
  refetchInterval,
  initialExecutionId,
  notify,
}: {
  refetchInterval: number;
  initialExecutionId?: number | null;
  notify: (kind: "success" | "error", msg: string) => void;
}) {
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [page, setPage] = useState(0);
  const [selectedId, setSelectedId] = useState<number | null>(initialExecutionId ?? null);
  const [resolveOutput, setResolveOutput] = useState("");
  const [ackUncertainty, setAckUncertainty] = useState(false);
  const [needsResolution, setNeedsResolution] = useState(false);

  useEffect(() => {
    if (initialExecutionId) {
      setSelectedId(initialExecutionId);
      setNeedsResolution(false);
      setAckUncertainty(false);
    }
  }, [initialExecutionId]);

  const agentsQ = useQuery({
    queryKey: ["agents"],
    queryFn: api.listAgents,
    refetchInterval,
  });
  const agents = agentsQ.data ?? [];
  const agentMap = new Map(agents.map((a) => [a.id, a.name]));

  const execsQ = useQuery({
    queryKey: ["executions-page", page, statusFilter],
    queryFn: () =>
      api.listExecutions({
        limit: PAGE_SIZE,
        offset: page * PAGE_SIZE,
        status: statusFilter || undefined,
      }),
    refetchInterval,
  });

  const metricsQ = useQuery({
    queryKey: ["metrics"],
    queryFn: api.getMetrics,
    refetchInterval,
  });

  const pageItems = execsQ.data?.items ?? [];
  const total = execsQ.data?.total ?? 0;

  const filtered = pageItems.filter((ex) => {
    if (!search.trim()) return true;
    const q = search.toLowerCase();
    return (
      String(ex.id).includes(q) ||
      ex.task_input.toLowerCase().includes(q) ||
      ex.status.toLowerCase().includes(q) ||
      (agentMap.get(ex.agent_id) ?? "").toLowerCase().includes(q)
    );
  });

  const selected = pageItems.find((ex) => ex.id === selectedId) ?? filtered[0] ?? null;

  const eventsQ = useQuery({
    queryKey: ["execution-events", selected?.id],
    enabled: selected !== null,
    queryFn: () => api.getExecutionEvents(selected!.id),
    refetchInterval,
  });

  const recoverMut = useMutation({
    mutationFn: (id: number) => api.recoverExecution(id),
    onSuccess: (res) => {
      setNeedsResolution(false);
      notify("success", `Recovered execution #${res.execution_id} (step ${res.restored_step}) -> ${res.status}`);
      void qc.invalidateQueries();
    },
    onError: (err) => {
      if (err instanceof ApiError && err.status === 409 && /manual resolution/i.test(err.message)) {
        setNeedsResolution(true);
      }
      notify("error", err instanceof ApiError ? err.message : "Recovery failed");
    },
  });

  const resolveMut = useMutation({
    mutationFn: (payload: {
      id: number;
      action: "confirm_completed" | "authorize_retry" | "abort";
      output?: string;
      acknowledge_uncertainty?: boolean;
    }) =>
      api.resolveExecution(payload.id, {
        action: payload.action,
        output: payload.output || undefined,
        acknowledge_uncertainty: payload.acknowledge_uncertainty,
      }),
    onSuccess: (res) => {
      setNeedsResolution(false);
      setResolveOutput("");
      setAckUncertainty(false);
      notify("success", `Resolved execution #${res.execution_id} -> ${res.status}`);
      void qc.invalidateQueries();
    },
    onError: (err) => {
      notify("error", err instanceof ApiError ? err.message : "Resolution failed");
    },
  });

  const cancelMut = useMutation({
    mutationFn: (executionId: number) => api.cancelExecution(executionId),
    onSuccess: (ex) => {
      notify("success", `Cancelled execution #${ex.id}`);
      void qc.invalidateQueries();
    },
    onError: (err) => {
      notify("error", err instanceof ApiError ? err.message : "Cancellation failed");
    },
  });

  const isActive = selected !== null && ["queued", "running"].includes(selected.status);
  const sandboxForSelected = selected
    ? metricsQ.data?.sandbox_by_execution?.[String(selected.id)] ??
      (metricsQ.data?.last_sandbox?.execution_id === selected.id
        ? metricsQ.data.last_sandbox
        : null)
    : null;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="space-y-3">
      {execsQ.isError ? (
        <ErrorBanner message="Failed to fetch executions." onRetry={() => void execsQ.refetch()} />
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <div className="relative w-64">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-muted" />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter current page..."
              className="pl-8"
            />
          </div>
          <Select
            className="w-36"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setPage(0);
            }}
          >
            <option value="">All statuses</option>
            <option value="queued">QUEUED</option>
            <option value="running">RUNNING</option>
            <option value="completed">COMPLETED</option>
            <option value="failed">FAILED</option>
            <option value="cancelled">CANCELLED</option>
          </Select>
        </div>
        <div className="flex items-center gap-2 font-mono text-[11px] text-muted">
          <span>
            {total} total · Page {page + 1}/{totalPages}
          </span>
          <Button
            size="xs"
            disabled={page === 0}
            onClick={() => setPage((p) => Math.max(0, p - 1))}
          >
            <ChevronLeft className="h-3 w-3" />
          </Button>
          <Button
            size="xs"
            disabled={page + 1 >= totalPages}
            onClick={() => setPage((p) => p + 1)}
          >
            <ChevronRight className="h-3 w-3" />
          </Button>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-5">
        <Card className="overflow-hidden xl:col-span-3">
          {filtered.length === 0 ? (
            <div className="p-4">
              <EmptyState title="No matching executions" />
            </div>
          ) : (
            <div className="overflow-x-auto max-h-[calc(100vh-200px)] overflow-y-auto">
              <table className="w-full text-left text-xs">
                <thead className="sticky top-0 border-b border-border bg-elevated text-[11px] text-muted">
                  <tr>
                    <th className="px-3 py-2 font-medium">ID</th>
                    <th className="px-3 py-2 font-medium">Agent</th>
                    <th className="px-3 py-2 font-medium">Task</th>
                    <th className="px-3 py-2 font-medium">Status</th>
                    <th className="px-3 py-2 font-medium">Created</th>
                    <th className="px-3 py-2 font-medium">Duration</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {filtered.map((ex) => (
                    <tr
                      key={ex.id}
                      onClick={() => setSelectedId(ex.id)}
                      className={`cursor-pointer ${
                        selected?.id === ex.id ? "bg-elevated" : "hover:bg-elevated/40"
                      }`}
                    >
                      <td className="px-3 py-1.5 font-mono text-emerald-400">#{ex.id}</td>
                      <td className="px-3 py-1.5">{agentMap.get(ex.agent_id) ?? ex.agent_id}</td>
                      <td className="max-w-[200px] truncate px-3 py-1.5 text-muted">
                        {ex.task_input}
                      </td>
                      <td className="px-3 py-1.5">
                        <StatusBadge status={ex.status} />
                      </td>
                      <td className="px-3 py-1.5 font-mono text-muted">
                        {formatTime(ex.created_at)}
                      </td>
                      <td className="px-3 py-1.5 font-mono text-muted">
                        {formatDurationMs(ex.created_at, ex.completed_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card className="p-4 space-y-3 xl:col-span-2 max-h-[calc(100vh-200px)] overflow-y-auto">
          {!selected ? (
            <EmptyState title="Select an execution" description="Click any row to inspect details and trace events." />
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5">
                <div className="flex items-center gap-2">
                  <span className="font-mono text-xs font-semibold text-emerald-400">
                    #{selected.id}
                  </span>
                  <StatusBadge status={selected.status} />
                  {selected.memory_eligible ? (
                    <span className="rounded border border-teal-800/70 bg-teal-950/60 px-1.5 py-0.5 font-mono text-[10px] text-teal-300">
                      MEM
                    </span>
                  ) : null}
                </div>
                <div className="flex items-center gap-1.5">
                  {isActive ? (
                    <Button
                      size="xs"
                      variant="danger"
                      disabled={cancelMut.isPending}
                      onClick={() => cancelMut.mutate(selected.id)}
                    >
                      <Ban className="h-3 w-3" />
                      Cancel
                    </Button>
                  ) : null}
                  {isActive ? (
                    <Button
                      size="xs"
                      disabled={recoverMut.isPending}
                      onClick={() => recoverMut.mutate(selected.id)}
                    >
                      <RotateCcw className="h-3 w-3" />
                      Recover
                    </Button>
                  ) : null}
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2 text-[11px]">
                <div>
                  <span className="text-muted">Agent: </span>
                  <span className="font-mono text-foreground">
                    {agentMap.get(selected.agent_id) ?? `#${selected.agent_id}`}
                  </span>
                </div>
                <div>
                  <span className="text-muted">Duration: </span>
                  <span className="font-mono text-foreground">
                    {formatDurationMs(selected.created_at, selected.completed_at)}
                  </span>
                </div>
                <div>
                  <span className="text-muted">Created: </span>
                  <span className="font-mono text-foreground">{formatTime(selected.created_at)}</span>
                </div>
                <div>
                  <span className="text-muted">Completed: </span>
                  <span className="font-mono text-foreground">{formatTime(selected.completed_at)}</span>
                </div>
              </div>

              <div>
                <div className="mb-1 text-[10px] font-medium uppercase tracking-wide text-muted">
                  Task Input
                </div>
                <pre className="whitespace-pre-wrap break-words rounded border border-border bg-canvas p-2 font-mono text-[11px] text-foreground">
                  {selected.task_input}
                </pre>
              </div>

              <div>
                <div className="mb-1 text-[10px] font-medium uppercase tracking-wide text-muted">
                  {selected.status === "failed" ? "Error / Output (untrusted)" : "Output (untrusted)"}
                </div>
                <pre className="whitespace-pre-wrap break-words rounded border border-border bg-canvas p-2 font-mono text-[11px] text-zinc-300">
                  {selected.task_output ?? "—"}
                </pre>
              </div>

              {isActive ? (
                <div className="rounded border border-amber-800/60 bg-amber-950/20 p-2.5 space-y-2">
                  <div className="flex items-center gap-1.5 text-[11px] font-semibold text-amber-300">
                    <ShieldCheck className="h-3.5 w-3.5" />
                    Manual Recovery Resolution
                    {needsResolution ? (
                      <span className="ml-auto font-mono text-[10px] text-rose-300">
                        Required
                      </span>
                    ) : null}
                  </div>
                  <p className="text-[10px] text-muted">
                    Use only when recovery detects an unresolved non-idempotent operation.
                  </p>
                  <Input
                    value={resolveOutput}
                    onChange={(e) => setResolveOutput(e.target.value)}
                    placeholder="Optional confirmed output..."
                  />
                  <label className="flex items-center gap-2 text-[11px] text-zinc-300">
                    <input
                      type="checkbox"
                      checked={ackUncertainty}
                      onChange={(e) => setAckUncertainty(e.target.checked)}
                      className="rounded border-border bg-canvas accent-amber-500"
                    />
                    Acknowledge uncertain side effect before retry
                  </label>
                  <div className="flex flex-wrap gap-1.5">
                    <Button
                      size="xs"
                      variant="primary"
                      disabled={resolveMut.isPending}
                      onClick={() =>
                        resolveMut.mutate({
                          id: selected.id,
                          action: "confirm_completed",
                          output: resolveOutput.trim() || undefined,
                        })
                      }
                    >
                      Confirm Completed
                    </Button>
                    <Button
                      size="xs"
                      disabled={resolveMut.isPending || !ackUncertainty}
                      onClick={() =>
                        resolveMut.mutate({
                          id: selected.id,
                          action: "authorize_retry",
                          acknowledge_uncertainty: ackUncertainty,
                        })
                      }
                    >
                      Authorize Retry
                    </Button>
                    <Button
                      size="xs"
                      variant="danger"
                      disabled={resolveMut.isPending}
                      onClick={() =>
                        resolveMut.mutate({ id: selected.id, action: "abort" })
                      }
                    >
                      Abort
                    </Button>
                  </div>
                </div>
              ) : null}

              {sandboxForSelected ? (
                <div className="rounded border border-border bg-canvas p-2 text-[10px] font-mono text-muted flex flex-wrap gap-x-3 gap-y-1">
                  <span className="text-foreground font-sans font-medium">
                    Sandbox Telemetry (#{sandboxForSelected.execution_id}):
                  </span>
                  <span>exit:{sandboxForSelected.exit_code ?? "—"}</span>
                  <span>timeout:{sandboxForSelected.timed_out ? "yes" : "no"}</span>
                  <span>wall:{sandboxForSelected.execution_duration.toFixed(3)}s</span>
                  <span>cpu:{sandboxForSelected.cpu_time !== null ? `${sandboxForSelected.cpu_time.toFixed(4)}s` : "—"}</span>
                  <span>rss:{sandboxForSelected.peak_memory !== null ? `${sandboxForSelected.peak_memory}KB` : "—"}</span>
                </div>
              ) : null}

              <div>
                <div className="mb-1.5 text-[10px] font-medium uppercase tracking-wide text-muted">
                  Event Timeline ({eventsQ.data?.length ?? 0})
                </div>
                {(eventsQ.data ?? []).length === 0 ? (
                  <p className="text-[11px] text-muted">No events recorded for this execution.</p>
                ) : (
                  <div className="space-y-1.5">
                    {(eventsQ.data ?? []).map((ev) => (
                      <div
                        key={ev.id}
                        className="rounded border border-border bg-canvas px-2.5 py-1.5 text-[11px]"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono font-medium text-emerald-300">
                            {ev.event_type}
                          </span>
                          <span className="font-mono text-[10px] text-muted">
                            {formatTime(ev.timestamp)}
                          </span>
                        </div>
                        {Object.keys(ev.details).length > 0 ? (
                          <pre className="mt-1 whitespace-pre-wrap break-all font-mono text-[10px] text-muted">
                            {JSON.stringify(ev.details)}
                          </pre>
                        ) : null}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          )}
        </Card>
      </div>
    </div>
  );
}
