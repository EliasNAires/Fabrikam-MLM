"use client";

import { Download, MoreHorizontal, RefreshCw, Trash2 } from "lucide-react";
import { StatusBadge } from "@/components/kit";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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
  onOpen: (candidate: CandidateRow) => void;
  onDownload: (candidate: CandidateRow) => void;
  onRegenerate: (candidate: CandidateRow) => void;
  onDelete: (candidate: CandidateRow) => void;
}

export function CandidatesTable({ candidates, newCandidateIds, ...actions }: CandidatesTableProps) {
  return (
    <div className="overflow-hidden rounded-lg border bg-card">
      <Table>
        <TableHeader>
          <TableRow className="bg-background hover:bg-background">
            <TableHead className="pl-4">Candidate</TableHead>
            <TableHead>Status</TableHead>
            <TableHead>Template</TableHead>
            <TableHead>Notes</TableHead>
            <TableHead>Prepared by</TableHead>
            <TableHead>
              <span className="sr-only">Actions</span>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {candidates.map((candidate) => (
            <TableRow
              key={candidate.id}
              className="cursor-pointer hover:bg-muted/50"
              onClick={() => actions.onOpen(candidate)}
            >
              <TableCell className="py-3 pl-4">
                <div className="min-w-0 max-w-[220px] lg:max-w-[260px] xl:max-w-[340px]">
                  <button
                    type="button"
                    className="block max-w-full truncate text-left text-sm font-medium hover:underline focus-visible:underline focus-visible:outline-none"
                    title={candidate.fullName}
                    onClick={(e) => {
                      e.stopPropagation();
                      actions.onOpen(candidate);
                    }}
                  >
                    {candidate.fullName}
                  </button>
                  {candidate.headline && (
                    <p
                      className="truncate text-xs text-muted-foreground"
                      title={candidate.headline}
                    >
                      {candidate.headline}
                    </p>
                  )}
                </div>
              </TableCell>
              <TableCell aria-live="polite">
                <StatusBadge view={reportStatusView(candidate.status)} />
              </TableCell>
              <TableCell
                className={cn(
                  differsFromActiveTemplate(candidate.templateVersion, actions.activeTemplateVersion) &&
                    "text-muted-foreground",
                )}
              >
                v{candidate.templateVersion}
              </TableCell>
              <TableCell className="whitespace-normal">
                <CandidateNotes candidate={candidate} isNew={newCandidateIds.includes(candidate.id)} />
              </TableCell>
              <TableCell className="text-[13px] text-muted-foreground">
                <span className="block max-w-[180px] truncate" title={candidate.preparedByEmail}>
                  {candidate.preparedByEmail}
                </span>
              </TableCell>
              <TableCell className="pr-3" onClick={(e) => e.stopPropagation()}>
                <CandidateActions candidate={candidate} {...actions} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function CandidateNotes({ candidate, isNew }: { candidate: CandidateRow; isNew: boolean }) {
  const blank = candidate.blankFields.length;
  if (!isNew && candidate.duplicateOf.length === 0 && blank === 0) {
    return <span className="text-muted-foreground">—</span>;
  }
  return (
    <div className="flex flex-wrap gap-1.5">
      {isNew && <Badge tone="info">New</Badge>}
      {candidate.duplicateOf.length > 0 && (
        <Tooltip>
          <TooltipTrigger asChild>
            <Badge tone="warning" tabIndex={0}>
              Possible duplicate
            </Badge>
          </TooltipTrigger>
          <TooltipContent className="max-w-xs">
            <p className="font-medium">Possible duplicate of:</p>
            <ul className="mt-1 list-disc pl-4">
              {candidate.duplicateOf.map((match, idx) => (
                <li key={`${idx}-${match}`}>{match}</li>
              ))}
            </ul>
          </TooltipContent>
        </Tooltip>
      )}
      {blank > 0 && <Badge tone="outline">{plural(blank, "blank field")}</Badge>}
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
}: Omit<CandidatesTableProps, "candidates" | "newCandidateIds"> & { candidate: CandidateRow }) {
  const busy = isReportBusy(candidate.status);
  const differsFromActive = differsFromActiveTemplate(candidate.templateVersion, activeTemplateVersion);
  return (
    <div className="flex items-center justify-end gap-1.5">
      {(differsFromActive || candidate.status === "failed") && !busy && (
        <Button variant="outline" size="sm" onClick={() => onRegenerate(candidate)}>
          <RefreshCw strokeWidth={1.8} />
          {candidate.status === "failed" ? "Retry" : "Regenerate"}
        </Button>
      )}
      <Button
        variant="outline"
        size="sm"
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
              <Button variant="ghost" size="icon-sm" aria-label={`More actions for ${candidate.fullName}`}>
                <MoreHorizontal strokeWidth={1.8} />
              </Button>
            </DropdownMenuTrigger>
          </TooltipTrigger>
          <TooltipContent>More actions</TooltipContent>
        </Tooltip>
        <DropdownMenuContent align="end" className="w-52">
          <DropdownMenuItem onSelect={() => onOpen(candidate)}>View details</DropdownMenuItem>
          <DropdownMenuItem disabled={busy} onSelect={() => onRegenerate(candidate)}>
            <RefreshCw strokeWidth={1.8} />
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
