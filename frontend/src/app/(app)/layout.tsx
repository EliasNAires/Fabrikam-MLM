import { SessionProvider } from "@/components/session";

/** Every screen in this group needs a signed-in user. */
export default function SignedInLayout({ children }: { children: React.ReactNode }) {
  return <SessionProvider>{children}</SessionProvider>;
}
