"use client";

import { Download, MoreHorizontal, RefreshCw, Trash2, Upload } from "lucide-react";
import { useFilePicker } from "@/components/file-picker";
import { PageHeader } from "@/components/kit";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { positionZipUrl } from "@/lib/data";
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
  onRegenerateAll: () => void;
  onDelete: () => void;
}

export function PositionHeader({
  position,
  role,
  canRegenerateAll,
  regenerating,
  showUpload,
  onUpload,
  onRegenerateAll,
  onDelete,
}: PositionHeaderProps) {
  const picker = useFilePicker({ accept: ".pdf", multiple: true, onFiles: onUpload });
  const hasReports = position.readyCount > 0;
  const templateHint =
    position.activeTemplateVersion > 0
      ? `New reports use template v${position.activeTemplateVersion}`
      : "No active template yet";
  return (
    <PageHeader
      title={position.jobTitle}
      description={`${position.hiringCompany} · ${plural(position.candidateCount, "candidate")} · ${templateHint}`}
      actions={
        <>
          {(canRegenerateAll || regenerating) && (
            <Button variant="outline" disabled={regenerating} onClick={onRegenerateAll}>
              <RefreshCw strokeWidth={1.8} />
              Regenerate all
            </Button>
          )}
          {hasReports ? (
            <Button variant="outline" asChild>
              <a href={positionZipUrl(position.id)} download>
                <Download strokeWidth={1.8} />
                Download all (.zip)
              </a>
            </Button>
          ) : (
            <Button variant="outline" disabled>
              <Download strokeWidth={1.8} />
              Download all (.zip)
            </Button>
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
        </>
      }
    />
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
