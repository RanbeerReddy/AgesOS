import React from "react";
import { useQuery } from "@tanstack/react-query";
import { Cpu, HardDrive, Network, Server } from "lucide-react";
import { api } from "../api/client";
import { Card, EmptyState, ErrorBanner } from "../components/ui";

function formatBytes(bytes: number | undefined): string {
  if (!bytes) return "0 B";
  const gb = bytes / (1024 * 1024 * 1024);
  if (gb >= 1) return `${gb.toFixed(1)} GB`;
  const mb = bytes / (1024 * 1024);
  return `${mb.toFixed(0)} MB`;
}

export function NativeRuntimePage({ refetchInterval }: { refetchInterval: number }) {
  const healthQ = useQuery({
    queryKey: ["native-health"],
    queryFn: api.getNativeHealth,
    refetchInterval,
  });

  const systemQ = useQuery({
    queryKey: ["native-system"],
    queryFn: api.getNativeSystem,
    refetchInterval,
  });

  const procsQ = useQuery({
    queryKey: ["native-processes"],
    queryFn: () => api.getNativeProcesses(25),
    refetchInterval,
  });

  const health = healthQ.data;
  const sys = systemQ.data;
  const procs = procsQ.data;

  return (
    <div className="space-y-4">
      {health && !health.connected ? (
        <ErrorBanner
          message={`C++20 Native Runtime not connected on ${health.pipe_name}: ${
            health.error ?? "Start aegisos_native.exe to enable Windows 11 native telemetry."
          }`}
          onRetry={() => void healthQ.refetch()}
        />
      ) : null}

      <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
        <Card className="p-3">
          <div className="flex items-center gap-2 text-[11px] text-muted">
            <Server className="h-3.5 w-3.5 text-cyan-400" /> IPC Pipe Status
          </div>
          <div className="mt-1 text-sm font-semibold text-foreground">
            {health?.connected ? `Connected (${health.latency_ms ?? 0} ms)` : "Disconnected"}
          </div>
          <div className="text-[11px] font-mono text-muted truncate">{health?.pipe_name ?? "—"}</div>
        </Card>

        <Card className="p-3">
          <div className="flex items-center gap-2 text-[11px] text-muted">
            <Cpu className="h-3.5 w-3.5 text-emerald-400" /> CPU Utilization
          </div>
          <div className="mt-1 text-sm font-semibold text-foreground">
            {sys?.connected && sys.metrics
              ? `${sys.metrics.cpu_percent.toFixed(1)}%`
              : "—"}
          </div>
          <div className="text-[11px] text-muted">
            {sys?.info ? `${sys.info.logical_processors} logical cores (${sys.info.architecture})` : "—"}
          </div>
        </Card>

        <Card className="p-3">
          <div className="flex items-center gap-2 text-[11px] text-muted">
            <HardDrive className="h-3.5 w-3.5 text-amber-400" /> RAM Usage
          </div>
          <div className="mt-1 text-sm font-semibold text-foreground">
            {sys?.connected && sys.metrics
              ? `${sys.metrics.memory.used_percent}%`
              : "—"}
          </div>
          <div className="text-[11px] text-muted">
            {sys?.connected && sys.metrics
              ? `${formatBytes(sys.metrics.memory.used_bytes)} / ${formatBytes(
                  sys.metrics.memory.total_bytes
                )}`
              : "—"}
          </div>
        </Card>

        <Card className="p-3">
          <div className="flex items-center gap-2 text-[11px] text-muted">
            <Network className="h-3.5 w-3.5 text-violet-400" /> Power & Network
          </div>
          <div className="mt-1 text-sm font-semibold text-foreground">
            {sys?.connected && sys.metrics
              ? sys.metrics.battery.present
                ? `Battery ${sys.metrics.battery.percent}%`
                : "AC Power"
              : "—"}
          </div>
          <div className="text-[11px] text-muted">
            {sys?.connected && sys.metrics
              ? `${sys.metrics.network_adapters.filter((a) => a.up).length} active adapters`
              : "—"}
          </div>
        </Card>
      </div>

      {health?.services?.length ? (
        <Card className="p-4 space-y-2">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-muted">
            Native C++20 Services
          </h3>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {health.services.map((s) => (
              <div
                key={s.name}
                className="flex items-center justify-between rounded border border-border bg-canvas px-3 py-2 text-xs"
              >
                <span className="font-mono text-foreground">{s.name}</span>
                <span className={s.healthy ? "text-emerald-300" : "text-rose-300"}>
                  {s.state}
                </span>
              </div>
            ))}
          </div>
        </Card>
      ) : null}

      <Card className="p-4 space-y-2">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-muted">
          Active Windows Processes
        </h3>
        {procs?.connected && procs.processes.length > 0 ? (
          <div className="max-h-72 overflow-y-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-border text-[11px] text-muted">
                <tr>
                  <th className="py-1.5">PID</th>
                  <th className="py-1.5">Name</th>
                  <th className="py-1.5">Parent PID</th>
                  <th className="py-1.5">Threads</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/50 font-mono">
                {procs.processes.map((p) => (
                  <tr key={p.pid}>
                    <td className="py-1 text-muted">{p.pid}</td>
                    <td className="py-1 text-foreground">{p.name}</td>
                    <td className="py-1 text-muted">{p.parent_pid}</td>
                    <td className="py-1 text-muted">{p.threads}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <EmptyState
            title="No native process telemetry"
            description="Connect the C++20 native runtime to inspect live Windows processes."
          />
        )}
      </Card>
    </div>
  );
}
