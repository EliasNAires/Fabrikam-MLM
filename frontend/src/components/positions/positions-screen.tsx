"use client";

import { Briefcase, Check, ChevronRight, Plus, RefreshCw, Search, TriangleAlert, Users } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useState } from "react";
import { toast } from "sonner";
import { AppShell } from "@/components/app-shell";
import { EmptyState, PageHeader, StatCard, TruncatedText, TruncatedTooltip } from "@/components/kit";
import { NewPositionDialog } from "@/components/positions/new-position-dialog";
import { useSession } from "@/components/session";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { createPosition, listPositions } from "@/lib/data";
import { formatDate, initials, plural } from "@/lib/format";
import type { PositionSummary } from "@/lib/types";
import { useDocumentTitle } from "@/lib/use-document-title";
import { useResource } from "@/lib/use-resource";

const WEEK_MS = 7 * 24 * 60 * 60 * 1000;

/** Screen 01 (+ 02 New position, state C first run). */
export function PositionsScreen() {
  const router = useRouter();
  const { reportError, setPositionCount } = useSession();
  const handleLoaded = useCallback(
    (loaded: PositionSummary[]) => {
      setPositionCount?.(loaded.length);
    },
    [setPositionCount],
  );
  const { data: positions, error: loadError, reload } = useResource(listPositions, reportError, handleLoaded);
  const [now] = useState(() => Date.now());
  const [query, setQuery] = useState("");
  const [creating, setCreating] = useState(false);

  useDocumentTitle("Positions");

  const create = async (input: { jobTitle: string; hiringCompany: string }) => {
    try {
      const position = await createPosition(input);
      setPositionCount?.(undefined);
      toast.success(`Position "${position.jobTitle}" created`);
      router.push(`/positions/${position.id}`);
      return null;
    } catch (error) {
      return reportError(error);
    }
  };

  const newPositionButton = (
    <Button onClick={() => setCreating(true)}>
      <Plus strokeWidth={1.8} />
      New position
    </Button>
  );

  return (
    <AppShell breadcrumbs={[{ label: "Positions" }]} skipPositionCountFetch>
      <PageHeader
        title="Positions"
        description="Every open search and its candidate reports. Visible to the whole team."
        actions={positions && positions.length > 0 ? newPositionButton : undefined}
      />
      <div className="mt-5">
        {loadError ? (
          <div className="max-w-xl space-y-4">
            <Alert className="border-danger-border bg-danger-bg text-danger">
              <TriangleAlert strokeWidth={1.8} />
              <AlertDescription className="text-danger">We couldn&apos;t load the positions. {loadError}</AlertDescription>
            </Alert>
            <Button variant="outline" onClick={reload}>
              <RefreshCw strokeWidth={1.8} />
              Try again
            </Button>
          </div>
        ) : !positions ? (
          <div className="space-y-5">
            <div className="grid grid-cols-3 gap-4">
              {[0, 1, 2].map((i) => (
                <Skeleton key={i} className="h-[118px]" />
              ))}
            </div>
            <Skeleton className="h-72" />
          </div>
        ) : positions.length === 0 ? (
          <FirstRun action={newPositionButton} />
        ) : (
          <PositionsOverview
            positions={positions}
            now={now}
            query={query}
            onQuery={setQuery}
            onOpen={(id) => router.push(`/positions/${id}`)}
          />
        )}
      </div>
      <NewPositionDialog open={creating} onOpenChange={setCreating} onCreate={create} />
    </AppShell>
  );
}

