"use client";

import { Download, Layers, Loader2, TriangleAlert, Upload } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";
import { AppShell } from "@/components/app-shell";
import { Dropzone } from "@/components/dropzone";
import { FileIcon } from "@/components/file-icon";
import { useFilePicker } from "@/components/file-picker";
import { EmptyState, PageHeader } from "@/components/kit";
import { LeaveGuardDialog } from "@/components/leave-guard-dialog";
import { useSession } from "@/components/session";
import { ReviewConfirm, type ReviewConflict } from "@/components/templates/review-confirm";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  cancelTemplateDraft,
  confirmTemplateDraft,
  downloadTemplateFile,
  DraftExpiredError,
  getTemplateEditSchema,
  listTemplates,
  reactivateTemplate,
  rebaseTemplateDraft,
  saveTemplateRevision,
  TemplateParseError,
  TemplateVersionConflictError,
  uploadTemplate,
} from "@/lib/data";
import { formatDate, plural } from "@/lib/format";
import type { TemplateDraft, TemplateEditSchema, TemplateVersion } from "@/lib/types";
import { useDocumentTitle } from "@/lib/use-document-title";
import { useLeaveGuard } from "@/lib/use-leave-guard";
import { useResource } from "@/lib/use-resource";
import { cn } from "@/lib/utils";

type ScreenMode =
  | { kind: "idle" }
  | { kind: "parsing"; fileName: string }
  | { kind: "error"; message: string }
  | { kind: "draft"; draft: TemplateDraft; conflict: ReviewConflict | null }
  | { kind: "edit"; schema: TemplateEditSchema; dirtyCount: number; conflict: ReviewConflict | null };

function versionedDownloadName(fileName: string, versionNumber: number): string {
  const cleaned = fileName.trim() || "template.docx";
  const stem = cleaned.toLowerCase().endsWith(".docx") ? cleaned.slice(0, -5) : cleaned;
  return `${stem} (v${versionNumber}).docx`;
}

/** Screens 08, 08b and 09, plus states F (parse error) and G (reading the template). */
export function TemplatesScreen() {
  const { user } = useSession();
  useDocumentTitle("Report templates");
  if (user.role !== "manager") {
    return (
      <AppShell breadcrumbs={[{ label: "Report templates" }]}>
        <PageHeader
          title="Report templates"
          description="The Word template every new report is built from. Exactly one version is active."
        />
        <EmptyState
          icon={Layers}
          iconTone="muted"
          headingAs="h2"
          title="Managers only"
          body="Only Managers can change the report template. New reports use the active template automatically."
          actions={
            <Button variant="outline" asChild>
              <Link href="/">Back to positions</Link>
            </Button>
          }
        />
      </AppShell>
    );
  }
  return <ManageTemplates />;
}

