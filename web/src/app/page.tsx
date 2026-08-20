import DashboardClient, { DashboardBootstrap } from "./DashboardClient";
import { serverApiFetch } from "@/lib/serverApi";

export default async function DashboardPage() {
  const initialBootstrap = await serverApiFetch<DashboardBootstrap>(
    "/api/dashboard/bootstrap?alerts_limit=20&trades_limit=20"
  );
  return <DashboardClient initialBootstrap={initialBootstrap} />;
}
