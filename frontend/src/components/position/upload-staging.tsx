"use client";

import { Plus, X } from "lucide-react";
import { FileIcon } from "@/components/file-icon";
import { useFilePicker } from "@/components/file-picker";
import { Button } from "@/components/ui/button";
import { formatFileSize, plural } from "@/lib/format";
import { cn } from "@/lib/utils";

// Must stay aligned with backend/app/services/pdf_ingestion.py (MAX_PDF_BYTES, MAX_BATCH_FILES).
export const MAX_PDF_BYTES = 10 * 1024 * 1024;
export const MAX_BATCH_FILES = 25;

export interface StagedFile {
  id: string;
  file: File;
  error: string | null;
}

/** Client-side CV validation matching the backend's PDF & 10 MB limits. */
export function validateCvFile(file: File): string | null {
  if (!file.name.toLowerCase().endsWith(".pdf")) {
    return "Not a PDF · won't be uploaded";
  }
  if (file.size > MAX_PDF_BYTES) {
    return "Over 10 MB · won't be uploaded";
  }
  return null;
}

/** Appends incoming files while silently skipping exact (name, size) duplicates already listed. */
export function appendStagedFiles(current: StagedFile[], incoming: File[]): StagedFile[] {
  if (incoming.length === 0) return current;
  const seen = new Set(current.map((item) => `${item.file.name}\0${item.file.size}`));
  const next = [...current];
  for (const file of incoming) {
    const key = `${file.name}\0${file.size}`;
    if (seen.has(key)) continue;
    seen.add(key);
    next.push({ id: crypto.randomUUID(), file, error: validateCvFile(file) });
  }
  return next;
}

function fileTileProps(fileName: string): { type: "pdf" | "docx"; muted: boolean } {
  const lower = fileName.toLowerCase();
  if (lower.endsWith(".docx") || lower.endsWith(".doc")) {
    return { type: "docx", muted: false };
  }
  if (lower.endsWith(".pdf")) {
    return { type: "pdf", muted: false };
  }
  return { type: "pdf", muted: true };
}

interface UploadStagingProps {
  items: StagedFile[];
  activeTemplateVersion: number;
  onAddMore: (files: File[]) => void;
  onRemove: (id: string) => void;
  onCancel: () => void;
  onGenerate: () => void;
}

export function UploadStaging({
  items,
  activeTemplateVersion,
  onAddMore,
  onRemove,
  onCancel,
  onGenerate,
}: UploadStagingProps) {
  const picker = useFilePicker({ accept: ".pdf", multiple: true, onFiles: onAddMore });
  const validCount = items.filter((item) => item.error === null).length;
  const overLimit = validCount > MAX_BATCH_FILES;
  const canGenerate = validCount > 0 && !overLimit;
  const ctaLabel = validCount === 0 ? "Generate reports" : `Generate ${plural(validCount, "report")}`;

  return (
    <section aria-label="Upload staging" className="overflow-hidden rounded-lg border bg-card">
      <header className="flex items-start justify-between gap-4 border-b px-4 py-3.5">
        <div className="min-w-0">
          <p className="text-sm font-semibold">Upload CVs · {plural(items.length, "file")}</p>
          <p className="text-[13px] text-muted-foreground">
            {activeTemplateVersion > 0
              ? `Reports use template v${activeTemplateVersion}.`
              : "No active template yet."}
          </p>
        </div>
        <Button variant="ghost" size="sm" onClick={picker.open}>
          <Plus strokeWidth={1.8} />
          Add more
        </Button>
        {picker.input}
      </header>

      <ul className="max-h-[384px] overflow-y-auto">
        {items.map((item) => {
          const tile = fileTileProps(item.file.name);
          const invalid = item.error !== null;
          return (
            <li
              key={item.id}
              className="flex h-12 items-center gap-3 border-b px-4 last:border-b-0"
            >
              <span className={cn("shrink-0", tile.muted && "opacity-50")}>
                <FileIcon type={tile.type} />
              </span>
              <div className="flex min-w-0 flex-1 items-center gap-2">
                <span
                  className={cn(
                    "truncate text-sm font-medium",
                    invalid && "text-muted-foreground",
                  )}
                  title={item.file.name}
                >
                  {item.file.name}
                </span>
                {invalid && (
                  <span className="shrink-0 text-xs text-danger">{item.error}</span>
                )}
              </div>
              <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
                {formatFileSize(item.file.size)}
              </span>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={`Remove ${item.file.name}`}
                onClick={() => onRemove(item.id)}
              >
                <X strokeWidth={1.8} />
              </Button>
            </li>
          );
        })}
      </ul>

      <footer className="flex items-center justify-end gap-2 border-t px-4 py-3.5">
        {validCount === 0 && (
          <p className="mr-auto text-xs text-muted-foreground">No PDFs to upload.</p>
        )}
        {overLimit && (
          <p className="mr-auto text-xs text-danger">
            Up to {MAX_BATCH_FILES} files per upload. Remove {validCount - MAX_BATCH_FILES} to continue.
          </p>
        )}
        <Button variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button disabled={!canGenerate} onClick={onGenerate}>
          {ctaLabel}
        </Button>
      </footer>
    </section>
  );
}
