export type AgentStatus = "created" | "initializing" | "running" | "paused" | "stopped";

export interface Agent {
  id: number;
  name: string;
  description: string | null;
  status: AgentStatus;
  created_at: string;
}

export interface Execution {
  id: number;
  agent_id: number;
  task_input: string;
  task_output: string | null;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  memory_eligible: boolean;
  created_at: string;
  completed_at: string | null;
}

export interface ExecutionEvent {
  id: number;
  agent_id: number;
  execution_id: number;
  event_type: string;
  timestamp: string;
  details: Record<string, unknown>;
}

export interface RuntimesStatus {
  active_count: number;
  active_agent_ids: number[];
}

export interface SchedulerStatus {
  queued_tasks: number;
  running_tasks: number;
  active_llm_calls: number;
  active_tool_calls: number;
  max_concurrent_llm_calls: number;
  max_concurrent_tool_calls: number;
}

export interface DurationMetric {
  count: number;
  total_seconds: number;
  last_seconds: number | null;
}

export interface SandboxMetrics {
  execution_id: number | null;
  exit_code: number | null;
  timed_out: boolean;
  execution_duration: number;
  cpu_time: number | null;
  peak_memory: number | null;
  output_truncated: boolean;
}

export interface SystemMetrics {
  active_runtimes: number;
  queued_executions: number;
  running_scheduled_executions: number;
  running_direct_executions: number;
  running_recovery_executions: number;
  completed_executions: number;
  failed_executions: number;
  cancelled_executions: number;
  active_llm_calls: number;
  active_tool_calls: number;
  recovery_attempts: number;
  last_sandbox: SandboxMetrics | null;
  sandbox_by_execution?: Record<string, SandboxMetrics>;
  durations: {
    model_request: DurationMetric;
    tool_execution: DurationMetric;
    memory_retrieval: DurationMetric;
    sandbox_execution: DurationMetric;
  };
}

export interface PaginatedExecutions {
  items: Execution[];
  total: number;
  limit: number;
  offset: number;
}

export interface AuditLog {
  id: number;
  agent_id: number;
  execution_id: number;
  tool_name: string;
  decision: string;
  reason: string;
  created_at: string;
}

export interface PaginatedAudit {
  items: AuditLog[];
  total: number;
  limit: number;
  offset: number;
}

export interface PendingApproval {
  request_id: string;
  agent_id: number;
  execution_id: number;
  tool_name: string;
  risk_level: string;
  arguments: Record<string, unknown>;
  created_at: string;
  expires_at: string;
  status: string;
}

export interface ProviderHealthInfo {
  provider: string;
  healthy: boolean;
  configured: boolean;
  message: string;
  endpoint: string;
  active_model: string | null;
  latency_ms: number | null;
  active: boolean;
}

export interface RecommendedLocalModel {
  id: string;
  approx_ram_gb: number;
  cpu_friendly: boolean;
  role: string;
  fits_host_ram: boolean;
}

export interface AIProvidersResponse {
  active_provider: string;
  privacy_local_only: boolean;
  auto_fallback: boolean;
  providers: ProviderHealthInfo[];
  recommended_local_models: RecommendedLocalModel[];
}

export interface ProviderModelInfo {
  id: string;
  provider: string;
  size_bytes: number | null;
  parameter_size: string | null;
  recommended_ram_gb: number | null;
  capabilities: {
    supports_streaming: boolean;
    supports_tools: boolean;
    context_window: number;
    local_only: boolean;
  };
}

export interface NativeHealthResponse {
  connected: boolean;
  pipe_name: string;
  latency_ms?: number;
  runtime_state?: string;
  services?: Array<{ name: string; state: string; healthy: boolean; message: string }>;
  error?: string;
}

export interface NativeSystemResponse {
  connected: boolean;
  metrics?: {
    cpu_percent: number;
    memory: { total_bytes: number; available_bytes: number; used_bytes: number; used_percent: number };
    disks: Array<{ drive: string; total_bytes: number; free_bytes: number; used_bytes: number }>;
    battery: { present: boolean; ac_online?: boolean; percent?: number };
    network_adapters: Array<{ name: string; up: boolean }>;
  };
  info?: { os: string; hostname: string; architecture: string; logical_processors: number };
  error?: string;
}

export interface NativeProcessInfo {
  pid: number;
  parent_pid: number;
  name: string;
  threads: number;
}

