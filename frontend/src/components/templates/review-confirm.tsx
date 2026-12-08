"use client";

import {
  Check,
  ChevronDown,
  ChevronRight,
  Info,
  Loader2,
  RotateCcw,
  TriangleAlert,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { PageHeader, SegmentedControl } from "@/components/kit";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { plural } from "@/lib/format";
import type {
  DraftField,
  DraftInstruction,
  InstructionType,
  MissingRule,
  TemplateDraft,
  TemplateEditField,
  TemplateEditSchema,
  TemplateRevisionPayload,
} from "@/lib/types";
import { cn } from "@/lib/utils";

const NO_MATCH = "none";
const TEMPLATE_DEFAULT_DATE = "__template__";

const DATE_PRESETS = ["D MMMM YYYY", "DD/MM/YYYY", "MMMM D, YYYY"] as const;

const INSTRUCTION_TYPE_LABELS: Record<InstructionType, string> = {
  formatting: "Formatting",
  ordering: "Ordering",
  content_guidance: "Content guidance",
};

const MONTHS_LONG = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

function formatDateExample(pattern: string | null, date = new Date()): string {
  const effective = pattern || "D MMMM YYYY";
  const day = date.getDate();
  const monthIdx = date.getMonth();
  const monthName = MONTHS_LONG[monthIdx]!;
  const year = date.getFullYear();
  const dd = String(day).padStart(2, "0");
  const mm = String(monthIdx + 1).padStart(2, "0");

  switch (effective) {
    case "D MMMM YYYY":
      return `${day} ${monthName} ${year}`;
    case "DD/MM/YYYY":
      return `${dd}/${mm}/${year}`;
    case "MMMM D, YYYY":
      return `${monthName} ${day}, ${year}`;
    case "MMMM YYYY":
      return `${monthName} ${year}`;
    case "YYYY-MM-DD":
      return `${year}-${mm}-${dd}`;
    default:
      return effective
        .replace(/YYYY/g, String(year))
        .replace(/MMMM/g, monthName)
        .replace(/MM/g, mm)
        .replace(/DD/g, dd)
        .replace(/\bD\b/g, String(day));
  }
}

function formatPlacesCount(targetCount?: number): string | null {
  return targetCount && targetCount > 1 ? `${targetCount} places` : null;
}

function fieldKindBadgeText(field: { kind: DraftField["kind"]; kindLabel: string; targetCount?: number }): string | null {
  const places = formatPlacesCount(field.targetCount);
  if (field.kind === "list" || field.kind === "section_list" || field.kind === "section_nested") {
    return places ? `${field.kindLabel} · ${places}` : field.kindLabel;
  }
  return places ? `${field.kindLabel} · ${places}` : field.kindLabel;
}

export interface ReviewConflict {
  activeVersionNumber: number;
  message: string;
}

type NewUploadReviewProps = {
  mode?: "new";
  draft: TemplateDraft;
  onConfirm: (draft: TemplateDraft) => void | Promise<void>;
  onCancel: () => void | Promise<void>;
  onRebase?: () => void | Promise<void>;
  conflict?: ReviewConflict | null;
};

type EditRulesReviewProps = {
  mode: "edit";
  editSchema: TemplateEditSchema;
  onSaveRevision: (payload: TemplateRevisionPayload) => void | Promise<void>;
  onCancel: () => void | Promise<void>;
  onDirtyChange?: (changeCount: number) => void;
  onReloadActive?: () => void | Promise<void>;
  conflict?: ReviewConflict | null;
};

export type ReviewConfirmProps = NewUploadReviewProps | EditRulesReviewProps;

export function ReviewConfirm(props: ReviewConfirmProps) {
  if (props.mode === "edit") {
    return <EditRulesReview {...props} />;
  }
  return <NewUploadReview {...props} />;
}

// ---------------------------------------------------------------------------------------
// Mode 1: New upload (diff-first)
// ---------------------------------------------------------------------------------------

function NewUploadReview({
  draft,
  onConfirm,
  onCancel,
  onRebase,
  conflict,
}: NewUploadReviewProps) {
  const [fields, setFields] = useState<DraftField[]>(draft.fields);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [editingMatchKeys, setEditingMatchKeys] = useState<Set<string>>(new Set());
  const [dismissedFields, setDismissedFields] = useState<Set<string>>(new Set());
  const [dismissedInstructions, setDismissedInstructions] = useState<Set<string>>(new Set());
  const [selectedDateFormat, setSelectedDateFormat] = useState<string | null>(draft.dateFormat);
  const [saving, setSaving] = useState(false);
  const [rebasing, setRebasing] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const hasActiveVersion = draft.activeVersionNumber > 0 && draft.activeFields.length > 0;

  // Preserve initial bucket membership so toggling Change/Reset on an unchanged row does not jump it mid-edit
  const initialSameLabelKeys = useMemo(
    () =>
      new Set(
        draft.fields
          .filter((f) => hasActiveVersion && f.matchKind === "same_label" && f.lock !== "manual")
          .map((f) => f.key),
      ),
    [draft.fields, hasActiveVersion],
  );
  const activeByKey = useMemo(
    () => new Map(draft.activeFields.map((opt) => [opt.key, opt])),
    [draft.activeFields],
  );

  const keptFields = fields.filter((f) => !dismissedFields.has(f.key));
  const keptCvFields = keptFields.filter((f) => f.lock !== "manual");
  const keptInstructions = draft.instructions.filter((inst) => !dismissedInstructions.has(inst.id));

  const matchedKeys = new Set(keptCvFields.map((f) => f.matchedKey).filter(Boolean) as string[]);
  const droppedActiveFields = draft.activeFields.filter((f) => !matchedKeys.has(f.key));
  const droppedLabels = droppedActiveFields.map((f) => f.label);

  const toCheckFields = hasActiveVersion
    ? fields.filter((f) => f.lock !== "manual" && f.matchKind === "suggested" && !initialSameLabelKeys.has(f.key))
    : [];
  const newFields = hasActiveVersion
    ? fields.filter((f) => (f.lock === "manual" || f.matchKind === "new") && !initialSameLabelKeys.has(f.key))
    : fields;
  const unchangedFields = hasActiveVersion
    ? fields.filter((f) => initialSameLabelKeys.has(f.key))
    : [];

  const zeroDifferences =
    hasActiveVersion &&
    toCheckFields.length === 0 &&
    newFields.length === 0 &&
    droppedActiveFields.length === 0;

  const [unchangedOpen, setUnchangedOpen] = useState(zeroDifferences);

  const toCheckPending = keptCvFields.filter((f) => f.matchKind === "suggested" && !checked.has(f.key)).length;
  const isRuleChangedFromActive = (f: DraftField): boolean => {
    if (f.lock || !f.matchedKey) return false;
    const inherited = activeByKey.get(f.matchedKey);
    return inherited !== undefined && f.rule !== inherited.rule;
  };
  const unchangedChangedRules = unchangedFields.filter(
    (f) => !dismissedFields.has(f.key) && isRuleChangedFromActive(f),
  ).length;
  const totalRuleChanges = keptFields.filter(isRuleChangedFromActive).length;

  const zeroFieldsRemaining = keptCvFields.length === 0;
  const lastCvFieldKey = keptCvFields.length === 1 ? keptCvFields[0]!.key : null;

  const updateField = (key: string, change: Partial<DraftField>) =>
    setFields((current) => current.map((f) => (f.key === key ? { ...f, ...change } : f)));

  const toggleDismissField = (key: string) => {
    const target = fields.find((f) => f.key === key);
    if (!target || target.lock) return;
    const isRestoring = dismissedFields.has(key);
    if (!isRestoring && keptCvFields.length <= 1) return;
    if (isRestoring && target.matchedKey && matchedKeys.has(target.matchedKey)) {
      updateField(key, { matchedKey: null, matchKind: "new" });
    }
    setDismissedFields((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const toggleDismissInstruction = (id: string) =>
    setDismissedInstructions((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const handleMatchChange = (field: DraftField, matchedKey: string | null) => {
    const matchedActive = matchedKey ? activeByKey.get(matchedKey) : undefined;
    updateField(
      field.key,
      matchedActive && !field.lock ? { matchedKey, rule: matchedActive.rule } : { matchedKey },
    );
    setChecked((current) => new Set(current).add(field.key));
  };

  const claimedByOthersFor = (key: string) =>
    new Set(keptCvFields.filter((f) => f.key !== key && f.matchedKey).map((f) => f.matchedKey!));

  const renderFieldRow = (
    field: DraftField,
    opts: { isNew?: boolean; isUnchanged?: boolean },
  ) => {
    const dismissed = dismissedFields.has(field.key);
    const needsLook = !dismissed && field.matchKind === "suggested" && !checked.has(field.key);
    const matchedActive = field.matchedKey ? activeByKey.get(field.matchedKey) : undefined;
    const changedFromActive = !dismissed && isRuleChangedFromActive(field);
    const showMatchSelect =
      hasActiveVersion &&
      field.lock !== "manual" &&
      (!opts.isUnchanged || editingMatchKeys.has(field.key));
    const cannotDismiss = field.lock !== null || (!dismissed && lastCvFieldKey === field.key);

    return (
      <TableRow key={field.key} className={cn("hover:bg-transparent", dismissed && "bg-muted/40 opacity-70")}>
        <TableCell className="py-3 pl-4">
          <div className="flex flex-wrap items-center gap-2">
            <p className={cn("text-sm font-medium", dismissed && "line-through text-muted-foreground")}>
              {field.label}
            </p>
            {opts.isNew && field.lock !== "manual" && !dismissed && <Badge tone="info">New</Badge>}
          </div>
          <p className="text-xs text-muted-foreground">
            {field.lock === "manual" && field.placeholder
              ? field.placeholder
              : fieldKindBadgeText(field)}
          </p>
        </TableCell>

        {hasActiveVersion && (
          <TableCell>
            {dismissed || field.lock === "manual" ? (
              <span className="text-xs text-muted-foreground">—</span>
            ) : showMatchSelect ? (
              <Select
                value={field.matchedKey ?? NO_MATCH}
                onValueChange={(value) => handleMatchChange(field, value === NO_MATCH ? null : value)}
              >
                <SelectTrigger
                  aria-label={`Field in v${draft.activeVersionNumber} matching ${field.label}`}
                  className={cn("w-56 bg-card", needsLook && "border-warning-border bg-warning-bg")}
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {draft.activeFields.map((option) => (
                    <SelectItem
                      key={option.key}
                      value={option.key}
                      disabled={claimedByOthersFor(field.key).has(option.key)}
                    >
                      {option.label}
                    </SelectItem>
                  ))}
                  <SelectItem value={NO_MATCH}>New field</SelectItem>
                </SelectContent>
              </Select>
            ) : (
              <span className="inline-flex items-center gap-1.5 text-[13px] text-muted-foreground">
                <span>
                  {matchedActive && matchedActive.label !== field.label
                    ? `Same as ${matchedActive.label} in v${draft.activeVersionNumber}`
                    : `Same as in v${draft.activeVersionNumber}`}
                </span>
                {field.lock === null && (
                  <>
                    <span aria-hidden>·</span>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-6 px-1.5 text-xs text-primary"
                      onClick={() =>
                        setEditingMatchKeys((prev) => new Set(prev).add(field.key))
                      }
                    >
                      Change
                    </Button>
                  </>
                )}
              </span>
            )}
          </TableCell>
        )}

        <TableCell>
          <FieldRuleCell
            field={field}
            dismissed={dismissed}
            changedLabel={changedFromActive ? `Changed from v${draft.activeVersionNumber}` : null}
            onRule={(rule) => updateField(field.key, { rule })}
            onReset={
              changedFromActive && matchedActive
                ? () => updateField(field.key, { rule: matchedActive.rule })
                : undefined
            }
          />
        </TableCell>

        <TableCell className="pr-4 text-right">
          {field.lock === null && (
            <FieldDismissButton
              label={field.label}
              dismissed={dismissed}
              disabled={cannotDismiss}
              onClick={() => toggleDismissField(field.key)}
            />
          )}
        </TableCell>
      </TableRow>
    );
  };

  return (
    <div className="space-y-5 pb-28">
      <PageHeader
        title={`Review & confirm · v${draft.versionNumber} draft`}
        description={
          hasActiveVersion
            ? `${draft.fileName} · ${plural(keptFields.length, "field")} · compared with v${draft.activeVersionNumber}`
            : `${draft.fileName} · ${plural(keptFields.length, "field")} · first template version`
        }
        actions={
          <Badge tone="warning" dot>
            Draft · not saved yet
          </Badge>
        }
      />

      <Alert className="border-primary-soft-border bg-primary-soft">
        <Info className="text-primary" strokeWidth={1.8} />
        <AlertDescription className="text-foreground">
          {hasActiveVersion
            ? `Matching carries each field's missing-field rule over from v${draft.activeVersionNumber}. Only what changed is listed.`
            : "Review the detected fields and choose what a report does when a CV doesn't include each one."}
        </AlertDescription>
      </Alert>

      {/* Card 1: Fields (diff-first) */}
      <section aria-labelledby="fields-card-heading" className="overflow-hidden rounded-lg border bg-card">
        <div className="flex flex-wrap items-baseline justify-between gap-2 border-b px-4 py-3">
          <div>
            <h2 id="fields-card-heading" className="text-sm font-semibold">
              Fields
            </h2>
            <p className="text-xs text-muted-foreground">
              {hasActiveVersion
                ? `Fields that differ from v${draft.activeVersionNumber}. Unchanged fields keep their rules.`
                : "Detected fields and locked slots in this template."}
            </p>
          </div>
          {hasActiveVersion && (
            <p className="text-xs text-muted-foreground">
              {toCheckFields.length} to check · {newFields.length} new · {droppedActiveFields.length} removed ·{" "}
              {unchangedFields.length} unchanged
            </p>
          )}
        </div>

        {zeroDifferences && (
          <p className="border-b px-4 py-2.5 text-[13px] text-muted-foreground">
            Every field matches v{draft.activeVersionNumber}.
          </p>
        )}

        {(!zeroDifferences || !hasActiveVersion) && (
          <Table>
            <TableHeader>
              <TableRow className="bg-background hover:bg-background">
                <TableHead className="pl-4">Field</TableHead>
                {hasActiveVersion && <TableHead>Matches field in v{draft.activeVersionNumber}</TableHead>}
                <TableHead>If missing in the CV</TableHead>
                <TableHead className="w-20 pr-4 text-right">
                  <span className="sr-only">Dismiss</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {hasActiveVersion && toCheckFields.length > 0 && (
                <>
                  <SectionGroupRow colSpan={4} label="TO CHECK" />
                  {toCheckFields.map((f) => renderFieldRow(f, {}))}
                </>
              )}

              {newFields.length > 0 && (
                <>
                  {hasActiveVersion && <SectionGroupRow colSpan={4} label="NEW" />}
                  {newFields.map((f) => renderFieldRow(f, { isNew: hasActiveVersion }))}
                </>
              )}

              {hasActiveVersion && droppedActiveFields.length > 0 && (
                <>
                  <SectionGroupRow colSpan={4} label="REMOVED" />
                  {droppedActiveFields.map((removed) => (
                    <TableRow key={removed.key} className="hover:bg-transparent">
                      <TableCell className="py-3 pl-4">
                        <p className="text-sm font-medium text-muted-foreground">{removed.label}</p>
                      </TableCell>
                      <TableCell colSpan={3} className="text-[13px] text-muted-foreground">
                        In v{draft.activeVersionNumber}, not in this template. Reports made with v{draft.versionNumber}{" "}
                        won&apos;t include it.
                      </TableCell>
                    </TableRow>
                  ))}
                </>
              )}
            </TableBody>
          </Table>
        )}

        {hasActiveVersion && unchangedFields.length > 0 && (
          <Collapsible open={unchangedOpen} onOpenChange={setUnchangedOpen} className="border-t">
            <CollapsibleTrigger asChild>
              <button
                type="button"
                aria-expanded={unchangedOpen}
                className="flex w-full items-center justify-between px-4 py-2.5 text-left text-[13px] font-medium text-foreground transition-colors hover:bg-muted/50"
              >
                <span className="flex items-center gap-2">
                  {unchangedOpen ? (
                    <ChevronDown className="size-4 text-muted-foreground" strokeWidth={1.8} />
                  ) : (
                    <ChevronRight className="size-4 text-muted-foreground" strokeWidth={1.8} />
                  )}
                  <span>
                    {plural(unchangedFields.length, "unchanged field")}
                    {unchangedChangedRules > 0 && (
                      <>
                        {" · "}
                        <span className="text-muted-foreground">
                          {plural(unchangedChangedRules, "rule")} changed
                        </span>
                      </>
                    )}
                  </span>
                </span>
                <span className="text-xs font-normal text-muted-foreground">
                  {unchangedOpen ? "Hide" : "Show"}
                </span>
              </button>
            </CollapsibleTrigger>
            <CollapsibleContent className="border-t">
              <Table>
                {zeroDifferences && (
                  <TableHeader>
                    <TableRow className="bg-background hover:bg-background">
                      <TableHead className="pl-4">Field</TableHead>
                      <TableHead>Matches field in v{draft.activeVersionNumber}</TableHead>
                      <TableHead>If missing in the CV</TableHead>
                      <TableHead className="w-20 pr-4 text-right">
                        <span className="sr-only">Dismiss</span>
                      </TableHead>
                    </TableRow>
                  </TableHeader>
                )}
                <TableBody>
                  {unchangedFields.map((f) => renderFieldRow(f, { isUnchanged: true }))}
                </TableBody>
              </Table>
            </CollapsibleContent>
          </Collapsible>
        )}
      </section>

      {/* Card 2: Instructions (not printed) — always rendered */}
      <InstructionsCard
        mode="new"
        instructions={draft.instructions}
        dismissedIds={dismissedInstructions}
        onToggleDismiss={toggleDismissInstruction}
      />

      {/* Card 3: Cover details */}
      <CoverDetailsCard
        dateFormatDetected={draft.dateFormat}
        value={selectedDateFormat}
        changedLabel={
          selectedDateFormat !== draft.dateFormat
            ? hasActiveVersion
              ? `Changed from v${draft.activeVersionNumber}`
              : "Changed"
            : null
        }
        onChange={setSelectedDateFormat}
        onReset={() => setSelectedDateFormat(draft.dateFormat)}
      />

      <StickyActionBar
        conflict={conflict}
        conflictActionLabel={conflict ? `Review against v${conflict.activeVersionNumber}` : undefined}
        conflictActionBusy={rebasing}
        onConflictAction={
          onRebase
            ? async () => {
                setRebasing(true);
                try {
                  await onRebase();
                } finally {
                  setRebasing(false);
                }
              }
            : undefined
        }
        statusNode={
          saveError ? (
            <span role="alert" className="flex items-center gap-2 text-danger">
              <TriangleAlert className="size-4" strokeWidth={1.8} aria-hidden />
              {saveError}
            </span>
          ) : zeroFieldsRemaining ? (
            <span role="alert" className="flex items-center gap-2 text-danger">
              <TriangleAlert className="size-4" strokeWidth={1.8} aria-hidden />
              A template needs at least one field from the CV.
            </span>
          ) : hasActiveVersion && toCheckPending > 0 ? (
            <>
              <TriangleAlert className="size-4 text-warning" strokeWidth={1.8} aria-hidden />
              {plural(toCheckPending, "suggested match", "suggested matches")} still{" "}
              {toCheckPending === 1 ? "needs" : "need"} a look
            </>
          ) : hasActiveVersion && totalRuleChanges > 0 ? (
            <>
              <Check className="size-4 text-success" strokeWidth={1.8} aria-hidden />
              {plural(totalRuleChanges, "rule")} changed from v{draft.activeVersionNumber}
            </>
          ) : (
            <>
              <Check className="size-4 text-success" strokeWidth={1.8} aria-hidden />
              {hasActiveVersion ? "Every match has been checked" : "Ready to confirm"}
            </>
          )
        }
        cancelLabel={
          hasActiveVersion ? `Cancel · keep v${draft.activeVersionNumber}` : "Cancel · discard draft"
        }
        primaryLabel={`Confirm & make v${draft.versionNumber} active`}
        saving={saving}
        primaryDisabled={saving || zeroFieldsRemaining || rebasing}
        onCancel={onCancel}
        onPrimary={async () => {
          setSaving(true);
          setSaveError(null);
          try {
            await onConfirm({
              ...draft,
              dateFormat: selectedDateFormat,
              fields: keptFields,
              instructions: keptInstructions,
              droppedLabels,
            });
          } catch (failure) {
            setSaveError(
              failure instanceof Error ? failure.message : "Couldn't save the template. Try again.",
            );
          } finally {
            setSaving(false);
          }
        }}
      />
    </div>
  );
}

// ---------------------------------------------------------------------------------------
// Mode 2: Edit rules on Active version (zero AI calls)
// ---------------------------------------------------------------------------------------

function EditRulesReview({
  editSchema,
  onSaveRevision,
  onCancel,
  onDirtyChange,
  onReloadActive,
  conflict,
}: EditRulesReviewProps) {
  const [fields, setFields] = useState<TemplateEditField[]>(editSchema.fields);
  const [instructions, setInstructions] = useState<DraftInstruction[]>(editSchema.instructions);
  const [selectedDateFormat, setSelectedDateFormat] = useState<string | null>(editSchema.dateFormat);
  const [dismissedFieldsOpen, setDismissedFieldsOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [reloading, setReloading] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const initialFieldsByKey = useMemo(
    () => new Map(editSchema.fields.map((f) => [f.key, f])),
    [editSchema.fields],
  );
  const initialInstsById = useMemo(
    () => new Map(editSchema.instructions.map((inst) => [inst.id, inst])),
    [editSchema.instructions],
  );

  // Fields that were already dismissed in vN stay in the collapsed Dismissed group until restored
  const preDismissedFields = fields.filter(
    (f) => f.dismissed && Boolean(initialFieldsByKey.get(f.key)?.dismissed),
  );
  const mainFields = fields.filter(
    (f) => !(f.dismissed && Boolean(initialFieldsByKey.get(f.key)?.dismissed)),
  );
  const activeFields = fields.filter((f) => !f.dismissed);
  const activeCvFields = activeFields.filter((f) => f.lock !== "manual");
  const zeroFieldsRemaining = activeCvFields.length === 0;
  const lastCvFieldKey = activeCvFields.length === 1 ? activeCvFields[0]!.key : null;

  // Group mainFields by section while preserving template order
  const sectionGroups = useMemo(() => {
    const groups: { name: string | null; items: TemplateEditField[] }[] = [];
    const byName = new Map<string, { name: string | null; items: TemplateEditField[] }>();
    for (const f of mainFields) {
      const secName = f.section ?? null;
      const mapKey = secName ?? "__none__";
      let group = byName.get(mapKey);
      if (!group) {
        group = { name: secName, items: [] };
        byName.set(mapKey, group);
        groups.push(group);
      }
      group.items.push(f);
    }
    return groups;
  }, [mainFields]);

  const isFieldChanged = (f: TemplateEditField) => {
    const init = initialFieldsByKey.get(f.key);
    return Boolean(init && (init.rule !== f.rule || init.dismissed !== f.dismissed));
  };
  const isInstChanged = (inst: DraftInstruction) => {
    const init = initialInstsById.get(inst.id);
    return Boolean(init && Boolean(init.dismissed) !== Boolean(inst.dismissed));
  };
  const dateChanged = (selectedDateFormat ?? null) !== (editSchema.dateFormat ?? null);

  const totalChanges =
    fields.filter(isFieldChanged).length +
    instructions.filter(isInstChanged).length +
    (dateChanged ? 1 : 0);

  useEffect(() => {
    onDirtyChange?.(totalChanges);
  }, [totalChanges, onDirtyChange]);

  const updateField = (key: string, change: Partial<TemplateEditField>) =>
    setFields((current) => current.map((f) => (f.key === key ? { ...f, ...change } : f)));

  const toggleInstructionDismissed = (id: string) =>
    setInstructions((current) =>
      current.map((inst) => (inst.id === id ? { ...inst, dismissed: !inst.dismissed } : inst)),
    );

  const v = editSchema.versionNumber;
  const nextV = editSchema.nextVersionNumber;

  return (
    <div className="space-y-5 pb-28">
      <PageHeader
        title={`Edit rules · v${v}`}
        description={`${editSchema.fileName} · ${plural(activeFields.length, "field")} · saving creates v${nextV}`}
      />

      <Alert className="border-primary-soft-border bg-primary-soft">
        <Info className="text-primary" strokeWidth={1.8} />
        <AlertDescription className="text-foreground">
          Same .docx as v{v}, no AI needed. Saving creates v{nextV} and archives v{v}. Existing reports don&apos;t
          change until they&apos;re regenerated.
        </AlertDescription>
      </Alert>

      {/* Card 1: Fields grouped by section */}
      <section aria-labelledby="fields-card-heading" className="overflow-hidden rounded-lg border bg-card">
        <div className="flex flex-wrap items-baseline justify-between gap-2 border-b px-4 py-3">
          <div>
            <h2 id="fields-card-heading" className="text-sm font-semibold">
              Fields
            </h2>
            <p className="text-xs text-muted-foreground">
              Every field in v{v}, grouped by template section. Keys stay identical because the .docx hasn&apos;t changed.
            </p>
          </div>
          <p className="text-xs text-muted-foreground">{plural(activeFields.length, "active field")}</p>
        </div>

        <Table>
          <TableHeader>
            <TableRow className="bg-background hover:bg-background">
              <TableHead className="pl-4">Field</TableHead>
              <TableHead>If missing in the CV</TableHead>
              <TableHead className="w-24 pr-4 text-right">
                <span className="sr-only">Actions</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {sectionGroups.map((group) => (
              <FragmentGroup key={group.name ?? "__general__"} heading={group.name}>
                {group.items.map((field) => {
                  const init = initialFieldsByKey.get(field.key);
                  const changed = isFieldChanged(field);
                  const cannotDismiss =
                    field.lock !== null || (!field.dismissed && lastCvFieldKey === field.key);
                  return (
                    <TableRow
                      key={field.key}
                      className={cn("hover:bg-transparent", field.dismissed && "bg-muted/40 opacity-70")}
                    >
                      <TableCell className="py-3 pl-4">
                        <p
                          className={cn(
                            "text-sm font-medium",
                            field.dismissed && "line-through text-muted-foreground",
                          )}
                        >
                          {field.label}
                        </p>
                        <p className="text-xs text-muted-foreground">
                          {field.lock === "manual" && field.placeholder
                            ? field.placeholder
                            : fieldKindBadgeText(field)}
                        </p>
                      </TableCell>
                      <TableCell>
                        <FieldRuleCell
                          field={field}
                          dismissed={field.dismissed}
                          changedLabel={changed ? `Changed from v${v}` : null}
                          onRule={(rule) => updateField(field.key, { rule })}
                          onReset={
                            changed && init
                              ? () =>
                                  updateField(field.key, {
                                    rule: init.rule,
                                    dismissed: init.dismissed,
                                  })
                              : undefined
                          }
                        />
                      </TableCell>
                      <TableCell className="pr-4 text-right">
                        {field.lock === null && (
                          <FieldDismissButton
                            label={field.label}
                            dismissed={field.dismissed}
                            disabled={cannotDismiss}
                            onClick={() => updateField(field.key, { dismissed: !field.dismissed })}
                          />
                        )}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </FragmentGroup>
            ))}
          </TableBody>
        </Table>

        {preDismissedFields.length > 0 && (
          <Collapsible
            open={dismissedFieldsOpen}
            onOpenChange={setDismissedFieldsOpen}
            className="border-t"
          >
            <CollapsibleTrigger asChild>
              <button
                type="button"
                aria-expanded={dismissedFieldsOpen}
                className="flex w-full items-center justify-between px-4 py-2.5 text-left text-[13px] font-medium text-muted-foreground transition-colors hover:bg-muted/50"
              >
                <span className="flex items-center gap-2">
                  {dismissedFieldsOpen ? (
                    <ChevronDown className="size-4" strokeWidth={1.8} />
                  ) : (
                    <ChevronRight className="size-4" strokeWidth={1.8} />
                  )}
                  Dismissed ({preDismissedFields.length})
                </span>
                <span className="text-xs font-normal">{dismissedFieldsOpen ? "Hide" : "Show"}</span>
              </button>
            </CollapsibleTrigger>
            <CollapsibleContent className="border-t">
              <ul className="divide-y">
                {preDismissedFields.map((field) => (
                  <li
                    key={field.key}
                    className="flex items-center justify-between gap-4 bg-muted/25 px-4 py-2.5"
                  >
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-muted-foreground line-through">
                        {field.label}
                      </p>
                      <p className="text-xs text-muted-foreground">{fieldKindBadgeText(field)}</p>
                    </div>
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`Restore ${field.label}`}
                      onClick={() => updateField(field.key, { dismissed: false })}
                    >
                      Restore
                    </Button>
                  </li>
                ))}
              </ul>
            </CollapsibleContent>
          </Collapsible>
        )}
      </section>

      {/* Card 2: Instructions (not printed) */}
      <InstructionsCard
        mode="edit"
        versionNumber={v}
        instructions={instructions}
        initialDismissedIds={
          new Set(editSchema.instructions.filter((i) => i.dismissed).map((i) => i.id))
        }
        onToggleDismiss={toggleInstructionDismissed}
      />

      {/* Card 3: Cover details */}
      <CoverDetailsCard
        dateFormatDetected={editSchema.dateFormatDetected}
        value={selectedDateFormat}
        changedLabel={dateChanged ? `Changed from v${v}` : null}
        onChange={setSelectedDateFormat}
        onReset={() => setSelectedDateFormat(editSchema.dateFormat)}
      />

      <StickyActionBar
        conflict={conflict}
        conflictActionLabel={conflict ? `Start again from v${conflict.activeVersionNumber}` : undefined}
        conflictActionBusy={reloading}
        onConflictAction={
          onReloadActive
            ? async () => {
                setReloading(true);
                try {
                  await onReloadActive();
                } finally {
                  setReloading(false);
                }
              }
            : undefined
        }
        statusNode={
          saveError ? (
            <span role="alert" className="flex items-center gap-2 text-danger">
              <TriangleAlert className="size-4" strokeWidth={1.8} aria-hidden />
              {saveError}
            </span>
          ) : zeroFieldsRemaining ? (
            <span role="alert" className="flex items-center gap-2 text-danger">
              <TriangleAlert className="size-4" strokeWidth={1.8} aria-hidden />
              A template needs at least one field from the CV.
            </span>
          ) : totalChanges > 0 ? (
            <>
              <Check className="size-4 text-success" strokeWidth={1.8} aria-hidden />
              {plural(totalChanges, "change")}
            </>
          ) : (
            <span>No changes yet</span>
          )
        }
        cancelLabel="Cancel"
        primaryLabel={`Save as v${nextV}`}
        saving={saving}
        primaryDisabled={saving || totalChanges === 0 || zeroFieldsRemaining || reloading}
        onCancel={onCancel}
        onPrimary={async () => {
          setSaving(true);
          setSaveError(null);
          try {
            await onSaveRevision({
              fields: fields.map((f) => ({ key: f.key, rule: f.rule, dismissed: f.dismissed })),
              instructions: instructions.map((i) => ({ id: i.id, dismissed: Boolean(i.dismissed) })),
              dateFormat: selectedDateFormat,
            });
          } catch (failure) {
            setSaveError(
              failure instanceof Error ? failure.message : "Couldn't save the template. Try again.",
            );
          } finally {
            setSaving(false);
          }
        }}
      />
    </div>
  );
}

// ---------------------------------------------------------------------------------------
// Shared sub-components
// ---------------------------------------------------------------------------------------

function SectionGroupRow({ colSpan, label }: { colSpan: number; label: string }) {
  return (
    <TableRow className="bg-muted/35 hover:bg-muted/35">
      <TableCell
        colSpan={colSpan}
        className="py-1.5 pl-4 text-[11px] font-semibold tracking-wider text-muted-foreground"
      >
        {label}
      </TableCell>
    </TableRow>
  );
}

function FragmentGroup({
  heading,
  children,
}: {
  heading: string | null;
  children: React.ReactNode;
}) {
  return (
    <>
      {heading && (
        <TableRow className="bg-muted/35 hover:bg-muted/35">
          <TableCell colSpan={3} className="py-1.5 pl-4 text-xs font-semibold text-muted-foreground">
            {heading}
          </TableCell>
        </TableRow>
      )}
      {children}
    </>
  );
}

function FieldRuleCell({
  field,
  dismissed,
  changedLabel,
  onRule,
  onReset,
}: {
  field: { label: string; kind: DraftField["kind"]; lock: DraftField["lock"]; rule: MissingRule };
  dismissed: boolean;
  changedLabel: string | null;
  onRule: (rule: MissingRule) => void;
  onReset?: () => void;
}) {
  const isSection = field.kind === "section_list" || field.kind === "section_nested";

  if (dismissed) {
    return (
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted-foreground">Dismissed · left untouched</span>
        {changedLabel && <Badge tone="outline">{changedLabel}</Badge>}
      </div>
    );
  }

  if (field.lock) {
    return <Badge tone="neutral">Always kept</Badge>;
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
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
      {changedLabel && <Badge tone="outline">{changedLabel}</Badge>}
      {onReset && (
        <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={onReset}>
          Reset
        </Button>
      )}
    </div>
  );
}

function FieldDismissButton({
  label,
  dismissed,
  disabled,
  onClick,
}: {
  label: string;
  dismissed: boolean;
  disabled: boolean;
  onClick: () => void;
}) {
  if (dismissed) {
    return (
      <Button
        variant="ghost"
        size="sm"
        aria-label={`Undo dismiss ${label}`}
        onClick={onClick}
      >
        <RotateCcw className="size-3.5" strokeWidth={1.8} />
        Undo
      </Button>
    );
  }

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="inline-flex">
          <Button
            variant="ghost"
            size="icon"
            className="size-8 text-muted-foreground"
            aria-label={`Dismiss ${label}`}
            disabled={disabled}
            onClick={onClick}
          >
            <X className="size-4" strokeWidth={1.8} />
          </Button>
        </span>
      </TooltipTrigger>
      <TooltipContent>
        {disabled ? "A template needs at least one field from the CV." : "Not a field: dismiss"}
      </TooltipContent>
    </Tooltip>
  );
}

function InstructionsCard({
  mode,
  versionNumber,
  instructions,
  dismissedIds,
  initialDismissedIds,
  onToggleDismiss,
}: {
  mode: "new" | "edit";
  versionNumber?: number;
  instructions: DraftInstruction[];
  dismissedIds?: Set<string>;
  initialDismissedIds?: Set<string>;
  onToggleDismiss: (id: string) => void;
}) {
  const [dismissedOpen, setDismissedOpen] = useState(false);

  const isDismissed = (inst: DraftInstruction) =>
    mode === "new" ? Boolean(dismissedIds?.has(inst.id)) : Boolean(inst.dismissed);

  const preDismissed =
    mode === "edit"
      ? instructions.filter((inst) => isDismissed(inst) && Boolean(initialDismissedIds?.has(inst.id)))
      : [];
  const mainInstructions =
    mode === "edit"
      ? instructions.filter(
          (inst) => !(isDismissed(inst) && Boolean(initialDismissedIds?.has(inst.id))),
        )
      : instructions;
  const activeCount = instructions.filter((inst) => !isDismissed(inst)).length;

  return (
    <section
      aria-labelledby="instructions-card-heading"
      className="overflow-hidden rounded-lg border bg-card"
    >
      <div className="border-b px-4 py-3">
        <h2 id="instructions-card-heading" className="text-sm font-semibold">
          Instructions (not printed) · {activeCount}
        </h2>
        <p className="text-xs text-muted-foreground">
          Notes written in the template for whoever fills it. Reports follow them; they never print.
        </p>
      </div>

      {instructions.length === 0 ? (
        <p className="px-4 py-4 text-[13px] text-muted-foreground">
          No formatting, ordering or content instructions found in this template. Reports follow its layout as written.
        </p>
      ) : (
        <>
          {mainInstructions.length > 0 && (
            <ul className="divide-y">
              {mainInstructions.map((inst) => {
                const dismissed = isDismissed(inst);
                const scopeLabel = inst.scope.label || "Whole report";
                const changed =
                  mode === "edit" && Boolean(initialDismissedIds?.has(inst.id)) !== dismissed;
                return (
                  <li
                    key={inst.id}
                    className={cn(
                      "flex flex-wrap items-center gap-3 px-4 py-3",
                      dismissed && "bg-muted/35 text-muted-foreground",
                    )}
                  >
                    <div className="w-[132px] shrink-0">
                      <Badge tone="outline">{INSTRUCTION_TYPE_LABELS[inst.type]}</Badge>
                    </div>
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <span className="w-[180px] shrink-0 truncate text-[13px] font-medium">
                          {scopeLabel}
                        </span>
                      </TooltipTrigger>
                      <TooltipContent>{scopeLabel}</TooltipContent>
                    </Tooltip>
                    <p className={cn("min-w-0 flex-1 text-sm", dismissed && "line-through")}>
                      &ldquo;{inst.text}&rdquo;
                    </p>
                    <div className="flex shrink-0 items-center gap-2">
                      {dismissed && (
                        <span className="text-xs text-muted-foreground">
                          Dismissed · reports ignore it
                        </span>
                      )}
                      {changed && versionNumber && (
                        <Badge tone="outline">Changed from v{versionNumber}</Badge>
                      )}
                      {dismissed ? (
                        <Button
                          variant="ghost"
                          size="sm"
                          aria-label={`Undo dismiss instruction ${inst.text}`}
                          onClick={() => onToggleDismiss(inst.id)}
                        >
                          Undo
                        </Button>
                      ) : (
                        <Button
                          variant="ghost"
                          size="sm"
                          className="text-muted-foreground"
                          aria-label={`Dismiss instruction ${inst.text}`}
                          onClick={() => onToggleDismiss(inst.id)}
                        >
                          Dismiss
                        </Button>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}

          {mode === "edit" && preDismissed.length > 0 && (
            <Collapsible
              open={dismissedOpen}
              onOpenChange={setDismissedOpen}
              className={cn(mainInstructions.length > 0 && "border-t")}
            >
              <CollapsibleTrigger asChild>
                <button
                  type="button"
                  aria-expanded={dismissedOpen}
                  className="flex w-full items-center justify-between px-4 py-2.5 text-left text-[13px] font-medium text-muted-foreground transition-colors hover:bg-muted/50"
                >
                  <span className="flex items-center gap-2">
                    {dismissedOpen ? (
                      <ChevronDown className="size-4" strokeWidth={1.8} />
                    ) : (
                      <ChevronRight className="size-4" strokeWidth={1.8} />
                    )}
                    Dismissed ({preDismissed.length})
                  </span>
                  <span className="text-xs font-normal">{dismissedOpen ? "Hide" : "Show"}</span>
                </button>
              </CollapsibleTrigger>
              <CollapsibleContent className="border-t">
                <ul className="divide-y">
                  {preDismissed.map((inst) => {
                    const scopeLabel = inst.scope.label || "Whole report";
                    return (
                      <li
                        key={inst.id}
                        className="flex flex-wrap items-center gap-3 bg-muted/25 px-4 py-3 text-muted-foreground"
                      >
                        <div className="w-[132px] shrink-0">
                          <Badge tone="outline">{INSTRUCTION_TYPE_LABELS[inst.type]}</Badge>
                        </div>
                        <span className="w-[180px] shrink-0 truncate text-[13px] font-medium">
                          {scopeLabel}
                        </span>
                        <p className="min-w-0 flex-1 text-sm line-through">
                          &ldquo;{inst.text}&rdquo;
                        </p>
                        <Button
                          variant="ghost"
                          size="sm"
                          aria-label={`Restore instruction ${inst.text}`}
                          onClick={() => onToggleDismiss(inst.id)}
                        >
                          Restore
                        </Button>
                      </li>
                    );
                  })}
                </ul>
              </CollapsibleContent>
            </Collapsible>
          )}
        </>
      )}
    </section>
  );
}

function CoverDetailsCard({
  dateFormatDetected,
  value,
  changedLabel,
  onChange,
  onReset,
}: {
  dateFormatDetected: string | null;
  value: string | null;
  changedLabel: string | null;
  onChange: (next: string | null) => void;
  onReset: () => void;
}) {
  const selectValue =
    (value ?? null) === (dateFormatDetected ?? null)
      ? TEMPLATE_DEFAULT_DATE
      : (value ?? TEMPLATE_DEFAULT_DATE);

  const firstOptionLabel = dateFormatDetected
    ? `As in template: ${formatDateExample(dateFormatDetected)}`
    : `Default: ${formatDateExample("D MMMM YYYY")}`;

  const extraCustomValue =
    value &&
    value !== dateFormatDetected &&
    !(DATE_PRESETS as readonly string[]).includes(value)
      ? value
      : null;

  return (
    <section aria-labelledby="cover-details-heading" className="overflow-hidden rounded-lg border bg-card">
      <div className="border-b px-4 py-3">
        <h2 id="cover-details-heading" className="text-sm font-semibold">
          Cover details
        </h2>
      </div>
      <div className="divide-y">
        <div className="flex flex-wrap items-center gap-4 px-4 py-3">
          <span className="w-36 shrink-0 text-[13px] font-medium">Cover date</span>
          <div className="flex flex-wrap items-center gap-2.5">
            <Select
              value={selectValue}
              onValueChange={(next) =>
                onChange(next === TEMPLATE_DEFAULT_DATE ? dateFormatDetected : next)
              }
            >
              <SelectTrigger aria-label="Cover date format" className="w-64 bg-card">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={TEMPLATE_DEFAULT_DATE}>{firstOptionLabel}</SelectItem>
                {DATE_PRESETS.map((preset) => (
                  <SelectItem key={preset} value={preset}>
                    {formatDateExample(preset)} ({preset})
                  </SelectItem>
                ))}
                {extraCustomValue && (
                  <SelectItem value={extraCustomValue}>
                    {formatDateExample(extraCustomValue)} ({extraCustomValue})
                  </SelectItem>
                )}
              </SelectContent>
            </Select>
            <span className="text-xs text-muted-foreground">
              {dateFormatDetected
                ? "Found in the template"
                : "No date example in the template, so reports use the default."}
            </span>
            {changedLabel && <Badge tone="outline">{changedLabel}</Badge>}
            {changedLabel && (
              <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={onReset}>
                Reset
              </Button>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-4 px-4 py-3">
          <span className="w-36 shrink-0 text-[13px] font-medium">Prepared by</span>
          <span className="text-[13px] text-muted-foreground">
            Email of the person who generates the report
          </span>
        </div>
      </div>
    </section>
  );
}

function StickyActionBar({
  conflict,
  conflictActionLabel,
  conflictActionBusy,
  onConflictAction,
  statusNode,
  cancelLabel,
  primaryLabel,
  saving,
  primaryDisabled,
  onCancel,
  onPrimary,
}: {
  conflict?: ReviewConflict | null;
  conflictActionLabel?: string;
  conflictActionBusy?: boolean;
  onConflictAction?: () => void | Promise<void>;
  statusNode: React.ReactNode;
  cancelLabel: string;
  primaryLabel: string;
  saving: boolean;
  primaryDisabled: boolean;
  onCancel: () => void | Promise<void>;
  onPrimary: () => void | Promise<void>;
}) {
  return (
    <div className="fixed right-0 bottom-0 left-52 z-10 xl:left-60">
      {conflict && (
        <div className="border-t border-danger-border bg-danger-bg px-6 py-2.5 xl:px-8">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p role="alert" className="flex items-center gap-2 text-[13px] text-danger">
              <TriangleAlert className="size-4 shrink-0" strokeWidth={1.8} aria-hidden />
              {conflict.message}
            </p>
            {onConflictAction && conflictActionLabel && (
              <Button
                variant="outline"
                size="sm"
                disabled={conflictActionBusy}
                onClick={onConflictAction}
              >
                {conflictActionBusy && <Loader2 className="animate-spin" />}
                {conflictActionLabel}
              </Button>
            )}
          </div>
        </div>
      )}
      <div className="flex items-center justify-between border-t bg-card px-6 py-3 shadow-[0_-4px_12px_rgb(0_0_0/0.04)] xl:px-8">
        <p className="flex items-center gap-2 text-[13px] text-muted-foreground">{statusNode}</p>
        <div className="flex gap-2">
          <Button variant="outline" onClick={onCancel} disabled={saving}>
            {cancelLabel}
          </Button>
          <Button disabled={primaryDisabled} onClick={onPrimary}>
            {saving && <Loader2 className="animate-spin" />}
            {primaryLabel}
          </Button>
        </div>
      </div>
    </div>
  );
}
