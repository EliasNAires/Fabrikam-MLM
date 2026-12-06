"use client"

import { CircleCheckIcon } from "lucide-react"
import { Toaster as Sonner, type ToasterProps } from "sonner"

// Success confirmations only (errors stay inline). Dark toast as in the design (state K).
const Toaster = (props: ToasterProps) => {
  return (
    <Sonner
      theme="light"
      position="bottom-right"
      className="toaster group"
      icons={{ success: <CircleCheckIcon className="size-4" strokeWidth={1.8} /> }}
      toastOptions={{
        classNames: {
          toast: "!bg-foreground !text-background !border-foreground !text-[13px] !shadow-lg",
        },
      }}
      style={{ "--border-radius": "var(--radius-lg)" } as React.CSSProperties}
      {...props}
    />
  )
}

export { Toaster }
