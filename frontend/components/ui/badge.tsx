import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium leading-4 transition-colors whitespace-nowrap",
  {
    variants: {
      variant: {
        default:
          "border-[var(--border-subtle)] bg-[var(--bg-muted)] text-[var(--text-secondary)]",
        accent:
          "border-[var(--status-info-border)] bg-[var(--status-info-bg)] text-[var(--status-info-fg)]",
        teal:
          "border-[var(--border-subtle)] bg-[var(--kpi-lavender)] text-[var(--text-primary)]",
        success:
          "border-[var(--status-success-border)] bg-[var(--status-success-bg)] text-[var(--status-success-fg)]",
        warning:
          "border-[var(--status-warning-border)] bg-[var(--status-warning-bg)] text-[var(--status-warning-fg)]",
        error:
          "border-[var(--status-error-border)] bg-[var(--status-error-bg)] text-[var(--status-error-fg)]",
        critical:
          "border-[var(--status-error-border)] bg-[var(--status-error-bg)] text-[var(--status-error-fg)] font-semibold",
        muted:
          "border-transparent bg-[var(--bg-muted)] text-[var(--text-muted)]",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  }
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ variant }), className)} {...props} />;
}

export function severityVariant(
  level: string | null | undefined
): VariantProps<typeof badgeVariants>["variant"] {
  const up = (level || "").toUpperCase();
  if (up === "CRITICAL" || up === "FATAL") return "critical";
  if (up === "ERROR" || up === "HIGH") return "error";
  if (up === "WARNING" || up === "WARN" || up === "MEDIUM") return "warning";
  if (up === "INFO" || up === "LOW") return "accent";
  if (up === "NOTICE" || up === "AUDIT") return "teal";
  return "muted";
}

export function riskVariant(
  level: string | null | undefined
): VariantProps<typeof badgeVariants>["variant"] {
  const up = (level || "").toUpperCase();
  if (up === "HIGH" || up === "CRITICAL") return "error";
  if (up === "MEDIUM") return "warning";
  if (up === "LOW") return "accent";
  return "muted";
}

export function statusVariant(
  status: string | null | undefined
): VariantProps<typeof badgeVariants>["variant"] {
  if (status === "completed" || status === "active" || status === "verified") return "success";
  if (
    status === "completed_with_warnings" ||
    status === "completed_with_limitations" ||
    status === "needs_review" ||
    status === "requires_review" ||
    status === "insufficient_evidence" ||
    status === "requires_reinvestigation"
  ) {
    return "warning";
  }
  if (status === "failed" || status === "unverified") return "error";
  if (status === "inactive" || status === "skipped" || status === "cancelled" || status === "pending") {
    return "muted";
  }
  return "accent";
}
