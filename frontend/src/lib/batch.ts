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
}

export type BatchAction =
  | { type: "files_added"; files: { id: string; file: File }[] }
  | { type: "job_event"; id: string; job: JobState; candidateName?: string }
  | { type: "fail_pending"; ids: string[]; message: string }
  | { type: "resend"; id: string; skipCheck: boolean }
  | { type: "discard"; id: string };

export const emptyBatch: BatchState = { items: [], newCandidateIds: [] };

const needsDecision = (item: BatchItem) => item.job.kind === "flagged" || item.job.kind === "failed";
export const isBatchItemInProgress = (item: BatchItem) => item.job.kind !== "ready" && !needsDecision(item);

export function batchReducer(state: BatchState, action: BatchAction): BatchState {
  switch (action.type) {
    case "files_added": {
      const added = action.files.map(({ id, file }) => ({ id, file, job: { kind: "queued" } as const, skipCheck: false }));
      const items = hasUnsavedWork(state) ? [...state.items, ...added] : added;
      return { ...state, items };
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
      return { items, newCandidateIds };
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
    case "discard":
      return { ...state, items: state.items.filter((item) => item.id !== action.id) };
  }
}

export function batchSummary(state: BatchState) {
  const count = (kind: JobState["kind"]) => state.items.filter((i) => i.job.kind === kind).length;
  const inProgress = state.items.filter(isBatchItemInProgress).length;
  return {
    total: state.items.length,
    ready: count("ready"),
    flagged: count("flagged"),
    failed: count("failed"),
    inProgress,
    finished: inProgress === 0,
  };
}

/** Drives the beforeunload leave guard and whether the batch panel stays open. */
export function hasUnsavedWork(state: BatchState): boolean {
  return state.items.some((item) => isBatchItemInProgress(item) || needsDecision(item));
}

/**
 * Rows of the batch panel: every file while the batch runs (decisions first),
 * only the files waiting for a decision once it has finished, nothing once all are decided.
 */
export function rowsToShow(state: BatchState): BatchItem[] {
  if (!hasUnsavedWork(state)) return [];
  const decisions = state.items.filter(needsDecision);
  if (batchSummary(state).finished) return decisions;
  return [...decisions, ...state.items.filter((i) => !needsDecision(i))];
}