function ManageTemplates() {
  const { expired, reportError } = useSession();
  const { data: versions, error: loadError, reload } = useResource(listTemplates, reportError);
  const [mode, setMode] = useState<ScreenMode>({ kind: "idle" });
  const [loadingEditId, setLoadingEditId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [toReactivate, setToReactivate] = useState<TemplateVersion | null>(null);
  const [reactivating, setReactivating] = useState(false);
  const [reactivateError, setReactivateError] = useState<string | null>(null);

  const active = versions?.find((v) => v.status === "active");

  const shouldGuardLeave =
    !expired && (mode.kind === "draft" || (mode.kind === "edit" && mode.dirtyCount > 0));

  const leaveCopy =
    mode.kind === "edit"
      ? {
          title: "Leave without saving your changes?",
          body: `Your ${plural(mode.dirtyCount, "change")} to v${mode.schema.versionNumber}'s rules aren't saved. If you leave, v${mode.schema.versionNumber} stays active as it is.`,
          stayLabel: "Keep editing",
          leaveLabel: "Discard changes and leave",
        }
      : {
          title: `Leave without confirming v${mode.kind === "draft" ? mode.draft.versionNumber : 0}?`,
          body: `This draft isn't saved. If you leave, ${
            mode.kind === "draft" && (mode.draft.activeVersionNumber || active?.versionNumber)
              ? `v${mode.draft.activeVersionNumber || active?.versionNumber} stays the active template`
              : "no template is activated"
          } and you'll need to upload the file again.`,
          stayLabel: "Keep reviewing",
          leaveLabel: "Discard draft and leave",
        };

  const leaveGuard = useLeaveGuard({
    when: shouldGuardLeave,
    copy: leaveCopy,
  });

  const parse = async (file: File) => {
    setActionError(null);
    setMode({ kind: "parsing", fileName: file.name });
    try {
      setMode({ kind: "draft", draft: await uploadTemplate(file), conflict: null });
    } catch (error) {
      setMode({
        kind: "error",
        message: error instanceof TemplateParseError ? error.message : reportError(error),
      });
    }
  };

  const openEditRules = async (version: TemplateVersion) => {
    setActionError(null);
    setLoadingEditId(version.id);
    try {
      const schema = await getTemplateEditSchema(version.id);
      setMode({ kind: "edit", schema, dirtyCount: 0, conflict: null });
    } catch (error) {
      setActionError(reportError(error));
      reload();
    } finally {
      setLoadingEditId(null);
    }
  };

  if (mode.kind === "draft") {
    return (
      <AppShell breadcrumbs={[{ label: "Report templates" }, { label: "Review & confirm" }]}>
        <LeaveGuardDialog {...leaveGuard} />
        <ReviewConfirm
          key={mode.draft.draftId}
          mode="new"
          draft={mode.draft}
          conflict={mode.conflict}
          onCancel={async () => {
            const draftId = mode.draft.draftId;
            setMode({ kind: "idle" });
            try {
              await cancelTemplateDraft(draftId);
            } catch (error) {
              reportError(error);
            }
          }}
          onRebase={async () => {
            try {
              const rebased = await rebaseTemplateDraft(mode.draft.draftId);
              setMode({ kind: "draft", draft: rebased, conflict: null });
              reload();
            } catch (error) {
              if (error instanceof DraftExpiredError) {
                setMode({ kind: "error", message: error.message });
                return;
              }
              setMode((prev) =>
                prev.kind === "draft"
                  ? {
                      ...prev,
                      conflict: {
                        activeVersionNumber: prev.conflict?.activeVersionNumber ?? 0,
                        message: reportError(error),
                      },
                    }
                  : prev,
              );
            }
          }}
          onConfirm={async (draft) => {
            let version;
            try {
              version = await confirmTemplateDraft(draft);
            } catch (error) {
              if (error instanceof DraftExpiredError) {
                setMode({ kind: "error", message: error.message });
                return;
              }
              if (error instanceof TemplateVersionConflictError) {
                setMode((prev) =>
                  prev.kind === "draft"
                    ? {
                        ...prev,
                        conflict: {
                          activeVersionNumber: error.activeVersionNumber,
                          message: error.message,
                        },
                      }
                    : prev,
                );
                return;
              }
              throw new Error(reportError(error));
            }
            setMode({ kind: "idle" });
            toast.success(
              `v${version.versionNumber} is active. Existing reports keep their version until regenerated.`,
            );
            reload();
          }}
        />
      </AppShell>
    );
  }

  if (mode.kind === "edit") {
    return (
      <AppShell breadcrumbs={[{ label: "Report templates" }, { label: "Edit rules" }]}>
        <LeaveGuardDialog {...leaveGuard} />
        <ReviewConfirm
          key={`${mode.schema.templateId}-v${mode.schema.versionNumber}`}
          mode="edit"
          editSchema={mode.schema}
          conflict={mode.conflict}
          onDirtyChange={(dirtyCount) =>
            setMode((prev) =>
              prev.kind === "edit" && prev.dirtyCount !== dirtyCount ? { ...prev, dirtyCount } : prev,
            )
          }
          onCancel={() => setMode({ kind: "idle" })}
          onReloadActive={async () => {
            try {
              const freshVersions = await listTemplates();
              const latestActive = freshVersions.find((v) => v.status === "active");
              if (!latestActive) {
                setMode({ kind: "idle" });
                reload();
                return;
              }
              const schema = await getTemplateEditSchema(latestActive.id);
              setMode({ kind: "edit", schema, dirtyCount: 0, conflict: null });
              reload();
            } catch (error) {
              setActionError(reportError(error));
              setMode({ kind: "idle" });
              reload();
            }
          }}
          onSaveRevision={async (payload) => {
            let version;
            try {
              version = await saveTemplateRevision(mode.schema.templateId, payload);
            } catch (error) {
              if (error instanceof TemplateVersionConflictError) {
                setMode((prev) =>
                  prev.kind === "edit"
                    ? {
                        ...prev,
                        conflict: {
                          activeVersionNumber: error.activeVersionNumber,
                          message: error.message,
                        },
                      }
                    : prev,
                );
                return;
              }
              throw new Error(reportError(error));
            }
            setMode({ kind: "idle" });
            toast.success(
              `v${version.versionNumber} is active. Existing reports keep their version until regenerated.`,
            );
            reload();
          }}
        />
      </AppShell>
    );
  }

  return (
    <AppShell breadcrumbs={[{ label: "Report templates" }]}>
      <PageHeader
        title="Report templates"
        description="The Word template every new report is built from. Exactly one version is active."
      />

      <div className="mt-5 space-y-5">
        {mode.kind === "parsing" && (
          <ReadingTemplate fileName={mode.fileName} activeVersion={active?.versionNumber} />
        )}
        {mode.kind === "error" && <UploadError message={mode.message} onFile={parse} />}
        {mode.kind === "idle" && (
          <Dropzone
            title="Upload a new template"
            body="Use the Word document exactly as Fabrikam writes it. You'll review every field before anything changes."
            hint=".docx only · nothing changes until you confirm"
            buttonLabel="Choose .docx file"
            accept=".docx"
            onFiles={(files) => parse(files[0]!)}
          />
        )}

        {actionError && (
          <Alert className="border-danger-border bg-danger-bg text-danger">
            <TriangleAlert strokeWidth={1.8} />
            <AlertDescription className="text-danger">{actionError}</AlertDescription>
          </Alert>
        )}

        {loadError ? (
          <Alert className="border-danger-border bg-danger-bg text-danger">
            <TriangleAlert strokeWidth={1.8} />
            <AlertDescription className="text-danger">
              We couldn&apos;t load the template versions. {loadError}{" "}
              <button type="button" className="underline" onClick={reload}>
                Try again
              </button>
            </AlertDescription>
          </Alert>
        ) : !versions ? (
          <Skeleton className="h-56" />
        ) : versions.length === 0 ? (
          <div className="rounded-lg border bg-card p-6 text-center text-sm text-muted-foreground">
            No report template has been uploaded yet. Upload Fabrikam&apos;s Word template above to create v1.
          </div>
        ) : (
          <VersionsTable
            versions={versions}
            loadingEditId={loadingEditId}
            disableEdit={mode.kind === "parsing"}
            onEdit={openEditRules}
            onReactivate={setToReactivate}
            onReportError={reportError}
          />
        )}
        <p className="text-xs text-muted-foreground">
          Reports keep the template they were made with. Regenerating a report uses the active template.
        </p>
      </div>

      <AlertDialog
        open={toReactivate !== null}
        onOpenChange={(open) => {
          if (!open && !reactivating) {
            setToReactivate(null);
            setReactivateError(null);
          }
        }}
      >
        <AlertDialogContent className="sm:max-w-[480px]">
          <AlertDialogHeader className="text-left">
            <AlertDialogTitle className="text-lg">
              Make v{toReactivate?.versionNumber} the active template?
            </AlertDialogTitle>
            <AlertDialogDescription>
              New reports and regenerated reports will use v{toReactivate?.versionNumber}. Reports that already exist
              stay as they are.
            </AlertDialogDescription>
          </AlertDialogHeader>
          {reactivateError && (
            <p role="alert" className="text-xs text-danger">
              {reactivateError}
            </p>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={reactivating}>Cancel</AlertDialogCancel>
            <Button
              disabled={reactivating}
              onClick={async () => {
                if (!toReactivate) return;
                setReactivating(true);
                setReactivateError(null);
                try {
                  await reactivateTemplate(toReactivate.id);
                  toast.success(
                    `v${toReactivate.versionNumber} is active. Existing reports keep their version until regenerated.`,
                  );
                  setToReactivate(null);
                  reload();
                } catch (error) {
                  setReactivateError(reportError(error));
                } finally {
                  setReactivating(false);
                }
              }}
            >
              {reactivating && <Loader2 className="animate-spin" />}
              Make v{toReactivate?.versionNumber} active
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </AppShell>
  );
}

function VersionsTable({
  versions,
  loadingEditId,
  disableEdit,
  onEdit,
  onReactivate,
  onReportError,
}: {
  versions: TemplateVersion[];
  loadingEditId: string | null;
  disableEdit: boolean;
  onEdit: (v: TemplateVersion) => void;
  onReactivate: (v: TemplateVersion) => void;
  onReportError: (error: unknown) => string;
}) {
  const [downloadingIds, setDownloadingIds] = useState<Set<string>>(new Set());
  const [failedDownloads, setFailedDownloads] = useState<Set<string>>(new Set());

  const handleDownload = async (v: TemplateVersion) => {
    setDownloadingIds((prev) => new Set(prev).add(v.id));
    setFailedDownloads((prev) => {
      const next = new Set(prev);
      next.delete(v.id);
      return next;
    });
    try {
      await downloadTemplateFile(v.id, versionedDownloadName(v.fileName, v.versionNumber));
    } catch (error) {
      onReportError(error);
      setFailedDownloads((prev) => new Set(prev).add(v.id));
    } finally {
      setDownloadingIds((prev) => {
        const next = new Set(prev);
        next.delete(v.id);
        return next;
      });
    }
  };

  return (
    <div className="overflow-hidden rounded-lg border bg-card">
      <Table className="w-full table-fixed">
        <TableHeader>
          <TableRow className="bg-background hover:bg-background">
            <TableHead className="w-[136px] pl-4">Version</TableHead>
            <TableHead>Template file</TableHead>
            <TableHead className="w-[176px]">Created by</TableHead>
            <TableHead className="w-20 text-right">Reports</TableHead>
            <TableHead className="w-[152px] px-3 text-right">
              <span className="sr-only">Actions</span>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {versions.map((v) => {
            const downloading = downloadingIds.has(v.id);
            const downloadFailed = failedDownloads.has(v.id);
            const isLoadingEdit = loadingEditId === v.id;
            const editBlocked = disableEdit || isLoadingEdit;
            return (
              <TableRow key={v.id} className="hover:bg-transparent">
                <TableCell className="py-3 pl-4 align-top">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium">v{v.versionNumber}</span>
                    {v.status === "active" ? (
                      <Badge tone="success" dot>
                        Active
                      </Badge>
                    ) : (
                      <Badge tone="neutral">Archived</Badge>
                    )}
                  </div>
                </TableCell>
                <TableCell className="py-3 align-top">
                  <div className="min-w-0">
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <span className="flex min-w-0 items-center gap-2">
                          <FileIcon type="docx" />
                          <span className="truncate text-sm">{v.fileName}</span>
                        </span>
                      </TooltipTrigger>
                      <TooltipContent>{v.fileName}</TooltipContent>
                    </Tooltip>
                    <p className="mt-0.5 truncate text-xs text-muted-foreground">
                      {plural(v.fieldCount, "field")}
                      {v.derivedFromVersion ? ` · Rules edited from v${v.derivedFromVersion}` : ""}
                    </p>
                  </div>
                </TableCell>
                <TableCell className="py-3 align-top">
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <p className="truncate text-[13px]">{v.createdByEmail || v.uploadedByName}</p>
                    </TooltipTrigger>
                    <TooltipContent>{v.createdByEmail || v.uploadedByName}</TooltipContent>
                  </Tooltip>
                  <p className="mt-0.5 text-xs text-muted-foreground">{formatDate(v.createdAt)}</p>
                </TableCell>
                <TableCell className="py-3 text-right align-top tabular-nums text-muted-foreground">
                  {v.reportCount}
                </TableCell>
                <TableCell className="px-3 py-3 text-right align-top">
                  <div className="flex items-center justify-end gap-1">
                    {v.status === "active" ? (
                      disableEdit ? (
                        <Tooltip>
                          <TooltipTrigger asChild>
                            <span className="inline-flex">
                              <Button variant="outline" size="sm" disabled>
                                Edit rules
                              </Button>
                            </span>
                          </TooltipTrigger>
                          <TooltipContent>Finish or cancel the template draft first</TooltipContent>
                        </Tooltip>
                      ) : (
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={editBlocked}
                          onClick={() => onEdit(v)}
                        >
                          {isLoadingEdit && <Loader2 className="animate-spin" />}
                          Edit rules
                        </Button>
                      )
                    ) : (
                      <Button variant="outline" size="sm" onClick={() => onReactivate(v)}>
                        Reactivate
                      </Button>
                    )}

                    <Tooltip>
                      <TooltipTrigger asChild>
                        <Button
                          variant="ghost"
                          size="icon"
                          className={cn("size-[30px]", downloadFailed && "text-danger")}
                          aria-label={`Download v${v.versionNumber} .docx`}
                          disabled={downloading}
                          onClick={() => handleDownload(v)}
                        >
                          {downloading ? (
                            <Loader2 className="size-4 animate-spin" strokeWidth={1.8} />
                          ) : (
                            <Download className="size-4" strokeWidth={1.8} />
                          )}
                        </Button>
                      </TooltipTrigger>
                      <TooltipContent>
                        {downloadFailed ? "Couldn't download. Try again." : "Download .docx"}
                      </TooltipContent>
                    </Tooltip>
                  </div>
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}

/** State G. */
function ReadingTemplate({ fileName, activeVersion }: { fileName: string; activeVersion?: number }) {
  return (
    <div className="rounded-lg border bg-card p-6" aria-busy>
      <p className="text-[13px] text-muted-foreground" aria-live="polite">
        Reading &quot;{fileName}&quot;…{" "}
        {activeVersion ? `finding fields and matching them to v${activeVersion}.` : "finding fields."}
      </p>
      <div className="mt-5 space-y-5">
        {[0, 1, 2, 3].map((row) => (
          <div key={row} className="flex gap-4">
            <Skeleton className="h-4 w-44" />
            <Skeleton className="h-4 w-56" />
            <Skeleton className="h-4 w-36" />
          </div>
        ))}
      </div>
    </div>
  );
}

/** State F: the active template is unchanged. */
function UploadError({ message, onFile }: { message: string; onFile: (file: File) => void }) {
  const picker = useFilePicker({ accept: ".docx", onFiles: ([file]) => file && onFile(file) });
  return (
    <div className="space-y-4 rounded-lg border bg-card p-6">
      <Alert className="border-danger-border bg-danger-bg text-danger">
        <TriangleAlert strokeWidth={1.8} />
        <AlertDescription className="text-danger">{message}</AlertDescription>
      </Alert>
      <Button onClick={picker.open}>
        <Upload strokeWidth={1.8} />
        Choose another file
      </Button>
      {picker.input}
    </div>
  );
}
