"use client";

import { TriangleAlert, Upload } from "lucide-react";
import { useState } from "react";
import { useFilePicker } from "@/components/file-picker";
import { toast } from "sonner";
import { AppShell } from "@/components/app-shell";
import { Dropzone } from "@/components/dropzone";
import { FileIcon } from "@/components/file-icon";
import { PageHeader } from "@/components/kit";
import { useSession } from "@/components/session";
import { ReviewConfirm } from "@/components/templates/review-confirm";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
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
import { confirmTemplateDraft, listTemplates, reactivateTemplate, TemplateParseError, uploadTemplate } from "@/lib/data";
import { formatDate, plural } from "@/lib/format";
import type { TemplateDraft, TemplateVersion } from "@/lib/types";
import { useLeaveGuard } from "@/lib/use-leave-guard";
import { useResource } from "@/lib/use-resource";

type UploadState =
  | { kind: "idle" }
  | { kind: "parsing"; fileName: string }
  | { kind: "error"; message: string }
  | { kind: "draft"; draft: TemplateDraft };

/** Screens 08, 08b and 09, plus states F (parse error) and G (reading the template). */
export function TemplatesScreen() {
  const { user } = useSession();
  if (user.role !== "manager") {
    return (
      <AppShell breadcrumbs={[{ label: "Report templates" }]}>
        <p className="text-sm text-muted-foreground">Only Managers can change the report template.</p>
      </AppShell>
    );
  }
  return <ManageTemplates />;
}

function ManageTemplates() {
  const { reportError } = useSession();
  const { data: versions, error: loadError, reload } = useResource(listTemplates, reportError);
  const [actionError, setActionError] = useState<string | null>(null);
  const [upload, setUpload] = useState<UploadState>({ kind: "idle" });
  const [toReactivate, setToReactivate] = useState<TemplateVersion | null>(null);

  // The draft only lives in this tab until it's confirmed.
  useLeaveGuard(upload.kind === "draft", "Leave this page? The template draft isn't saved and will be lost.");

  const active = versions?.find((v) => v.status === "active");

  const parse = async (file: File) => {
    setUpload({ kind: "parsing", fileName: file.name });
    try {
      setUpload({ kind: "draft", draft: await uploadTemplate(file) });
    } catch (error) {
      setUpload({ kind: "error", message: error instanceof TemplateParseError ? error.message : reportError(error) });
    }
  };

  if (upload.kind === "draft") {
    return (
      <AppShell breadcrumbs={[{ label: "Report templates", href: "/templates" }, { label: `v${upload.draft.versionNumber} draft` }]}>
        <ReviewConfirm
          draft={upload.draft}
          onCancel={() => setUpload({ kind: "idle" })}
          onConfirm={async (draft) => {
            let version;
            try {
              version = await confirmTemplateDraft(draft);
            } catch (error) {
              throw new Error(reportError(error));
            }
            setUpload({ kind: "idle" });
            toast.success(`Template v${version.versionNumber} is now active`);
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
        {upload.kind === "parsing" && <ReadingTemplate fileName={upload.fileName} activeVersion={active?.versionNumber} />}
        {upload.kind === "error" && <UploadError message={upload.message} onFile={parse} />}
        {upload.kind === "idle" && (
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
        ) : (
          <VersionsTable versions={versions} onReactivate={setToReactivate} />
        )}
        <p className="text-xs text-muted-foreground">
          Reports keep the template they were made with. Regenerating a report uses the active template.
        </p>
      </div>

      <AlertDialog open={toReactivate !== null} onOpenChange={(open) => !open && setToReactivate(null)}>
        <AlertDialogContent className="sm:max-w-[480px]">
          <AlertDialogHeader className="text-left">
            <AlertDialogTitle className="text-lg">Make v{toReactivate?.versionNumber} the active template?</AlertDialogTitle>
            <AlertDialogDescription>
              New reports and regenerated reports will use v{toReactivate?.versionNumber}. Reports that already exist
              stay as they are.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={async () => {
                if (!toReactivate) return;
                try {
                  await reactivateTemplate(toReactivate.id);
                  toast.success(`Template v${toReactivate.versionNumber} is now active`);
                  reload();
                } catch (error) {
                  setActionError(reportError(error));
                }
              }}
            >
              Make v{toReactivate?.versionNumber} active
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </AppShell>
  );
}

function VersionsTable({ versions, onReactivate }: { versions: TemplateVersion[]; onReactivate: (v: TemplateVersion) => void }) {
  return (
    <div className="overflow-hidden rounded-lg border bg-card">
      <Table>
        <TableHeader>
          <TableRow className="bg-background hover:bg-background">
            <TableHead className="pl-4">Version</TableHead>
            <TableHead>Status</TableHead>
            <TableHead>File</TableHead>
            <TableHead>Fields</TableHead>
            <TableHead>Reports</TableHead>
            <TableHead>Uploaded by</TableHead>
            <TableHead>
              <span className="sr-only">Actions</span>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {versions.map((v) => (
            <TableRow key={v.id} className="hover:bg-transparent">
              <TableCell className="py-3 pl-4 font-semibold">v{v.versionNumber}</TableCell>
              <TableCell>
                {v.status === "active" ? (
                  <Badge tone="success" dot>
                    Active
                  </Badge>
                ) : (
                  <Badge tone="neutral">Archived</Badge>
                )}
              </TableCell>
              <TableCell>
                <span className="flex items-center gap-2.5">
                  <FileIcon type="docx" />
                  {v.fileName}
                </span>
              </TableCell>
              <TableCell className="text-muted-foreground">{plural(v.fieldCount, "field")}</TableCell>
              <TableCell className="text-muted-foreground">{v.reportCount > 0 ? plural(v.reportCount, "report") : "—"}</TableCell>
              <TableCell>
                <p className="text-[13px]">{v.uploadedByName}</p>
                <p className="text-xs text-muted-foreground">{formatDate(v.createdAt)}</p>
              </TableCell>
              <TableCell className="pr-4 text-right">
                {v.status === "active" ? (
                  <span className="text-xs text-muted-foreground">Used for new reports</span>
                ) : (
                  <Button variant="outline" size="sm" onClick={() => onReactivate(v)}>
                    Reactivate
                  </Button>
                )}
              </TableCell>
            </TableRow>
          ))}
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
        Reading &quot;{fileName}&quot;… finding fields and matching them to v{activeVersion}.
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
