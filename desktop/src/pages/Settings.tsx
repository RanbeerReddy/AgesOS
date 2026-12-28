import React from "react";
import { useQuery } from "@tanstack/react-query";
import { api, BackendStatus } from "../api/client";
import { Card, Select, StatusBadge } from "../components/ui";

export function SettingsPage({
  connected,
  backendStatus,
  refetchInterval,
  onChangeInterval,
  compact,
  onToggleCompact,
}: {
  connected: boolean;
  backendStatus: BackendStatus | undefined;
  refetchInterval: number;
  onChangeInterval: (ms: number) => void;
  compact: boolean;
  onToggleCompact: () => void;
}) {
  const configQ = useQuery({
    queryKey: ["system-config"],
    queryFn: api.getSystemConfig,
    enabled: connected,
  });
  const cfg = configQ.data;
  return (
    <div className="max-w-2xl space-y-4">
      <Card className="p-4 space-y-3">
        <h2 className="text-xs font-semibold text-foreground">Backend Connection</h2>
        <div className="flex items-center justify-between text-xs">
          <span className="text-muted">Origin (fixed trusted)</span>
          <span className="font-mono text-foreground">http://127.0.0.1:8000</span>
        </div>
        <div className="flex items-center justify-between text-xs">
          <span className="text-muted">Status</span>
          <StatusBadge status={connected ? "running" : "stopped"} />
        </div>
        <div className="flex items-center justify-between text-xs">
          <span className="text-muted">Transport</span>
          <span className="font-mono text-muted">
            {window.aegisos ? "Electron IPC Allowlist Bridge" : "Vite Dev Proxy (/api)"}
          </span>
        </div>
        <div className="flex items-center justify-between text-xs">
          <span className="text-muted">Lifecycle Mode</span>
          <span className="font-mono text-foreground">
            {backendStatus ? backendStatus.mode : "unknown"}
          </span>
        </div>
      </Card>

      <Card className="p-4 space-y-2 text-xs">
        <h2 className="text-xs font-semibold text-foreground">Runtime Configuration (Read-only)</h2>
        {!cfg ? (
          <p className="text-[11px] text-muted">Unavailable while backend is offline.</p>
        ) : (
          <div className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-[11px]">
            <span className="text-muted">LLM Model</span>
            <span className="font-mono text-right">{cfg.ollama_model}</span>
            <span className="text-muted">Embed Model</span>
            <span className="font-mono text-right">{cfg.ollama_embed_model}</span>
            <span className="text-muted">Scheduler Algorithm</span>
            <span className="font-mono text-right">{cfg.scheduler_algorithm}</span>
            <span className="text-muted">Aging Interval</span>
            <span className="font-mono text-right">{cfg.aging_interval_seconds}s</span>
            <span className="text-muted">Max Runtimes</span>
            <span className="font-mono text-right">{cfg.max_runtimes}</span>
            <span className="text-muted">Max LLM / Tool Calls</span>
            <span className="font-mono text-right">
              {cfg.max_concurrent_llm_calls} / {cfg.max_concurrent_tool_calls}
            </span>
            <span className="text-muted">Reasoning Iterations</span>
            <span className="font-mono text-right">{cfg.max_reasoning_iterations}</span>
            <span className="text-muted">Max Execution Duration</span>
            <span className="font-mono text-right">{cfg.max_execution_seconds}s</span>
            <span className="text-muted">Sandbox Limits</span>
            <span className="font-mono text-right">
              {cfg.sandbox_cpus} CPU / {cfg.sandbox_memory} / {cfg.sandbox_pids_limit} PIDs
            </span>
            <span className="text-muted">Approval Timeout</span>
            <span className="font-mono text-right">{cfg.approval_timeout_seconds}s</span>
          </div>
        )}
      </Card>

      <Card className="p-4 space-y-3">
        <h2 className="text-xs font-semibold text-foreground">Monitoring & Display</h2>
        <div className="flex items-center justify-between gap-4 text-xs">
          <div>
            <div className="text-foreground">Polling Refresh Interval</div>
            <div className="text-[11px] text-muted">Controls active data refresh rate.</div>
          </div>
          <Select
            className="w-36"
            value={refetchInterval}
            onChange={(e) => onChangeInterval(Number(e.target.value))}
          >
            <option value={2000}>2 seconds</option>
            <option value={3000}>3 seconds</option>
            <option value={5000}>5 seconds</option>
            <option value={10000}>10 seconds</option>
            <option value={0}>Manual only</option>
          </Select>
        </div>
        <div className="flex items-center justify-between gap-4 text-xs pt-2 border-t border-border">
          <div>
            <div className="text-foreground">Compact Sidebar</div>
            <div className="text-[11px] text-muted">Collapse navigation labels for narrower screens.</div>
          </div>
          <button
            onClick={onToggleCompact}
            className={`rounded border px-3 py-1 text-xs font-medium ${
              compact
                ? "border-emerald-700 bg-emerald-950/60 text-emerald-300"
                : "border-border bg-elevated text-muted"
            }`}
          >
            {compact ? "Enabled" : "Disabled"}
          </button>
        </div>
      </Card>

      <Card className="p-4 space-y-2 text-xs">
        <h2 className="text-xs font-semibold text-foreground">Application Information</h2>
        <div className="flex justify-between">
          <span className="text-muted">Application</span>
          <span className="font-mono">AegisOS Desktop Control Center</span>
        </div>
        <div className="flex justify-between">
          <span className="text-muted">Version</span>
          <span className="font-mono">0.1.0 (Block 16)</span>
        </div>
        <div className="flex justify-between">
          <span className="text-muted">Credentials Exposed</span>
          <span className="font-mono text-emerald-400">None</span>
        </div>
      </Card>
    </div>
  );
}
