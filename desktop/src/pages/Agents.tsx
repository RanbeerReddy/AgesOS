import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pause, Play, Plus, RotateCcw, Square, Trash2 } from "lucide-react";
import { Agent, api, ApiError, formatTime } from "../api/client";
import {
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  StatusBadge,
} from "../components/ui";

export function AgentsPage({
  refetchInterval,
  onCreateAgent,
  onSubmitTask,
  onOpenExecution,
  notify,
}: {
  refetchInterval: number;
  onCreateAgent: () => void;
  onSubmitTask: (agent: Agent) => void;
  onOpenExecution: (executionId: number) => void;
  notify: (kind: "success" | "error", msg: string) => void;
}) {
  const qc = useQueryClient();
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);

  const agentsQ = useQuery({
    queryKey: ["agents"],
    queryFn: api.listAgents,
    refetchInterval,
  });
  const agents = agentsQ.data ?? [];
  const selected = agents.find((a) => a.id === selectedId) ?? agents[0] ?? null;

  const execsQ = useQuery({
    queryKey: ["agent-executions", selected?.id],
    enabled: selected !== null,
    queryFn: () => api.listAgentExecutions(selected!.id),
    refetchInterval,
  });

  const lifecycleMut = useMutation({
    mutationFn: ({ id, action }: { id: number; action: "start" | "pause" | "resume" | "stop" }) =>
      api.lifecycleAction(id, action),
    onSuccess: (updated, vars) => {
      notify("success", `Agent ${updated.name} -> ${updated.status.toUpperCase()} (${vars.action})`);
      void qc.invalidateQueries({ queryKey: ["agents"] });
      void qc.invalidateQueries({ queryKey: ["metrics"] });
      void qc.invalidateQueries({ queryKey: ["runtimes"] });
    },
    onError: (err) => {
      notify("error", err instanceof ApiError ? err.message : "Lifecycle action failed");
    },
  });

  const deleteMut = useMutation({
    mutationFn: (id: number) => api.deleteAgent(id),
    onSuccess: (_, deletedId) => {
      setConfirmDeleteId(null);
      if (selectedId === deletedId) {
        setSelectedId(null);
      }
      notify("success", `Agent #${deletedId} deleted`);
      void qc.invalidateQueries({ queryKey: ["agents"] });
      void qc.invalidateQueries({ queryKey: ["metrics"] });
      void qc.invalidateQueries({ queryKey: ["runtimes"] });
      void qc.invalidateQueries({ queryKey: ["executions"] });
    },
    onError: (err) => {
      setConfirmDeleteId(null);
      notify("error", err instanceof ApiError ? err.message : "Failed to delete agent");
    },
  });

  const grantMut = useMutation({
    mutationFn: (id: number) =>
      api.setAgentPermissions(id, {
        native_list_directory: "ALLOW",
        native_search_files: "ALLOW",
        native_read_file: "ALLOW",
        native_create_directory: "ALLOW",
        native_create_file: "ALLOW",
        native_move_file: "ALLOW",
        native_copy_file: "ALLOW",
        native_delete_file: "ALLOW",
        native_system_monitor: "ALLOW",
        native_pdf_read: "ALLOW",
        native_pdf_edit: "ALLOW",
        native_list_agents: "ALLOW",
        native_delegate_task: "ALLOW",
        native_run_command: "ALLOW",
      }),
    onSuccess: (res) => {
      notify(
        "success",
        `Granted file & command tools to Agent #${res.agent_id} (critical/system paths & installs require approval)`
      );
    },
    onError: (err) => {
      notify("error", err instanceof ApiError ? err.message : "Failed to grant permissions");
    },
  });

  return (
    <div className="space-y-3">
      {agentsQ.isError ? (
        <ErrorBanner
          message="Failed to fetch agents."
          onRetry={() => void agentsQ.refetch()}
        />
      ) : null}

      <div className="flex items-center justify-between">
        <p className="text-xs text-muted">Manage registered agents and lifecycle state transitions.</p>
        <Button variant="primary" onClick={onCreateAgent}>
          <Plus className="h-3.5 w-3.5" />
          Create Agent
        </Button>
      </div>

      {agents.length === 0 ? (
        <EmptyState
          title="No agents registered"
          description="Create an agent to start managing its runtime lifecycle and executing tasks."
        />
      ) : (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
          <Card className="overflow-hidden lg:col-span-1">
            <div className="border-b border-border px-3 py-2 text-xs font-semibold">
              Agents ({agents.length})
            </div>
            <div className="divide-y divide-border max-h-[calc(100vh-210px)] overflow-y-auto">
              {agents.map((agent) => (
                <button
                  key={agent.id}
                  onClick={() => setSelectedId(agent.id)}
                  className={`flex w-full items-center justify-between gap-2 px-3 py-2.5 text-left transition-colors ${
                    selected?.id === agent.id ? "bg-elevated" : "hover:bg-elevated/40"
                  }`}
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-[11px] text-emerald-400">#{agent.id}</span>
                      <span className="truncate font-medium text-foreground">{agent.name}</span>
                    </div>
                    <p className="truncate text-[11px] text-muted">
                      {agent.description || "No description"}
                    </p>
                  </div>
                  <StatusBadge status={agent.status} />
                </button>
              ))}
            </div>
          </Card>

          {selected ? (
            <Card className="p-4 space-y-4 lg:col-span-2">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-3">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-xs text-emerald-400">#{selected.id}</span>
                    <h2 className="text-sm font-semibold text-foreground">{selected.name}</h2>
                    <StatusBadge status={selected.status} />
                  </div>
                  <p className="mt-1 text-xs text-muted">
                    {selected.description || "No description provided."}
                  </p>
                  <p className="mt-1 font-mono text-[10px] text-zinc-500">
                    Created: {new Date(selected.created_at).toLocaleString()}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <Button
                    disabled={grantMut.isPending}
                    onClick={() => grantMut.mutate(selected.id)}
                  >
                    Grant Native Tools
                  </Button>
                  <Button variant="primary" onClick={() => onSubmitTask(selected)}>
                    <Play className="h-3.5 w-3.5" />
                    Submit Task
                  </Button>
                </div>
              </div>

              <div>
                <div className="mb-2 text-[11px] font-medium uppercase tracking-wide text-muted">
                  Lifecycle Controls
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button
                    disabled={
                      lifecycleMut.isPending ||
                      !["created", "initializing"].includes(selected.status)
                    }
                    onClick={() => lifecycleMut.mutate({ id: selected.id, action: "start" })}
                  >
                    <Play className="h-3.5 w-3.5 text-emerald-400" />
                    Start
                  </Button>
                  <Button
                    disabled={lifecycleMut.isPending || selected.status !== "running"}
                    onClick={() => lifecycleMut.mutate({ id: selected.id, action: "pause" })}
                  >
                    <Pause className="h-3.5 w-3.5 text-amber-400" />
                    Pause
                  </Button>
                  <Button
                    disabled={lifecycleMut.isPending || selected.status !== "paused"}
                    onClick={() => lifecycleMut.mutate({ id: selected.id, action: "resume" })}
                  >
                    <RotateCcw className="h-3.5 w-3.5 text-sky-400" />
                    Resume
                  </Button>
                  <Button
                    variant="danger"
                    disabled={
                      lifecycleMut.isPending ||
                      !["initializing", "running", "paused"].includes(selected.status)
                    }
                    onClick={() => lifecycleMut.mutate({ id: selected.id, action: "stop" })}
                  >
                    <Square className="h-3.5 w-3.5" />
                    Stop
                  </Button>
                  {confirmDeleteId === selected.id ? (
                    <>
                      <Button
                        variant="danger"
                        disabled={deleteMut.isPending}
                        onClick={() => deleteMut.mutate(selected.id)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                        Confirm Delete
                      </Button>
                      <Button
                        variant="ghost"
                        disabled={deleteMut.isPending}
                        onClick={() => setConfirmDeleteId(null)}
                      >
                        Cancel
                      </Button>
                    </>
                  ) : (
                    <Button
                      variant="danger"
                      disabled={
                        deleteMut.isPending ||
                        ["initializing", "running", "paused"].includes(selected.status)
                      }
                      onClick={() => setConfirmDeleteId(selected.id)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Delete
                    </Button>
                  )}
                </div>
              </div>

              <div>
                <div className="mb-2 text-[11px] font-medium uppercase tracking-wide text-muted">
                  Execution History
                </div>
                {(execsQ.data ?? []).length === 0 ? (
                  <EmptyState title="No executions for this agent" />
                ) : (
                  <div className="overflow-x-auto rounded border border-border">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-border bg-elevated/50 text-[11px] text-muted">
                        <tr>
                          <th className="px-3 py-1.5 font-medium">ID</th>
                          <th className="px-3 py-1.5 font-medium">Task</th>
                          <th className="px-3 py-1.5 font-medium">Status</th>
                          <th className="px-3 py-1.5 font-medium">Created</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {(execsQ.data ?? [])
                          .slice()
                          .reverse()
                          .map((ex) => (
                            <tr
                              key={ex.id}
                              onClick={() => onOpenExecution(ex.id)}
                              className="cursor-pointer hover:bg-elevated/40"
                            >
                              <td className="px-3 py-1.5 font-mono text-emerald-400">#{ex.id}</td>
                              <td className="max-w-xs truncate px-3 py-1.5 text-muted">
                                {ex.task_input}
                              </td>
                              <td className="px-3 py-1.5">
                                <StatusBadge status={ex.status} />
                              </td>
                              <td className="px-3 py-1.5 font-mono text-muted">
                                {formatTime(ex.created_at)}
                              </td>
                            </tr>
                          ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </Card>
          ) : null}
        </div>
      )}
    </div>
  );
}