export interface CapabilityGrantInfo {
  grant_id: string;
  agent_id: number;
  capabilities: string[];
  allowed_paths: string[];
  single_use: boolean;
  approved: boolean;
  risk_level: string;
  reason: string;
  created_at: number;
  expires_at: number;
  status: string;
}

export interface RuntimeConfig {
  app_name: string;
  max_runtimes: number;
  max_concurrent_llm_calls: number;
  max_concurrent_tool_calls: number;
  max_reasoning_iterations: number;
  max_execution_seconds: number;
  aging_interval_seconds: number;
  ollama_model: string;
  ollama_embed_model: string;
  sandbox_cpus: string;
  sandbox_memory: string;
  sandbox_pids_limit: number;
  sandbox_timeout_seconds: number;
  approval_timeout_seconds: number;
  scheduler_algorithm: string;
}

export interface ResolutionRequest {
  action: "confirm_completed" | "authorize_retry" | "abort";
  output?: string;
  acknowledge_uncertainty?: boolean;
}

export interface BackendStatus {
  mode: "managed" | "external" | "error";
  error?: string;
}

export interface SchedulerTask {
  id: string;
  agent_id: number;
  execution_id: number | null;
  name: string;
  priority: number;
  algorithm: string;
  status: "PENDING" | "RUNNING" | "COMPLETED" | "FAILED" | "CANCELLED";
  payload: Record<string, unknown>;
  error: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  duration_ms: number | null;
}

