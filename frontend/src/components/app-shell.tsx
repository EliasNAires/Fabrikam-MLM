"use client";

import { Briefcase, Layers, LogOut, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Fragment, useEffect } from "react";
import { useSession } from "@/components/session";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { listPositions } from "@/lib/data";
import { initials } from "@/lib/format";
import { loginUrlWithNext } from "@/lib/navigation";
import { guardNavigation } from "@/lib/use-leave-guard";
import type { User } from "@/lib/types";
import { cn } from "@/lib/utils";

export interface Crumb {
  label: string;
  href?: string;
}

/** Sidebar + top bar around every signed-in screen. */
export function AppShell({
  breadcrumbs,
  skipPositionCountFetch = false,
  children,
}: {
  breadcrumbs: Crumb[];
  /** Set by PositionsScreen, which already loads the positions list and syncs the count. */
  skipPositionCountFetch?: boolean;
  children: React.ReactNode;
}) {
  const { user, expired, positionCount, setPositionCount, signOut, reportError } = useSession();

  useEffect(() => {
    if (skipPositionCountFetch || positionCount !== undefined || !setPositionCount) return;
    let active = true;
    listPositions()
      .then((positions) => {
        if (active) setPositionCount(positions.length);
      })
      .catch((error) => {
        if (!active) return;
        reportError(error);
      });
    return () => {
      active = false;
    };
  }, [positionCount, reportError, setPositionCount, skipPositionCountFetch]);

  return (
    <div className="flex min-h-dvh">
      <AppSidebar
        user={user}
        positionCount={positionCount}
        onSignOut={() => guardNavigation(() => void signOut())}
      />
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center border-b bg-card px-6 xl:px-8">
          <nav aria-label="Breadcrumb" className="min-w-0">
            <ol className="flex min-w-0 items-center gap-2 text-[13px]">
              {breadcrumbs.map((crumb, index) => (
                <Fragment key={`${index}-${crumb.label}`}>
                  {index > 0 && <li aria-hidden className="shrink-0 text-muted-foreground">/</li>}
                  <li className={crumb.href ? "shrink-0" : "min-w-0"}>
                    {crumb.href ? (
                      <Link href={crumb.href} className="text-muted-foreground hover:text-foreground">
                        {crumb.label}
                      </Link>
                    ) : (
                      <span
                        aria-current="page"
                        className="block max-w-[32rem] truncate font-medium"
                        title={crumb.label}
                      >
                        {crumb.label}
                      </span>
                    )}
                  </li>
                </Fragment>
              ))}
            </ol>
          </nav>
        </header>
        <main className="@container min-w-0 flex-1 px-6 pt-7 pb-10 xl:px-8">
          {expired ? <SessionExpired /> : children}
        </main>
      </div>
    </div>
  );
}

export function AppSidebar({
  user,
  positionCount,
  onSignOut,
}: {
  user: User;
  positionCount?: number;
  onSignOut: () => void;
}) {
  const pathname = usePathname();
  const onTemplates = pathname.startsWith("/templates");
  return (
    <aside className="sticky top-0 flex h-screen w-52 shrink-0 flex-col border-r bg-background px-3 py-5 xl:w-60">
      <Brand className="px-2" />
      <p className="mt-8 px-2.5 text-xs text-muted-foreground">Workspace</p>
      <nav aria-label="Main" className="mt-1.5 flex flex-col gap-1">
        <NavItem href="/" icon={Briefcase} label="Positions" count={positionCount} active={!onTemplates} />
        {user.role === "manager" && (
          <NavItem href="/templates" icon={Layers} label="Report templates" active={onTemplates} />
        )}
      </nav>
      <div className="mt-auto flex items-center gap-2.5 border-t px-2 pt-4">
        <Avatar className="size-8 shrink-0">
          <AvatarFallback className="bg-primary-soft text-xs font-semibold text-primary">
            {initials(user.name)}
          </AvatarFallback>
        </Avatar>
        <div className="min-w-0 flex-1">
          <p className="truncate text-[13px] font-medium" title={user.name}>
            {user.name}
          </p>
          <p className="text-xs text-muted-foreground">{user.role === "manager" ? "Manager" : "Consultant"}</p>
        </div>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button variant="ghost" size="icon-sm" aria-label="Sign out" onClick={onSignOut}>
              <LogOut className="text-subtle-foreground" strokeWidth={1.8} />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Sign out</TooltipContent>
        </Tooltip>
      </div>
    </aside>
  );
}

function NavItem({
  href,
  icon: Icon,
  label,
  count,
  active,
}: {
  href: string;
  icon: typeof Briefcase;
  label: string;
  count?: number;
  active: boolean;
}) {
  return (
    <Link
      href={href}
      aria-current={active ? "page" : undefined}
      className={cn(
        "flex h-9 items-center gap-2.5 rounded-md px-2.5 text-sm",
        active ? "bg-muted font-medium text-foreground" : "text-muted-foreground hover:bg-muted/60 hover:text-foreground",
      )}
    >
      <Icon className="size-4 shrink-0" strokeWidth={1.8} aria-hidden />
      <span className="flex-1 truncate">{label}</span>
      {count !== undefined && <span className="text-xs text-muted-foreground tabular-nums">{count}</span>}
    </Link>
  );
}

export function Brand({ className }: { className?: string }) {
  return (
    <div className={cn("flex items-center gap-2.5", className)}>
      <span className="flex size-7 shrink-0 items-center justify-center rounded-md bg-primary text-sm font-semibold text-primary-foreground">
        F
      </span>
      <div className="min-w-0 leading-tight">
        <p className="text-sm font-semibold">Fabrikam</p>
        <p className="text-xs text-muted-foreground">Candidate reports</p>
      </div>
    </div>
  );
}

/** State L: any 401 replaces the screen with this prompt. Nothing saved was changed. */
function SessionExpired() {
  const pathname = usePathname();
  const search = typeof window !== "undefined" ? window.location.search : "";
  return (
    <div className="max-w-xl space-y-4">
      <Alert className="border-warning-border bg-warning-bg text-warning">
        <TriangleAlert strokeWidth={1.8} />
        <AlertDescription className="text-warning">
          Your session expired. Sign in again to continue. Files that were still processing in this tab weren&apos;t
          saved.
        </AlertDescription>
      </Alert>
      <Button asChild>
        <Link href={loginUrlWithNext(pathname, search)}>Sign in again</Link>
      </Button>
    </div>
  );
}
