import DashboardClient from "./DashboardClient";

// 总览改为客户端拉 bootstrap，避免 SSR 等交易所余额时导航“卡住无反应”
export default function DashboardPage() {
  return <DashboardClient initialBootstrap={null} />;
}
