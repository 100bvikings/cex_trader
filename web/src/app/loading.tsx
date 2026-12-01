export default function Loading() {
  return (
    <div className="animate-pulse space-y-6">
      <div className="space-y-2">
        <div className="h-8 w-24 rounded bg-bn-panel" />
        <div className="h-4 w-48 max-w-[70vw] rounded bg-bn-bg" />
      </div>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="card h-40 bg-bn-panel/50 sm:col-span-2" />
        <div className="card h-40 bg-bn-panel/50" />
        <div className="card h-40 bg-bn-panel/50" />
      </div>
    </div>
  );
}
