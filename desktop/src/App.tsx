import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Bot,
  CalendarClock,
  Cpu,
  LayoutDashboard,
  ListChecks,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  Server,
  Settings,
  ShieldAlert,
} from "lucide-react";
import { Agent, api, ApiError } from "./api/client";
import {
  Button,
  ErrorBanner,
  Input,
  Modal,
  Select,
  Textarea,
} from "./components/ui";
import { MetricSample, OverviewPage } from "./pages/Overview";
import { AgentsPage } from "./pages/Agents";
import { ExecutionsPage } from "./pages/Executions";
import { SchedulerPage } from "./pages/Scheduler";
import { ObservabilityPage } from "./pages/Observability";
import { ApprovalsPage } from "./pages/Approvals";
import { AIProvidersPage } from "./pages/AIProviders";
import { NativeRuntimePage } from "./pages/NativeRuntime";
import { SettingsPage } from "./pages/Settings";

type PageId =
  | "overview"
  | "agents"
  | "executions"
  | "approvals"
  | "scheduler"
  | "observability"
  | "ai_providers"
  | "native_runtime"
  | "settings";

const NAV_ITEMS: Array<{ id: PageId; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "agents", label: "Agents", icon: Bot },
  { id: "executions", label: "Executions", icon: ListChecks },
  { id: "approvals", label: "Approvals", icon: ShieldAlert },
  { id: "scheduler", label: "Scheduler", icon: CalendarClock },
  { id: "observability", label: "Observability", icon: Activity },
  { id: "ai_providers", label: "AI Providers", icon: Cpu },
  { id: "native_runtime", label: "Native Runtime", icon: Server },
  { id: "settings", label: "Settings", icon: Settings },
];

