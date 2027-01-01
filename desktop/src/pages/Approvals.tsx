import React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Check, ShieldAlert, X } from "lucide-react";
import { api, ApiError, formatTime, PendingApproval } from "../api/client";
import { Button, Card, EmptyState, ErrorBanner } from "../components/ui";

export function ApprovalsPage({
  refetchInterval,
  notify,
}: {
  refetchInterval: number;
  notify: (kind: "success" | "error", msg: string) => void;
}) {
  const qc = useQueryClient();
  const agentsQ = useQuery({
    queryKey: ["agents"],
    queryFn: api.listAgents,
    refetchInterval,
  });
  const approvalsQ = useQuery({
    queryKey: ["approvals"],
    queryFn: api.listApprovals,
    refetchInterval,
    retry: false,
  });

  const capsQ = useQuery({
    queryKey: ["capabilities"],
    queryFn: api.listCapabilities,
    refetchInterval,
    retry: false,
  });

  const revokeMut = useMutation({
    mutationFn: api.revokeCapability,
    onSuccess: (res) => {
      notify("success", `Revoked capability grant ${res.grant_id.slice(0, 8)}`);
      void qc.invalidateQueries({ queryKey: ["capabilities"] });
    },
    onError: (err) => {
      notify("error", err instanceof ApiError ? err.message : "Revoke failed");
    },
  });

  const agentMap = new Map((agentsQ.data ?? []).map((a) => [a.id, a.name]));

  const decideMut = useMutation({
    mutationFn: ({ id, approve }: { id: string; approve: boolean }) =>
      approve ? api.approveRequest(id) : api.rejectRequest(id),
    onSuccess: (item) => {
      notify("success", `Approval ${item.request_id.slice(0, 8)} ${item.status}`);
      void qc.invalidateQueries({ queryKey: ["approvals"] });
      void qc.invalidateQueries({ queryKey: ["audit-logs"] });
    },
    onError: (err) => {
      notify("error", err instanceof ApiError ? err.message : "Approval action failed");
      void qc.invalidateQueries({ queryKey: ["approvals"] });
    },
  });

  const items: PendingApproval[] = approvalsQ.data ?? [];

  return (
    <div className="space-y-4">
      <p className="text-xs text-muted">
        Pending tool executions awaiting explicit operator authorization. Approvals are single-use
        and bound to the exact operation arguments.
      </p>

      {approvalsQ.isError ? (
        <ErrorBanner
          message={
            approvalsQ.error instanceof ApiError
              ? `${approvalsQ.error.message} (status ${approvalsQ.error.status})`
              : "Unable to load pending approvals. Operator endpoints require the Electron IPC bridge."
          }
          onRetry={() => void approvalsQ.refetch()}
        />
      ) : null}

      {items.length === 0 && !approvalsQ.isError ? (
        <Card className="p-6">
          <EmptyState
            title="No pending approvals"
            description="High-risk or ASK-policy tool requests will appear here for review."
          />
        </Card>
      ) : (
        <div className="space-y-3">
          {items.map((item) => {
            const isExec = item.risk_level.toUpperCase() === "EXEC";
            const proposedCode =
              item.tool_name === "execute_python" && typeof item.arguments.code === "string"
                ? item.arguments.code
                : null;
            return (
              <Card
                key={item.request_id}
                className={`p-4 space-y-3 ${
                  isExec ? "border-amber-700/80" : "border-border"
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    {isExec ? (
                      <ShieldAlert className="h-4 w-4 text-amber-400" />
                    ) : (
                      <AlertTriangle className="h-4 w-4 text-sky-400" />
                    )}
                    <span className="font-mono text-xs font-semibold text-foreground">
                      {item.tool_name}
                    </span>
                    <span
                      className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-medium uppercase ${
                        isExec
                          ? "border-rose-700 bg-rose-950/70 text-rose-300"
                          : "border-amber-700 bg-amber-950/60 text-amber-300"
                      }`}
                    >
                      {item.risk_level}
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <Button
                      size="xs"
                      variant="danger"
                      disabled={decideMut.isPending}
                      onClick={() => decideMut.mutate({ id: item.request_id, approve: false })}
                    >
                      <X className="h-3 w-3" />
                      Reject
                    </Button>
                    <Button
                      size="xs"
                      variant="primary"
                      disabled={decideMut.isPending}
                      onClick={() => decideMut.mutate({ id: item.request_id, approve: true })}
                    >
                      <Check className="h-3 w-3" />
                      Approve
                    </Button>
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-2 text-[11px] sm:grid-cols-4">
                  <div>
                    <span className="text-muted">Agent: </span>
                    <span className="font-mono text-foreground">
                      {agentMap.get(item.agent_id) ?? `#${item.agent_id}`}
                    </span>
                  </div>
                  <div>
                    <span className="text-muted">Execution: </span>
                    <span className="font-mono text-emerald-400">#{item.execution_id}</span>
                  </div>
                  <div>
                    <span className="text-muted">Requested: </span>
                    <span className="font-mono text-foreground">{formatTime(item.created_at)}</span>
                  </div>
                  <div>
                    <span className="text-muted">Expires: </span>
                    <span className="font-mono text-foreground">{formatTime(item.expires_at)}</span>
                  </div>
                </div>

                {proposedCode !== null ? (
                  <div>
                    <div className="mb-1 text-[10px] font-medium uppercase tracking-wide text-amber-300">
                      Proposed Python Code (escaped, non-executable)
                    </div>
                    <pre className="max-h-60 overflow-auto whitespace-pre-wrap break-words rounded border border-amber-800/60 bg-canvas p-2.5 font-mono text-[11px] text-zinc-200">
                      {proposedCode}
                    </pre>
                  </div>
                ) : (
                  <div>
                    <div className="mb-1 text-[10px] font-medium uppercase tracking-wide text-muted">
                      Validated Arguments
                    </div>
                    <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-words rounded border border-border bg-canvas p-2 font-mono text-[11px] text-zinc-300">
                      {JSON.stringify(item.arguments, null, 2)}
                    </pre>
                  </div>
                )}

                <div className="font-mono text-[10px] text-zinc-500">
                  Request ID: {item.request_id}
                </div>
              </Card>
            );
          })}
        </div>
      )}

      <Card className="p-4 space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-muted">
            Capability Grants (Active, Expired, Revoked)
          </h3>
          <span className="text-[11px] text-muted">
            {(capsQ.data?.grants ?? []).length} total
          </span>
        </div>
        {(capsQ.data?.grants ?? []).length === 0 ? (
          <p className="text-xs text-muted">No capability grants issued in this session.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-border text-[11px] text-muted">
                <tr>
                  <th className="py-1.5">Grant</th>
                  <th className="py-1.5">Agent</th>
                  <th className="py-1.5">Capabilities</th>
                  <th className="py-1.5">Risk</th>
                  <th className="py-1.5">Status</th>
                  <th className="py-1.5 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/50">
                {(capsQ.data?.grants ?? []).map((g) => (
                  <tr key={g.grant_id}>
                    <td className="py-1.5 font-mono text-muted">{g.grant_id.slice(0, 8)}</td>
                    <td className="py-1.5">{g.agent_id}</td>
                    <td className="py-1.5 font-mono">{g.capabilities.join(", ")}</td>
                    <td className="py-1.5">{g.risk_level}</td>
                    <td className="py-1.5">{g.status}</td>
                    <td className="py-1.5 text-right">
                      {g.status === "active" ? (
                        <Button
                          size="xs"
                          variant="danger"
                          disabled={revokeMut.isPending}
                          onClick={() => revokeMut.mutate(g.grant_id)}
                        >
                          Revoke
                        </Button>
                      ) : (
                        <span className="text-muted">—</span>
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
