export default function StatCard({
  label,
  value,
  sub,
  accent,
}: {
  label: string;
  value: string;
  sub?: string;
  accent?: "green" | "red" | "yellow";
}) {
  const color =
    accent === "green"
      ? "text-bn-green"
      : accent === "red"
        ? "text-bn-red"
        : accent === "yellow"
          ? "text-bn-yellow"
          : "text-bn-text";
  return (
    <div className="card p-4">
      <div className="text-xs uppercase tracking-wide text-bn-muted">{label}</div>
      <div className={`mt-1 font-mono text-2xl font-semibold ${color}`}>{value}</div>
      {sub && <div className="mt-1 text-xs text-bn-muted">{sub}</div>}
    </div>
  );
}
