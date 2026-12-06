export default async function PositionDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return (
    <main className="p-8">
      <h1 className="text-2xl font-semibold">Position {id}</h1>
      <p className="mt-2 text-sm text-neutral-600">Position workspace placeholder.</p>
    </main>
  );
}
