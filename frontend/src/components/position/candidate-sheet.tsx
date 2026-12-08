"use client";

import { Download, RefreshCw, TriangleAlert, Upload } from "lucide-react";
import { useState } from "react";
import { useFilePicker } from "@/components/file-picker";
import { FileIcon } from "@/components/file-icon";
import { StatusBadge } from "@/components/kit";
import { validateCvFile } from "@/components/position/upload-staging";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { formatDate } from "@/lib/format";
import { isReportBusy, reportStatusView } from "@/lib/status";
import type { CandidateRow, PositionDetail } from "@/lib/types";

interface CandidateSheetProps {
  position: PositionDetail;
  candidate: CandidateRow | null;
  error?: string | null;
  onClose: () => void;
  onDownload: (candidate: CandidateRow) => void;
  onUploadNewerCv: (candidate: CandidateRow, file: File) => void;
  onRegenerate: (candidate: CandidateRow) => void;
}

/** Screen 06. Download is the one main action; comments are written in Word, not here. */
export function CandidateSheet({
  position,
  candidate,
  error,
  onClose,
  onDownload,
  onUploadNewerCv,
  onRegenerate,
}: CandidateSheetProps) {
  const [pendingState, setPendingState] = useState<{ candidateId: string; file: File } | null>(null);
  const pendingFile =
    candidate !== null && pendingState?.candidateId === candidate.id ? pendingState.file : null;
  const pendingError = pendingFile ? validateCvFile(pendingFile) : null;

  const picker = useFilePicker({
    accept: ".pdf",
    onFiles: ([file]) => {
      if (candidate && file) setPendingState({ candidateId: candidate.id, file });
    },
  });
  const busy = candidate !== null && isReportBusy(candidate.status);

  const handleClose = () => {
    setPendingState(null);
    onClose();
  };

  return (
    <Sheet open={candidate !== null} onOpenChange={(open) => !open && handleClose()}>
      <SheetContent side="right" className="sm:max-w-[560px]">
        {candidate && (
          <>
            <SheetHeader className="gap-1 border-b px-7 pt-7 pb-5">
              <p className="text-xs text-muted-foreground">
                {position.jobTitle} · {position.hiringCompany}
              </p>
              <SheetTitle className="mt-2 text-xl font-semibold">{candidate.fullName}</SheetTitle>
              <SheetDescription className="text-sm">{candidate.headline ?? "Current role not in the CV"}</SheetDescription>
              <div className="mt-2 flex flex-wrap items-center gap-1.5" aria-live="polite">
                <StatusBadge view={reportStatusView(candidate.status)} />
                {candidate.duplicateOf.length > 0 && <Badge tone="warning">Possible duplicate</Badge>}
              </div>
            </SheetHeader>

            <div className="flex-1 space-y-6 overflow-y-auto px-7 py-5">
              {error && (
                <Alert className="border-danger-border bg-danger-bg text-danger">
                  <TriangleAlert strokeWidth={1.8} />
                  <AlertDescription className="text-danger">{error}</AlertDescription>
                </Alert>
              )}
              <div className="flex items-center gap-3 rounded-lg border p-3.5">
                <FileIcon type="docx" />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium">{candidate.reportFileName}</p>
                  <p className="text-xs text-muted-foreground">
                    Template v{candidate.templateVersion} · generated {formatDate(candidate.generatedAt)}
                  </p>
                </div>
                <Button onClick={() => onDownload(candidate)}>
                  <Download strokeWidth={1.8} />
                  Download .docx
                </Button>
              </div>
              {candidate.status === "failed" && (
                <p className="text-xs text-muted-foreground">
                  The previous .docx stays downloadable until a regeneration succeeds.
                </p>
              )}

              <section>
                <h3 className="text-sm font-semibold">On the cover</h3>
                <dl className="mt-2 grid grid-cols-[150px_1fr] gap-y-2.5 text-[13px]">
                  <dt className="text-muted-foreground">Date</dt>
                  <dd>{formatDate(candidate.generatedAt)}</dd>
                  <dt className="text-muted-foreground">Prepared by</dt>
                  <dd>{candidate.preparedByEmail}</dd>
                  <dt className="text-muted-foreground">Job title</dt>
                  <dd>{position.jobTitle}</dd>
                  <dt className="text-muted-foreground">Hiring company</dt>
                  <dd>{position.hiringCompany}</dd>
                </dl>
              </section>

              {candidate.duplicateOf.length > 0 && (
                <section>
                  <h3 className="text-sm font-semibold">Possible duplicate in this position</h3>
                  <ul className="mt-2 list-disc space-y-1 pl-5 text-[13px] text-muted-foreground">
                    {candidate.duplicateOf.map((match, idx) => (
                      <li key={`${idx}-${match}`}>{match}</li>
                    ))}
                  </ul>
                </section>
              )}

              {candidate.blankFields.length > 0 && (
                <section>
                  <h3 className="text-sm font-semibold">Left blank · not in the CV</h3>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {candidate.blankFields.map((label) => (
                      <Badge key={label} tone="warning">
                        {label}
                      </Badge>
                    ))}
                  </div>
                  <p className="mt-2 text-xs text-muted-foreground">
                    These labels stay in the report with an empty value, so you can fill them in Word.
                  </p>
                </section>
              )}

              <section>
                <h3 className="text-sm font-semibold">Comments</h3>
                <p className="mt-2 text-[13px] text-muted-foreground">
                  Write your comments in Word. The report keeps the template&apos;s comments placeholder for you to
                  replace.
                </p>
              </section>
            </div>

            <footer className="flex flex-col gap-2.5 border-t px-7 py-4">
              {pendingFile && (
                <div className="flex items-center gap-2">
                  {pendingError ? (
                    <>
                      <p className="min-w-0 flex-1 text-xs text-danger">{pendingError}</p>
                      <Button variant="ghost" size="sm" onClick={() => setPendingState(null)}>
                        Cancel
                      </Button>
                    </>
                  ) : (
                    <>
                      <p className="min-w-0 flex-1 truncate text-xs text-foreground" title={pendingFile.name}>
                        Replace the CV with <strong className="font-semibold">{pendingFile.name}</strong>?
                      </p>
                      <Button variant="ghost" size="sm" onClick={() => setPendingState(null)}>
                        Cancel
                      </Button>
                      <Button
                        size="sm"
                        disabled={busy}
                        onClick={() => {
                          const file = pendingFile;
                          setPendingState(null);
                          onUploadNewerCv(candidate, file);
                        }}
                      >
                        Replace and regenerate
                      </Button>
                    </>
                  )}
                </div>
              )}
              <div className="flex gap-2">
                <Button variant="outline" disabled={busy} onClick={picker.open}>
                  <Upload strokeWidth={1.8} />
                  Upload newer CV
                </Button>
                <Button variant="outline" disabled={busy} onClick={() => onRegenerate(candidate)}>
                  <RefreshCw strokeWidth={1.8} />
                  {candidate.status === "failed" ? "Retry" : "Regenerate"}
                </Button>
              </div>
              {picker.input}
            </footer>
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}
