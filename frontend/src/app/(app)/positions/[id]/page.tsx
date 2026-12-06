import { PositionScreen } from "@/components/position/position-screen";

export default async function PositionPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <PositionScreen positionId={id} />;
}
