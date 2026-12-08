"use client";

import { Briefcase, RefreshCw, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { toast } from "sonner";
import { AppShell } from "@/components/app-shell";
import { Dropzone } from "@/components/dropzone";
import { EmptyState } from "@/components/kit";
import { BatchPanel } from "@/components/position/batch-panel";
import { CandidateSheet } from "@/components/position/candidate-sheet";
import { CandidatesTable } from "@/components/position/candidates-table";
import { DeleteCandidateDialog, DeletePositionDialog } from "@/components/position/delete-dialogs";
import { PositionHeader } from "@/components/position/position-header";
import { RegeneratePanel } from "@/components/position/regenerate-panel";
import { useSession } from "@/components/session";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  batchReducer,
  emptyBatch,
  hasUnsavedWork,
  isBatchItemInProgress,
  type BatchItem,
} from "@/lib/batch";
import {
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
import { useLeaveGuard } from "@/lib/use-leave-guard";
import { useResource } from "@/lib/use-resource";

const isBusy = (c: CandidateRow) => isReportBusy(c.status);

function withCandidateStatus(
  candidates: CandidateRow[],
  candidateId: string,
  status: ReportStatus,
): CandidateRow[] {
  return candidates.map((c) => (c.id === candidateId ? { ...c, status } : c));
}

export function PositionScreen({ positionId }: { positionId: string }) {
  const router = useRouter();
  const { user, reportError, setPositionCount } = useSession();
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
  const [deletingPosition, setDeletingPosition] = useState(false);
  const [candidateToDelete, setCandidateToDelete] = useState<CandidateRow | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [sheetError, setSheetError] = useState<string | null>(null);

  // One live channel per Position. Only open after the initial position load succeeds so
  // 404/bad-id routes never open an SSE stream. Replays recent job states on connect/reconnect.
  useEffect(() => {
    if (!hasLoaded) return;
    return subscribeToPosition(
      positionId,
      (event) => {
        if (event.type === "job") {
          pendingReconnectIdsRef.current?.delete(event.clientId);
          dispatch({ type: "job_event", id: event.clientId, job: event.job, candidateName: event.candidateName });
          if (event.job.kind === "ready") reload();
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
          reload();
        }
      },
      {
        onOpen: reload,
        onReconnect: () => {
          const pendingIds = batchItemsRef.current
            .filter((item) => isBatchItemInProgress(item) && !inFlightUploadIdsRef.current.has(item.id))
            .map((item) => item.id);
          pendingReconnectIdsRef.current = new Set(pendingIds);
          reload();
        },
        onError: reportError,
      },
    );
  }, [hasLoaded, positionId, reload, reportError, setPosition]);

  useLeaveGuard(
    hasUnsavedWork(batch),
    "Leave this page? Files still processing or waiting for your decision aren't saved and will be lost.",
  );

  // The regeneration panel lists this tab's regenerations plus any running on the Position,
  // and closes once every report in it has finished.
  const inPanel = position?.candidates.filter((c) => regenIds.includes(c.id) || isBusy(c)) ?? [];
  const regenerating = inPanel.some(isBusy) ? inPanel : [];

  if (loadError) {
    if (isNotFound) {
      return <PositionNotFound />;
    }
    return (
      <AppShell breadcrumbs={[{ label: "Positions", href: "/" }, { label: "Position" }]}>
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

  const send = async (items: { clientId: string; file: File; skipCheck: boolean }[]) => {
    items.forEach(({ clientId }) => inFlightUploadIdsRef.current.add(clientId));
    try {
      const result = await uploadCvs(position.id, items);
      result.rejected.forEach(({ clientId, message }) =>
        dispatch({ type: "job_event", id: clientId, job: { kind: "failed", message } }),
      );
    } catch (error) {
      const message = reportError(error);
      items.forEach(({ clientId }) => dispatch({ type: "job_event", id: clientId, job: { kind: "failed", message } }));
    } finally {
      items.forEach(({ clientId }) => inFlightUploadIdsRef.current.delete(clientId));
    }
  };

  const upload = (chosen: File[]) => {
    const files = chosen.filter((f) => f.name.toLowerCase().endsWith(".pdf"));
    const skipped = chosen.filter((f) => !files.includes(f)).map((f) => f.name);
    if (files.length > 25) {
      setActionError("You can upload at most 25 PDF files per batch.");
      return;
    }
    setActionError(skipped.length > 0 ? `Only PDF CVs can be uploaded. Skipped: ${skipped.join(", ")}` : null);
    if (files.length === 0) return;
    const added = files.map((file) => ({ id: crypto.randomUUID(), file }));
    dispatch({ type: "files_added", files: added });
    void send(added.map(({ id, file }) => ({ clientId: id, file, skipCheck: false })));
  };

  const resend = (item: BatchItem, skipCheck: boolean) => {
    dispatch({ type: "resend", id: item.id, skipCheck });
    void send([{ clientId: item.id, file: item.file, skipCheck }]);
  };

  const regenerate = async (
    candidates: CandidateRow[],
    onError: (message: string | null) => void = setActionError,
    options?: { bulk?: boolean },
  ) => {
    onError(null);
    const ids = candidates.map((c) => c.id);
    setRegenIds((current) => (regenerating.length > 0 ? [...new Set([...current, ...ids])] : ids));
    try {
      await regenerateReports(position.id, ids, options);
    } catch (error) {
      setRegenIds((current) => current.filter((id) => !ids.includes(id)));
      onError(reportError(error));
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

  const downloadZip = async () => {
    setActionError(null);
    try {
      await downloadPositionReportsZip(
        position.id,
        `${position.jobTitle}_${position.hiringCompany}_reports.zip`,
      );
    } catch (error) {
      setActionError(reportError(error));
    }
  };

  const newIds = batch.newCandidateIds;
  const candidates = [...position.candidates].sort(
    (a, b) => Number(newIds.includes(b.id)) - Number(newIds.includes(a.id)),
  );
  const mismatched = position.candidates.filter(
    (c) => c.status === "ready" && differsFromActiveTemplate(c.templateVersion, position.activeTemplateVersion),
  );
  const openCandidate = position.candidates.find((c) => c.id === openId) ?? null;
  const isEmpty = position.candidates.length === 0 && batch.items.length === 0;

  return (
    <AppShell breadcrumbs={[{ label: "Positions", href: "/" }, { label: position.jobTitle }]}>
      <PositionHeader
        position={position}
        role={user.role}
        canRegenerateAll={mismatched.length > 0}
        regenerating={regenerating.length > 0}
        showUpload={!isEmpty}
        onUpload={upload}
        onDownloadZip={() => void downloadZip()}
        onRegenerateAll={() => regenerate(mismatched, setActionError, { bulk: true })}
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
            onFiles={upload}
          />
        ) : (
          <>
            <BatchPanel
              batch={batch}
              onOpenCandidate={setOpenId}
              onResend={resend}
              onDiscard={(item) => dispatch({ type: "discard", id: item.id })}
            />
            <RegeneratePanel candidates={regenerating} templateVersion={position.activeTemplateVersion} />
            {candidates.length > 0 && (
              <CandidatesTable
                candidates={candidates}
                activeTemplateVersion={position.activeTemplateVersion}
                newCandidateIds={newIds}
                role={user.role}
                onOpen={(c) => setOpenId(c.id)}
                onDownload={(c) => void downloadReport(c, setActionError)}
                onRegenerate={(c) => regenerate([c])}
                onDelete={setCandidateToDelete}
              />
            )}
          </>
        )}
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
