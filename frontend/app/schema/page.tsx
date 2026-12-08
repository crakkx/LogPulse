"use client";

import React, { useEffect, useState } from "react";
import { Database, Lock, Layers, Search } from "lucide-react";
import { api } from "@/lib/api";
import type { SchemaField } from "@/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  DataTable,
  ErrorBanner,
  LoadingState,
  MetricCard,
  PageHeader,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/primitives";

export default function SchemaRegistryPage() {
  const [fields, setFields] = useState<SchemaField[]>([]);
  const [filterMode, setFilterMode] = useState<"all" | "canonical" | "dynamic">("all");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .listSchemaFields()
      .then(setFields)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load schema registry"))
      .finally(() => setLoading(false));
  }, []);

  const canonicalCount = fields.filter((f) => f.is_canonical).length;
  const dynamicCount = fields.filter((f) => !f.is_canonical).length;

  const filtered = fields.filter((f) => {
    if (filterMode === "canonical" && !f.is_canonical) return false;
    if (filterMode === "dynamic" && f.is_canonical) return false;
    if (search.trim()) {
      const q = search.toLowerCase();
      return (
        f.field_name.toLowerCase().includes(q) ||
        f.description.toLowerCase().includes(q) ||
        f.field_category.toLowerCase().includes(q) ||
        f.associated_formats.some((fmt) => fmt.toLowerCase().includes(q))
      );
    }
    return true;
  });

  return (
    <div className="space-y-6">
      <PageHeader
        title="Schema Registry"
        description="Unified 28-column canonical schema preserved alongside dynamically discovered attributes."
      />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <MetricCard
          tone="blue"
          label="Canonical Fields"
          value={canonicalCount}
          subtext="Fixed unified 28-column core"
          icon={Lock}
        />
        <MetricCard
          tone="lavender"
          label="Dynamic Discovered"
          value={dynamicCount}
          subtext="Stored inside attributes JSON"
          icon={Layers}
        />
        <MetricCard
          tone="neutral"
          label="Total Registered"
          value={fields.length}
          subtext="Persisted across schema versions"
          icon={Database}
        />
      </div>

      {error && <ErrorBanner message={error} />}

      <Card>
        <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <CardTitle>Schema Definitions ({filtered.length})</CardTitle>
            <CardDescription>
              Extended CSV exports flatten approved dynamic fields alongside the 28 canonical columns
            </CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative w-56">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-[var(--text-muted)]" />
              <Input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search fields or formats..."
                className="pl-8"
              />
            </div>
            <Button
              size="sm"
              variant={filterMode === "all" ? "primary" : "secondary"}
              onClick={() => setFilterMode("all")}
            >
              All ({fields.length})
            </Button>
            <Button
              size="sm"
              variant={filterMode === "canonical" ? "primary" : "secondary"}
              onClick={() => setFilterMode("canonical")}
            >
              Canonical ({canonicalCount})
            </Button>
            <Button
              size="sm"
              variant={filterMode === "dynamic" ? "primary" : "secondary"}
              onClick={() => setFilterMode("dynamic")}
            >
              Dynamic ({dynamicCount})
            </Button>
          </div>
        </CardHeader>

        <CardContent>
          {loading ? (
            <LoadingState rows={3} />
          ) : (
            <DataTable>
              <TableHeader>
                <TableRow>
                  <TableHead>Field Name</TableHead>
                  <TableHead>Scope</TableHead>
                  <TableHead>Type</TableHead>
                  <TableHead>Category</TableHead>
                  <TableHead>Unit</TableHead>
                  <TableHead>Description & Extraction Rule</TableHead>
                  <TableHead>Formats</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filtered.map((field) => (
                  <TableRow key={field.id}>
                    <TableCell className="font-mono font-semibold whitespace-nowrap">
                      {field.field_name}
                    </TableCell>
                    <TableCell>
                      {field.is_canonical ? (
                        <Badge variant="default">Canonical</Badge>
                      ) : (
                        <Badge variant="teal">Dynamic</Badge>
                      )}
                    </TableCell>
                    <TableCell className="font-mono text-[11px] text-[var(--text-secondary)]">
                      {field.data_type}
                    </TableCell>
                    <TableCell className="text-[11px] text-[var(--text-secondary)]">
                      {field.field_category}
                    </TableCell>
                    <TableCell className="font-mono text-[11px] text-[var(--text-muted)]">
                      {field.unit || "—"}
                    </TableCell>
                    <TableCell className="max-w-md space-y-1">
                      <div>{field.description}</div>
                      {field.extraction_rules.length > 0 && (
                        <div className="font-mono text-[11px] text-[var(--text-secondary)] break-all">
                          Rule: {field.extraction_rules[0].extraction_rule}
                        </div>
                      )}
                    </TableCell>
                    <TableCell>
                      <div className="flex flex-wrap gap-1 max-w-xs">
                        {field.associated_formats.length > 0 ? (
                          field.associated_formats.map((fmt) => (
                            <Badge key={fmt} variant="muted" className="font-mono">
                              {fmt}
                            </Badge>
                          ))
                        ) : (
                          <span className="text-[11px] text-[var(--text-muted)]">
                            All canonical runs
                          </span>
                        )}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </DataTable>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
