"use client";

import { Check, Info, RefreshCw } from "lucide-react";
import { FileIcon } from "@/components/file-icon";
import { StatusBadge } from "@/components/kit";
import { ProcessingSteps } from "@/components/processing-steps";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { batchSummary, rowsToShow, type BatchItem, type BatchState } from "@/lib/batch";
import { formatFileSize, plural } from "@/lib/format";
import { jobStatusView } from "@/lib/status";

interface BatchPanelProps {
  batch: BatchState;
  onOpenCandidate: (candidateId: string) => void;
  onResend: (item: BatchItem, skipCheck: boolean) => void;
  onDiscard: (item: BatchItem) => void;
  onDiscardAll?: () => void;
}

/**
 * Screens 04 (processing) and 05 (batch summary). It has no Close button: it collapses on
 * its own once every flagged or failed file has been decided.
 */
export function BatchPanel({ batch, onOpenCandidate, onResend, onDiscard, onDiscardAll }: BatchPanelProps) {
  const rows = rowsToShow(batch);
  if (rows.length === 0) return null;
  const summary = batchSummary(batch);
  const toDecide = summary.flagged + summary.failed;
  const finishedTally = [
    summary.ready > 0 && `${summary.ready} ready`,
    summary.notCv > 0 && `${summary.notCv} not a CV`,
    summary.nonEnglish > 0 && `${summary.nonEnglish} not in English`,
    summary.failed > 0 && `${summary.failed} failed`,
  ]
    .filter(Boolean)
    .join(" · ");
  const finishedTitle =
    summary.ready === 0
      ? `None of the ${plural(summary.total, "file")} could be processed`
      : `Batch finished · ${finishedTally}`;

  return (
    <section aria-label="Uploaded CVs" className="overflow-hidden rounded-lg border bg-card">
      <header className="flex items-center gap-4 border-b px-4 py-3.5">
        {summary.finished ? (
          <span className="flex size-7 items-center justify-center rounded-full bg-success-bg text-success">
            <Check className="size-4" strokeWidth={1.8} aria-hidden />
          </span>
        ) : (
          <span aria-hidden className="mx-1.5 size-4 rounded-full border-[1.5px] border-primary border-t-transparent motion-safe:animate-spin" />
        )}
        <div className="min-w-0 flex-1" aria-live="polite">
          {summary.finished ? (
            <>
              <p className="text-sm font-semibold tabular-nums">{finishedTitle}</p>
              <p className="text-[13px] text-muted-foreground">
                {plural(toDecide, "file needs", "files need")} your decision.{" "}
                {toDecide === 1 ? "It isn't" : "They aren't"} saved until you do.
              </p>
            </>
          ) : (
            <>
              <p className="text-sm font-semibold">Processing {plural(summary.total, "CV")}</p>
              <p className="text-xs text-muted-foreground">
                {[
                  `${summary.ready} ready`,
                  summary.flagged > 0 && `${summary.flagged} flagged`,
                  summary.failed > 0 && `${summary.failed} failed`,
                  `${summary.inProgress} in progress`,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
            </>
          )}
        </div>
        {summary.finished ? (
          toDecide >= 2 && onDiscardAll ? (
            <Button variant="ghost" size="sm" onClick={onDiscardAll}>
              Discard all
            </Button>
          ) : null
        ) : (
          // Moves only on real events: share of files that reached a final state.
          <div
            role="progressbar"
            aria-label="Batch progress"
            aria-valuemin={0}
            aria-valuemax={summary.total}
            aria-valuenow={summary.total - summary.inProgress}
            className="h-1.5 w-72 overflow-hidden rounded-full bg-muted"
          >
            <div
              className="h-full rounded-full bg-primary transition-[width] duration-500"
              style={{ width: `${((summary.total - summary.inProgress) / summary.total) * 100}%` }}
            />
          </div>
        )}
      </header>

      <ul>
        {rows.map((item) => (
          <BatchRow key={item.id} item={item} onOpenCandidate={onOpenCandidate} onResend={onResend} onDiscard={onDiscard} />
        ))}
      </ul>

      {!summary.finished && (
        <div className="p-4 pt-1">
          <Alert className="border-primary-soft-border bg-primary-soft">
            <Info className="text-primary" strokeWidth={1.8} />
            <AlertDescription className="text-foreground">
              Flagged and failed files are only shown to you and aren&apos;t saved. If you leave this page before
              deciding, you&apos;ll be asked to confirm.
            </AlertDescription>
          </Alert>
        </div>
      )}
    </section>
  );
}

function BatchRow({ item, onOpenCandidate, onResend, onDiscard }: Omit<BatchPanelProps, "batch"> & { item: BatchItem }) {
  const view = jobStatusView(item.job);
  const candidateId = item.job.kind === "ready" ? item.job.candidateId : null;
  const meta = [formatFileSize(item.file.size), item.candidateName].filter(Boolean).join(" · ");
  return (
    <li className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.35fr)_190px_220px] items-center gap-4 border-b px-4 py-3 last:border-b-0">
      <div className="flex min-w-0 items-center gap-3">
        <FileIcon type="pdf" />
        <div className="min-w-0">
          <p className="truncate text-sm font-medium">{item.file.name}</p>
          <p className="text-xs text-muted-foreground">{meta}</p>
        </div>
      </div>
      <div className="min-w-0">
        {view.stage ? <ProcessingSteps stage={view.stage} /> : <p className="text-[13px] text-muted-foreground">{view.reason}</p>}
      </div>
      <div aria-live="polite">
        <StatusBadge view={view} />
      </div>
      <div className="flex justify-end gap-1.5">
        {candidateId && (
          <Button variant="outline" size="sm" onClick={() => onOpenCandidate(candidateId)}>
            Open
          </Button>
        )}
        {item.job.kind === "flagged" && (
          <Button variant="outline" size="sm" onClick={() => onResend(item, true)}>
            Process anyway
          </Button>
        )}
        {item.job.kind === "failed" && (
          <Button variant="outline" size="sm" onClick={() => onResend(item, false)}>
            <RefreshCw strokeWidth={1.8} />
            Retry
          </Button>
        )}
        {(item.job.kind === "flagged" || item.job.kind === "failed") && (
          <Button variant="ghost" size="sm" className="text-muted-foreground" onClick={() => onDiscard(item)}>
            Discard
          </Button>
        )}
      </div>
    </li>
  );
}
