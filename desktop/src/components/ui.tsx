import React from "react";
import { clsx } from "clsx";
import { twMerge } from "tailwind-merge";
import { AlertCircle, X } from "lucide-react";

export function cn(...inputs: (string | undefined | null | false)[]): string {
  return twMerge(clsx(inputs));
}

export function Card({
  className,
  children,
}: {
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <div className={cn("rounded-md border border-border bg-panel", className)}>
      {children}
    </div>
  );
}

const STATUS_STYLES: Record<string, string> = {
  created: "border-zinc-700 bg-zinc-800/70 text-zinc-300",
  initializing: "border-sky-800/70 bg-sky-950/60 text-sky-300",
  running: "border-emerald-800/70 bg-emerald-950/60 text-emerald-300",
  paused: "border-amber-800/70 bg-amber-950/60 text-amber-300",
  stopped: "border-zinc-700 bg-zinc-900 text-zinc-400",
  queued: "border-slate-700 bg-slate-800/70 text-slate-300",
  pending: "border-slate-700 bg-slate-800/70 text-slate-300",
  completed: "border-emerald-800/70 bg-emerald-950/60 text-emerald-300",
  failed: "border-rose-800/70 bg-rose-950/60 text-rose-300",
  cancelled: "border-amber-800/70 bg-amber-950/60 text-amber-300",
};

export function StatusBadge({ status }: { status: string }) {
  const key = status.toLowerCase();
  return (
    <span
      className={cn(
        "inline-flex items-center rounded border px-1.5 py-0.5 font-mono text-[10px] font-medium uppercase tracking-wide",
        STATUS_STYLES[key] ?? "border-border bg-elevated text-muted"
      )}
    >
      {status.toUpperCase()}
    </span>
  );
}

export function Button({
  variant = "secondary",
  size = "sm",
  className,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "danger" | "ghost";
  size?: "sm" | "xs";
}) {
  const variants = {
    primary: "border-emerald-700 bg-emerald-600/90 text-white hover:bg-emerald-500",
    secondary: "border-border bg-elevated text-foreground hover:bg-zinc-800",
    danger: "border-rose-800/80 bg-rose-950/70 text-rose-200 hover:bg-rose-900/70",
    ghost: "border-transparent bg-transparent text-muted hover:bg-elevated hover:text-foreground",
  };
  const sizes = {
    sm: "px-2.5 py-1.5 text-xs",
    xs: "px-2 py-1 text-[11px]",
  };
  return (
    <button
      {...props}
      className={cn(
        "inline-flex items-center justify-center gap-1.5 rounded border font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40",
        variants[variant],
        sizes[size],
        className
      )}
    />
  );
}

export function Input({ className, ...props }: React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      {...props}
      className={cn(
        "w-full rounded border border-border bg-canvas px-2.5 py-1.5 text-xs text-foreground placeholder:text-zinc-500 focus:border-accent focus:outline-none",
        className
      )}
    />
  );
}

export function Textarea({
  className,
  ...props
}: React.TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <textarea
      {...props}
      className={cn(
        "w-full rounded border border-border bg-canvas px-2.5 py-1.5 text-xs text-foreground placeholder:text-zinc-500 focus:border-accent focus:outline-none",
        className
      )}
    />
  );
}

export function Select({ className, ...props }: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select
      {...props}
      className={cn(
        "w-full rounded border border-border bg-canvas px-2.5 py-1.5 text-xs text-foreground focus:border-accent focus:outline-none",
        className
      )}
    />
  );
}

export function ProgressBar({ value, max, label }: { value: number; max: number; label: string }) {
  const pct = max > 0 ? Math.min(100, Math.round((value / max) * 100)) : 0;
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between text-xs">
        <span className="text-muted">{label}</span>
        <span className="font-mono text-foreground">
          {value} / {max} ({pct}%)
        </span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded bg-canvas border border-border">
        <div
          className={cn(
            "h-full transition-all",
            pct >= 90 ? "bg-rose-500" : pct >= 60 ? "bg-amber-500" : "bg-accent"
          )}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

export function StatTile({
  label,
  value,
  sub,
}: {
  label: string;
  value: string | number;
  sub?: string;
}) {
  return (
    <Card className="p-3">
      <div className="text-[11px] text-muted">{label}</div>
      <div className="mt-1 font-mono text-lg font-semibold text-foreground">{value}</div>
      {sub ? <div className="mt-0.5 font-mono text-[10px] text-zinc-500">{sub}</div> : null}
    </Card>
  );
}

export function EmptyState({ title, description }: { title: string; description?: string }) {
  return (
    <div className="flex flex-col items-center justify-center rounded border border-dashed border-border py-10 px-4 text-center">
      <p className="text-xs font-medium text-zinc-300">{title}</p>
      {description ? <p className="mt-1 text-[11px] text-muted">{description}</p> : null}
    </div>
  );
}

export function ErrorBanner({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className="flex items-center justify-between gap-3 rounded border border-rose-800/70 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
      <div className="flex items-center gap-2 min-w-0">
        <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
        <span className="truncate">{message}</span>
      </div>
      {onRetry ? (
        <Button size="xs" variant="danger" onClick={onRetry}>
          Retry
        </Button>
      ) : null}
    </div>
  );
}

export function Modal({
  open,
  title,
  onClose,
  children,
}: {
  open: boolean;
  title: string;
  onClose: () => void;
  children: React.ReactNode;
}) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
      <div className="w-full max-w-md rounded-md border border-border bg-panel shadow-2xl">
        <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
          <h3 className="text-xs font-semibold text-foreground">{title}</h3>
          <button
            onClick={onClose}
            className="rounded p-1 text-muted hover:bg-elevated hover:text-foreground"
            aria-label="Close"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
        <div className="p-4">{children}</div>
      </div>
    </div>
  );
}
