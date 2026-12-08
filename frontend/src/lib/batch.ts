// State of the CV batch uploaded in this browser tab. Flagged and failed files are never
// saved by the backend, so this reducer is the only place they exist until the user decides.
import type { JobState } from "./types";

export interface BatchItem {
  /** Client-side id, also sent to the backend so live events can be matched back. */
  id: string;
  file: File;
  job: JobState;
  candidateName?: string;
  /** Set by Process anyway: the resend skips the CV / language check. */
  skipCheck: boolean;
}

export interface BatchState {
  items: BatchItem[];
  /** Candidates created from this tab's uploads ("New" badge). Survives across batches. */
  newCandidateIds: string[];
  /** Number of flagged/failed files discarded in the current batch. */
  discardedCount: number;
}

export type BatchAction =
  | { type: "files_added"; files: { id: string; file: File }[] }
  | { type: "job_event"; id: string; job: JobState; candidateName?: string }
  | { type: "fail_pending"; ids: string[]; message: string }
  | { type: "resend"; id: string; skipCheck: boolean }
  | { type: "discard"; id: string }
  | { type: "discard_all" };

export const emptyBatch: BatchState = { items: [], newCandidateIds: [], discardedCount: 0 };

const needsDecision = (item: BatchItem) => item.job.kind === "flagged" || item.job.kind === "failed";
export const isBatchItemInProgress = (item: BatchItem) => item.job.kind !== "ready" && !needsDecision(item);

export function batchReducer(state: BatchState, action: BatchAction): BatchState {
  switch (action.type) {
    case "files_added": {
      const added = action.files.map(({ id, file }) => ({ id, file, job: { kind: "queued" } as const, skipCheck: false }));
      const active = hasUnsavedWork(state);
      const items = active ? [...state.items, ...added] : added;
      return { ...state, items, discardedCount: active ? state.discardedCount : 0 };
    }
    case "job_event": {
      if (!state.items.some((i) => i.id === action.id)) return state;
      const items = state.items.map((item) =>
        item.id === action.id
          ? { ...item, job: action.job, candidateName: action.candidateName ?? item.candidateName }
          : item,
      );
      const newCandidateIds =
        action.job.kind === "ready" ? [...state.newCandidateIds, action.job.candidateId] : state.newCandidateIds;
      return { ...state, items, newCandidateIds };
    }
    case "fail_pending": {
      if (action.ids.length === 0) return state;
      const targetIds = new Set(action.ids);
      let changed = false;
      const items = state.items.map((item) => {
        if (targetIds.has(item.id) && isBatchItemInProgress(item)) {
          changed = true;
          return { ...item, job: { kind: "failed" as const, message: action.message } };
        }
        return item;
      });
      return changed ? { ...state, items } : state;
    }
    case "resend":
      return {
        ...state,
        items: state.items.map((item) =>
          item.id === action.id ? { ...item, job: { kind: "queued" }, skipCheck: action.skipCheck } : item,
        ),
      };
    case "discard": {
      const existed = state.items.some((item) => item.id === action.id);
      return {
        ...state,
        items: state.items.filter((item) => item.id !== action.id),
        discardedCount: state.discardedCount + (existed ? 1 : 0),
      };
    }
    case "discard_all": {
      const removed = state.items.filter(needsDecision).length;
      return {
        ...state,
        items: state.items.filter((item) => !needsDecision(item)),
        discardedCount: state.discardedCount + removed,
      };
    }
  }
}

export function batchSummary(state: BatchState) {
  const count = (kind: JobState["kind"]) => state.items.filter((i) => i.job.kind === kind).length;
  const inProgress = state.items.filter(isBatchItemInProgress).length;
  const notCv = state.items.filter((i) => i.job.kind === "flagged" && i.job.reason === "not_cv").length;
  const nonEnglish = state.items.filter((i) => i.job.kind === "flagged" && i.job.reason === "not_english").length;
  return {
    total: state.items.length,
    ready: count("ready"),
    flagged: count("flagged"),
    notCv,
    nonEnglish,
    failed: count("failed"),
    inProgress,
    finished: inProgress === 0,
  };
}

/** Shared breakdown labels for undecided files (used by BatchPanel tally and LeaveGuardDialog). */
export function formatUndecidedParts(summary: ReturnType<typeof batchSummary>): string[] {
  return [
    summary.notCv > 0 && `${summary.notCv} not a CV`,
    summary.nonEnglish > 0 && `${summary.nonEnglish} not in English`,
    summary.failed > 0 && `${summary.failed} failed`,
  ].filter((part): part is string => Boolean(part));
}

/** Drives the leave guard and whether the batch panel stays open. */
export function hasUnsavedWork(state: BatchState): boolean {
  return state.items.some((item) => isBatchItemInProgress(item) || needsDecision(item));
}

/**
 * Rows of the batch panel: ready files move straight to the table, so the panel only
 * keeps files still in progress, flagged, or failed (decisions first).
 */
export function rowsToShow(state: BatchState): BatchItem[] {
  if (!hasUnsavedWork(state)) return [];
  const decisions = state.items.filter(needsDecision);
  if (batchSummary(state).finished) return decisions;
  return [...decisions, ...state.items.filter(isBatchItemInProgress)];
}