function PositionsOverview({
  positions,
  now,
  query,
  onQuery,
  onOpen,
}: {
  positions: PositionSummary[];
  now: number;
  query: string;
  onQuery: (query: string) => void;
  onOpen: (id: string) => void;
}) {
  const needle = query.trim().toLowerCase();
  const visible = positions.filter(
    (p) => p.jobTitle.toLowerCase().includes(needle) || p.hiringCompany.toLowerCase().includes(needle),
  );
  const createdThisWeek = positions.filter((p) => now - Date.parse(p.createdAt) < WEEK_MS).length;
  const candidates = positions.reduce((sum, p) => sum + p.candidateCount, 0);
  const ready = positions.reduce((sum, p) => sum + p.readyCount, 0);

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-3 gap-4">
        <StatCard icon={Briefcase} label="Open positions" value={positions.length} hint={`${createdThisWeek} created this week`} />
        <StatCard icon={Users} label="Candidates" value={candidates} hint="across all positions" />
        <StatCard icon={Check} label="Reports ready" value={ready} hint="ready to download" />
      </div>

      <div className="overflow-hidden rounded-lg border bg-card">
        <div className="flex items-center justify-between gap-4 border-b p-4">
          <div className="relative w-80 max-w-full">
            <Search className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-subtle-foreground" strokeWidth={1.8} aria-hidden />
            <Input
              aria-label="Filter by job title or company"
              placeholder="Filter by job title or company"
              className="pl-9"
              value={query}
              onChange={(e) => onQuery(e.target.value)}
            />
          </div>
          <p className="shrink-0 text-xs text-muted-foreground">{plural(visible.length, "position")} · newest first</p>
        </div>
        <Table className="w-full table-fixed">
          <colgroup>
            <col />
            <col className="w-[20%]" />
            <col className="w-[96px]" />
            <col className="w-[120px]" />
            <col className="w-[56px] @min-[1100px]:w-[176px]" />
            <col className="hidden w-[152px] @min-[960px]:table-column" />
            <col className="w-[48px]" />
          </colgroup>
          <TableHeader>
            <TableRow className="bg-background hover:bg-background">
              <TableHead className="px-4">Position</TableHead>
              <TableHead className="px-3">Hiring company</TableHead>
              <TableHead className="px-3">Candidates</TableHead>
              <TableHead className="px-3">Reports</TableHead>
              <TableHead className="px-3">
                <span className="sr-only @min-[1100px]:not-sr-only">Created by</span>
              </TableHead>
              <TableHead className="hidden px-3 @min-[960px]:table-cell">Created</TableHead>
              <TableHead className="px-3">
                <span className="sr-only">Open</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {visible.map((p) => (
              <TableRow key={p.id} className="cursor-pointer hover:bg-muted/50" onClick={() => onOpen(p.id)}>
                <TableCell className="px-4 py-3 font-medium">
                  <TruncatedTooltip text={p.jobTitle}>
                    <Link
                      href={`/positions/${p.id}`}
                      className="block truncate hover:underline"
                      title={p.jobTitle}
                      onClick={(e) => e.stopPropagation()}
                    >
                      {p.jobTitle}
                    </Link>
                  </TruncatedTooltip>
                </TableCell>
                <TableCell className="px-3 text-muted-foreground">
                  <TruncatedText text={p.hiringCompany} />
                </TableCell>
                <TableCell className="px-3 tabular-nums">{p.candidateCount}</TableCell>
                <TableCell className="px-3">
                  {p.candidateCount === 0 ? (
                    <Badge tone="neutral">No CVs yet</Badge>
                  ) : (
                    <Badge tone={p.readyCount === p.candidateCount ? "success" : "info"}>
                      {p.readyCount} of {p.candidateCount} ready
                    </Badge>
                  )}
                </TableCell>
                <TableCell className="px-3">
                  <span className="flex min-w-0 items-center gap-2">
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <Avatar className="size-[22px] shrink-0">
                          <AvatarFallback className="bg-primary-soft text-[10px] font-semibold text-primary">
                            {initials(p.createdByName)}
                          </AvatarFallback>
                        </Avatar>
                      </TooltipTrigger>
                      <TooltipContent>{p.createdByName}</TooltipContent>
                    </Tooltip>
                    <span className="hidden truncate @min-[1100px]:inline" title={p.createdByName}>
                      {p.createdByName}
                    </span>
                  </span>
                </TableCell>
                <TableCell className="hidden px-3 text-muted-foreground @min-[960px]:table-cell">
                  {formatDate(p.createdAt)}
                </TableCell>
                <TableCell className="px-3 pr-4 text-right">
                  <ChevronRight aria-hidden className="ml-auto size-4 text-subtle-foreground" strokeWidth={1.8} />
                </TableCell>
              </TableRow>
            ))}
            {visible.length === 0 && (
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={7} className="h-24 text-center text-sm text-muted-foreground">
                  <span>No positions match &quot;{query}&quot;.</span>
                  <Button variant="ghost" size="sm" className="ml-2" onClick={() => onQuery("")}>
                    Clear search
                  </Button>
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}

/** State C: no positions yet. */
function FirstRun({ action }: { action: React.ReactNode }) {
  return (
    <EmptyState
      icon={Briefcase}
      iconTone="primary"
      headingAs="h2"
      title="No positions yet"
      body="Create a position for each search. Its CVs and reports stay together."
      actions={action}
      footer="Everyone on the team will see it"
      className="rounded-lg border border-dashed bg-card px-6"
    />
  );
}
