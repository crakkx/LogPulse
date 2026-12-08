import * as React from "react";
import type { LucideIcon } from "lucide-react";
import { AlertCircle, Inbox, TrendingDown, TrendingUp } from "lucide-react";
import { cn } from "@/lib/utils";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

export function PageHeader({
  title,
  description,
  actions,
  badge,
}: {
  title: string;
  description?: string;
  actions?: React.ReactNode;
  badge?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-base font-semibold tracking-tight text-[var(--text-primary)]">
            {title}
          </h1>
          {badge}
        </div>
        {description ? (
          <p className="mt-0.5 text-xs text-[var(--text-secondary)]">{description}</p>
        ) : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2 shrink-0">{actions}</div> : null}
    </div>
  );
}

export function MetricCard({
  label,
  value,
  subtext,
  tone = "neutral",
  icon: Icon,
  deltaText,
  deltaDirection,
}: {
  label: string;
  value: string | number;
  subtext?: string;
  tone?: "blue" | "lavender" | "neutral";
  icon?: LucideIcon;
  deltaText?: string;
  deltaDirection?: "up" | "down" | "neutral";
}) {
  const toneBg =
    tone === "blue"
      ? "bg-[var(--kpi-blue)] border-transparent"
      : tone === "lavender"
      ? "bg-[var(--kpi-lavender)] border-transparent"
      : "bg-[var(--bg-surface)] border-[var(--border-subtle)]";

  return (
    <div className={cn("rounded-2xl border p-5 transition-colors", toneBg)}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium text-[var(--text-primary)]">{label}</span>
        {Icon ? <Icon className="h-4 w-4 text-[var(--text-secondary)]" strokeWidth={1.75} /> : null}
      </div>
      <div className="mt-2.5 flex items-baseline justify-between gap-2">
        <div className="text-2xl font-semibold tracking-tight tabular-nums text-[var(--text-primary)]">
          {value}
        </div>
        {deltaText ? (
          <span className="inline-flex items-center gap-1 text-[11px] font-medium tabular-nums text-[var(--text-secondary)]">
            {deltaText}
            {deltaDirection === "up" ? (
              <TrendingUp className="h-3 w-3" />
            ) : deltaDirection === "down" ? (
              <TrendingDown className="h-3 w-3" />
            ) : null}
          </span>
        ) : null}
      </div>
      {subtext ? (
        <div className="mt-1 text-[11px] text-[var(--text-secondary)] truncate">{subtext}</div>
      ) : null}
    </div>
  );
}

export function ChartCard({
  title,
  description,
  actions,
  className,
  contentClassName,
  children,
}: {
  title: string;
  description?: string;
  actions?: React.ReactNode;
  className?: string;
  contentClassName?: string;
  children: React.ReactNode;
}) {
  return (
    <Card className={className}>
      <CardHeader className="flex flex-row items-start justify-between gap-3 space-y-0">
        <div className="min-w-0">
          <CardTitle>{title}</CardTitle>
          {description ? <CardDescription className="mt-0.5">{description}</CardDescription> : null}
        </div>
        {actions ? <div className="flex items-center gap-2 shrink-0">{actions}</div> : null}
      </CardHeader>
      <CardContent className={contentClassName}>{children}</CardContent>
    </Card>
  );
}

export function SectionHeader({
  title,
  subtitle,
  action,
}: {
  title: string;
  subtitle?: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex items-center justify-between gap-2">
      <div>
        <h2 className="text-sm font-semibold text-[var(--text-primary)]">{title}</h2>
        {subtitle ? <p className="text-xs text-[var(--text-secondary)]">{subtitle}</p> : null}
      </div>
      {action}
    </div>
  );
}

export function FilterBar({
  children,
  className,
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "flex flex-wrap items-center gap-2.5 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 py-3",
        className
      )}
    >
      {children}
    </div>
  );
}

export function StatusIndicator({
  status,
  label,
}: {
  status: string;
  label?: string;
}) {
  const norm = status.toLowerCase();
  const dotClass =
    norm === "completed" || norm === "active" || norm === "verified" || norm === "ok"
      ? "bg-emerald-500"
      : norm === "running" || norm === "processing" || norm === "extracting"
      ? "bg-blue-500"
      : norm === "failed" || norm === "unverified" || norm === "critical"
      ? "bg-rose-500"
      : norm.includes("warning") || norm.includes("limitation") || norm.includes("insufficient") || norm.includes("reinvestigation")
      ? "bg-amber-500"
      : "bg-slate-400";

  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-[var(--text-secondary)]">
      <span className={cn("h-1.5 w-1.5 rounded-full shrink-0", dotClass)} />
      <span className="truncate">{label || status}</span>
    </span>
  );
}

export function EmptyState({
  icon: Icon = Inbox,
  title,
  description,
  action,
}: {
  icon?: LucideIcon;
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <Card>
      <CardContent className="flex flex-col items-center justify-center py-14 text-center">
        <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[var(--bg-muted)] text-[var(--text-secondary)]">
          <Icon className="h-5 w-5" strokeWidth={1.75} />
        </div>
        <h3 className="mt-3 text-sm font-semibold text-[var(--text-primary)]">{title}</h3>
        <p className="mt-1 max-w-md text-xs text-[var(--text-secondary)]">{description}</p>
        {action ? <div className="mt-4">{action}</div> : null}
      </CardContent>
    </Card>
  );
}

export function LoadingState({ rows = 3 }: { rows?: number }) {
  return (
    <div className="space-y-4">
      {Array.from({ length: rows }).map((_, idx) => (
        <div
          key={idx}
          className="h-24 animate-pulse rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)]"
        />
      ))}
    </div>
  );
}

export function ErrorBanner({
  message,
  action,
}: {
  message: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex items-start justify-between gap-3 rounded-xl border border-[var(--status-error-border)] bg-[var(--status-error-bg)] px-4 py-3 text-xs text-[var(--status-error-fg)]">
      <div className="flex items-start gap-2">
        <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
        <span>{message}</span>
      </div>
      {action}
    </div>
  );
}

export {
  Table as DataTable,
  TableHeader,
  TableBody,
  TableRow,
  TableHead,
  TableCell,
} from "@/components/ui/table";
