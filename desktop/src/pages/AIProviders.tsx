import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Cloud, Cpu, Download, KeyRound, Lock, RefreshCw, XCircle } from "lucide-react";
import { api, ApiError } from "../api/client";
import { Button, Card, EmptyState, ErrorBanner, Input } from "../components/ui";

export function AIProvidersPage({
  refetchInterval,
  notify,
}: {
  refetchInterval: number;
  notify: (kind: "success" | "error", msg: string) => void;
}) {
  const qc = useQueryClient();
  const [nimKey, setNimKey] = useState("");
  const [nimBaseUrl, setNimBaseUrl] = useState("https://integrate.api.nvidia.com/v1");
  const [nimModel, setNimModel] = useState("nvidia/llama-3.1-nemotron-ultra-253b-v1");
  const [nimFilter, setNimFilter] = useState("");
  const [pullModelName, setPullModelName] = useState("");

  const providersQ = useQuery({
    queryKey: ["ai-providers"],
    queryFn: api.getAIProviders,
    refetchInterval,
  });

  const ollamaModelsQ = useQuery({
    queryKey: ["provider-models", "ollama"],
    queryFn: () => api.listProviderModels("ollama"),
    retry: false,
  });

  const nimModelsQ = useQuery({
    queryKey: ["provider-models", "nvidia_nim"],
    queryFn: () => api.listProviderModels("nvidia_nim"),
    retry: false,
  });

  const selectMut = useMutation({
    mutationFn: api.selectAIProvider,
    onSuccess: (res) => {
      notify("success", `Active AI provider set to ${res.active_provider}`);
      void qc.invalidateQueries({ queryKey: ["ai-providers"] });
    },
    onError: (err) => {
      notify("error", err instanceof ApiError ? err.message : "Failed to switch provider");
    },
  });

  const configNimMut = useMutation({
    mutationFn: api.configureNvidiaNim,
    onSuccess: (res) => {
      setNimKey("");
      notify(res.healthy ? "success" : "error", `NVIDIA NIM: ${res.message}`);
      void qc.invalidateQueries({ queryKey: ["ai-providers"] });
      void qc.invalidateQueries({ queryKey: ["provider-models", "nvidia_nim"] });
    },
    onError: (err) => {
      notify("error", err instanceof ApiError ? err.message : "Failed to configure NVIDIA NIM");
    },
  });

  const pullMut = useMutation({
    mutationFn: api.pullOllamaModel,
    onSuccess: (res) => {
      setPullModelName("");
      notify("success", `Pulled Ollama model ${res.model}`);
      void qc.invalidateQueries({ queryKey: ["provider-models", "ollama"] });
      void qc.invalidateQueries({ queryKey: ["ai-providers"] });
    },
    onError: (err) => {
      notify("error", err instanceof ApiError ? err.message : "Model pull failed");
    },
  });

  const data = providersQ.data;

  return (
    <div className="space-y-4">
      {providersQ.isError ? (
        <ErrorBanner
          message={
            providersQ.error instanceof ApiError
              ? providersQ.error.message
              : "Failed to load AI providers"
          }
          onRetry={() => void providersQ.refetch()}
        />
      ) : null}

      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {(data?.providers ?? []).map((p) => (
          <Card key={p.provider} className="p-4 space-y-3">
            <div className="flex items-start justify-between">
              <div className="flex items-center gap-2">
                {p.provider === "ollama" ? (
                  <Cpu className="h-4 w-4 text-emerald-400" />
                ) : (
                  <Cloud className="h-4 w-4 text-cyan-400" />
                )}
                <div>
                  <h3 className="text-sm font-semibold text-foreground">
                    {p.provider === "ollama" ? "Local Ollama" : "NVIDIA NIM"}
                  </h3>
                  <p className="text-[11px] font-mono text-muted">{p.endpoint}</p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                {p.healthy ? (
                  <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-2 py-0.5 text-[11px] text-emerald-300">
                    <CheckCircle2 className="h-3 w-3" /> Healthy
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1 rounded bg-rose-500/15 px-2 py-0.5 text-[11px] text-rose-300">
                    <XCircle className="h-3 w-3" /> Unavailable
                  </span>
                )}
              </div>
            </div>

            <div className="text-xs text-muted space-y-1">
              <div>Status: {p.message}</div>
              <div>
                Active model:{" "}
                <span className="font-mono text-foreground">{p.active_model ?? "—"}</span>
              </div>
              {p.latency_ms !== null ? <div>Latency: {p.latency_ms} ms</div> : null}
            </div>

            <div className="flex items-center justify-between pt-1">
              <Button
                size="xs"
                variant={p.active ? "primary" : "secondary"}
                disabled={p.active || selectMut.isPending}
                onClick={() => selectMut.mutate({ provider: p.provider })}
              >
                {p.active ? "Active Provider" : "Set Active"}
              </Button>
              <Button
                size="xs"
                onClick={() => {
                  void providersQ.refetch();
                  void ollamaModelsQ.refetch();
                  void nimModelsQ.refetch();
                }}
              >
                <RefreshCw className="h-3 w-3" /> Test
              </Button>
            </div>
          </Card>
        ))}
      </div>

      <Card className="p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 text-xs">
          <Lock className="h-4 w-4 text-emerald-400" />
          <span className="font-medium text-foreground">Local-Only Privacy Mode:</span>
          <span className="text-muted">
            Blocks external cloud routing (NVIDIA NIM) so sensitive data stays on-device.
          </span>
        </div>
        <Button
          size="xs"
          variant={data?.privacy_local_only ? "primary" : "secondary"}
          onClick={() =>
            selectMut.mutate({
              provider: data?.privacy_local_only ? data.active_provider : "ollama",
              privacy_local_only: !data?.privacy_local_only,
            })
          }
        >
          {data?.privacy_local_only ? "Local-Only Enabled" : "Local-Only Disabled"}
        </Button>
      </Card>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card className="p-4 space-y-3">
          <div className="flex items-center gap-2">
            <KeyRound className="h-4 w-4 text-cyan-400" />
            <h3 className="text-xs font-semibold uppercase tracking-wider text-muted">
              NVIDIA NIM Configuration (DPAPI Encrypted)
            </h3>
          </div>
          <form
            className="space-y-2.5"
            onSubmit={(e) => {
              e.preventDefault();
              configNimMut.mutate({
                api_key: nimKey || undefined,
                base_url: nimBaseUrl,
                model: nimModel,
              });
            }}
          >
            <div>
              <label className="mb-1 block text-[11px] text-muted">
                NVIDIA API Key (stored via Windows DPAPI, never exposed to UI)
              </label>
              <Input
                type="password"
                value={nimKey}
                onChange={(e) => setNimKey(e.target.value)}
                placeholder="nvapi-..."
              />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="mb-1 block text-[11px] text-muted">Base URL</label>
                <Input value={nimBaseUrl} onChange={(e) => setNimBaseUrl(e.target.value)} />
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-muted">Model ID</label>
                <Input value={nimModel} onChange={(e) => setNimModel(e.target.value)} />
              </div>
            </div>
            <Button type="submit" size="xs" variant="primary" disabled={configNimMut.isPending}>
              Save & Test NIM Connection
            </Button>
          </form>

          <div className="pt-2 border-t border-border space-y-2">
            <div className="flex items-center justify-between gap-2">
              <div className="text-[11px] font-medium text-muted">
                Available NIM Models ({nimModelsQ.data?.models?.length ?? 0})
              </div>
              <Input
                value={nimFilter}
                onChange={(e) => setNimFilter(e.target.value)}
                placeholder="Filter models (e.g. nemotron, llama)..."
                className="max-w-[200px]"
              />
            </div>
            {nimModelsQ.data?.models?.length ? (
              <div className="max-h-52 overflow-y-auto space-y-1 text-xs">
                {nimModelsQ.data.models
                  .filter((m) =>
                    m.id.toLowerCase().includes(nimFilter.trim().toLowerCase())
                  )
                  .map((m) => (
                    <div
                      key={m.id}
                      className="flex items-center justify-between rounded bg-canvas px-2 py-1"
                    >
                      <div className="min-w-0 pr-2">
                        <div className="font-mono truncate text-foreground">{m.id}</div>
                        <div className="text-[10px] text-muted">
                          tools: {m.capabilities.supports_tools ? "yes" : "no"} · ctx:{" "}
                          {m.capabilities.context_window.toLocaleString()}
                        </div>
                      </div>
                      <Button
                        size="xs"
                        onClick={() => {
                          setNimModel(m.id);
                          selectMut.mutate({ provider: "nvidia_nim", model: m.id });
                        }}
                      >
                        Use
                      </Button>
                    </div>
                  ))}
              </div>
            ) : (
              <p className="text-[11px] text-muted">
                Configure a valid NVIDIA NIM API key to discover all available models.
              </p>
            )}
          </div>
        </Card>

        <Card className="p-4 space-y-3">
          <div className="flex items-center gap-2">
            <Download className="h-4 w-4 text-emerald-400" />
            <h3 className="text-xs font-semibold uppercase tracking-wider text-muted">
              Local Ollama Models (16 GB RAM CPU-Aware)
            </h3>
          </div>

          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (pullModelName.trim()) pullMut.mutate(pullModelName.trim());
            }}
          >
            <Input
              value={pullModelName}
              onChange={(e) => setPullModelName(e.target.value)}
              placeholder="Pull model (e.g. qwen3:0.6b, llama3.2:1b)"
            />
            <Button type="submit" size="xs" variant="primary" disabled={pullMut.isPending}>
              {pullMut.isPending ? "Pulling..." : "Pull"}
            </Button>
          </form>

          {ollamaModelsQ.data?.models?.length ? (
            <div className="space-y-1.5 max-h-44 overflow-y-auto">
              {ollamaModelsQ.data.models.map((m) => (
                <div
                  key={m.id}
                  className="flex items-center justify-between rounded border border-border bg-canvas px-2.5 py-1.5 text-xs"
                >
                  <div>
                    <div className="font-mono text-foreground">{m.id}</div>
                    <div className="text-[11px] text-muted">
                      {m.parameter_size ?? "—"} · tools:{" "}
                      {m.capabilities.supports_tools ? "yes" : "no"} · est. RAM:{" "}
                      {m.recommended_ram_gb ?? "—"} GB
                    </div>
                  </div>
                  <Button
                    size="xs"
                    onClick={() => selectMut.mutate({ provider: "ollama", model: m.id })}
                  >
                    Select
                  </Button>
                </div>
              ))}
            </div>
          ) : (
            <EmptyState
              title="No local Ollama models found"
              description="Ensure Ollama is running at localhost:11434 or pull a CPU-friendly model above."
            />
          )}
        </Card>
      </div>
    </div>
  );
}
