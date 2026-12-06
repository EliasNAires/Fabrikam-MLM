"use client";

import { Check, Info, Loader2, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { PageHeader, SegmentedControl } from "@/components/kit";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { plural } from "@/lib/format";
import type { DraftField, MissingRule, TemplateDraft } from "@/lib/types";
import { cn } from "@/lib/utils";

const NO_MATCH = "none";

interface ReviewConfirmProps {
  draft: TemplateDraft;
  /** Rejects with a displayable message on failure; the draft stays open. */
  onConfirm: (draft: TemplateDraft) => void | Promise<void>;
  onCancel: () => void;
}

/**
 * The Manager checks how each field of the uploaded template matches the active version
 * (so missing-field defaults carry over) and sets what happens when a CV lacks it.
 * Nothing is saved until Confirm.
 */
export function ReviewConfirm({ draft, onConfirm, onCancel }: ReviewConfirmProps) {
  const [fields, setFields] = useState(draft.fields);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const toCheck = fields.filter((f) => f.matchKind === "suggested" && !checked.has(f.key)).length;
  const count = (kind: DraftField["matchKind"]) => draft.fields.filter((f) => f.matchKind === kind).length;
  const matchedKeys = new Set(fields.map((f) => f.matchedKey).filter(Boolean));
  const droppedLabels = draft.activeFields.filter((f) => !matchedKeys.has(f.key)).map((f) => f.label);

  const update = (key: string, change: Partial<DraftField>) =>
    setFields((current) => current.map((f) => (f.key === key ? { ...f, ...change } : f)));

  return (
    <div className="pb-24">
      <PageHeader
        title={`Review & confirm · v${draft.versionNumber} draft`}
        description={`${draft.fileName} · ${plural(fields.length, "field")} found · nothing changes until you confirm`}
        actions={
          <Badge tone="warning" dot>
            Draft · not saved yet
          </Badge>
        }
      />

      <Alert className="mt-5 border-primary-soft-border bg-primary-soft">
        <Info className="text-primary" strokeWidth={1.8} />
        <AlertDescription className="space-y-1.5 text-foreground">
          <p>
            Check that each field matches the right field from v{draft.activeVersionNumber}, then choose what a report
            does when a CV doesn&apos;t include it.
            {draft.dateFormat && (
              <>
                {" "}
                Cover date format: <span className="font-medium">{draft.dateFormat}</span>.
              </>
            )}
          </p>
          {draft.instructions.length > 0 && (
            <p className="text-xs text-muted-foreground">
              Template instructions (applied during generation and never printed): {draft.instructions.join(" · ")}
            </p>
          )}
        </AlertDescription>
      </Alert>

      <div className="mt-5 overflow-hidden rounded-lg border bg-card">
        <div className="flex items-center justify-between gap-4 border-b px-4 py-3">
          <div className="flex gap-2">
            <Badge tone="success">{count("same_label")} same label</Badge>
            <Badge tone="warning">{count("suggested")} to check</Badge>
            <Badge tone="info">{count("new")} new</Badge>
          </div>
          {droppedLabels.length > 0 && (
            <p className="text-xs text-muted-foreground">Not in the new template: {droppedLabels.join(", ")}</p>
          )}
        </div>
        <Table>
          <TableHeader>
            <TableRow className="bg-background hover:bg-background">
              <TableHead className="pl-4">Field in new template</TableHead>
              <TableHead>Same as field in v{draft.activeVersionNumber}</TableHead>
              <TableHead>How it was matched</TableHead>
              <TableHead>If a CV doesn&apos;t include it</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {fields.map((field) => (
              <FieldRow
                key={field.key}
                field={field}
                activeFields={draft.activeFields}
                activeVersion={draft.activeVersionNumber}
                checked={checked.has(field.key)}
                onMatch={(matchedKey) => {
                  const matchedActive = matchedKey
                    ? draft.activeFields.find((option) => option.key === matchedKey)
                    : undefined;
                  update(
                    field.key,
                    matchedActive && !field.lock ? { matchedKey, rule: matchedActive.rule } : { matchedKey },
                  );
                  setChecked((current) => new Set(current).add(field.key));
                }}
                onRule={(rule) => update(field.key, { rule })}
              />
            ))}
          </TableBody>
        </Table>
      </div>

      <div className="fixed right-0 bottom-0 left-60 z-10 flex items-center justify-between border-t bg-card px-8 py-3 shadow-[0_-4px_12px_rgb(0_0_0/0.04)]">
        <p className="flex items-center gap-2 text-[13px] text-muted-foreground">
          {saveError ? (
            <span role="alert" className="flex items-center gap-2 text-danger">
              <TriangleAlert className="size-4" strokeWidth={1.8} aria-hidden />
              {saveError}
            </span>
          ) : toCheck > 0 ? (
            <>
              <TriangleAlert className="size-4 text-warning" strokeWidth={1.8} aria-hidden />
              {plural(toCheck, "suggested match", "suggested matches")} still need a look
            </>
          ) : (
            <>
              <Check className="size-4 text-success" strokeWidth={1.8} aria-hidden />
              Every match has been checked
            </>
          )}
        </p>
        <div className="flex gap-2">
          <Button variant="outline" onClick={onCancel} disabled={saving}>
            Cancel · keep v{draft.activeVersionNumber}
          </Button>
          <Button
            disabled={saving}
            onClick={async () => {
              setSaving(true);
              setSaveError(null);
              try {
                await onConfirm({ ...draft, fields, droppedLabels });
              } catch (failure) {
                setSaveError(failure instanceof Error ? failure.message : "Couldn't save the template. Try again.");
              } finally {
                setSaving(false);
              }
            }}
          >
            {saving && <Loader2 className="animate-spin" />}
            Confirm & make v{draft.versionNumber} active
          </Button>
        </div>
      </div>
    </div>
  );
}

function FieldRow({
  field,
  activeFields,
  activeVersion,
  checked,
  onMatch,
  onRule,
}: {
  field: DraftField;
  activeFields: TemplateDraft["activeFields"];
  activeVersion: number;
  checked: boolean;
  onMatch: (matchedKey: string | null) => void;
  onRule: (rule: MissingRule) => void;
}) {
  const needsLook = field.matchKind === "suggested" && !checked;
  const isSection = field.kind === "section_list" || field.kind === "section_nested";
  return (
    <TableRow className="hover:bg-transparent">
      <TableCell className="py-3 pl-4">
        <p className="text-sm font-medium">{field.label}</p>
        <p className="text-xs text-muted-foreground">{field.kindLabel}</p>
      </TableCell>
      <TableCell>
        <Select value={field.matchedKey ?? NO_MATCH} onValueChange={(value) => onMatch(value === NO_MATCH ? null : value)}>
          <SelectTrigger
            aria-label={`Field in v${activeVersion} matching ${field.label}`}
            className={cn("w-56 bg-card", needsLook && "border-warning-border bg-warning-bg")}
          >
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {activeFields.map((option) => (
              <SelectItem key={option.key} value={option.key}>
                {option.label}
              </SelectItem>
            ))}
            <SelectItem value={NO_MATCH}>None · new field</SelectItem>
          </SelectContent>
        </Select>
      </TableCell>
      <TableCell>
        <MatchBadge field={field} checked={checked} />
      </TableCell>
      <TableCell>
        {field.lock ? (
          <span className="flex items-center gap-2">
            <Badge tone="neutral">Always kept</Badge>
            <span className="text-xs text-muted-foreground">Fabrikam rule</span>
          </span>
        ) : (
          <SegmentedControl
            label={`If a CV doesn't include ${field.label}`}
            value={field.rule}
            onChange={onRule}
            options={
              isSection
                ? [
                    { value: "leave_blank", label: "Keep section" },
                    { value: "remove_line", label: "Remove section" },
                  ]
                : [
                    { value: "leave_blank", label: "Keep blank" },
                    { value: "remove_line", label: "Remove line" },
                  ]
            }
          />
        )}
      </TableCell>
    </TableRow>
  );
}

function MatchBadge({ field, checked }: { field: DraftField; checked: boolean }) {
  if (checked) return <Badge tone="outline">Checked by you</Badge>;
  if (field.matchKind === "same_label") return <Badge tone="success">Same label</Badge>;
  if (field.matchKind === "suggested") return <Badge tone="warning">Suggested · check</Badge>;
  return <Badge tone="info">New field</Badge>;
}
