import React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban } from "lucide-react";
import { api, ApiError, formatTime, PRIORITY_LABELS } from "../api/client";
import {
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  ProgressBar,
  StatTile,
  StatusBadge,
} from "../components/ui";

export function SchedulerPage({
  refetchInterval,
  notify,
}: {
  refetchInterval: number;
  notify: (kind: "success" | "error", msg: string) => void;
}) {
  const qc = useQueryClient();
  const statusQ = useQuery({
    queryKey: ["scheduler-status"],
    queryFn: api.getSchedulerStatus,
    refetchInterval,
  });
  const tasksQ = useQuery({
    queryKey: ["scheduler-tasks"],
    queryFn: api.listSchedulerTasks,
    refetchInterval,
  });

  const cancelMut = useMutation({
    mutationFn: (id: string) => api.cancelSchedulerTask(id),
    onSuccess: () => {
      notify("success", "Task cancelled");
      void qc.invalidateQueries();
    },
    onError: (err) => {
      notify("error", err instanceof ApiError ? err.message : "Cancel failed");
    },
  });

  const s = statusQ.data;
  const tasks = tasksQ.data?.tasks ?? [];

  return (
    <div className="space-y-4">
      {statusQ.isError || tasksQ.isError ? (
        <ErrorBanner
          message="Failed to fetch scheduler status."
          onRetry={() => void qc.invalidateQueries()}
        />
      ) : null}

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatTile label="Queued Tasks" value={s ? s.queued_tasks : "—"} />
        <StatTile label="Running Scheduled Tasks" value={s ? s.running_tasks : "—"} />
        <StatTile
          label="LLM Concurrency"
          value={s ? `${s.active_llm_calls} / ${s.max_concurrent_llm_calls}` : "—"}
        />
        <StatTile
          label="Tool Concurrency"
          value={s ? `${s.active_tool_calls} / ${s.max_concurrent_tool_calls}` : "—"}
        />
      </div>

      <Card className="p-4 space-y-4">
        <h2 className="text-xs font-semibold text-foreground">Resource Concurrency Limits</h2>
        {s ? (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <ProgressBar
              label="Active Model Requests (K_LLM)"
              value={s.active_llm_calls}
              max={s.max_concurrent_llm_calls}
            />
            <ProgressBar
              label="Active Tool Executions (K_TOOL)"
              value={s.active_tool_calls}
              max={s.max_concurrent_tool_calls}
            />
          </div>
        ) : (
          <EmptyState title="Concurrency metrics unavailable" />
        )}
      </Card>

      <Card className="overflow-hidden">
        <div className="border-b border-border px-3 py-2 text-xs font-semibold">
          Scheduled Tasks ({tasks.length})
        </div>
        {tasks.length === 0 ? (
          <div className="p-4">
            <EmptyState
              title="No scheduler tasks"
              description="Submit a scheduled execution from the Agents page to populate the queue."
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-border bg-elevated/50 text-[11px] text-muted">
                <tr>
                  <th className="px-3 py-2 font-medium">Task ID</th>
                  <th className="px-3 py-2 font-medium">Agent</th>
                  <th className="px-3 py-2 font-medium">Exec</th>
                  <th className="px-3 py-2 font-medium">Priority</th>
                  <th className="px-3 py-2 font-medium">Status</th>
                  <th className="px-3 py-2 font-medium">Created</th>
                  <th className="px-3 py-2 font-medium text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {tasks.map((t) => (
                  <tr key={t.id} className="hover:bg-elevated/40">
                    <td className="px-3 py-1.5 font-mono text-[11px] text-zinc-300">
                      {t.id.slice(0, 8)}
                    </td>
                    <td className="px-3 py-1.5 font-mono">#{t.agent_id}</td>
                    <td className="px-3 py-1.5 font-mono text-emerald-400">
                      {t.execution_id ? `#${t.execution_id}` : "—"}
                    </td>
                    <td className="px-3 py-1.5 font-mono text-[11px]">
                      {PRIORITY_LABELS[t.priority] ?? t.priority} ({t.priority})
                    </td>
                    <td className="px-3 py-1.5">
                      <StatusBadge status={t.status} />
                    </td>
                    <td className="px-3 py-1.5 font-mono text-muted">
                      {formatTime(t.created_at)}
                    </td>
                    <td className="px-3 py-1.5 text-right">
                      {t.status === "PENDING" ? (
                        <Button
                          size="xs"
                          variant="danger"
                          disabled={cancelMut.isPending}
                          onClick={() => cancelMut.mutate(t.id)}
                        >
                          <Ban className="h-3 w-3" />
                          Cancel
                        </Button>
                      ) : (
                        <span className="text-[11px] text-zinc-600">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
