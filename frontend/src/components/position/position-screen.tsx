"use client";

import { Briefcase, RefreshCw, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { toast } from "sonner";
import { AppShell } from "@/components/app-shell";
import { Dropzone } from "@/components/dropzone";
import { EmptyState } from "@/components/kit";
import { LeaveGuardDialog } from "@/components/leave-guard-dialog";
import { BatchPanel } from "@/components/position/batch-panel";
import { CandidateSheet } from "@/components/position/candidate-sheet";
import { CandidatesTable } from "@/components/position/candidates-table";
import { DeleteCandidateDialog, DeletePositionDialog } from "@/components/position/delete-dialogs";
import { PositionHeader } from "@/components/position/position-header";
import { RegenerateAllDialog } from "@/components/position/regenerate-all-dialog";
import { RegeneratePanel } from "@/components/position/regenerate-panel";
import {
  appendStagedFiles,
  MAX_BATCH_FILES,
  UploadStaging,
  type StagedFile,
} from "@/components/position/upload-staging";
import { useSession } from "@/components/session";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  batchReducer,
  batchSummary,
  emptyBatch,
  formatUndecidedParts,
  hasUnsavedWork,
  isBatchItemInProgress,
  type BatchItem,
} from "@/lib/batch";
import { plural } from "@/lib/format";
import {
  ConflictError,
  deleteCandidate,
  deletePosition,
  downloadCandidateReport,
  downloadPositionReportsZip,
  getPosition,
  NotFoundError,
  regenerateReports,
  replaceCv,
  subscribeToPosition,
  uploadCvs,
} from "@/lib/data";
import { differsFromActiveTemplate, isReportBusy } from "@/lib/status";
import type { CandidateRow, PositionDetail, ReportStatus } from "@/lib/types";
import { useDocumentTitle } from "@/lib/use-document-title";
import { useLeaveGuard, type LeaveGuardCopy } from "@/lib/use-leave-guard";
import { useResource } from "@/lib/use-resource";

const isBusy = (c: CandidateRow) => isReportBusy(c.status);
const SSE_RELOAD_DEBOUNCE_MS = 300;

function buildBatchLeaveCopy(
  uploadingCount: number,
  summary: ReturnType<typeof batchSummary>,
): LeaveGuardCopy {
  if (uploadingCount > 0) {
    return {
      title: "Leave before the upload finishes?",
      body: `${plural(uploadingCount, "file hasn't", "files haven't")} finished uploading. If you leave now, ${uploadingCount === 1 ? "it won't" : "they won't"} be processed.`,
      stayLabel: "Stay",
      leaveLabel: "Leave anyway",
    };
  }

  const undecided = summary.flagged + summary.failed;
  if (summary.inProgress > 0) {
    const readyPart =
      summary.ready > 0
        ? `The ${plural(summary.ready, "report")} already ready ${summary.ready === 1 ? "is" : "are"} saved, and files that finish after you leave are saved too.`
        : "Files that finish after you leave are saved.";
    const undecidedPart =
      undecided > 0
        ? ` ${plural(undecided, "file")} already ${undecided === 1 ? "needs" : "need"} your decision.`
        : "";
    return {
      title: `Leave while ${plural(summary.inProgress, "file is", "files are")} processing?`,
      body: `${readyPart} Any that are flagged or fail will be discarded, because they need your decision here.${undecidedPart}`,
      stayLabel: "Stay",
      leaveLabel: "Leave anyway",
    };
  }

  const readyPrefix =
    summary.ready > 0
      ? `The ${plural(summary.ready, "report")} that ${summary.ready === 1 ? "is" : "are"} ready ${summary.ready === 1 ? "is" : "are"} saved. `
      : "";
  const breakdown = formatUndecidedParts(summary).join(", ");

  return {
    title: `Leave without deciding on ${plural(undecided, "file")}?`,
    body: `${readyPrefix}${plural(undecided, "file")} still ${undecided === 1 ? "needs" : "need"} your decision (${breakdown}) and will be discarded if you leave.`,
    stayLabel: "Stay and review",
    leaveLabel: "Leave anyway",
  };
}

