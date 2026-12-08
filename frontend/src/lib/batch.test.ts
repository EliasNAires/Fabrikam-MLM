import { describe, expect, it } from "vitest";
import {
  batchReducer,
  batchSummary,
  emptyBatch,
  hasUnsavedWork,
  rowsToShow,
  type BatchAction,
  type BatchState,
} from "./batch";

const pdf = (name: string) => new File(["%PDF"], name, { type: "application/pdf" });

function run(actions: BatchAction[], state: BatchState = emptyBatch): BatchState {
  return actions.reduce(batchReducer, state);
}

const threeFiles: BatchAction = {
  type: "files_added",
  files: [
    { id: "a", file: pdf("Lindqvist_Maja_CV.pdf") },
    { id: "b", file: pdf("Cover_letter_Petrov.pdf") },
    { id: "c", file: pdf("Moreau_J_CV_scanned.pdf") },
  ],
};

describe("batch upload session", () => {
  it("starts every new file waiting for AI capacity and guards the tab", () => {
    const state = run([threeFiles]);
    expect(state.items.map((i) => i.job.kind)).toEqual(["queued", "queued", "queued"]);
    expect(batchSummary(state)).toMatchObject({ total: 3, inProgress: 3, finished: false });
    expect(hasUnsavedWork(state)).toBe(true);
  });

  it("advances a file only on real events and remembers the candidate it created", () => {
    const state = run([
      threeFiles,
      { type: "job_event", id: "a", job: { kind: "validating" } },
      { type: "job_event", id: "a", job: { kind: "extracting" } },
      { type: "job_event", id: "a", job: { kind: "ready", candidateId: "cand-1" }, candidateName: "Maja Lindqvist" },
    ]);
    const a = state.items.find((i) => i.id === "a")!;
    expect(a.job).toEqual({ kind: "ready", candidateId: "cand-1" });
    expect(a.candidateName).toBe("Maja Lindqvist");
    expect(state.newCandidateIds).toEqual(["cand-1"]);
  });

  it("ignores events for files that were already discarded", () => {
    const state = run([
      threeFiles,
      { type: "discard", id: "b" },
      { type: "job_event", id: "b", job: { kind: "validating" } },
    ]);
    expect(state.items.map((i) => i.id)).toEqual(["a", "c"]);
  });

  it("lists only the files that need a decision once the batch finishes", () => {
    const state = run([
      threeFiles,
      { type: "job_event", id: "a", job: { kind: "ready", candidateId: "cand-1" } },
      { type: "job_event", id: "b", job: { kind: "flagged", reason: "not_cv" } },
      { type: "job_event", id: "c", job: { kind: "failed" } },
    ]);
    expect(batchSummary(state)).toMatchObject({ total: 3, ready: 1, flagged: 1, failed: 1, inProgress: 0, finished: true });
    expect(rowsToShow(state).map((i) => i.id)).toEqual(["b", "c"]);
    expect(hasUnsavedWork(state)).toBe(true);
  });

  it("shows every file, flagged and failed first, while the batch is still running", () => {
    const state = run([threeFiles, { type: "job_event", id: "c", job: { kind: "flagged", reason: "not_english" } }]);
    expect(rowsToShow(state).map((i) => i.id)).toEqual(["c", "a", "b"]);
  });

  it("sends a file back to the queue on Process anyway (skipping the check) and on Retry", () => {
    const state = run([
      threeFiles,
      { type: "job_event", id: "b", job: { kind: "flagged", reason: "not_cv" } },
      { type: "job_event", id: "c", job: { kind: "failed" } },
      { type: "resend", id: "b", skipCheck: true },
      { type: "resend", id: "c", skipCheck: false },
    ]);
    expect(state.items.find((i) => i.id === "b")).toMatchObject({ job: { kind: "queued" }, skipCheck: true });
    expect(state.items.find((i) => i.id === "c")).toMatchObject({ job: { kind: "queued" }, skipCheck: false });
    expect(batchSummary(state).finished).toBe(false);
  });

  it("collapses on its own and lifts the leave guard once every file is decided", () => {
    const state = run([
      threeFiles,
      { type: "job_event", id: "a", job: { kind: "ready", candidateId: "cand-1" } },
      { type: "job_event", id: "b", job: { kind: "flagged", reason: "not_cv" } },
      { type: "job_event", id: "c", job: { kind: "failed" } },
      { type: "discard", id: "b" },
      { type: "discard", id: "c" },
    ]);
    expect(hasUnsavedWork(state)).toBe(false);
    expect(rowsToShow(state)).toEqual([]);
  });

  it("starts a fresh batch when files are added after the last one closed, keeping New badges", () => {
    const first = run([threeFiles, ...["a", "b", "c"].map((id, n) => ({
      type: "job_event" as const,
      id,
      job: { kind: "ready" as const, candidateId: `cand-${n}` },
    }))]);
    const second = run([{ type: "files_added", files: [{ id: "d", file: pdf("Oduya_Samuel.pdf") }] }], first);
    expect(second.items.map((i) => i.id)).toEqual(["d"]);
    expect(second.newCandidateIds).toEqual(["cand-0", "cand-1", "cand-2"]);
  });

  it("adds files to the running batch while it still has work", () => {
    const state = run([threeFiles, { type: "files_added", files: [{ id: "d", file: pdf("Oduya_Samuel.pdf") }] }]);
    expect(state.items.map((i) => i.id)).toEqual(["a", "b", "c", "d"]);
  });

  it("hides ready files from rowsToShow immediately while other files are still processing", () => {
    const state = run([
      threeFiles,
      { type: "job_event", id: "a", job: { kind: "ready", candidateId: "cand-1" } },
      { type: "job_event", id: "c", job: { kind: "flagged", reason: "not_cv" } },
    ]);
    expect(rowsToShow(state).map((i) => i.id)).toEqual(["c", "b"]);
  });

  it("supports discard_all and tracks discardedCount until the next batch starts", () => {
    const mixed = run([
      threeFiles,
      { type: "job_event", id: "a", job: { kind: "ready", candidateId: "cand-1" } },
      { type: "job_event", id: "b", job: { kind: "flagged", reason: "not_cv" } },
      { type: "job_event", id: "c", job: { kind: "failed" } },
    ]);
    const cleared = batchReducer(mixed, { type: "discard_all" });
    expect(hasUnsavedWork(cleared)).toBe(false);
    expect(cleared.discardedCount).toBe(2);
    expect(rowsToShow(cleared)).toEqual([]);

    const next = batchReducer(cleared, { type: "files_added", files: [{ id: "d", file: pdf("next.pdf") }] });
    expect(next.discardedCount).toBe(0);
  });
});
