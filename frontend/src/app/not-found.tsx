import Link from "next/link";
import { Brand } from "@/components/app-shell";
import { Button } from "@/components/ui/button";

export default function NotFound() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-muted px-4">
      <section className="w-full max-w-[400px] rounded-lg border bg-card p-8 shadow-sm">
        <Brand />
        <h1 className="mt-6 text-lg font-semibold">Page not found</h1>
        <p className="mt-1 text-[13px] text-muted-foreground">
          The page you requested doesn&apos;t exist or may have been moved.
        </p>
        <Button asChild className="mt-6 w-full">
          <Link href="/">Back to Fabrikam</Link>
        </Button>
      </section>
    </main>
  );
}
