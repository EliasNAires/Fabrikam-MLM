// Small shared pieces of the Fabrikam kit that have no shadcn counterpart.
"use client";

import type { LucideIcon } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { StatusView } from "@/lib/status";
import { cn } from "@/lib/utils";

export function StatusBadge({ view }: { view: StatusView }) {
  return (
    <Badge tone={view.tone} dot={view.dot}>
      {view.label}
    </Badge>
  );
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description: React.ReactNode;
  actions?: React.ReactNode;
}) {
  return (
    <div className="flex items-end justify-between gap-6">
      <div className="min-w-0">
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        <p className="mt-0.5 text-sm text-muted-foreground">{description}</p>
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}

/** Positions screen only. */
export function StatCard({ label, value, hint, icon: Icon }: { label: string; value: number; hint: string; icon: LucideIcon }) {
  return (
    <Card className="gap-0 rounded-lg px-5 py-5 shadow-none">
      <p className="flex items-center gap-1.5 text-[13px] text-muted-foreground">
        <Icon className="size-3.5 text-subtle-foreground" strokeWidth={1.8} aria-hidden />
        {label}
      </p>
      <p className="mt-1 text-[28px] leading-9 font-semibold">{value}</p>
      <p className="mt-1.5 text-xs text-muted-foreground">{hint}</p>
    </Card>
  );
}

/** Two-option segmented control (Keep blank / Remove line, Keep section / Remove section). */
export function SegmentedControl<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: [{ value: T; label: string }, { value: T; label: string }];
  onChange: (value: T) => void;
}) {
  return (
    <ToggleGroup
      type="single"
      aria-label={label}
      value={value}
      onValueChange={(next) => next && onChange(next as T)}
      className="gap-0 rounded-md bg-muted p-0.5"
    >
      {options.map((option) => (
        <ToggleGroupItem
          key={option.value}
          value={option.value}
          className="h-7 rounded-[5px] px-3 text-[13px] font-normal text-muted-foreground hover:bg-transparent data-[state=on]:bg-card data-[state=on]:font-medium data-[state=on]:text-foreground data-[state=on]:shadow-xs"
        >
          {option.label}
        </ToggleGroupItem>
      ))}
    </ToggleGroup>
  );
}

const EMPTY_ICON_TONE = {
  primary: "bg-primary-soft text-primary",
  muted: "bg-muted text-muted-foreground",
  danger: "bg-danger-bg text-danger",
} as const;

/** Shared empty, not-found, error, and restricted state block (spec §8 & §10). */
export function EmptyState({
  icon: Icon,
  iconTone = "primary",
  headingAs = "h2",
  title,
  body,
  actions,
  footer,
  className,
}: {
  icon: LucideIcon;
  iconTone?: keyof typeof EMPTY_ICON_TONE;
  headingAs?: "h1" | "h2";
  title: string;
  body: string;
  actions?: React.ReactNode;
  footer?: React.ReactNode;
  className?: string;
}) {
  const Heading = headingAs;
  return (
    <div className={cn("flex flex-col items-center py-16 text-center", className)}>
      <div className={cn("grid size-10 place-items-center rounded-full", EMPTY_ICON_TONE[iconTone])}>
        <Icon className="size-4" strokeWidth={1.8} aria-hidden />
      </div>
      <Heading className="mt-4 text-lg font-semibold">{title}</Heading>
      <p className="mt-1 max-w-sm text-sm text-muted-foreground">{body}</p>
      {actions && <div className="mt-5 flex flex-wrap items-center justify-center gap-2">{actions}</div>}
      {footer && <div className="mt-2.5 text-xs text-muted-foreground">{footer}</div>}
    </div>
  );
}

/** Single-line truncated text that opens a Radix Tooltip only when actually overflowed. */
export function TruncatedText({
  text,
  className,
}: {
  text: string;
  className?: string;
}) {
  return (
    <TruncatedTooltip text={text}>
      <span title={text} className={cn("block truncate", className)}>
        {text}
      </span>
    </TruncatedTooltip>
  );
}

/** Wraps a truncated inline/block trigger (Link, button, span) so a Radix Tooltip opens only when clipped. */
export function TruncatedTooltip({
  text,
  children,
}: {
  text: string;
  children: React.ReactElement<{
    title?: string;
    onMouseEnter?: React.MouseEventHandler<HTMLElement>;
    onFocus?: React.FocusEventHandler<HTMLElement>;
  }>;
}) {
  const [truncated, setTruncated] = useState(false);

  const checkOverflow = (el: HTMLElement) => {
    setTruncated(el.scrollWidth > el.clientWidth);
  };

  return (
    <Tooltip open={truncated ? undefined : false}>
      <TooltipTrigger
        asChild
        onMouseEnter={(e) => checkOverflow(e.currentTarget)}
        onFocus={(e) => checkOverflow(e.currentTarget)}
      >
        {children}
      </TooltipTrigger>
      <TooltipContent className="max-w-xs break-words">{text}</TooltipContent>
    </Tooltip>
  );
}
