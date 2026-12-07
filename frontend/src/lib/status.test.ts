import { describe, expect, it } from "vitest";
import { differsFromActiveTemplate, isReportBusy, jobStatusView, reportStatusView } from "./status";

describe("upload job status → UI", () => {
  it("names the in-progress stages in the user's words", () => {
    expect(jobStatusView({ kind: "validating" })).toMatchObject({ label: "Checking", tone: "info", stage: "checking" });
    expect(jobStatusView({ kind: "extracting" })).toMatchObject({ label: "Reading CV", tone: "info", stage: "reading" });
    expect(jobStatusView({ kind: "generating" })).toMatchObject({ label: "Building report", tone: "info", stage: "building" });
  });

  it("says explicitly when a file waits for AI capacity", () => {
    expect(jobStatusView({ kind: "queued" })).toMatchObject({
      label: "Waiting for AI capacity",
      tone: "neutral",
      stage: "waiting",
    });
  });

  it("shows ready as a green dotted badge with the stage line complete", () => {
    expect(jobStatusView({ kind: "ready", candidateId: "c1" })).toMatchObject({
      label: "Ready",
      tone: "success",
      dot: true,
      stage: "done",
    });
  });

  it("replaces the stage line with a reason on flagged and failed files", () => {
    expect(jobStatusView({ kind: "flagged", reason: "not_cv" })).toMatchObject({
      label: "Not a CV",
      tone: "warning",
      dot: true,
      stage: null,
      reason: "Looks like a cover letter, not a CV",
    });
    expect(jobStatusView({ kind: "flagged", reason: "not_english" })).toMatchObject({
      label: "Not in English",
      tone: "warning",
      stage: null,
      reason: "The CV isn't in English",
    });
    expect(jobStatusView({ kind: "failed" })).toMatchObject({
      label: "Couldn't read",
      tone: "danger",
      dot: true,
      stage: null,
    });
  });
});

describe("saved report status → UI", () => {
  it("keeps the previous report on a failed regeneration", () => {
    expect(reportStatusView("failed")).toMatchObject({
      label: "Regeneration failed · previous report kept",
      tone: "danger",
      dot: true,
      stage: null,
      reason: "The previous .docx stays downloadable until a regeneration succeeds",
    });
  });

  it("holds actions only while a report is being rebuilt", () => {
    expect(isReportBusy("queued")).toBe(true);
    expect(isReportBusy("generating")).toBe(true);
    expect(isReportBusy("ready")).toBe(false);
    expect(isReportBusy("failed")).toBe(false);
  });

  it("uses the same stage labels while a report regenerates", () => {
    expect(reportStatusView("extracting")).toMatchObject({ label: "Reading CV", stage: "reading" });
    expect(reportStatusView("ready")).toMatchObject({ label: "Ready", tone: "success", stage: "done" });
  });

  it("flags reports whose template version differs from an active template (upgrade or rollback)", () => {
    expect(differsFromActiveTemplate(1, 2)).toBe(true);
    expect(differsFromActiveTemplate(2, 1)).toBe(true);
    expect(differsFromActiveTemplate(2, 2)).toBe(false);
    expect(differsFromActiveTemplate(1, 0)).toBe(false);
  });
});
