"use client";

import React, { Suspense, useMemo, useState } from "react";
import { Area, CartesianGrid, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Day2Shell } from "@/components/day2/Day2Shell";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { CHART_AXIS_PROPS, CHART_GRID_PROPS, CHART_TOOLTIP_STYLE } from "@/lib/chart-theme";
import { fmtNum, fmtTime, PRED_TYPE_LABEL, riskVariant, statusBadge, type Day2Summary, type Forecast } from "@/lib/day2";

function ForecastChart({ f }: { f: Forecast }) {
  const data = useMemo(() => {
    const obs = f.observed.map((o) => ({ t: o.time.slice(11, 19), observed: o.value }));
    const last = f.observed[f.observed.length - 1];
    const fc = f.forecast.map((p) => ({ t: p.time.slice(11, 19), forecast: p.value, band: [p.lower, p.upper] as [number, number] }));
    if (last) fc.unshift({ t: last.time.slice(11, 19), forecast: last.value, band: [last.value, last.value] });
    return [...obs.slice(0, -1), { ...obs[obs.length - 1], ...(fc[0] || {}) }, ...fc.slice(1)];
  }, [f]);
  return (
    <div className="h-[220px] w-full">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
          <CartesianGrid {...CHART_GRID_PROPS} />
          <XAxis dataKey="t" {...CHART_AXIS_PROPS} minTickGap={24} />
          <YAxis {...CHART_AXIS_PROPS} width={56} tickFormatter={(v: number) => fmtNum(v)} />
          <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
          <Area dataKey="band" stroke="none" fill="var(--chart-2)" fillOpacity={0.18} name="forecast band" isAnimationActive={false} />
          <Line dataKey="observed" stroke="var(--chart-1)" strokeWidth={1.8} dot={false} name="observed (history)" isAnimationActive={false} />
          <Line dataKey="forecast" stroke="var(--chart-2)" strokeWidth={1.8} strokeDasharray="5 4" dot={false} name="forecast (future)" isAnimationActive={false} />
          <ReferenceLine y={f.threshold} stroke="#ef4444" strokeDasharray="3 3" label={{ value: "threshold", fontSize: 10, fill: "#ef4444", position: "insideTopRight" }} />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

function PredictionsView({ summary }: { summary: Day2Summary }) {
  const p = summary.prediction;
  const [svc, setSvc] = useState<string>("");
  const services = Array.from(new Set((p.forecasts || []).map((f) => f.service)));
  const shownService = svc || services[0] || "";
  const sup = p.supervised || { status: "skipped" };
  const supTest = (sup as Record<string, unknown>).test_metrics as Record<string, number> | undefined;
  const supBase = ((sup as Record<string, unknown>).baseline as { test_metrics?: Record<string, number> } | undefined)?.test_metrics;

  return (
    <div className="space-y-6">
      <div className="rounded-xl border border-[var(--status-warning-border)] bg-[var(--status-warning-bg)] px-4 py-2.5 text-[11px] text-[var(--status-warning-fg)]">
        Prediction cutoff {fmtTime(p.prediction_cutoff)}: only data before this time was used. Risk scores are heuristic (0–100), not failure probabilities.
        “Ongoing” means it is already happening at the cutoff — that is detection, not prediction.
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Predictions ({p.predictions.length})</CardTitle>
          <CardDescription>{p.method}</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3 lg:grid-cols-2">
          {p.predictions.length === 0 && <p className="text-xs text-[var(--text-secondary)]">No service had enough support for a prediction. See abstentions below.</p>}
          {p.predictions.map((pr) => (
            <div key={pr.prediction_id} className="rounded-xl border border-[var(--border-subtle)] p-3 text-xs">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-mono text-[11px] text-[var(--text-secondary)]">{pr.prediction_id}</span>
                <Badge variant={pr.prediction_type === "ongoing_incident" ? "muted" : "teal"}>{PRED_TYPE_LABEL[pr.prediction_type] || pr.prediction_type}</Badge>
                <Badge variant={riskVariant(pr.risk_level)}>{pr.risk_level} · {pr.risk_score}</Badge>
                <Badge variant={statusBadge(pr.validation_status)}>{pr.validation_status}</Badge>
              </div>
              <div className="mt-1.5 font-medium text-[var(--text-primary)]">{pr.affected_service}: {pr.predicted_issue}</div>
              <div className="mt-1 text-[11px] text-[var(--text-secondary)]">
                Horizon: {pr.forecast_horizon_minutes ? `${pr.forecast_horizon_minutes} min` : "now"} · model: {pr.model_used}
              </div>
              <div className="mt-1 text-[11px] text-[var(--text-secondary)]">{pr.confidence_rationale}</div>
              {pr.precursor_signals.length > 0 && (
                <div className="mt-1 text-[11px] text-[var(--text-secondary)]">
                  Precursors: {pr.precursor_signals.map((d) => `${d.label} ${d.observed} vs ${d.baseline}`).join("; ")}
                </div>
              )}
              {pr.supporting_anomaly_ids.length > 0 && <div className="mt-1 text-[11px] text-[var(--text-muted)]">Evidence: {pr.supporting_anomaly_ids.join(", ")}</div>}
            </div>
          ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Risk by service</CardTitle>
          <CardDescription>Weighted signals (only the ones measured in these logs).</CardDescription>
        </CardHeader>
        <CardContent className="overflow-x-auto">
          <table className="w-full text-left text-[11px]">
            <thead className="text-[var(--text-secondary)]">
              <tr>
                <th className="py-1.5 pr-3">Service</th>
                <th className="pr-3">Risk</th>
                <th className="pr-3">Type</th>
                {Object.keys(p.service_risk[0]?.signals || {}).map((k) => <th key={k} className="pr-3">{k.replace(/_/g, " ")}</th>)}
                <th>Why</th>
              </tr>
            </thead>
            <tbody>
              {p.service_risk.map((r) => (
                <tr key={r.service} className="border-t border-[var(--border-subtle)]">
                  <td className="py-1.5 pr-3 font-mono">{r.service}</td>
                  <td className="pr-3"><Badge variant={riskVariant(r.risk_level)}>{r.risk_level} · {r.risk_score}</Badge></td>
                  <td className="pr-3">{r.prediction_type ? PRED_TYPE_LABEL[r.prediction_type] : "—"}</td>
                  {Object.entries(r.signals).map(([k, v]) => <td key={k} className="pr-3 tabular-nums">{v === null ? <span className="text-[var(--text-muted)]">n/a</span> : v.toFixed(2)}</td>)}
                  <td className="text-[var(--text-secondary)]">{r.why}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle>Forecasts</CardTitle>
              <CardDescription>Solid = observed history, dashed = forecast with uncertainty band, red = threshold. Model picked per metric by backtest error.</CardDescription>
            </div>
            <select className="h-8 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2 text-xs" value={shownService} onChange={(e) => setSvc(e.target.value)}>
              {services.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </div>
        </CardHeader>
        <CardContent className="grid gap-4 lg:grid-cols-2">
          {(p.forecasts || []).filter((f) => f.service === shownService).map((f) => (
            <div key={f.metric} className="rounded-xl border border-[var(--border-subtle)] p-3">
              <div className="flex flex-wrap items-center gap-1.5 text-xs">
                <span className="font-medium">{f.metric_label}</span>
                <Badge variant="muted">{f.model_used}</Badge>
                {f.first_breach_minutes !== null && <Badge variant="critical">breach in ≤{f.first_breach_minutes} min</Badge>}
              </div>
              <ForecastChart f={f} />
              <div className="mt-1 flex flex-wrap gap-x-3 text-[10.5px] text-[var(--text-secondary)]">
                <span>current {fmtNum(f.current)}</span>
                <span>baseline {fmtNum(f.baseline_mean)}</span>
                <span>threshold {fmtNum(f.threshold)}</span>
                {Object.entries(f.backtest).map(([m, b]) => <span key={m}>{m} MAE {fmtNum(b.mae)}</span>)}
              </div>
              <div className="mt-1 flex flex-wrap gap-1">
                {f.horizons.map((h) => (
                  <Badge key={h.horizon_minutes} variant={h.status.startsWith("breach") || h.status.startsWith("already") ? "warning" : "muted"}>
                    +{h.horizon_minutes}m: {fmtNum(h.forecast)} ({h.status.replace(/_/g, " ")})
                  </Badge>
                ))}
              </div>
            </div>
          ))}
          {services.length === 0 && <p className="text-xs text-[var(--text-secondary)]">No metric had enough history to forecast.</p>}
        </CardContent>
      </Card>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Supervised model (XGBoost)</CardTitle>
            <CardDescription>Trained only with enough labelled history; used only if it beats a simple baseline.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-1.5 text-[11px] text-[var(--text-secondary)]">
            <div><Badge variant={sup.status === "trained" ? "teal" : "muted"}>{sup.status}</Badge></div>
            {sup.reason && <p>{String(sup.reason)}</p>}
            {"target" in sup && <p>Target: {String((sup as Record<string, unknown>).target)}</p>}
            {"label_source" in sup && <p>Labels: {String((sup as Record<string, unknown>).label_source)}</p>}
            {supTest && <p>Held-out model: precision {supTest.precision}, recall {supTest.recall}, F1 {supTest.f1}{supTest.roc_auc !== undefined ? `, ROC-AUC ${supTest.roc_auc}` : ""}</p>}
            {supBase && <p>Baseline (persistence): precision {supBase.precision}, recall {supBase.recall}, F1 {supBase.f1}{supBase.roc_auc !== undefined ? `, ROC-AUC ${supBase.roc_auc}` : ""}</p>}
            {sup.note && <p className="text-[var(--text-primary)]">{String(sup.note)}</p>}
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Abstentions & data sufficiency</CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="list-disc space-y-1 pl-4 text-[11px] text-[var(--text-secondary)]">
              {(p.abstentions || []).map((a, i) => <li key={i}><span className="font-mono">{a.scope}</span>: {a.reason}</li>)}
              {(p.limitations || []).map((l, i) => <li key={`l${i}`}>{l}</li>)}
            </ul>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

export default function PredictionsPage() {
  return (
    <Suspense fallback={null}>
      <Day2Shell title="Predictions & risk" subtitle="Forecast threshold breaches, emerging risks and supervised predictions — all from data before the cutoff.">
        {({ summary }) => <PredictionsView summary={summary} />}
      </Day2Shell>
    </Suspense>
  );
}
