import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight } from "lucide-react";
import {
  Bar,
  BarChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api, formatTime } from "../api/client";
import {
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  Select,
  StatTile,
} from "../components/ui";

const AUDIT_PAGE_SIZE = 15;

export function ObservabilityPage({ refetchInterval }: { refetchInterval: number }) {
  const [execFilter, setExecFilter] = useState<string>("");
  const [typeFilter, setTypeFilter] = useState<string>("ALL");
  const [auditPage, setAuditPage] = useState(0);

  const metricsQ = useQuery({
    queryKey: ["metrics"],
    queryFn: api.getMetrics,
    refetchInterval,
  });
  const execsQ = useQuery({
    queryKey: ["obs-executions"],
    queryFn: () => api.listExecutions({ limit: 50, offset: 0 }),
    refetchInterval,
  });
  const auditQ = useQuery({
    queryKey: ["audit-logs", auditPage],
    queryFn: () =>
      api.listAuditLogs({ limit: AUDIT_PAGE_SIZE, offset: auditPage * AUDIT_PAGE_SIZE }),
    refetchInterval,
  });

  const execList = execsQ.data?.items ?? [];
  const targetExecId = execFilter
    ? Number(execFilter)
    : execList[0]?.id ?? null;

  const eventsQ = useQuery({
    queryKey: ["execution-events", targetExecId],
    enabled: targetExecId !== null,
    queryFn: () => api.getExecutionEvents(targetExecId!),
    refetchInterval,
  });

  const m = metricsQ.data;
  const durationRows = m
    ? [
        { name: "Model", lastMs: m.durations.model_request.last_seconds !== null ? Number((m.durations.model_request.last_seconds * 1000).toFixed(2)) : null, count: m.durations.model_request.count, total: m.durations.model_request.total_seconds },
        { name: "Tool", lastMs: m.durations.tool_execution.last_seconds !== null ? Number((m.durations.tool_execution.last_seconds * 1000).toFixed(2)) : null, count: m.durations.tool_execution.count, total: m.durations.tool_execution.total_seconds },
        { name: "Memory", lastMs: m.durations.memory_retrieval.last_seconds !== null ? Number((m.durations.memory_retrieval.last_seconds * 1000).toFixed(2)) : null, count: m.durations.memory_retrieval.count, total: m.durations.memory_retrieval.total_seconds },
        { name: "Sandbox", lastMs: m.durations.sandbox_execution.last_seconds !== null ? Number((m.durations.sandbox_execution.last_seconds * 1000).toFixed(2)) : null, count: m.durations.sandbox_execution.count, total: m.durations.sandbox_execution.total_seconds },
      ]
    : [];

  const measuredBars = durationRows.filter((r) => r.count > 0 && r.lastMs !== null);
  const events = eventsQ.data ?? [];
  const eventTypes = Array.from(new Set(events.map((e) => e.event_type)));
  const visibleEvents =
    typeFilter === "ALL" ? events : events.filter((e) => e.event_type === typeFilter);

  return (
    <div className="space-y-4">
      {metricsQ.isError ? (
        <ErrorBanner
          message="Failed to fetch runtime metrics."
          onRetry={() => void metricsQ.refetch()}
        />
      ) : null}

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatTile label="Completed" value={m ? m.completed_executions : "—"} />
        <StatTile label="Failed" value={m ? m.failed_executions : "—"} />
        <StatTile label="Cancelled" value={m ? m.cancelled_executions : "—"} />
        <StatTile label="Recovery Attempts" value={m ? m.recovery_attempts : "—"} />
      </div>

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <Card className="p-3">
          <h2 className="mb-2 text-xs font-semibold text-foreground">
            Last Recorded Latency (ms)
          </h2>
          {measuredBars.length === 0 ? (
            <EmptyState
              title="No latency measurements yet"
              description="Run executions to record real model, tool, memory, and sandbox durations."
            />
          ) : (
            <div className="h-48 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={measuredBars}>
                  <XAxis dataKey="name" stroke="#6b7280" fontSize={10} />
                  <YAxis stroke="#6b7280" fontSize={10} width={44} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#14171c",
                      border: "1px solid #252a33",
                      fontSize: "11px",
                    }}
                  />
                  <Bar dataKey="lastMs" name="Last (ms)" fill="#10b981" radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </Card>

        <Card className="p-3">
          <h2 className="mb-2 text-xs font-semibold text-foreground">Duration Summary</h2>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-border text-[11px] text-muted">
                <tr>
                  <th className="py-1.5 font-medium">Operation</th>
                  <th className="py-1.5 font-medium">Count</th>
                  <th className="py-1.5 font-medium">Last</th>
                  <th className="py-1.5 font-medium">Total</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border font-mono text-[11px]">
                {durationRows.map((row) => (
                  <tr key={row.name}>
                    <td className="py-1.5 font-sans text-foreground">{row.name}</td>
                    <td className="py-1.5 text-muted">{row.count}</td>
                    <td className="py-1.5 text-foreground">
                      {row.lastMs !== null ? `${row.lastMs}ms` : "—"}
                    </td>
                    <td className="py-1.5 text-muted">
                      {row.count > 0 ? `${row.total.toFixed(4)}s` : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="mt-3 rounded border border-border bg-canvas p-2.5 text-[11px]">
            <div className="mb-1.5 font-medium text-foreground">
              Latest Sandbox Telemetry (child-process, C++ supervisor
              {m?.last_sandbox?.execution_id != null
                ? `, exec #${m.last_sandbox.execution_id}`
                : ""}
              )
            </div>
            {m?.last_sandbox ? (
              <div className="grid grid-cols-2 gap-1.5 font-mono text-[11px] sm:grid-cols-3">
                <div>
                  <span className="text-muted">CPU: </span>
                  {m.last_sandbox.cpu_time !== null ? `${m.last_sandbox.cpu_time.toFixed(4)}s` : "—"}
                </div>
                <div>
                  <span className="text-muted">Peak RSS: </span>
                  {m.last_sandbox.peak_memory !== null ? `${m.last_sandbox.peak_memory} KB` : "—"}
                </div>
                <div>
                  <span className="text-muted">Wall: </span>
                  {`${m.last_sandbox.execution_duration.toFixed(3)}s`}
                </div>
                <div>
                  <span className="text-muted">Exit: </span>
                  {m.last_sandbox.exit_code ?? "—"}
                </div>
                <div>
                  <span className="text-muted">Timed out: </span>
                  {m.last_sandbox.timed_out ? "yes" : "no"}
                </div>
                <div>
                  <span className="text-muted">Truncated: </span>
                  {m.last_sandbox.output_truncated ? "yes" : "no"}
                </div>
              </div>
            ) : (
              <p className="text-[11px] text-zinc-500">
                Unavailable — no sandbox runs recorded in this backend session.
              </p>
            )}
          </div>
        </Card>
      </div>

      <Card className="p-3 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-xs font-semibold text-foreground">Execution Event Viewer</h2>
          <div className="flex items-center gap-2">
            <Select
              value={targetExecId ?? ""}
              onChange={(e) => {
                setExecFilter(e.target.value);
                setTypeFilter("ALL");
              }}
              className="w-40"
            >
              {execList.length === 0 ? (
                <option value="">No executions</option>
              ) : (
                execList.map((ex) => (
                  <option key={ex.id} value={ex.id}>
                    Execution #{ex.id} ({ex.status})
                  </option>
                ))
              )}
            </Select>
            <Select
              value={typeFilter}
              onChange={(e) => setTypeFilter(e.target.value)}
              className="w-44"
            >
              <option value="ALL">All event types</option>
              {eventTypes.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </Select>
          </div>
        </div>
        {visibleEvents.length === 0 ? (
          <EmptyState title="No events available" />
        ) : (
          <div className="overflow-x-auto max-h-64 overflow-y-auto rounded border border-border">
            <table className="w-full text-left text-xs">
              <thead className="sticky top-0 border-b border-border bg-elevated text-[11px] text-muted">
                <tr>
                  <th className="px-3 py-1.5 font-medium">Time</th>
                  <th className="px-3 py-1.5 font-medium">Event</th>
                  <th className="px-3 py-1.5 font-medium">Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border font-mono text-[11px]">
                {visibleEvents.map((ev) => (
                  <tr key={ev.id}>
                    <td className="whitespace-nowrap px-3 py-1.5 text-muted">
                      {formatTime(ev.timestamp)}
                    </td>
                    <td className="whitespace-nowrap px-3 py-1.5 text-emerald-300">
                      {ev.event_type}
                    </td>
                    <td className="break-all px-3 py-1.5 text-zinc-300">
                      {Object.keys(ev.details).length > 0 ? JSON.stringify(ev.details) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card className="p-3 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-xs font-semibold text-foreground">Authorization Audit Log</h2>
          <div className="flex items-center gap-2 font-mono text-[11px] text-muted">
            <span>
              {auditQ.data?.total ?? 0} total · Page {auditPage + 1}/
              {Math.max(1, Math.ceil((auditQ.data?.total ?? 0) / AUDIT_PAGE_SIZE))}
            </span>
            <Button
              size="xs"
              disabled={auditPage === 0}
              onClick={() => setAuditPage((p) => Math.max(0, p - 1))}
            >
              <ChevronLeft className="h-3 w-3" />
            </Button>
            <Button
              size="xs"
              disabled={
                auditPage + 1 >=
                Math.max(1, Math.ceil((auditQ.data?.total ?? 0) / AUDIT_PAGE_SIZE))
              }
              onClick={() => setAuditPage((p) => p + 1)}
            >
              <ChevronRight className="h-3 w-3" />
            </Button>
          </div>
        </div>
        {(auditQ.data?.items ?? []).length === 0 ? (
          <EmptyState title="No audit records yet" />
        ) : (
          <div className="overflow-x-auto max-h-64 overflow-y-auto rounded border border-border">
            <table className="w-full text-left text-xs">
              <thead className="sticky top-0 border-b border-border bg-elevated text-[11px] text-muted">
                <tr>
                  <th className="px-3 py-1.5 font-medium">Time</th>
                  <th className="px-3 py-1.5 font-medium">Agent</th>
                  <th className="px-3 py-1.5 font-medium">Exec</th>
                  <th className="px-3 py-1.5 font-medium">Tool</th>
                  <th className="px-3 py-1.5 font-medium">Decision</th>
                  <th className="px-3 py-1.5 font-medium">Reason</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border font-mono text-[11px]">
                {(auditQ.data?.items ?? []).map((row) => (
                  <tr key={row.id}>
                    <td className="whitespace-nowrap px-3 py-1.5 text-muted">
                      {formatTime(row.created_at)}
                    </td>
                    <td className="px-3 py-1.5">#{row.agent_id}</td>
                    <td className="px-3 py-1.5 text-emerald-400">#{row.execution_id}</td>
                    <td className="px-3 py-1.5 text-foreground">{row.tool_name}</td>
                    <td className="px-3 py-1.5">{row.decision}</td>
                    <td className="font-sans text-zinc-300 px-3 py-1.5">{row.reason}</td>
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
