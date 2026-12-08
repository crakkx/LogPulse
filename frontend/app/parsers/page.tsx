"use client";

import React, { useEffect, useState } from "react";
import {
  BookOpen,
  CheckCircle2,
  Code2,
  FlaskConical,
  History,
  Play,
  Search,
} from "lucide-react";
import { api } from "@/lib/api";
import { formatCoverage, formatDateTime, formatNumber } from "@/lib/utils";
import type { ParserDetail, ParserVersion, SandboxValidationResult } from "@/types";
import { Badge, statusVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Textarea } from "@/components/ui/input";
import {
  DataTable,
  ErrorBanner,
  LoadingState,
  PageHeader,
  StatusIndicator,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/primitives";

export default function ParserRegistryPage() {
  const [parsers, setParsers] = useState<ParserVersion[]>([]);
  const [search, setSearch] = useState("");
  const [selectedDetail, setSelectedDetail] = useState<ParserDetail | null>(null);
  const [activeTab, setActiveTab] = useState<"config" | "validation" | "versions" | "sandbox">(
    "config"
  );
  const [sandboxInput, setSandboxInput] = useState("");
  const [sandboxResult, setSandboxResult] = useState<SandboxValidationResult | null>(null);
  const [sandboxRunning, setSandboxRunning] = useState(false);
  const [activatingId, setActivatingId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadParsers = async (keepSelectedFormatId?: string) => {
    setLoading(true);
    try {
      const list = await api.listParsers();
      setParsers(list);
      const targetId = keepSelectedFormatId || list[0]?.log_format_id;
      if (targetId) {
        const detail = await api.getParserDetail(targetId);
        setSelectedDetail(detail);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load parsers");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    api
      .listParsers()
      .then(async (list) => {
        if (cancelled) return;
        setParsers(list);
        const targetId = list[0]?.log_format_id;
        if (targetId) {
          const detail = await api.getParserDetail(targetId);
          if (!cancelled) setSelectedDetail(detail);
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load parsers");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleSelectParser = async (p: ParserVersion) => {
    setSandboxResult(null);
    try {
      const detail = await api.getParserDetail(p.log_format_id);
      setSelectedDetail(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed loading parser detail");
    }
  };

  const handleRunSandbox = async () => {
    if (!selectedDetail?.active_version || !sandboxInput.trim()) return;
    setSandboxRunning(true);
    setError(null);
    try {
      const lines = sandboxInput.split(/\r?\n/).filter((l) => l.trim().length > 0);
      const res = await api.validateParserSandbox(
        selectedDetail.active_version.id,
        lines,
        selectedDetail.active_version.id
      );
      setSandboxResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sandbox validation failed");
    } finally {
      setSandboxRunning(false);
    }
  };

  const handleActivate = async (versionId: string) => {
    setActivatingId(versionId);
    try {
      await api.activateParser(versionId);
      await loadParsers(selectedDetail?.format_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to activate version");
    } finally {
      setActivatingId(null);
    }
  };

  const filteredParsers = parsers.filter((p) => {
    if (!search.trim()) return true;
    const q = search.toLowerCase();
    return (
      p.format_name.toLowerCase().includes(q) ||
      p.format_description.toLowerCase().includes(q) ||
      p.generation_source.toLowerCase().includes(q)
    );
  });

  const activeVer = selectedDetail?.active_version;
  const headerPattern = activeVer
    ? String((activeVer.parser_configuration?.header_pattern as string) || "")
    : "";

  return (
    <div className="space-y-6">
      <PageHeader
        title="Parser Registry"
        description="Deterministic regex and JSON parser configurations persisted and deduplicated by pattern fingerprint."
      />

      {error && <ErrorBanner message={error} />}

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        {/* Left List */}
        <Card className="xl:col-span-5">
          <CardHeader className="space-y-3">
            <div>
              <CardTitle>Registered Formats ({filteredParsers.length})</CardTitle>
              <CardDescription>
                Select a parser to inspect regex rules, validation reports, and live test sandbox
              </CardDescription>
            </div>
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-[var(--text-muted)]" />
              <Input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Filter parsers..."
                className="pl-8"
              />
            </div>
          </CardHeader>
          <CardContent className="p-0">
            {loading ? (
              <div className="p-5">
                <LoadingState rows={3} />
              </div>
            ) : (
              <div className="max-h-[660px] divide-y divide-[var(--border-subtle)] overflow-y-auto">
                {filteredParsers.map((p) => {
                  const selected = selectedDetail?.format_id === p.log_format_id;
                  return (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => handleSelectParser(p)}
                      className={`w-full px-5 py-3.5 text-left transition-colors cursor-pointer ${
                        selected
                          ? "bg-[var(--bg-muted)] border-l-2 border-[var(--accent-primary)]"
                          : "hover:bg-[var(--bg-muted)]"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-[var(--text-primary)]">
                          {p.format_name}
                        </span>
                        <div className="flex items-center gap-1.5">
                          <Badge variant={p.generation_source === "llm" ? "teal" : "default"}>
                            {p.generation_source}
                          </Badge>
                          <StatusIndicator status={p.status} />
                        </div>
                      </div>
                      <p className="mt-1 line-clamp-1 text-[11px] text-[var(--text-secondary)]">
                        {p.format_description}
                      </p>
                      <div className="mt-2 flex flex-wrap items-center gap-4 text-[11px] tabular-nums text-[var(--text-muted)]">
                        <span>v{p.version}</span>
                        <span>Score: {formatCoverage(p.validation_score)}</span>
                        <span>Reused: {formatNumber(p.reuse_count)}×</span>
                        <span>Fields: {p.supported_fields.length}</span>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </CardContent>
        </Card>

        {/* Right Detail & Sandbox */}
        <Card className="xl:col-span-7">
          {!selectedDetail || !activeVer ? (
            <CardContent className="flex h-64 items-center justify-center text-xs text-[var(--text-muted)]">
              Select a parser format on the left to inspect its rules and validation history.
            </CardContent>
          ) : (
            <>
              <CardHeader className="border-b border-[var(--border-subtle)] pb-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <BookOpen className="h-4 w-4 text-[var(--text-secondary)]" />
                      <CardTitle className="text-base">
                        {selectedDetail.format_name}
                      </CardTitle>
                      <Badge variant={statusVariant(activeVer.status)}>
                        v{activeVer.version} · {activeVer.status}
                      </Badge>
                    </div>
                    <CardDescription className="mt-1">{selectedDetail.description}</CardDescription>
                  </div>
                  <div className="text-right text-[11px] tabular-nums text-[var(--text-muted)]">
                    <div>Type: {activeVer.parser_type}</div>
                    <div>{formatDateTime(activeVer.created_at)}</div>
                  </div>
                </div>

                <div className="mt-4 flex flex-wrap gap-1.5">
                  {[
                    { id: "config", label: "Regex & Mappings", icon: Code2 },
                    { id: "validation", label: "Validation & Dynamic Fields", icon: CheckCircle2 },
                    {
                      id: "versions",
                      label: `Versions (${selectedDetail.versions.length})`,
                      icon: History,
                    },
                    { id: "sandbox", label: "Live Sandbox", icon: FlaskConical },
                  ].map((tab) => {
                    const Icon = tab.icon;
                    const active = activeTab === tab.id;
                    return (
                      <Button
                        key={tab.id}
                        size="sm"
                        variant={active ? "primary" : "secondary"}
                        onClick={() => setActiveTab(tab.id as typeof activeTab)}
                      >
                        <Icon className="h-3.5 w-3.5" />
                        {tab.label}
                      </Button>
                    );
                  })}
                </div>
              </CardHeader>

              <CardContent className="pt-5 space-y-5">
                {activeTab === "config" && (
                  <div className="space-y-4">
                    <div>
                      <div className="mb-1.5 text-xs font-semibold">
                        {activeVer.parser_type === "json"
                          ? "Required JSON Keys"
                          : "Primary Header Regex Pattern"}
                      </div>
                      <pre className="overflow-x-auto whitespace-pre-wrap break-all rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5 font-mono text-xs">
                        {activeVer.parser_type === "json"
                          ? JSON.stringify(
                              activeVer.parser_configuration?.json_required_keys || [],
                              null,
                              2
                            )
                          : headerPattern || "(JSON parser)"}
                      </pre>
                    </div>

                    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                      <div>
                        <div className="mb-1.5 text-xs font-semibold">Canonical Field Mappings</div>
                        <pre className="overflow-x-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 font-mono text-[11px] text-[var(--text-secondary)]">
                          {JSON.stringify(activeVer.field_mappings, null, 2)}
                        </pre>
                      </div>
                      <div>
                        <div className="mb-1.5 text-xs font-semibold">
                          Timestamp & Multiline Rules
                        </div>
                        <pre className="overflow-x-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 font-mono text-[11px] text-[var(--text-secondary)]">
                          {JSON.stringify(
                            {
                              multiline_strategy: activeVer.parser_configuration?.multiline_strategy,
                              timestamp_formats: activeVer.parser_configuration?.timestamp_formats,
                              severity_mapping: activeVer.parser_configuration?.severity_mapping,
                              pattern_fingerprint: activeVer.pattern_fingerprint,
                            },
                            null,
                            2
                          )}
                        </pre>
                      </div>
                    </div>

                    <div>
                      <div className="mb-1.5 text-xs font-semibold">Secondary Patterns</div>
                      <pre className="max-h-48 overflow-x-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 font-mono text-[11px] text-[var(--text-secondary)]">
                        {JSON.stringify(
                          activeVer.parser_configuration?.secondary_patterns || [],
                          null,
                          2
                        )}
                      </pre>
                    </div>
                  </div>
                )}

                {activeTab === "validation" && (
                  <div className="space-y-5">
                    <div className="grid grid-cols-3 gap-3 text-xs">
                      <div className="rounded-xl bg-[var(--kpi-blue)] p-3.5">
                        <div className="text-[var(--text-secondary)]">Validation Score</div>
                        <div className="mt-1 text-lg font-semibold tabular-nums">
                          {formatCoverage(activeVer.validation_score)}
                        </div>
                      </div>
                      <div className="rounded-xl bg-[var(--kpi-lavender)] p-3.5">
                        <div className="text-[var(--text-secondary)]">Tested Samples</div>
                        <div className="mt-1 text-lg font-semibold tabular-nums">
                          {activeVer.validation_report?.passed_sample_count ?? 0} /{" "}
                          {activeVer.validation_report?.tested_sample_count ?? 0}
                        </div>
                      </div>
                      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5">
                        <div className="text-[var(--text-secondary)]">Generator</div>
                        <div className="mt-1 truncate text-xs font-medium">
                          {activeVer.llm_provider
                            ? `${activeVer.llm_provider} / ${activeVer.llm_model}`
                            : "Built-in"}
                        </div>
                      </div>
                    </div>

                    {activeVer.dynamic_fields.length > 0 && (
                      <div>
                        <div className="mb-2 text-xs font-semibold">
                          Discovered Dynamic Fields
                        </div>
                        <DataTable>
                          <TableHeader>
                            <TableRow>
                              <TableHead>Field</TableHead>
                              <TableHead>Type</TableHead>
                              <TableHead>Category</TableHead>
                              <TableHead>Extraction Rule</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {activeVer.dynamic_fields.map((df) => (
                              <TableRow key={df.field_name}>
                                <TableCell className="font-mono font-medium">
                                  {df.field_name}
                                </TableCell>
                                <TableCell>{df.data_type}</TableCell>
                                <TableCell>{df.category}</TableCell>
                                <TableCell className="font-mono text-[11px] break-all">
                                  {df.extraction_rule}
                                </TableCell>
                              </TableRow>
                            ))}
                          </TableBody>
                        </DataTable>
                      </div>
                    )}

                    {(activeVer.validation_report?.failed_examples || []).length > 0 && (
                      <div>
                        <div className="mb-2 text-xs font-semibold text-[var(--status-warning-fg)]">
                          Failed Sample Examples
                        </div>
                        <div className="space-y-2">
                          {activeVer.validation_report.failed_examples!.map((fe, idx) => (
                            <div
                              key={idx}
                              className="rounded-xl border border-[var(--status-warning-border)] bg-[var(--status-warning-bg)] p-3 font-mono text-[11px]"
                            >
                              <div className="font-semibold text-[var(--status-warning-fg)]">
                                Line {fe.line_number}: {fe.reason}
                              </div>
                              <div className="mt-1 text-[var(--text-primary)] break-all">
                                {fe.raw_log}
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {activeTab === "versions" && (
                  <DataTable>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Version</TableHead>
                        <TableHead>Source</TableHead>
                        <TableHead>Score</TableHead>
                        <TableHead>Reuses</TableHead>
                        <TableHead>Status</TableHead>
                        <TableHead>Created</TableHead>
                        <TableHead className="text-right">Action</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {selectedDetail.versions.map((v) => (
                        <TableRow key={v.id}>
                          <TableCell className="font-medium tabular-nums">v{v.version}</TableCell>
                          <TableCell>{v.generation_source}</TableCell>
                          <TableCell className="tabular-nums">
                            {formatCoverage(v.validation_score)}
                          </TableCell>
                          <TableCell className="tabular-nums">{v.reuse_count}</TableCell>
                          <TableCell>
                            <Badge variant={statusVariant(v.status)}>{v.status}</Badge>
                          </TableCell>
                          <TableCell className="text-[var(--text-secondary)]">
                            {formatDateTime(v.created_at)}
                          </TableCell>
                          <TableCell className="text-right">
                            {v.status !== "active" && (
                              <Button
                                size="sm"
                                variant="secondary"
                                disabled={activatingId === v.id}
                                onClick={() => handleActivate(v.id)}
                              >
                                Activate
                              </Button>
                            )}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </DataTable>
                )}

                {activeTab === "sandbox" && (
                  <div className="space-y-4">
                    <div>
                      <label className="mb-1.5 block text-xs font-medium">
                        Sample Log Lines for `{selectedDetail.format_name}` (v{activeVer.version})
                      </label>
                      <Textarea
                        rows={5}
                        value={sandboxInput}
                        onChange={(e) => setSandboxInput(e.target.value)}
                        placeholder="Paste 1 or more raw log lines to validate extraction..."
                      />
                    </div>
                    <Button
                      onClick={handleRunSandbox}
                      disabled={sandboxRunning || !sandboxInput.trim()}
                    >
                      <Play className="h-3.5 w-3.5" />
                      {sandboxRunning ? "Running Validation..." : "Test Parser"}
                    </Button>

                    {sandboxResult && (
                      <div className="space-y-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-4">
                        <div className="flex items-center justify-between text-xs">
                          <span className="font-semibold">
                            Sandbox Score:{" "}
                            <span className="font-mono">
                              {formatCoverage(sandboxResult.validation_report.validation_score)}
                            </span>
                          </span>
                          <Badge
                            variant={
                              sandboxResult.validation_report.accepted ? "success" : "warning"
                            }
                          >
                            {sandboxResult.validation_report.accepted ? "Valid" : "Mismatch"}
                          </Badge>
                        </div>

                        <div className="max-h-72 space-y-2 overflow-y-auto">
                          {sandboxResult.extracted_preview.map((item, idx) => (
                            <div
                              key={idx}
                              className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3 font-mono text-[11px]"
                            >
                              <div className="mb-1.5 flex items-center justify-between">
                                <span className="text-[var(--text-muted)]">
                                  Line {item.line_number}
                                </span>
                                <Badge variant={item.matched ? "success" : "error"}>
                                  {item.matched ? "Matched" : "Rejected"}
                                </Badge>
                              </div>
                              <pre className="overflow-x-auto">
                                {item.matched
                                  ? JSON.stringify(item.record, null, 2)
                                  : `${item.error}\n${item.raw_log}`}
                              </pre>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </CardContent>
            </>
          )}
        </Card>
      </div>
    </div>
  );
}
