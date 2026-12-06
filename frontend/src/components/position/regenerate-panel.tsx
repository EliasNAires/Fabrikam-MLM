import { FileIcon } from "@/components/file-icon";
import { StatusBadge } from "@/components/kit";
import { ProcessingSteps } from "@/components/processing-steps";
import { plural } from "@/lib/format";
import { isReportBusy, reportStatusView } from "@/lib/status";
import type { CandidateRow } from "@/lib/types";

/** Screen 10b: the same stage line as an upload, for Regenerate / Regenerate all. */
export function RegeneratePanel({ candidates, templateVersion }: { candidates: CandidateRow[]; templateVersion: number }) {
  if (candidates.length === 0) return null;
  const done = candidates.filter((c) => !isReportBusy(c.status)).length;
  const waiting = candidates.filter((c) => c.status === "queued").length;
  const inProgress = candidates.length - done - waiting;

  return (
    <section aria-label="Regenerating reports" className="overflow-hidden rounded-lg border bg-card">
      <header className="flex items-center gap-4 border-b px-4 py-3.5">
        <span aria-hidden className="mx-1.5 size-4 rounded-full border-[1.5px] border-primary border-t-transparent motion-safe:animate-spin" />
        <div aria-live="polite">
          <p className="text-sm font-semibold">
            Regenerating {plural(candidates.length, "report")} with template v{templateVersion}
          </p>
          <p className="text-xs text-muted-foreground">
            {done} done · {inProgress} in progress · {waiting} waiting
          </p>
        </div>
      </header>
      <ul>
        {candidates.map((candidate) => {
          const view = reportStatusView(candidate.status);
          return (
            <li
              key={candidate.id}
              className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.35fr)_190px_220px] items-center gap-4 border-b px-4 py-3 last:border-b-0"
            >
              <div className="flex items-center gap-3">
                <FileIcon type="docx" />
                <p className="text-sm font-medium">{candidate.fullName}</p>
              </div>
              <div>
                {view.stage ? (
                  <ProcessingSteps stage={view.stage} />
                ) : (
                  <p className="text-[13px] text-muted-foreground">{view.reason}</p>
                )}
              </div>
              <StatusBadge view={view} />
            </li>
          );
        })}
      </ul>
    </section>
  );
}
