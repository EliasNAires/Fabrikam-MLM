"use client";

import { ChevronDown, ChevronRight, Loader2, RotateCcw, TriangleAlert, X } from "lucide-react";
import { useState } from "react";
import { SegmentedControl } from "@/components/kit";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { TableCell, TableRow } from "@/components/ui/table";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { DraftField, DraftInstruction, InstructionType, MissingRule } from "@/lib/types";
import { cn } from "@/lib/utils";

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

export interface ReviewConflict {
  activeVersionNumber: number;
  message: string;
}

export function formatDateExample(pattern: string | null, date = new Date()): string {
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

export function fieldKindBadgeText(field: { kindLabel: string; targetCount?: number }): string {
  return field.targetCount && field.targetCount > 1
    ? `${field.kindLabel} · ${field.targetCount} places`
    : field.kindLabel;
}

export function SectionGroupRow({ colSpan, label }: { colSpan: number; label: string }) {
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

export function FragmentGroup({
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

export function DismissedCollapsible({
  count,
  borderedTop = true,
  children,
}: {
  count: number;
  borderedTop?: boolean;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <Collapsible open={open} onOpenChange={setOpen} className={cn(borderedTop && "border-t")}>
      <CollapsibleTrigger asChild>
        <button
          type="button"
          aria-expanded={open}
          className="flex w-full items-center justify-between px-4 py-2.5 text-left text-[13px] font-medium text-muted-foreground transition-colors hover:bg-muted/50"
        >
          <span className="flex items-center gap-2">
            {open ? (
              <ChevronDown className="size-4" strokeWidth={1.8} />
            ) : (
              <ChevronRight className="size-4" strokeWidth={1.8} />
            )}
            Dismissed ({count})
          </span>
          <span className="text-xs font-normal">{open ? "Hide" : "Show"}</span>
        </button>
      </CollapsibleTrigger>
      <CollapsibleContent className="border-t">{children}</CollapsibleContent>
    </Collapsible>
  );
}

export function FieldRuleCell({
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

export function FieldDismissButton({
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
      <Button variant="ghost" size="sm" aria-label={`Undo dismiss ${label}`} onClick={onClick}>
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

export function InstructionsCard({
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
          No formatting, ordering or content instructions found in this template. Reports follow its
          layout as written.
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
            <DismissedCollapsible
              count={preDismissed.length}
              borderedTop={mainInstructions.length > 0}
            >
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
            </DismissedCollapsible>
          )}
        </>
      )}
    </section>
  );
}

export function CoverDetailsCard({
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
    <section
      aria-labelledby="cover-details-heading"
      className="overflow-hidden rounded-lg border bg-card"
    >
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

export function StickyActionBar({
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