export default function App() {
  const qc = useQueryClient();
  const [page, setPage] = useState<PageId>("overview");
  const [collapsed, setCollapsed] = useState(false);
  const [refetchInterval, setRefetchInterval] = useState(3000);
  const [selectedExecutionId, setSelectedExecutionId] = useState<number | null>(null);
  const [samples, setSamples] = useState<MetricSample[]>([]);
  const [toast, setToast] = useState<{ kind: "success" | "error"; msg: string } | null>(null);

  const [createOpen, setCreateOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");

  const [taskModalAgent, setTaskModalAgent] = useState<Agent | null>(null);
  const [taskInput, setTaskInput] = useState("");
  const [taskMode, setTaskMode] = useState<"scheduled" | "direct">("scheduled");
  const [taskPriority, setTaskPriority] = useState(2);
  const [memoryEligible, setMemoryEligible] = useState(false);

  const notify = (kind: "success" | "error", msg: string) => {
    setToast({ kind, msg });
    window.setTimeout(() => {
      setToast((prev) => (prev?.msg === msg ? null : prev));
    }, 4000);
  };

  const healthQ = useQuery({
    queryKey: ["health"],
    queryFn: api.health,
    refetchInterval: refetchInterval || false,
  });
  const connected = healthQ.isSuccess && healthQ.data?.status === "ok";

  const backendStatusQ = useQuery({
    queryKey: ["backend-status"],
    queryFn: api.backendStatus,
    refetchInterval: false,
  });

  const approvalsQ = useQuery({
    queryKey: ["approvals"],
    queryFn: api.listApprovals,
    refetchInterval: refetchInterval || false,
    enabled: connected,
    retry: false,
  });
  const pendingApprovalCount = approvalsQ.data?.length ?? 0;

  const metricsQ = useQuery({
    queryKey: ["metrics"],
    queryFn: api.getMetrics,
    refetchInterval: refetchInterval || false,
    enabled: connected,
  });

  useEffect(() => {
    const m = metricsQ.data;
    if (!m) return;
    const t = new Date().toLocaleTimeString([], {
      hour12: false,
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
    const running =
      m.running_scheduled_executions +
      m.running_direct_executions +
      m.running_recovery_executions;
    setSamples((prev) => [
      ...prev.slice(-29),
      { time: t, llm: m.active_llm_calls, tools: m.active_tool_calls, running, queued: m.queued_executions },
    ]);
  }, [metricsQ.dataUpdatedAt, metricsQ.data]);

  const createAgentMut = useMutation({
    mutationFn: () =>
      api.createAgent({
        name: newName.trim(),
        description: newDesc.trim() || undefined,
      }),
    onSuccess: (agent) => {
      notify("success", `Created agent #${agent.id} (${agent.name})`);
      setNewName("");
      setNewDesc("");
      setCreateOpen(false);
      void qc.invalidateQueries({ queryKey: ["agents"] });
    },
    onError: (err) => {
      notify("error", err instanceof ApiError ? err.message : "Failed to create agent");
    },
  });

  const submitTaskMut = useMutation({
    mutationFn: () => {
      if (!taskModalAgent) throw new Error("No agent selected");
      if (taskMode === "direct") {
        return api.executeDirect(taskModalAgent.id, {
          task_input: taskInput.trim(),
          memory_eligible: memoryEligible,
        });
      }
      return api.submitScheduledExecution(taskModalAgent.id, {
        task_input: taskInput.trim(),
        priority: taskPriority,
        memory_eligible: memoryEligible,
      });
    },
    onSuccess: (ex) => {
      notify(
        "success",
        `${taskMode === "direct" ? "Executed" : "Queued"} execution #${ex.id} (${ex.status})`
      );
      setTaskInput("");
      setTaskPriority(2);
      setMemoryEligible(false);
      setTaskModalAgent(null);
      setSelectedExecutionId(ex.id);
      void qc.invalidateQueries();
    },
    onError: (err) => {
      notify("error", err instanceof ApiError ? err.message : "Task submission failed");
    },
  });

  const openExecution = (id: number) => {
    setSelectedExecutionId(id);
    setPage("executions");
  };

  const activeTitle = NAV_ITEMS.find((n) => n.id === page)?.label ?? "Overview";

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-canvas text-foreground">
      <aside
        className={`flex shrink-0 flex-col border-r border-border bg-panel transition-all ${
          collapsed ? "w-14" : "w-52"
        }`}
      >
        <div className="flex h-11 items-center justify-between border-b border-border px-3">
          {!collapsed ? (
            <div className="flex items-center gap-2">
              <div className="h-2.5 w-2.5 rounded-sm bg-accent" />
              <span className="font-mono text-xs font-semibold tracking-wider text-foreground">
                AEGIS<span className="text-accent">OS</span>
              </span>
            </div>
          ) : (
            <div className="mx-auto h-2.5 w-2.5 rounded-sm bg-accent" />
          )}
          <button
            onClick={() => setCollapsed((c) => !c)}
            className="rounded p-1 text-muted hover:bg-elevated hover:text-foreground"
            aria-label="Toggle sidebar"
          >
            {collapsed ? (
              <PanelLeftOpen className="h-3.5 w-3.5" />
            ) : (
              <PanelLeftClose className="h-3.5 w-3.5" />
            )}
          </button>
        </div>
        <nav className="flex-1 space-y-0.5 p-2">
          {NAV_ITEMS.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              onClick={() => setPage(id)}
              title={label}
              className={`flex w-full items-center gap-2.5 rounded px-2.5 py-2 text-xs font-medium transition-colors ${
                page === id
                  ? "bg-elevated text-emerald-300 border border-border"
                  : "border border-transparent text-muted hover:bg-elevated/60 hover:text-foreground"
              }`}
            >
              <Icon className="h-4 w-4 shrink-0" />
              {!collapsed ? <span className="truncate flex-1 text-left">{label}</span> : null}
              {id === "approvals" && pendingApprovalCount > 0 ? (
                <span className="rounded bg-amber-600 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-white">
                  {pendingApprovalCount}
                </span>
              ) : null}
            </button>
          ))}
        </nav>
        {!collapsed ? (
          <div className="border-t border-border px-3 py-2 font-mono text-[10px] text-zinc-500">
            Local Control Center
          </div>
        ) : null}
      </aside>

      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <header className="flex h-11 shrink-0 items-center justify-between border-b border-border bg-panel px-4">
          <h1 className="text-sm font-semibold text-foreground">{activeTitle}</h1>
          <div className="flex items-center gap-3">
            <div className="flex items-center gap-1.5 font-mono text-[11px]">
              <span
                className={`h-2 w-2 rounded-full ${
                  connected ? "bg-accent" : "bg-rose-500"
                }`}
              />
              <span className={connected ? "text-emerald-300" : "text-rose-300"}>
                {healthQ.isLoading
                  ? "Connecting..."
                  : connected
                  ? "Backend Online"
                  : "Backend Offline"}
              </span>
            </div>
            <Button
              size="xs"
              onClick={() => {
                void qc.invalidateQueries();
              }}
            >
              <RefreshCw className="h-3 w-3" />
              Refresh
            </Button>
          </div>
        </header>

        <main className="flex-1 overflow-y-auto p-4 space-y-3">
          {backendStatusQ.data?.error ? (
            <ErrorBanner
              message={
                backendStatusQ.data.mode === "error"
                  ? `Backend startup error: ${backendStatusQ.data.error}`
                  : backendStatusQ.data.error
              }
              onRetry={() => void healthQ.refetch()}
            />
          ) : null}
          {!connected && !healthQ.isLoading ? (
            <ErrorBanner
              message="Backend offline at http://127.0.0.1:8000. Start FastAPI with uvicorn aegisos.main:app."
              onRetry={() => void healthQ.refetch()}
            />
          ) : null}

          {page === "overview" ? (
            <OverviewPage
              refetchInterval={refetchInterval || 0}
              samples={samples}
              onNavigate={(target, execId) => {
                if (execId) setSelectedExecutionId(execId);
                setPage(target);
              }}
              onQuickCreateAgent={() => setCreateOpen(true)}
              onQuickSubmitTask={(ag) => setTaskModalAgent(ag)}
            />
          ) : null}
          {page === "agents" ? (
            <AgentsPage
              refetchInterval={refetchInterval || 0}
              onCreateAgent={() => setCreateOpen(true)}
              onSubmitTask={(ag) => setTaskModalAgent(ag)}
              onOpenExecution={openExecution}
              notify={notify}
            />
          ) : null}
          {page === "executions" ? (
            <ExecutionsPage
              refetchInterval={refetchInterval || 0}
              initialExecutionId={selectedExecutionId}
              notify={notify}
            />
          ) : null}
          {page === "approvals" ? (
            <ApprovalsPage refetchInterval={refetchInterval || 0} notify={notify} />
          ) : null}
          {page === "scheduler" ? (
            <SchedulerPage refetchInterval={refetchInterval || 0} notify={notify} />
          ) : null}
          {page === "observability" ? (
            <ObservabilityPage refetchInterval={refetchInterval || 0} />
          ) : null}
          {page === "ai_providers" ? (
            <AIProvidersPage refetchInterval={refetchInterval || 0} notify={notify} />
          ) : null}
          {page === "native_runtime" ? (
            <NativeRuntimePage refetchInterval={refetchInterval || 0} />
          ) : null}
          {page === "settings" ? (
            <SettingsPage
              connected={connected}
              backendStatus={backendStatusQ.data}
              refetchInterval={refetchInterval}
              onChangeInterval={setRefetchInterval}
              compact={collapsed}
              onToggleCompact={() => setCollapsed((c) => !c)}
            />
          ) : null}
        </main>
      </div>

      {toast ? (
        <div
          className={`fixed bottom-4 right-4 z-50 rounded border px-3 py-2 text-xs shadow-xl ${
            toast.kind === "success"
              ? "border-emerald-700 bg-emerald-950 text-emerald-200"
              : "border-rose-700 bg-rose-950 text-rose-200"
          }`}
        >
          {toast.msg}
        </div>
      ) : null}

      <Modal open={createOpen} title="Create Agent" onClose={() => setCreateOpen(false)}>
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (newName.trim()) createAgentMut.mutate();
          }}
        >
          <div>
            <label className="mb-1 block text-[11px] text-muted">Name</label>
            <Input
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="e.g. planner-agent"
              required
            />
          </div>
          <div>
            <label className="mb-1 block text-[11px] text-muted">Description (optional)</label>
            <Textarea
              rows={2}
              value={newDesc}
              onChange={(e) => setNewDesc(e.target.value)}
              placeholder="Brief role description"
            />
          </div>
          <div className="flex justify-end gap-2 pt-1">
            <Button type="button" onClick={() => setCreateOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" disabled={!newName.trim() || createAgentMut.isPending}>
              Create
            </Button>
          </div>
        </form>
      </Modal>

      <Modal
        open={taskModalAgent !== null}
        title={taskModalAgent ? `Submit Task — ${taskModalAgent.name}` : "Submit Task"}
        onClose={() => setTaskModalAgent(null)}
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (taskInput.trim()) submitTaskMut.mutate();
          }}
        >
          <div>
            <label className="mb-1 block text-[11px] text-muted">Task Input</label>
            <Textarea
              rows={3}
              value={taskInput}
              onChange={(e) => setTaskInput(e.target.value)}
              placeholder="Describe the task..."
              required
            />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-[11px] text-muted">Execution Mode</label>
              <Select
                value={taskMode}
                onChange={(e) => setTaskMode(e.target.value as "scheduled" | "direct")}
              >
                <option value="scheduled">Scheduled (/executions)</option>
                <option value="direct">Direct (/execute)</option>
              </Select>
            </div>
            {taskMode === "scheduled" ? (
              <div>
                <label className="mb-1 block text-[11px] text-muted">Priority</label>
                <Select
                  value={taskPriority}
                  onChange={(e) => setTaskPriority(Number(e.target.value))}
                >
                  <option value={0}>0 — CRITICAL</option>
                  <option value={1}>1 — HIGH</option>
                  <option value={2}>2 — NORMAL</option>
                  <option value={3}>3 — LOW</option>
                </Select>
              </div>
            ) : (
              <div className="flex items-end pb-1.5 text-[11px] text-muted">
                Priority applies to scheduled tasks.
              </div>
            )}
          </div>
          <label className="flex items-center gap-2 text-xs text-foreground">
            <input
              type="checkbox"
              checked={memoryEligible}
              onChange={(e) => setMemoryEligible(e.target.checked)}
              className="rounded border-border bg-canvas accent-emerald-500"
            />
            Mark execution as memory-eligible (default off)
          </label>
          <div className="flex justify-end gap-2 pt-1">
            <Button type="button" onClick={() => setTaskModalAgent(null)}>
              Cancel
            </Button>
            <Button
              type="submit"
              variant="primary"
              disabled={!taskInput.trim() || submitTaskMut.isPending}
            >
              {taskMode === "direct" ? "Execute" : "Enqueue"}
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
