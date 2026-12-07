import type { JobState, ReportStatus } from "./types";

export type Tone = "success" | "warning" | "danger" | "info" | "violet" | "neutral" | "outline";

/** Position on the stage line: Checking → Reading CV → Building report. */
export type Stage = "waiting" | "checking" | "reading" | "building" | "done";

export interface StatusView {
  label: string;
  tone: Tone;
  dot: boolean;
  /** null hides the stage line (flagged / failed rows show `reason` instead). */
  stage: Stage | null;
  reason?: string;
}

const IN_PROGRESS: Record<"queued" | "validating" | "extracting" | "generating", StatusView> = {
  queued: { label: "Waiting for AI capacity", tone: "neutral", dot: false, stage: "waiting" },
  validating: { label: "Checking", tone: "info", dot: false, stage: "checking" },
  extracting: { label: "Reading CV", tone: "info", dot: false, stage: "reading" },
  generating: { label: "Building report", tone: "info", dot: false, stage: "building" },
};

const READY: StatusView = { label: "Ready", tone: "success", dot: true, stage: "done" };

/** A file uploaded in this session. */
export function jobStatusView(job: JobState): StatusView {
  switch (job.kind) {
    case "ready":
      return READY;
    case "flagged":
      return job.reason === "not_cv"
        ? { label: "Not a CV", tone: "warning", dot: true, stage: null, reason: "Looks like a cover letter, not a CV" }
        : { label: "Not in English", tone: "warning", dot: true, stage: null, reason: "The CV isn't in English" };
    case "failed":
      return {
        label: "Couldn't read",
        tone: "danger",
        dot: true,
        stage: null,
        reason: job.message ?? "Stopped before the report was built",
      };
    default:
      return IN_PROGRESS[job.kind];
  }
}

/** A saved report is being (re)generated: actions on it wait until it finishes. */
export function isReportBusy(status: ReportStatus): boolean {
  return status !== "ready" && status !== "failed";
}

/** True when an active template exists and the report was built with a different version (upgrade or rollback). */
export function differsFromActiveTemplate(templateVersion: number, activeTemplateVersion: number): boolean {
  return activeTemplateVersion > 0 && templateVersion !== activeTemplateVersion;
}

/** A saved report (only regenerations move it out of Ready). */
export function reportStatusView(status: ReportStatus): StatusView {
  switch (status) {
    case "ready":
      return READY;
    case "failed":
      return {
        label: "Regeneration failed · previous report kept",
        tone: "danger",
        dot: true,
        stage: null,
        reason: "The previous .docx stays downloadable until a regeneration succeeds",
      };
    default:
      return IN_PROGRESS[status];
  }
}
