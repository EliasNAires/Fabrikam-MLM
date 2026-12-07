"use client";

import { Check, Info, Loader2, RotateCcw, TriangleAlert, X } from "lucide-react";
import { type Dispatch, type SetStateAction, useState } from "react";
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

function formatPlacesCount(targetCount?: number): string | null {
  return targetCount && targetCount > 1 ? `${targetCount} places` : null;
}

interface ReviewConfirmProps {
  draft: TemplateDraft;
  /** Rejects with a displayable message on failure; the draft stays open. */
  onConfirm: (draft: TemplateDraft) => void | Promise<void>;
  onCancel: () => void | Promise<void>;
}

/**
 * The Manager inspects grouped CV fields, manual slots, and generator instructions,
 * dismisses any parser false positives (with Undo), verifies matches against the
 * active version, and sets missing-field policies. Nothing is saved until Confirm.
 */
export function ReviewConfirm({ draft, onConfirm, onCancel }: ReviewConfirmProps) {
  const [fields, setFields] = useState(draft.fields);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [dismissedFields, setDismissedFields] = useState<Set<string>>(new Set());
  const [dismissedInstructions, setDismissedInstructions] = useState<Set<string>>(new Set());
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const hasActiveVersion = draft.activeVersionNumber > 0 && draft.activeFields.length > 0;
  const cvFields = fields.filter((f) => f.lock !== "manual");
  const manualSlots = fields.filter((f) => f.lock === "manual");

  const keptCvFields = cvFields.filter((f) => !dismissedFields.has(f.key));
  const keptFields = fields.filter((f) => !dismissedFields.has(f.key));
  const keptInstructions = draft.instructions.filter((inst) => !dismissedInstructions.has(inst.id));

  const toCheck = keptCvFields.filter((f) => f.matchKind === "suggested" && !checked.has(f.key)).length;
  const count = (kind: DraftField["matchKind"]) => keptCvFields.filter((f) => f.matchKind === kind).length;

  const matchedKeys = new Set(keptCvFields.map((f) => f.matchedKey).filter(Boolean));
  const droppedLabels = draft.activeFields.filter((f) => !matchedKeys.has(f.key)).map((f) => f.label);

  const zeroFieldsRemaining = keptCvFields.length === 0;

  const update = (key: string, change: Partial<DraftField>) =>
    setFields((current) => current.map((f) => (f.key === key ? { ...f, ...change } : f)));

  const toggleInSet = (
    setter: Dispatch<SetStateAction<Set<string>>>,
    value: string,
  ) =>
    setter((current) => {
      const next = new Set(current);
      if (next.has(value)) next.delete(value);
      else next.add(value);
      return next;
    });

  const toggleDismissField = (key: string) => {
    const isRestoring = dismissedFields.has(key);
    if (isRestoring) {
      const target = fields.find((f) => f.key === key);
      if (target?.matchedKey && matchedKeys.has(target.matchedKey)) {
        update(key, { matchedKey: null, matchKind: "new" });
      }
    }
    toggleInSet(setDismissedFields, key);
  };
  const toggleDismissInstruction = (id: string) => toggleInSet(setDismissedInstructions, id);

  return (
    <div className="space-y-5 pb-24">
      <PageHeader
        title={`Review & confirm · v${draft.versionNumber} draft`}
        description={`${draft.fileName} · ${plural(keptCvFields.length, "CV field")} active · nothing changes until you confirm`}
        actions={
          <Badge tone="warning" dot>
            Draft · not saved yet
          </Badge>
        }
      />

      <Alert className="border-primary-soft-border bg-primary-soft">
        <Info className="text-primary" strokeWidth={1.8} />
        <AlertDescription className="space-y-1.5 text-foreground">
          <p>
            {hasActiveVersion ? (
              <>
                Check that each field matches the right field from v{draft.activeVersionNumber}, choose what a report
                does when a CV doesn&apos;t include it, and dismiss any static boilerplate the parser picked up.
              </>
            ) : (
              <>
                Review the detected fields, choose what a report does when a CV doesn&apos;t include each one, and
                dismiss any static boilerplate the parser picked up.
              </>
            )}
            {draft.dateFormat && (
              <>
                {" "}
                Cover date format: <span className="font-medium">{draft.dateFormat}</span>.
              </>
            )}
          </p>
        </AlertDescription>
      </Alert>

      {/* Group 1: Detected CV fields */}
      <section aria-labelledby="cv-fields-heading" className="overflow-hidden rounded-lg border bg-card">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b px-4 py-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <h2 id="cv-fields-heading" className="text-sm font-semibold">
              Detected CV fields
            </h2>
            {hasActiveVersion && (
              <div className="flex gap-1.5">
                <Badge tone="success">{count("same_label")} same label</Badge>
                <Badge tone="warning">{count("suggested")} to check</Badge>
                <Badge tone="info">{count("new")} new</Badge>
              </div>
            )}
          </div>
          {hasActiveVersion && droppedLabels.length > 0 && (
            <p className="text-xs text-muted-foreground">Not in the new template: {droppedLabels.join(", ")}</p>
          )}
        </div>
        <Table>
          <TableHeader>
            <TableRow className="bg-background hover:bg-background">
              <TableHead className="pl-4">Field in new template</TableHead>
              {hasActiveVersion && <TableHead>Same as field in v{draft.activeVersionNumber}</TableHead>}
              {hasActiveVersion && <TableHead>How it was matched</TableHead>}
              <TableHead>If a CV doesn&apos;t include it</TableHead>
              <TableHead className="pr-4 text-right">
                <span className="sr-only">Dismiss</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {cvFields.map((field) => {
              const dismissed = dismissedFields.has(field.key);
              const claimedByOthers = new Set(
                keptCvFields
                  .filter((f) => f.key !== field.key && f.matchedKey)
                  .map((f) => f.matchedKey!),
              );
              return (
                <FieldRow
                  key={field.key}
                  field={field}
                  hasActiveVersion={hasActiveVersion}
                  activeFields={draft.activeFields}
                  claimedByOthers={claimedByOthers}
                  activeVersion={draft.activeVersionNumber}
                  checked={checked.has(field.key)}
                  dismissed={dismissed}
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
                  onToggleDismiss={() => toggleDismissField(field.key)}
                />
              );
            })}
          </TableBody>
        </Table>
      </section>

      {/* Group 2: Manual hand-filled slots */}
      {manualSlots.length > 0 && (
        <section aria-labelledby="manual-slots-heading" className="overflow-hidden rounded-lg border bg-card">
          <div className="border-b px-4 py-3">
            <h2 id="manual-slots-heading" className="text-sm font-semibold">
              Manual slots
            </h2>
            <p className="text-xs text-muted-foreground">
              Skipped during CV extraction and kept verbatim in Word for consultants to complete by hand.
            </p>
          </div>
          <ul className="divide-y">
            {manualSlots.map((slot) => {
              const dismissed = dismissedFields.has(slot.key);
              return (
                <li
                  key={slot.key}
                  className={cn(
                    "flex items-center justify-between gap-4 px-4 py-3",
                    dismissed && "bg-muted/40 opacity-70",
                  )}
                >
                  <div className="min-w-0">
                    <p className={cn("text-sm font-medium", dismissed && "line-through text-muted-foreground")}>
                      {slot.label}
                      {formatPlacesCount(slot.targetCount) && (
                        <span className="ml-1.5 text-xs font-normal text-muted-foreground">
                          · {formatPlacesCount(slot.targetCount)}
                        </span>
                      )}
                    </p>
                    {slot.placeholder && (
                      <p className="mt-0.5 truncate text-xs text-muted-foreground">{slot.placeholder}</p>
                    )}
                  </div>
                  <div className="flex shrink-0 items-center gap-3">
                    {dismissed ? (
                      <Badge tone="neutral">Untouched boilerplate</Badge>
                    ) : (
                      <span className="flex items-center gap-2">
                        <Badge tone="neutral">Always kept</Badge>
                        <span className="text-xs text-muted-foreground">Fabrikam rule</span>
                      </span>
                    )}
                    <DismissButton
                      dismissed={dismissed}
                      dismissLabel={`Dismiss ${slot.label}`}
                      undoLabel={`Undo dismiss ${slot.label}`}
                      onClick={() => toggleDismissField(slot.key)}
                    />
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      {/* Group 3: Generator instructions */}
      {draft.instructions.length > 0 && (
        <section aria-labelledby="generator-instructions-heading" className="overflow-hidden rounded-lg border bg-card">
          <div className="border-b px-4 py-3">
            <h2 id="generator-instructions-heading" className="text-sm font-semibold">
              Generator instructions
            </h2>
            <p className="text-xs text-muted-foreground">
              Applied only to reports generated with this template version and stripped from the final Word file.
            </p>
          </div>
          <ul className="divide-y">
            {draft.instructions.map((inst) => {
              const dismissed = dismissedInstructions.has(inst.id);
              return (
                <li
                  key={inst.id}
                  className={cn(
                    "flex items-center justify-between gap-4 px-4 py-3",
                    dismissed && "bg-muted/40 opacity-70",
                  )}
                >
                  <p className={cn("text-sm", dismissed && "line-through text-muted-foreground")}>{inst.text}</p>
                  <div className="flex shrink-0 items-center gap-3">
                    {dismissed && <Badge tone="neutral">Untouched boilerplate</Badge>}
                    <DismissButton
                      dismissed={dismissed}
                      dismissLabel={`Dismiss instruction ${inst.text}`}
                      undoLabel={`Undo dismiss instruction ${inst.text}`}
                      onClick={() => toggleDismissInstruction(inst.id)}
                    />
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      <div className="fixed right-0 bottom-0 left-60 z-10 flex items-center justify-between border-t bg-card px-8 py-3 shadow-[0_-4px_12px_rgb(0_0_0/0.04)]">
        <p className="flex items-center gap-2 text-[13px] text-muted-foreground">
          {saveError ? (
            <span role="alert" className="flex items-center gap-2 text-danger">
              <TriangleAlert className="size-4" strokeWidth={1.8} aria-hidden />
              {saveError}
            </span>
          ) : zeroFieldsRemaining ? (
            <span role="alert" className="flex items-center gap-2 text-danger">
              <TriangleAlert className="size-4" strokeWidth={1.8} aria-hidden />
              Keep at least one CV field to confirm (use Undo on a dismissed field).
            </span>
          ) : hasActiveVersion && toCheck > 0 ? (
            <>
              <TriangleAlert className="size-4 text-warning" strokeWidth={1.8} aria-hidden />
              {plural(toCheck, "suggested match", "suggested matches")} still{" "}
              {toCheck === 1 ? "needs" : "need"} a look
            </>
          ) : (
            <>
              <Check className="size-4 text-success" strokeWidth={1.8} aria-hidden />
              {hasActiveVersion ? "Every match has been checked" : "Ready to confirm"}
            </>
          )}
        </p>
        <div className="flex gap-2">
          <Button variant="outline" onClick={onCancel} disabled={saving}>
            {hasActiveVersion ? `Cancel · keep v${draft.activeVersionNumber}` : "Cancel · discard draft"}
          </Button>
          <Button
            disabled={saving || zeroFieldsRemaining}
            onClick={async () => {
              setSaving(true);
              setSaveError(null);
              try {
                await onConfirm({
                  ...draft,
                  fields: keptFields,
                  instructions: keptInstructions,
                  droppedLabels,
                });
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

function DismissButton({
  dismissed,
  dismissLabel,
  undoLabel,
  onClick,
}: {
  dismissed: boolean;
  dismissLabel: string;
  undoLabel: string;
  onClick: () => void;
}) {
  if (dismissed) {
    return (
      <Button variant="outline" size="sm" aria-label={undoLabel} onClick={onClick}>
        <RotateCcw className="size-3.5" strokeWidth={1.8} />
        Undo
      </Button>
    );
  }
  return (
    <Button variant="ghost" size="sm" aria-label={dismissLabel} onClick={onClick} className="text-muted-foreground">
      <X className="size-3.5" strokeWidth={1.8} />
      Dismiss
    </Button>
  );
}

function FieldRow({
  field,
  hasActiveVersion,
  activeFields,
  claimedByOthers,
  activeVersion,
  checked,
  dismissed,
  onMatch,
  onRule,
  onToggleDismiss,
}: {
  field: DraftField;
  hasActiveVersion: boolean;
  activeFields: TemplateDraft["activeFields"];
  claimedByOthers: Set<string>;
  activeVersion: number;
  checked: boolean;
  dismissed: boolean;
  onMatch: (matchedKey: string | null) => void;
  onRule: (rule: MissingRule) => void;
  onToggleDismiss: () => void;
}) {
  const needsLook = !dismissed && field.matchKind === "suggested" && !checked;
  const isSection = field.kind === "section_list" || field.kind === "section_nested";
  const placesLabel = formatPlacesCount(field.targetCount);
  const subtitle = placesLabel ? `${field.kindLabel} · ${placesLabel}` : field.kindLabel;
  return (
    <TableRow className={cn("hover:bg-transparent", dismissed && "bg-muted/40 opacity-70")}>
      <TableCell className="py-3 pl-4">
        <p className={cn("text-sm font-medium", dismissed && "line-through text-muted-foreground")}>{field.label}</p>
        <p className="text-xs text-muted-foreground">{subtitle}</p>
      </TableCell>
      {hasActiveVersion && (
        <TableCell>
          {dismissed ? (
            <span className="text-xs text-muted-foreground">—</span>
          ) : (
            <Select
              value={field.matchedKey ?? NO_MATCH}
              onValueChange={(value) => onMatch(value === NO_MATCH ? null : value)}
            >
              <SelectTrigger
                aria-label={`Field in v${activeVersion} matching ${field.label}`}
                className={cn("w-56 bg-card", needsLook && "border-warning-border bg-warning-bg")}
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {activeFields.map((option) => (
                  <SelectItem
                    key={option.key}
                    value={option.key}
                    disabled={claimedByOthers.has(option.key)}
                  >
                    {option.label}
                  </SelectItem>
                ))}
                <SelectItem value={NO_MATCH}>None · new field</SelectItem>
              </SelectContent>
            </Select>
          )}
        </TableCell>
      )}
      {hasActiveVersion && (
        <TableCell>
          {dismissed ? <Badge tone="neutral">Untouched boilerplate</Badge> : <MatchBadge field={field} checked={checked} />}
        </TableCell>
      )}
      <TableCell>
        {dismissed ? (
          <span className="text-xs text-muted-foreground">Left verbatim in Word</span>
        ) : field.lock ? (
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
      <TableCell className="pr-4 text-right">
        <DismissButton
          dismissed={dismissed}
          dismissLabel={`Dismiss ${field.label}`}
          undoLabel={`Undo dismiss ${field.label}`}
          onClick={onToggleDismiss}
        />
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
