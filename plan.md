# Dashboard 性能优化与 API 独立部署 — 实施计划

> 版本：v1.0  
> 创建：2026-08-20  
> 关联设计：[design.md §20](design.md#20-dashboard-性能与-api-独立部署v18)  
> 原则：**先文档、后代码、分 Phase 交付**；每 Phase 可独立上线验证。

---

## 1. 目标

解决 Dashboard「页面加载慢」问题，**不更换开发语言**（Python + TypeScript 保持）。

| # | 优化项 | 一句话 |
|---|--------|--------|
| 1 | Shell 非阻塞 | 先出导航 + skeleton，auth 后台验 |
| 2 | Bootstrap 接口 | 总览 1 次请求拿 summary + 最近 alerts/trades |
| 3 | 图表渐进加载 | K 线先出，指标/markers 异步 |
| 4 | 重接口线程池 | `asyncio.to_thread` 避免阻塞 |
| 5 | 行情 SQL 分页 | 禁止全表拉取再 Python slice |
| 6 | Next.js SSR | 首屏带数据，减少 CSR 瀑布 |
| 7 | 文档/Chart 缓存 | strategy docs 预生成 + TTL |
| 8 | API 独立容器 | api 与 monitor 分进程部署 |

---

## 2. 目标架构（完成后）

```
浏览器
  ├─ HTTP  → web:3000  → 代理 → api:8000  （读为主）
  └─ WS    → api:8000/ws/alerts           （或 monitor，Phase 4 统一）

api:8000
  ├─ 只读 SQLite（WAL + query_only）
  ├─ Binance REST（chart、mark price）
  └─ 写请求转发 → monitor:8081（internal）

monitor
  ├─ WS + 检测 + 模拟盘写入
  ├─ :8080 /health
  └─ 不再对外暴露 :8000（过渡期可双栈）
```

---

## 3. 分 Phase 实施

### Phase 1 — 前端体感（#1 #2）⏱ 约 0.5 天

**目标**：总览首屏立刻见框架，数据请求减到 1 次。

| 任务 | 文件 | 验收 |
|------|------|------|
| Shell 非阻塞：nav 常显，main 区 skeleton | `web/src/components/Shell.tsx` | 刷新总览先见顶栏 < 200ms |
| 新增 `GET /api/dashboard/bootstrap` | `api/bootstrap.py`, `api/app.py` | 单请求含 summary + alerts(20) + trades(20) |
| 总览改用 bootstrap | `web/src/app/page.tsx` | Network 仅 1 个 bootstrap（+ auth verify） |
| alerts/trades 预览 limit 100→20 | 同上 | payload 明显变小 |

**部署**：`docker compose build web api monitor && up -d`（api 仍可在 monitor 内，Phase 4 再拆）

---

### Phase 2 — 后端读性能（#4 #5 #7）⏱ 约 1 天

**目标**：API 读路径不阻塞、行情可扩展、文档可缓存。

| 任务 | 文件 | 验收 |
|------|------|------|
| `list_market_snapshots_paged()` SQL LIMIT/OFFSET | `analysis/db.py` | 5000 行模拟仍 < 20ms |
| 重写 `fetch_market_quotes_paged` 用 SQL 分页 | `api/market_quotes.py` | 不再 `SELECT *` 全表 |
| dashboard/chart/quotes 路由 `asyncio.to_thread` | `api/app.py` | 巡检期间 API P99 < 200ms |
| strategy docs 启动缓存 + config 变更 invalidate | `api/strategy_docs.py` | 二次请求 < 20ms |
| chart cache TTL 45→120s，可配置 | `core/chart_cache.py`, `config.yaml` | 冷启动后 2min 内命中 |

**可选索引**（`analysis/db.py` migrate）：
```sql
CREATE INDEX IF NOT EXISTS idx_market_snapshots_market_chg24
  ON market_snapshots(market, change_24h_pct DESC);
```

---

### Phase 3 — 图表与 SSR（#3 #6）⏱ 约 1–1.5 天

**目标**：币种页 K 线 < 800ms 可见；总览/行情 SSR 带首屏数据。

| 任务 | 文件 | 验收 |
|------|------|------|
| chart API 分 phase：`klines` / `full` | `api/chart_analysis.py`, `api/app.py` | phase=klines < 800ms |
| SymbolChart 两阶段渲染 | `SymbolChart.tsx`, `symbol/[symbol]/page.tsx` | 先蜡烛，后 RSI/MACD |
| Next.js middleware Basic Auth | `web/src/middleware.ts` | 服务端可访问 API |
| 总览 Server Component 预取 bootstrap | `web/src/app/page.tsx` 拆分 | 查看源代码含初始 JSON |
| 行情页 SSR hot quotes + 首屏表格 | `web/src/app/market/page.tsx` 拆分 | FCP 含表格 skeleton/数据 |

**注意**：SSR 需 web 容器能访问 `http://api:8000`；auth 用 cookie 存 token 或 middleware 转发 Authorization。

---

### Phase 4 — API 独立部署（#8）⏱ 约 1 天

**目标**：monitor 与 api 分容器；写操作安全转发。

| 任务 | 文件 | 验收 |
|------|------|------|
| 新建 `api_server.py` + entrypoint `api` | `api_server.py`, `deploy/entrypoint.sh` | `docker compose up api` 单独健康 |
| monitor 移除嵌入 uvicorn（或 `API_MODE=external`） | `monitor.py` | monitor 仅 :8080 |
| docker-compose 三服务 | `docker-compose.yml` | `web→api→db`，monitor 写 db |
| api 只读连接 `PRAGMA query_only=ON` | `analysis/db.py` 或 api 启动 | 误写失败 |
| 写路由转发 monitor internal API | `api/proxy_writes.py` | 平仓/充提/config 仍可用 |
| WS `/ws/alerts` 迁至 api 或共享 bus | `api/app.py`, `runtime/event_bus.py` | Dashboard 雷达仍亮 |
| 更新 README / 部署文档 | `design.md §3.5`, `plan.md` | `docker compose ps` 三容器 healthy |

**过渡方案**（降低风险）：
- Week 1：`api` 容器跑同样代码，monitor 仍保留 :8000，web 指 api
- Week 2：关掉 monitor :8000，写请求走 internal 转发

---

## 4. 部署命令（Phase 4 完成后）

```bash
# 全量重建
docker compose build monitor api web
docker compose up -d

# 验证
curl -s http://localhost:8080/health          # monitor
curl -s -u admin:*** http://localhost:8000/api/health   # api
curl -s -o /dev/null -w "%{http_code}" http://localhost:3000/   # web

# 性能抽检
curl -w "%{time_total}\n" -u admin:*** http://localhost:8000/api/dashboard/bootstrap
curl -w "%{time_total}\n" -u admin:*** "http://localhost:8000/api/market/quotes?limit=10"
```

---

## 5. 验收清单（全部完成后）

- [x] 总览：顶栏即时可见；bootstrap 单请求；15s 轮询正常
- [x] 行情：分页/排序/搜索；481+ 币对 quotes < 20ms
- [x] 币种页：K 线 1s 内可见；指标异步补齐
- [ ] 持仓页：三请求可合并为 bootstrap-v2（可选后续）
- [x] monitor 巡检/涨幅扫描时 api 响应不明显变慢
- [x] 平仓、充提、策略 config 保存仍正常（写请求转发 monitor:8081）
- [x] WebSocket 告警推送正常（event forward → api）
- [x] `docker compose` 三容器重启自愈

---

## 6. 风险与回滚

| 风险 | 缓解 |
|------|------|
| SQLite 双进程读+写锁 | 启用 WAL；api query_only；写仅 monitor |
| 写转发增加延迟 | 写操作低频；可暂留 monitor:8000 双栈 |
| SSR auth 复杂 | Phase 3 可只做 bootstrap 预取，middleware 二期 |
| chart 分 phase 前端改动大 | Phase 3 可先只做 to_thread + cache，分 phase 后移 |

**回滚**：web `API_INTERNAL_URL` 指回 `http://monitor:8000`；停止 api 容器；monitor 恢复嵌入 uvicorn。

---

## 7. 进度跟踪

| Phase | 内容 | 状态 | 完成日 |
|-------|------|------|--------|
| **1** | Shell + bootstrap | ✅ 完成 | 2026-08-20 |
| **2** | SQL 分页 + thread + cache | ✅ 完成 | 2026-08-20 |
| **3** | Chart 渐进 + SSR | ✅ 完成 | 2026-08-20 |
| **4** | API 独立容器 | ✅ 完成 | 2026-08-20 |

> 实施时更新上表；Phase 完成在 commit message 中标注 `plan: phase-N done`。

---

## 8. 后续可选（不在本次 8 项内）

- 持仓页 `/api/positions/bootstrap`（positions + portfolio + curve 合并）
- Redis pub/sub 替代 WS 同进程 bus（多 api 副本时）
- 前端路由级 code splitting（recharts / lightweight-charts 动态 import）
- CDN 静态资源（若 Dashboard 公网访问）
