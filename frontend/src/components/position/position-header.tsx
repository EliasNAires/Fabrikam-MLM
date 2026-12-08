"use client";

import { Download, MoreHorizontal, RefreshCw, Trash2, Upload } from "lucide-react";
import { useFilePicker } from "@/components/file-picker";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { plural } from "@/lib/format";
import type { PositionDetail, Role } from "@/lib/types";

interface PositionHeaderProps {
  position: PositionDetail;
  role: Role;
  /** Some reports were made with a different template version than active: offer Regenerate all. */
  canRegenerateAll: boolean;
  regenerating: boolean;
  /** Hidden while the empty-state dropzone is already on screen. */
  showUpload: boolean;
  onUpload: (files: File[]) => void;
  onDownloadZip: () => void;
  onRegenerateAll: () => void;
  onDelete: () => void;
}

function Sep() {
  return (
    <span aria-hidden className="mx-1.5 text-subtle-foreground">
      ·
    </span>
  );
}

export function PositionHeader({
  position,
  role,
  canRegenerateAll,
  regenerating,
  showUpload,
  onUpload,
  onDownloadZip,
  onRegenerateAll,
  onDelete,
}: PositionHeaderProps) {
  const picker = useFilePicker({ accept: ".pdf", multiple: true, onFiles: onUpload });
  const hasReports = position.readyCount > 0;
  const templateHint =
    position.activeTemplateVersion > 0
      ? `Active template v${position.activeTemplateVersion}`
      : "No active template yet";

  const downloadZipButton = (
    <Button variant="outline" disabled={!hasReports} onClick={onDownloadZip}>
      <Download strokeWidth={1.8} />
      Download all (.zip)
    </Button>
  );

  return (
    <header className="flex flex-col gap-3 @min-[960px]:flex-row @min-[960px]:items-end @min-[960px]:justify-between">
      <div className="min-w-0 flex-1">
        <h1 className="line-clamp-2 break-words text-2xl font-semibold tracking-tight" title={position.jobTitle}>
          {position.jobTitle}
        </h1>
        <p className="mt-0.5 flex flex-wrap items-baseline text-sm text-muted-foreground">
          <span className="max-w-[24rem] truncate" title={position.hiringCompany}>
            {position.hiringCompany}
          </span>
          <span className="whitespace-nowrap">
            <Sep />
            {plural(position.candidateCount, "candidate")}
          </span>
          <span className="whitespace-nowrap">
            <Sep />
            {templateHint}
          </span>
        </p>
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-2">
        {(canRegenerateAll || regenerating) && (
          <Button variant="outline" disabled={regenerating} onClick={onRegenerateAll}>
            <RefreshCw strokeWidth={1.8} />
            Regenerate all
          </Button>
        )}
        {hasReports ? (
          downloadZipButton
        ) : (
          <Tooltip>
            <TooltipTrigger asChild>
              <span tabIndex={0} className="inline-flex">
                {downloadZipButton}
              </span>
            </TooltipTrigger>
            <TooltipContent>No reports ready yet</TooltipContent>
          </Tooltip>
        )}
        {/* The empty state's dropzone is the one main action until a CV or batch is shown. */}
        {showUpload && (
          <Button onClick={picker.open}>
            <Upload strokeWidth={1.8} />
            Upload CVs
          </Button>
        )}
        {picker.input}
        <PositionMenu role={role} onDelete={onDelete} />
      </div>
    </header>
  );
}

/** Delete position is Manager-only; consultants get no menu at all. */
export function PositionMenu({ role, onDelete }: { role: Role; onDelete: () => void }) {
  if (role !== "manager") return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" size="icon" aria-label="More position actions">
          <MoreHorizontal strokeWidth={1.8} />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-52">
        <DropdownMenuItem variant="destructive" onSelect={onDelete}>
          <Trash2 strokeWidth={1.8} />
          Delete position…
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