export interface RecoveryResult {
  execution_id: number;
  status: string;
  restored_step: number;
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

interface BridgeResponse {
  ok: boolean;
  status: number;
  data: unknown;
}

declare global {
  interface Window {
    aegisos?: {
      request: (payload: {
        method: string;
        path: string;
        body?: unknown;
      }) => Promise<BridgeResponse>;
      backendStatus: () => Promise<BackendStatus>;
    };
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  if (window.aegisos) {
    const res = await window.aegisos.request({ method, path, body });
    if (!res.ok) {
      const detail =
        res.data && typeof res.data === "object" && "detail" in res.data
          ? String((res.data as { detail: unknown }).detail)
          : `Request failed (${res.status})`;
      throw new ApiError(detail, res.status);
    }
    return res.data as T;
  }

  // Fallback for Vite browser dev server proxy (/api -> 127.0.0.1:8000)
  const resp = await fetch(`/api${path}`, {
    method,
    headers:
      body !== undefined
        ? { "Content-Type": "application/json", Accept: "application/json" }
        : { Accept: "application/json" },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const text = await resp.text();
  const data = text ? JSON.parse(text) : null;
  if (!resp.ok) {
    const detail =
      data && typeof data === "object" && "detail" in data
        ? String(data.detail)
        : `Request failed (${resp.status})`;
    throw new ApiError(detail, resp.status);
  }
  return data as T;
}

export const api = {
  health: () => request<{ status: string }>("GET", "/health"),
  listAgents: () => request<Agent[]>("GET", "/agents"),
  createAgent: (payload: { name: string; description?: string }) =>
    request<Agent>("POST", "/agents", payload),
  deleteAgent: (agentId: number) => request<void>("DELETE", `/agents/${agentId}`),
  lifecycleAction: (agentId: number, action: "start" | "pause" | "resume" | "stop") =>
    request<Agent>("POST", `/agents/${agentId}/${action}`),
  listAgentExecutions: (agentId: number) =>
    request<Execution[]>("GET", `/agents/${agentId}/executions`),
  getExecution: (executionId: number) =>
    request<Execution>("GET", `/executions/${executionId}`),
  getExecutionEvents: (executionId: number) =>
    request<ExecutionEvent[]>("GET", `/executions/${executionId}/events`),
  submitScheduledExecution: (
    agentId: number,
    payload: { task_input: string; priority: number; memory_eligible: boolean }
  ) => request<Execution>("POST", `/agents/${agentId}/executions`, payload),
  executeDirect: (
    agentId: number,
    payload: { task_input: string; memory_eligible: boolean }
  ) => request<Execution>("POST", `/agents/${agentId}/execute`, payload),
  recoverExecution: (executionId: number) =>
    request<RecoveryResult>("POST", `/executions/${executionId}/recover`),
  listExecutions: (params?: {
    limit?: number;
    offset?: number;
    agent_id?: number;
    status?: string;
  }) => {
    const qs = new URLSearchParams();
    if (params?.limit !== undefined) qs.set("limit", String(params.limit));
    if (params?.offset !== undefined) qs.set("offset", String(params.offset));
    if (params?.agent_id !== undefined) qs.set("agent_id", String(params.agent_id));
    if (params?.status) qs.set("status", params.status);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<PaginatedExecutions>("GET", `/executions${suffix}`);
  },
  cancelExecution: (executionId: number) =>
    request<Execution>("POST", `/executions/${executionId}/cancel`),
  resolveExecution: (executionId: number, payload: ResolutionRequest) =>
    request<RecoveryResult>("POST", `/executions/${executionId}/resolve`, payload),
  listAuditLogs: (params?: { limit?: number; offset?: number }) => {
    const qs = new URLSearchParams();
    if (params?.limit !== undefined) qs.set("limit", String(params.limit));
    if (params?.offset !== undefined) qs.set("offset", String(params.offset));
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<PaginatedAudit>("GET", `/system/audit${suffix}`);
  },
  getSystemConfig: () => request<RuntimeConfig>("GET", "/system/config"),
  listApprovals: () => request<PendingApproval[]>("GET", "/approvals"),
  approveRequest: (requestId: string) =>
    request<PendingApproval>("POST", `/approvals/${requestId}/approve`),
  rejectRequest: (requestId: string) =>
    request<PendingApproval>("POST", `/approvals/${requestId}/reject`),
  backendStatus: async (): Promise<BackendStatus> => {
    if (window.aegisos) return window.aegisos.backendStatus();
    return { mode: "external" };
  },
  getRuntimes: () => request<RuntimesStatus>("GET", "/system/runtimes"),
  getSchedulerStatus: () => request<SchedulerStatus>("GET", "/system/scheduler"),
  getMetrics: () => request<SystemMetrics>("GET", "/system/metrics"),
  listSchedulerTasks: () =>
    request<{ tasks: SchedulerTask[]; total: number }>("GET", "/scheduler/tasks"),
  cancelSchedulerTask: (taskId: string) =>
    request<SchedulerTask>("DELETE", `/scheduler/tasks/${taskId}`),
  getAIProviders: () => request<AIProvidersResponse>("GET", "/ai/providers"),
  selectAIProvider: (payload: {
    provider: string;
    model?: string;
    privacy_local_only?: boolean;
    auto_fallback?: boolean;
  }) => request<{ active_provider: string; privacy_local_only: boolean; auto_fallback: boolean }>(
    "POST",
    "/ai/providers/select",
    payload
  ),
  listProviderModels: (provider: string) =>
    request<{ provider: string; models: ProviderModelInfo[] }>(
      "GET",
      `/ai/providers/${provider}/models`
    ),
  configureNvidiaNim: (payload: { api_key?: string; base_url?: string; model?: string }) =>
    request<{ configured: boolean; healthy: boolean; message: string; base_url: string; model: string }>(
      "POST",
      "/ai/providers/nvidia_nim/configure",
      payload
    ),
  pullOllamaModel: (model: string) =>
    request<{ model: string; result: Record<string, unknown> }>(
      "POST",
      "/ai/providers/ollama/pull",
      { model }
    ),
  getNativeHealth: () => request<NativeHealthResponse>("GET", "/native/health"),
  getNativeSystem: () => request<NativeSystemResponse>("GET", "/native/system"),
  getNativeProcesses: (limit = 40) =>
    request<{ connected: boolean; processes: NativeProcessInfo[]; count: number }>(
      "GET",
      `/native/processes?limit=${limit}`
    ),
  listCapabilities: () =>
    request<{ grants: CapabilityGrantInfo[] }>("GET", "/security/capabilities"),
  revokeCapability: (grantId: string) =>
    request<{ grant_id: string; revoked: boolean }>(
      "POST",
      `/security/capabilities/${grantId}/revoke`
    ),
  setAgentPermissions: (agentId: number, permissions: Record<string, "ALLOW" | "ASK" | "DENY">) =>
    request<{ agent_id: number; permissions: Record<string, string> }>(
      "POST",
      `/agents/${agentId}/permissions`,
      { permissions }
    ),
};

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleTimeString([], { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function formatDurationMs(startIso: string | null, endIso: string | null): string {
  if (!startIso || !endIso) return "—";
  const diff = new Date(endIso).getTime() - new Date(startIso).getTime();
  if (Number.isNaN(diff) || diff < 0) return "—";
  if (diff < 1000) return `${diff}ms`;
  return `${(diff / 1000).toFixed(2)}s`;
}

export const PRIORITY_LABELS: Record<number, string> = {
  0: "CRITICAL",
  1: "HIGH",
  2: "NORMAL",
  3: "LOW",
};
