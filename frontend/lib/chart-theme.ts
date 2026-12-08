/** Centralized SnowUI chart tokens & Recharts props mapped directly from CSS variables. */

export const CHART_SERIES = [
  "var(--chart-1)",
  "var(--chart-2)",
  "var(--chart-3)",
  "var(--chart-4)",
  "var(--chart-5)",
  "var(--chart-6)",
];

export const SEMANTIC_SEVERITY_COLORS: Record<string, string> = {
  CRITICAL: "#dc2626",
  critical: "#dc2626",
  ERROR: "#ef4444",
  high: "#ef4444",
  WARNING: "#f59e0b",
  medium: "#f59e0b",
  INFO: "#95a4fc",
  low: "#95a4fc",
  NOTICE: "#a1e3cb",
  DEBUG: "#a8c5da",
  UNKNOWN: "#cbd5e1",
};

export const CHART_GRID_PROPS = {
  strokeDasharray: "3 3",
  stroke: "var(--chart-grid)",
  vertical: false,
} as const;

export const CHART_AXIS_PROPS = {
  stroke: "var(--chart-axis)",
  tickLine: false,
  axisLine: false,
  fontSize: 11,
} as const;

export const CHART_TOOLTIP_STYLE: React.CSSProperties = {
  backgroundColor: "var(--bg-elevated)",
  borderColor: "var(--border-subtle)",
  borderWidth: "1px",
  borderRadius: "10px",
  boxShadow: "var(--shadow-popover)",
  color: "var(--text-primary)",
  fontSize: "12px",
  padding: "8px 12px",
};
