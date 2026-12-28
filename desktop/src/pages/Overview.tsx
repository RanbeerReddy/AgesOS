import React from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Plus, Play } from "lucide-react";
import {
  api,
  Agent,
  Execution,
  formatDurationMs,
  formatTime,
  SystemMetrics,
} from "../api/client";
import {
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  StatTile,
  StatusBadge,
} from "../components/ui";

export interface MetricSample {
  time: string;
  llm: number;
  tools: number;
  running: number;
  queued: number;
}

export function OverviewPage({
  refetchInterval,
  samples,
  onNavigate,
  onQuickCreateAgent,
  onQuickSubmitTask,
}: {
  refetchInterval: number;
  samples: MetricSample[];
  onNavigate: (page: "agents" | "executions", executionId?: number) => void;
  onQuickCreateAgent: () => void;
  onQuickSubmitTask: (agent: Agent | null) => void;
}) {
  const qc = useQueryClient();
  const agentsQ = useQuery({
    queryKey: ["agents"],
    queryFn: api.listAgents,
    refetchInterval,
  });
  const metricsQ = useQuery({
    queryKey: ["metrics"],
    queryFn: api.getMetrics,
    refetchInterval,
  });
  const execsQ = useQuery({
    queryKey: ["overview-executions"],
    queryFn: () => api.listExecutions({ limit: 8, offset: 0 }),
    refetchInterval,
  });

  const metrics: SystemMetrics | undefined = metricsQ.data;
  const agents = agentsQ.data ?? [];
  const executions: Execution[] = execsQ.data?.items ?? [];
  const agentMap = new Map(agents.map((a) => [a.id, a.name]));

  const runningTotal = metrics
    ? metrics.running_scheduled_executions +
      metrics.running_direct_executions +
      metrics.running_recovery_executions
    : 0;

  return (
    <div className="space-y-4">
      {metricsQ.isError || agentsQ.isError ? (
        <ErrorBanner
          message="Unable to load overview data from backend."
          onRetry={() => {
            void qc.invalidateQueries();
          }}
        />
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-muted">
          Live snapshot of AegisOS runtime, execution throughput, and concurrency.
        </p>
        <div className="flex items-center gap-2">
          <Button variant="secondary" onClick={onQuickCreateAgent}>
            <Plus className="h-3.5 w-3.5" />
            New Agent
          </Button>
          <Button
            variant="primary"
            disabled={agents.length === 0}
            onClick={() => onQuickSubmitTask(agents[0] ?? null)}
          >
            <Play className="h-3.5 w-3.5" />
            Submit Task
          </Button>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatTile label="Registered Agents" value={agentsQ.data ? agents.length : "—"} />
        <StatTile label="Active Runtimes" value={metrics ? metrics.active_runtimes : "—"} />
        <StatTile
          label="Running Executions"
          value={metrics ? runningTotal : "—"}
          sub={
            metrics
              ? `sched:${metrics.running_scheduled_executions} direct:${metrics.running_direct_executions} rec:${metrics.running_recovery_executions}`
              : undefined
          }
        />
        <StatTile label="Queued Executions" value={metrics ? metrics.queued_executions : "—"} />
        <StatTile label="Completed" value={metrics ? metrics.completed_executions : "—"} />
        <StatTile label="Failed" value={metrics ? metrics.failed_executions : "—"} />
        <StatTile label="Active LLM Calls" value={metrics ? metrics.active_llm_calls : "—"} />
        <StatTile label="Active Tool Calls" value={metrics ? metrics.active_tool_calls : "—"} />
      </div>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-3">
        <Card className="p-3 xl:col-span-2">
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-xs font-semibold text-foreground">Live Concurrency Samples</h2>
            <span className="font-mono text-[10px] text-muted">
              {samples.length} sample{samples.length === 1 ? "" : "s"} collected
            </span>
          </div>
          {samples.length < 2 ? (
            <EmptyState
              title="Collecting live samples"
              description="Charts populate automatically from real backend polls while the app runs."
            />
          ) : (
            <div className="h-48 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={samples}>
                  <XAxis dataKey="time" stroke="#6b7280" fontSize={10} />
                  <YAxis stroke="#6b7280" fontSize={10} allowDecimals={false} width={28} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#14171c",
                      border: "1px solid #252a33",
                      fontSize: "11px",
                    }}
                  />
                  <Line type="monotone" dataKey="running" name="Running" stroke="#10b981" dot={false} strokeWidth={1.5} />
                  <Line type="monotone" dataKey="llm" name="LLM" stroke="#38bdf8" dot={false} strokeWidth={1.5} />
                  <Line type="monotone" dataKey="tools" name="Tools" stroke="#f59e0b" dot={false} strokeWidth={1.5} />
                  <Line type="monotone" dataKey="queued" name="Queued" stroke="#9ca3af" dot={false} strokeWidth={1.5} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </Card>

        <Card className="p-3">
          <h2 className="mb-2 text-xs font-semibold text-foreground">Recent Activity</h2>
          {executions.length === 0 ? (
            <EmptyState title="No executions yet" description="Submit a task to see runtime activity." />
          ) : (
            <div className="space-y-2 max-h-48 overflow-y-auto pr-1">
              {executions.slice(0, 6).map((ex) => (
                <button
                  key={ex.id}
                  onClick={() => onNavigate("executions", ex.id)}
                  className="flex w-full items-center justify-between gap-2 rounded border border-border bg-canvas px-2.5 py-1.5 text-left hover:border-zinc-600"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-[11px] text-emerald-400">#{ex.id}</span>
                      <span className="truncate text-[11px] text-foreground">
                        {agentMap.get(ex.agent_id) ?? `Agent ${ex.agent_id}`}
                      </span>
                    </div>
                    <p className="truncate text-[11px] text-muted">{ex.task_input}</p>
                  </div>
                  <StatusBadge status={ex.status} />
                </button>
              ))}
            </div>
          )}
        </Card>
      </div>

      <Card className="overflow-hidden">
        <div className="flex items-center justify-between border-b border-border px-3 py-2">
          <h2 className="text-xs font-semibold text-foreground">Recent Executions</h2>
          <Button variant="ghost" size="xs" onClick={() => onNavigate("executions")}>
            View all
          </Button>
        </div>
        {executions.length === 0 ? (
          <div className="p-4">
            <EmptyState title="No executions recorded" />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-border bg-elevated/50 text-[11px] text-muted">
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
                {executions.slice(0, 8).map((ex) => (
                  <tr
                    key={ex.id}
                    onClick={() => onNavigate("executions", ex.id)}
                    className="cursor-pointer hover:bg-elevated/40"
                  >
                    <td className="px-3 py-1.5 font-mono text-emerald-400">#{ex.id}</td>
                    <td className="px-3 py-1.5">{agentMap.get(ex.agent_id) ?? ex.agent_id}</td>
                    <td className="max-w-xs truncate px-3 py-1.5 text-muted">{ex.task_input}</td>
                    <td className="px-3 py-1.5">
                      <StatusBadge status={ex.status} />
                    </td>
                    <td className="px-3 py-1.5 font-mono text-muted">{formatTime(ex.created_at)}</td>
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
    </div>
  );
}