function withCandidateStatus(
  candidates: CandidateRow[],
  candidateId: string,
  status: ReportStatus,
): CandidateRow[] {
  return candidates.map((c) => (c.id === candidateId ? { ...c, status } : c));
}

export function PositionScreen({ positionId }: { positionId: string }) {
  const router = useRouter();
  const { user, expired, reportError, setPositionCount } = useSession();
  const [regenIds, setRegenIds] = useState<string[]>([]);
  const fetchPosition = useCallback(() => getPosition(positionId), [positionId]);
  const handlePositionLoaded = useCallback((next: PositionDetail) => {
    if (!next.candidates.some(isBusy)) setRegenIds([]);
  }, []);
  const { data: position, error: loadError, errorCause: loadErrorCause, reload, setData: setPosition } = useResource(
    fetchPosition,
    reportError,
    handlePositionLoaded,
  );
  const isNotFound = loadErrorCause instanceof NotFoundError;
  const hasLoaded = position !== undefined && !loadError;

  useDocumentTitle(isNotFound ? "Not found" : (position?.jobTitle ?? "Position"));
  const [batch, dispatch] = useReducer(batchReducer, emptyBatch);
  const batchItemsRef = useRef<BatchItem[]>([]);
  const inFlightUploadIdsRef = useRef<Set<string>>(new Set());
  const pendingReconnectIdsRef = useRef<Set<string> | null>(null);
  useEffect(() => {
    batchItemsRef.current = batch.items;
  }, [batch.items]);
  const [openId, setOpenId] = useState<string | null>(null);
  const [staged, setStaged] = useState<StagedFile[]>([]);
  const [uploadingCount, setUploadingCount] = useState(0);
  const [pageDropActive, setPageDropActive] = useState(false);
  const dragDepthRef = useRef(0);
  const [deletingPosition, setDeletingPosition] = useState(false);
  const [confirmingRegenAll, setConfirmingRegenAll] = useState(false);
  const [candidateToDelete, setCandidateToDelete] = useState<CandidateRow | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [bulkError, setBulkError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [sheetError, setSheetError] = useState<string | null>(null);

  // One live channel per Position. Only open after the initial position load succeeds so
  // 404/bad-id routes never open an SSE stream. Replays recent job states on connect/reconnect.
  useEffect(() => {
    if (!hasLoaded) return;
    let reloadTimer: ReturnType<typeof setTimeout> | null = null;
    const cancelPendingReload = () => {
      if (reloadTimer !== null) {
        clearTimeout(reloadTimer);
        reloadTimer = null;
      }
    };
    const scheduleReload = () => {
      cancelPendingReload();
      reloadTimer = setTimeout(() => {
        reloadTimer = null;
        reload();
      }, SSE_RELOAD_DEBOUNCE_MS);
    };
    const reloadNow = () => {
      cancelPendingReload();
      reload();
    };
    const unsubscribe = subscribeToPosition(
      positionId,
      (event) => {
        if (event.type === "job") {
          pendingReconnectIdsRef.current?.delete(event.clientId);
          dispatch({ type: "job_event", id: event.clientId, job: event.job, candidateName: event.candidateName });
          if (event.job.kind === "ready") scheduleReload();
          return;
        }
        if (event.type === "sync") {
          const pending = pendingReconnectIdsRef.current;
          pendingReconnectIdsRef.current = null;
          if (pending && pending.size > 0) {
            const lostIds = [...pending].filter((id) => !inFlightUploadIdsRef.current.has(id));
            if (lostIds.length > 0) {
              dispatch({ type: "fail_pending", ids: lostIds, message: "Lost connection — Retry" });
            }
          }
          return;
        }
        setPosition((current) => {
          if (!current) return current;
          const candidates = withCandidateStatus(current.candidates, event.candidateId, event.status);
          return {
            ...current,
            candidates,
            readyCount: candidates.filter((c) => c.status === "ready").length,
          };
        });
        if (event.status === "ready" || event.status === "failed") {
          scheduleReload();
        }
      },
      {
        onOpen: reloadNow,
        onReconnect: () => {
          const pendingIds = batchItemsRef.current
            .filter((item) => isBatchItemInProgress(item) && !inFlightUploadIdsRef.current.has(item.id))
            .map((item) => item.id);
          pendingReconnectIdsRef.current = new Set(pendingIds);
          reloadNow();
        },
        onError: reportError,
      },
    );
    return () => {
      cancelPendingReload();
      unsubscribe();
    };
  }, [hasLoaded, positionId, reload, reportError, setPosition]);

  const batchActive = hasUnsavedWork(batch);
  const summary = batchSummary(batch);
  const wasBatchActiveRef = useRef(false);
  useEffect(() => {
    if (wasBatchActiveRef.current && !batchActive) {
      if (batch.discardedCount === 0 && summary.ready > 0) {
        toast.success(`${plural(summary.ready, "report")} ready`);
      } else if (batch.discardedCount > 0 && summary.ready > 0) {
        toast.success(`Batch closed · ${plural(summary.ready, "report")} ready`);
      }
    }
    wasBatchActiveRef.current = batchActive;
  }, [batchActive, batch.discardedCount, summary.ready]);

  const closeOverlaysForLeave = useCallback(() => {
    setOpenId(null);
    setConfirmingRegenAll(false);
    setDeletingPosition(false);
    setCandidateToDelete(null);
  }, []);

  const leaveGuard = useLeaveGuard({
    when: batchActive && !expired && !isNotFound,
    copy: buildBatchLeaveCopy(uploadingCount, summary),
    onOpen: closeOverlaysForLeave,
  });

  // The regeneration panel lists this tab's regenerations plus any running on the Position,
  // and closes once every report in it has finished.
  const regenerating = useMemo(() => {
    const inPanel = position?.candidates.filter((c) => regenIds.includes(c.id) || isBusy(c)) ?? [];
    return inPanel.some(isBusy) ? inPanel : [];
  }, [position, regenIds]);
  const lastRegenRef = useRef<{ ids: string[]; version: number } | null>(null);
  useEffect(() => {
    if (!position) return;
    if (regenerating.length > 0) {
      const mergedIds = lastRegenRef.current
        ? [...new Set([...lastRegenRef.current.ids, ...regenerating.map((c) => c.id)])]
        : regenerating.map((c) => c.id);
      lastRegenRef.current = {
        ids: mergedIds,
        version: position.activeTemplateVersion,
      };
      return;
    }
    if (lastRegenRef.current) {
      const { ids, version } = lastRegenRef.current;
      lastRegenRef.current = null;
      const succeededCount = position.candidates.filter(
        (c) => ids.includes(c.id) && c.status === "ready",
      ).length;
      if (succeededCount > 0 && version > 0) {
        toast.success(`${plural(succeededCount, "report")} regenerated with v${version}`);
      }
    }
  }, [regenerating, position]);

  if (loadError) {
    if (isNotFound) {
      return <PositionNotFound />;
    }
    return (
      <AppShell breadcrumbs={[{ label: "Positions", href: "/" }, { label: "Position" }]}>
        <LeaveGuardDialog {...leaveGuard} />
        <EmptyState
          icon={TriangleAlert}
          iconTone="danger"
          headingAs="h1"
          title="We couldn't load this position"
          body="Check your connection and try again."
          actions={
            <>
              <Button onClick={reload}>
                <RefreshCw strokeWidth={1.8} />
                Try again
              </Button>
              <Button variant="ghost" asChild>
                <Link href="/">Back to positions</Link>
              </Button>
            </>
          }
        />
      </AppShell>
    );
  }

  if (!position) {
    return (
      <AppShell breadcrumbs={[{ label: "Positions", href: "/" }, { label: "Loading…" }]}>
        <Skeleton className="h-8 w-80" />
        <Skeleton className="mt-2 h-4 w-96" />
        <Skeleton className="mt-6 h-64 w-full" />
      </AppShell>
    );
  }

  const send = async (items: { clientId: string; file: File }[], skipCheck = false) => {
    items.forEach(({ clientId }) => inFlightUploadIdsRef.current.add(clientId));
    setUploadingCount((c) => c + items.length);
    try {
      const result = await uploadCvs(position.id, items, { skipCheck });
      result.rejected.forEach(({ clientId, message }) =>
        dispatch({ type: "job_event", id: clientId, job: { kind: "failed", message } }),
      );
    } catch (error) {
      const message = reportError(error);
      items.forEach(({ clientId }) => dispatch({ type: "job_event", id: clientId, job: { kind: "failed", message } }));
    } finally {
      items.forEach(({ clientId }) => inFlightUploadIdsRef.current.delete(clientId));
      setUploadingCount((c) => Math.max(0, c - items.length));
    }
  };

  const undecidedCount = summary.flagged + summary.failed;
  const uploadDisabledReason = !batchActive
    ? null
    : summary.inProgress > 0
      ? "Wait for this upload to finish."
      : `Decide on the ${plural(undecidedCount, "file")} above first.`;

  const stageFiles = (chosen: File[]) => {
    if (batchActive || chosen.length === 0) return;
    setActionError(null);
    setStaged((current) => appendStagedFiles(current, chosen));
  };

  const generateStaged = () => {
    const valid = staged.filter((item) => item.error === null);
    if (valid.length === 0 || valid.length > MAX_BATCH_FILES) return;
    const added = valid.map(({ file }) => ({ id: crypto.randomUUID(), file }));
    setStaged([]);
    setActionError(null);
    dispatch({ type: "files_added", files: added });
    void send(added.map(({ id, file }) => ({ clientId: id, file })), false);
  };

  const resend = (item: BatchItem, skipCheck: boolean) => {
    dispatch({ type: "resend", id: item.id, skipCheck });
    void send([{ clientId: item.id, file: item.file }], skipCheck);
  };

  const regenerate = async (
    candidatesToRegen: CandidateRow[],
    onError: (message: string | null) => void = setActionError,
    options?: { bulk?: boolean; all?: boolean; conflictMessage?: string },
  ): Promise<boolean> => {
    onError(null);
    const ids = candidatesToRegen.map((c) => c.id);
    setRegenIds((current) => (regenerating.length > 0 ? [...new Set([...current, ...ids])] : ids));
    try {
      await regenerateReports(position.id, options?.all ? undefined : ids, {
        bulk: options?.bulk || options?.all,
      });
      return true;
    } catch (error) {
      setRegenIds((current) => current.filter((id) => !ids.includes(id)));
      const message =
        options?.conflictMessage && error instanceof ConflictError
          ? options.conflictMessage
          : reportError(error);
      onError(message);
      return false;
    }
  };

  const downloadReport = async (
    candidate: CandidateRow,
    onError: (message: string | null) => void = setActionError,
  ) => {
    onError(null);
    try {
      await downloadCandidateReport(position.id, candidate.id, candidate.reportFileName);
    } catch (error) {
      onError(reportError(error));
    }
  };

  const downloadZip = async (
    candidateIds?: string[],
    onError: (message: string | null) => void = setActionError,
  ) => {
    onError(null);
    try {
      const zipName = `${position.jobTitle}_${position.hiringCompany}_reports.zip`;
      if (candidateIds && candidateIds.length > 0) {
        await downloadPositionReportsZip(position.id, zipName, candidateIds);
      } else {
        await downloadPositionReportsZip(position.id, zipName);
      }
    } catch (error) {
      onError(reportError(error));
    }
  };

  const newIds = batch.newCandidateIds;
  const candidates = [...position.candidates].sort(
    (a, b) => newIds.lastIndexOf(b.id) - newIds.lastIndexOf(a.id),
  );
  const visibleSelectedIds = selectedIds.filter((id) =>
    position.candidates.some((c) => c.id === id),
  );
  const selectedCandidates = candidates.filter((c) => visibleSelectedIds.includes(c.id));

  const toggleRow = (candidateId: string) => {
    setBulkError(null);
    setSelectedIds((curr) =>
      curr.includes(candidateId) ? curr.filter((id) => id !== candidateId) : [...curr, candidateId],
    );
  };

  const toggleAll = () => {
    setBulkError(null);
    if (visibleSelectedIds.length === candidates.length) {
      setSelectedIds([]);
    } else {
      setSelectedIds(candidates.map((c) => c.id));
    }
  };

  const clearSelection = () => {
    setBulkError(null);
    setSelectedIds([]);
  };

  const regenerateSelected = async () => {
    if (selectedCandidates.length === 0) return;
    const ok = await regenerate(selectedCandidates, setBulkError, {
      bulk: true,
      conflictMessage: "Wait for the current regeneration to finish.",
    });
    if (ok) clearSelection();
  };

  const downloadSelected = async () => {
    if (selectedCandidates.length === 0) return;
    if (selectedCandidates.length === 1) {
      await downloadReport(selectedCandidates[0]!, setBulkError);
      return;
    }
    await downloadZip(
      selectedCandidates.map((c) => c.id),
      setBulkError,
    );
  };
  const mismatched = position.candidates.filter(
    (c) => c.status === "ready" && differsFromActiveTemplate(c.templateVersion, position.activeTemplateVersion),
  );
  const openCandidate = position.candidates.find((c) => c.id === openId) ?? null;
  const isEmpty = position.candidates.length === 0 && batch.items.length === 0 && staged.length === 0;
  const allowPageDrop = !isEmpty && !batchActive;

  return (
    <AppShell breadcrumbs={[{ label: "Positions", href: "/" }, { label: position.jobTitle }]}>
      <div
        className="relative"
        onDragEnter={(e) => {
          if (!allowPageDrop) return;
          e.preventDefault();
          dragDepthRef.current += 1;
          setPageDropActive(true);
        }}
        onDragOver={(e) => {
          if (!allowPageDrop) return;
          e.preventDefault();
        }}
        onDragLeave={() => {
          if (!allowPageDrop) return;
          dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
          if (dragDepthRef.current === 0) setPageDropActive(false);
        }}
        onDrop={(e) => {
          if (!allowPageDrop) return;
          e.preventDefault();
          dragDepthRef.current = 0;
          setPageDropActive(false);
          stageFiles(Array.from(e.dataTransfer.files));
        }}
      >
        {pageDropActive && allowPageDrop && (
          <div className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center rounded-lg border-2 border-dashed border-primary bg-primary-soft/80">
            <p className="text-sm font-medium text-primary">Drop PDFs to add them to this position</p>
          </div>
        )}
      <PositionHeader
        position={position}
        role={user.role}
        canRegenerateAll={mismatched.length > 0}
        regenerating={regenerating.length > 0}
        showUpload={!isEmpty}
        uploadDisabledReason={uploadDisabledReason}
        onUpload={stageFiles}
        onDownloadZip={() => void downloadZip()}
        onRegenerateAll={() => void regenerate(position.candidates, setActionError, { all: true })}
        onRegenerateAllPrompt={() => setConfirmingRegenAll(true)}
        onDelete={() => setDeletingPosition(true)}
      />

      <div className="mt-5 space-y-5">
        {actionError && (
          <Alert className="border-danger-border bg-danger-bg text-danger">
            <TriangleAlert strokeWidth={1.8} />
            <AlertDescription className="text-danger">{actionError}</AlertDescription>
          </Alert>
        )}
        {isEmpty ? (
          <Dropzone
            title="Upload candidate CVs"
            body="Drop one or many PDF files here. Each CV becomes a Word report using the active template."
            hint="PDF only · English CVs · scanned files are fine"
            buttonLabel="Choose PDF files"
            accept=".pdf"
            multiple
            onFiles={stageFiles}
          />
        ) : (
          <>
            {staged.length > 0 ? (
              <UploadStaging
                items={staged}
                activeTemplateVersion={position.activeTemplateVersion}
                onAddMore={stageFiles}
                onRemove={(id) => setStaged((curr) => curr.filter((item) => item.id !== id))}
                onCancel={() => setStaged([])}
                onGenerate={generateStaged}
              />
            ) : (
              <BatchPanel
                batch={batch}
                onOpenCandidate={setOpenId}
                onResend={resend}
                onDiscard={(item) => dispatch({ type: "discard", id: item.id })}
                onDiscardAll={() => dispatch({ type: "discard_all" })}
              />
            )}
            <RegeneratePanel candidates={regenerating} templateVersion={position.activeTemplateVersion} />
            {candidates.length > 0 && (
              <CandidatesTable
                candidates={candidates}
                activeTemplateVersion={position.activeTemplateVersion}
                newCandidateIds={newIds}
                role={user.role}
                selectedIds={visibleSelectedIds}
                regenerating={regenerating.length > 0}
                bulkError={bulkError}
                onToggleRow={toggleRow}
                onToggleAll={toggleAll}
                onClearSelection={clearSelection}
                onRegenerateSelected={() => void regenerateSelected()}
                onDownloadSelected={() => void downloadSelected()}
                onOpen={(c) => setOpenId(c.id)}
                onDownload={(c) => void downloadReport(c, setActionError)}
                onRegenerate={(c) => void regenerate([c])}
                onDelete={setCandidateToDelete}
              />
            )}
          </>
        )}
      </div>
      </div>

      <CandidateSheet
        position={position}
        candidate={openCandidate}
        error={sheetError}
        onClose={() => {
          setOpenId(null);
          setSheetError(null);
        }}
        onDownload={(c) => void downloadReport(c, setSheetError)}
        onRegenerate={(c) => regenerate([c], setSheetError)}
        onUploadNewerCv={async (c, file) => {
          if (!file.name.toLowerCase().endsWith(".pdf")) {
            setSheetError(`Only PDF CVs can be uploaded. Skipped: ${file.name}`);
            return;
          }
          setSheetError(null);
          setRegenIds((current) => (regenerating.length > 0 ? [...new Set([...current, c.id])] : [c.id]));
          try {
            await replaceCv(position.id, c.id, file);
          } catch (error) {
            setRegenIds((current) => current.filter((id) => id !== c.id));
            setSheetError(reportError(error));
          }
        }}
      />

      <LeaveGuardDialog {...leaveGuard} />

      <RegenerateAllDialog
        open={confirmingRegenAll}
        candidates={position.candidates}
        activeTemplateVersion={position.activeTemplateVersion}
        onOpenChange={setConfirmingRegenAll}
        onConfirm={() => {
          setConfirmingRegenAll(false);
          void regenerate(position.candidates, setActionError, { all: true });
        }}
      />

      {user.role === "manager" && (
        <>
          <DeletePositionDialog
            open={deletingPosition}
            position={position}
            onOpenChange={setDeletingPosition}
            onConfirm={async () => {
              try {
                await deletePosition(position.id);
              } catch (error) {
                throw new Error(reportError(error));
              }
              setPositionCount?.(undefined);
              toast.success(`"${position.jobTitle}" deleted.`);
              router.replace("/");
            }}
          />
          <DeleteCandidateDialog
            candidateName={candidateToDelete?.fullName ?? null}
            onOpenChange={(open) => !open && setCandidateToDelete(null)}
            onConfirm={async () => {
              if (!candidateToDelete) return;
              try {
                await deleteCandidate(position.id, candidateToDelete.id);
              } catch (error) {
                throw new Error(reportError(error));
              }
              toast.success(`${candidateToDelete.fullName} deleted`);
              setCandidateToDelete(null);
              if (openId === candidateToDelete.id) setOpenId(null);
              reload();
            }}
          />
        </>
      )}
    </AppShell>
  );
}

/** Shared 404 view used both by app/(app)/positions/[id]/not-found.tsx and client-side NotFoundError. */
export function PositionNotFound() {
  useDocumentTitle("Not found");
  return (
    <AppShell breadcrumbs={[{ label: "Positions", href: "/" }, { label: "Not found" }]}>
      <EmptyState
        icon={Briefcase}
        iconTone="muted"
        headingAs="h1"
        title="This position doesn't exist"
        body="It may have been deleted, or the link is incomplete."
        actions={
          <Button asChild>
            <Link href="/">Back to positions</Link>
          </Button>
        }
      />
    </AppShell>
  );
}
