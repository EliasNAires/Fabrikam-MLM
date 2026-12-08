"use client";

import { Download, FileText, MoreHorizontal, RefreshCw, Trash2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { StatusBadge, TruncatedText, TruncatedTooltip } from "@/components/kit";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { plural } from "@/lib/format";
import { differsFromActiveTemplate, isReportBusy, reportStatusView } from "@/lib/status";
import type { CandidateRow, Role } from "@/lib/types";
import { cn } from "@/lib/utils";

interface CandidatesTableProps {
  candidates: CandidateRow[];
  activeTemplateVersion: number;
  newCandidateIds: string[];
  role: Role;
  selectedIds: string[];
  regenerating: boolean;
  bulkError?: string | null;
  onToggleRow: (candidateId: string) => void;
  onToggleAll: () => void;
  onClearSelection: () => void;
  onRegenerateSelected: () => void;
  onDownloadSelected: () => void;
  onOpen: (candidate: CandidateRow) => void;
  onDownload: (candidate: CandidateRow) => void;
  onRegenerate: (candidate: CandidateRow) => void;
  onDelete: (candidate: CandidateRow) => void;
}

export function CandidatesTable({
  candidates,
  newCandidateIds,
  selectedIds,
  regenerating,
  bulkError,
  onToggleRow,
  onToggleAll,
  onClearSelection,
  onRegenerateSelected,
  onDownloadSelected,
  ...actions
}: CandidatesTableProps) {
  const wrapperRef = useRef<HTMLDivElement>(null);
  const [overflowing, setOverflowing] = useState(false);

  const selectedSet = new Set(selectedIds);
  const selectedCount = selectedIds.length;
  const headerChecked: boolean | "indeterminate" =
    selectedCount === 0
      ? false
      : selectedCount === candidates.length
        ? true
        : "indeterminate";

  useEffect(() => {
    const container = wrapperRef.current?.querySelector<HTMLElement>('[data-slot="table-container"]');
    if (!container) return;
    const check = () => setOverflowing(container.scrollWidth > container.clientWidth + 1);
    check();
    const observer = new ResizeObserver(check);
    observer.observe(container);
    return () => observer.disconnect();
  }, [candidates.length]);

  const regenerateSelectedButton = (
    <Button
      variant="outline"
      size="sm"
      disabled={regenerating}
      onClick={onRegenerateSelected}
    >
      <RefreshCw strokeWidth={1.8} />
      Regenerate selected
    </Button>
  );

  return (
    <div
      ref={wrapperRef}
      data-overflow={overflowing ? "true" : undefined}
      className="overflow-hidden rounded-lg border bg-card"
      onKeyDown={(e) => {
        if (e.key === "Escape" && selectedCount > 0) {
          e.preventDefault();
          onClearSelection();
        }
      }}
    >
      {selectedCount > 0 && (
        <div
          role="toolbar"
          aria-label="Bulk actions"
          className="sticky top-0 z-10 flex min-h-12 flex-wrap items-center gap-2 border-b border-primary-soft-border bg-primary-soft px-4 py-1.5"
        >
          <Checkbox
            checked={headerChecked}
            onCheckedChange={onToggleAll}
            aria-label="Select all candidates"
          />
          <span className="ml-1 text-sm font-medium tabular-nums text-foreground" aria-live="polite">
            {selectedCount} selected
          </span>
          <div className="ml-2 flex items-center gap-2">
            {regenerating ? (
              <Tooltip>
                <TooltipTrigger asChild>
                  <span tabIndex={0} className="inline-flex">
                    {regenerateSelectedButton}
                  </span>
                </TooltipTrigger>
                <TooltipContent>Wait for the current regeneration to finish.</TooltipContent>
              </Tooltip>
            ) : (
              regenerateSelectedButton
            )}
            <Button variant="outline" size="sm" onClick={onDownloadSelected}>
              <Download strokeWidth={1.8} />
              {selectedCount === 1 ? "Download .docx" : "Download selected (.zip)"}
            </Button>
          </div>
          {bulkError && (
            <span className="text-xs text-danger" role="alert">
              {bulkError}
            </span>
          )}
          <Button variant="ghost" size="sm" className="ml-auto" onClick={onClearSelection}>
            <X strokeWidth={1.8} />
            Clear
          </Button>
        </div>
      )}
      <Table className="w-full min-w-[720px] table-fixed">
        <colgroup>
          <col className="w-10" />
          <col />
          <col className="w-[128px]" />
          <col className="hidden w-[80px] @min-[960px]:table-column" />
          <col className="w-[96px] @min-[1100px]:w-[180px]" />
          <col className="w-[136px] @min-[960px]:w-[192px] @min-[1100px]:w-[236px]" />
          <col className="w-[172px] @min-[960px]:w-[256px]" />
        </colgroup>
        {selectedCount === 0 && (
          <TableHeader>
            <TableRow className="bg-background hover:bg-background">
              <TableHead className="w-10 pl-4 pr-0">
                <Checkbox
                  checked={headerChecked}
                  onCheckedChange={onToggleAll}
                  aria-label="Select all candidates"
                />
              </TableHead>
              <TableHead className="pl-2 pr-3">Candidate</TableHead>
              <TableHead className="px-3">Status</TableHead>
              <TableHead className="hidden px-3 @min-[960px]:table-cell">Template</TableHead>
              <TableHead className="px-3">Notes</TableHead>
              <TableHead className="px-3">Prepared by</TableHead>
              <TableHead
                className={cn(
                  "sticky right-0 z-[1] bg-background pl-2 pr-3",
                  overflowing && "border-l",
                )}
              >
                <span className="sr-only">Actions</span>
              </TableHead>
            </TableRow>
          </TableHeader>
        )}
        <TableBody>
          {candidates.map((candidate) => {
            const isNew = newCandidateIds.includes(candidate.id);
            const isSelected = selectedSet.has(candidate.id);
            return (
              <TableRow
                key={candidate.id}
                className={cn(
                  "group cursor-pointer",
                  isSelected ? "bg-primary-soft hover:bg-primary-soft" : "hover:bg-muted/50",
                )}
                onClick={() => actions.onOpen(candidate)}
              >
                <TableCell
                  className="w-10 py-3 pl-4 pr-0 align-middle"
                  onClick={(e) => e.stopPropagation()}
                >
                  <Checkbox
                    checked={isSelected}
                    onCheckedChange={() => onToggleRow(candidate.id)}
                    aria-label={`Select ${candidate.fullName}`}
                  />
                </TableCell>
                <TableCell className="py-3 pl-2 pr-3">
                  <div className="min-w-0">
                    <div className="flex min-w-0 items-center gap-1.5">
                      <TruncatedTooltip text={candidate.fullName}>
                        <button
                          type="button"
                          className="min-w-0 truncate text-left text-sm font-medium hover:underline focus-visible:underline focus-visible:outline-none"
                          title={candidate.fullName}
                          onClick={(e) => {
                            e.stopPropagation();
                            actions.onOpen(candidate);
                          }}
                        >
                          {candidate.fullName}
                        </button>
                      </TruncatedTooltip>
                      {isNew && (
                        <Badge tone="info" className="shrink-0">
                          New
                        </Badge>
                      )}
                    </div>
                    {candidate.headline && (
                      <TruncatedText text={candidate.headline} className="text-[13px] text-muted-foreground" />
                    )}
                  </div>
                </TableCell>
                <TableCell className="px-3" aria-live="polite">
                  <StatusBadge view={reportStatusView(candidate.status)} />
                </TableCell>
                <TableCell
                  className={cn(
                    "hidden px-3 @min-[960px]:table-cell",
                    differsFromActiveTemplate(candidate.templateVersion, actions.activeTemplateVersion) &&
                      "text-muted-foreground",
                  )}
                >
                  v{candidate.templateVersion}
                </TableCell>
                <TableCell className="px-3">
                  <CandidateNotes candidate={candidate} />
                </TableCell>
                <TableCell className="px-3 text-[13px] text-muted-foreground">
                  <TruncatedText text={candidate.preparedByEmail} />
                </TableCell>
                <TableCell
                  className={cn(
                    "sticky right-0 z-[1] pl-2 pr-3",
                    isSelected ? "bg-primary-soft" : "bg-card group-hover:bg-background",
                    overflowing && "border-l",
                  )}
                  onClick={(e) => e.stopPropagation()}
                >
                  <CandidateActions candidate={candidate} {...actions} />
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}

function CandidateNotes({ candidate }: { candidate: CandidateRow }) {
  const hasDup = candidate.duplicateOf.length > 0;
  const blank = candidate.blankFields.length;

  if (!hasDup && blank === 0) {
    return <span className="text-muted-foreground">—</span>;
  }

  const blankSummary = `${plural(blank, "field")} left blank · not in the CV`;
  const ariaParts: string[] = [];
  if (hasDup) ariaParts.push(`Possible duplicate of ${candidate.duplicateOf.join(", ")}.`);
  if (blank > 0) ariaParts.push(`${plural(blank, "field")} left blank, not in the CV.`);
  const ariaLabel = ariaParts.join(" ");

  const duplicateTooltipBody = (includeBlank: boolean) => (
    <TooltipContent className="max-w-xs">
      <p className="font-medium">Possible duplicate of:</p>
      <ul className="mt-1 list-disc pl-4">
        {candidate.duplicateOf.map((match, idx) => (
          <li key={`${idx}-${match}`}>{match}</li>
        ))}
      </ul>
      {includeBlank && blank > 0 && <p className="mt-1.5 text-xs opacity-90">{blankSummary}</p>}
    </TooltipContent>
  );

  return (
    <div className="flex flex-nowrap items-center gap-1 overflow-hidden" aria-label={ariaLabel}>
      {/* Wide (>= 1100px): full label + optional +1 chip */}
      <div className="hidden flex-nowrap items-center gap-1 @min-[1100px]:flex">
        {hasDup && (
          <Tooltip>
            <TooltipTrigger asChild>
              <Badge tone="warning" tabIndex={0}>
                Possible duplicate
              </Badge>
            </TooltipTrigger>
            {duplicateTooltipBody(false)}
          </Tooltip>
        )}
        {hasDup && blank > 0 && (
          <Tooltip>
            <TooltipTrigger asChild>
              <Badge tone="outline" tabIndex={0} className="h-5 px-1.5 tabular-nums">
                +1
              </Badge>
            </TooltipTrigger>
            <TooltipContent>{blankSummary}</TooltipContent>
          </Tooltip>
        )}
        {!hasDup && blank > 0 && (
          <Tooltip>
            <TooltipTrigger asChild>
              <Badge tone="outline" tabIndex={0}>
                {plural(blank, "blank field")}
              </Badge>
            </TooltipTrigger>
            <TooltipContent>{blankSummary}</TooltipContent>
          </Tooltip>
        )}
      </div>

      {/* Medium / Narrow (< 1100px): single short badge with full tooltip */}
      <div className="flex flex-nowrap items-center gap-1 @min-[1100px]:hidden">
        {hasDup ? (
          <Tooltip>
            <TooltipTrigger asChild>
              <Badge tone="warning" tabIndex={0}>
                Duplicate
              </Badge>
            </TooltipTrigger>
            {duplicateTooltipBody(true)}
          </Tooltip>
        ) : (
          <Tooltip>
            <TooltipTrigger asChild>
              <Badge tone="outline" tabIndex={0}>
                {blank} blank
              </Badge>
            </TooltipTrigger>
            <TooltipContent>{blankSummary}</TooltipContent>
          </Tooltip>
        )}
      </div>
    </div>
  );
}

export function CandidateActions({
  candidate,
  activeTemplateVersion,
  role,
  onOpen,
  onDownload,
  onRegenerate,
  onDelete,
}: Pick<
  CandidatesTableProps,
  "activeTemplateVersion" | "role" | "onOpen" | "onDownload" | "onRegenerate" | "onDelete"
> & { candidate: CandidateRow }) {
  const busy = isReportBusy(candidate.status);
  const differsFromActive = differsFromActiveTemplate(candidate.templateVersion, activeTemplateVersion);
  const isFailed = candidate.status === "failed";
  const showRegen = (differsFromActive || isFailed) && !busy;
  const regenLabel = isFailed ? "Retry" : "Regenerate";
  const regenTooltip = isFailed
    ? "Retry generating report"
    : `Regenerate with v${activeTemplateVersion} (this report used v${candidate.templateVersion})`;

  return (
    <div className="flex items-center justify-end gap-1.5">
      {showRegen && (
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="outline"
              size="sm"
              aria-label={
                isFailed
                  ? `Retry report for ${candidate.fullName}`
                  : `Regenerate report for ${candidate.fullName}`
              }
              className="h-[30px] w-[30px] p-0 @min-[960px]:w-auto @min-[960px]:px-2.5"
              onClick={() => onRegenerate(candidate)}
            >
              <RefreshCw strokeWidth={1.8} />
              <span className="hidden @min-[960px]:inline">{regenLabel}</span>
            </Button>
          </TooltipTrigger>
          <TooltipContent>{regenTooltip}</TooltipContent>
        </Tooltip>
      )}
      <Button
        variant="outline"
        size="sm"
        className="h-[30px] px-2.5"
        aria-label={`Download ${candidate.fullName}'s report (.docx)`}
        onClick={() => onDownload(candidate)}
      >
        <Download strokeWidth={1.8} />
        .docx
      </Button>
      <DropdownMenu>
        <Tooltip>
          <TooltipTrigger asChild>
            <DropdownMenuTrigger asChild>
              <Button
                variant="ghost"
                size="icon-sm"
                className="size-[30px]"
                aria-label={`More actions for ${candidate.fullName}`}
              >
                <MoreHorizontal strokeWidth={1.8} />
              </Button>
            </DropdownMenuTrigger>
          </TooltipTrigger>
          <TooltipContent>More actions</TooltipContent>
        </Tooltip>
        <DropdownMenuContent align="end" className="w-52">
          <DropdownMenuItem onSelect={() => onOpen(candidate)}>
            <FileText className="text-subtle-foreground" strokeWidth={1.8} />
            View details
          </DropdownMenuItem>
          <DropdownMenuItem disabled={busy} onSelect={() => onRegenerate(candidate)}>
            <RefreshCw className="text-subtle-foreground" strokeWidth={1.8} />
            Regenerate
          </DropdownMenuItem>
          {role === "manager" && (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem variant="destructive" onSelect={() => onDelete(candidate)}>
                <Trash2 strokeWidth={1.8} />
                Delete candidate…
              </DropdownMenuItem>
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}
