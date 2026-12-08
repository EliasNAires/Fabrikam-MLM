import { notFound } from "next/navigation";
import { PositionScreen } from "@/components/position/position-screen";

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export default async function PositionPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!UUID_RE.test(id)) {
    notFound();
  }
  return <PositionScreen positionId={id} />;
}
