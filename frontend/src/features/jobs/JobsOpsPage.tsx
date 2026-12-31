import { useEffect, useMemo, useState, type FormEvent } from "react";
import {
  Activity,
  AlertTriangle,
  Clock,
  Lock,
  RefreshCw,
  RotateCcw,
  XCircle,
} from "lucide-react";
import { ApiError } from "../../lib/api";
import type { SpaceSummary, UserProfile } from "../../types";
import { agentsApi, type AgentItem } from "../agents/api";
import { jobsApi, type JobItem, type OpsOverviewResponse } from "./api";

interface JobsOpsPageProps {
  user: UserProfile;
  spaces: SpaceSummary[];
}

function jobStatusText(status: JobItem["status"]): { label: string; cls: string } {
  switch (status) {
    case "succeeded":
      return { label: "成功", cls: "text-[var(--wv-accent)] font-medium" };
    case "running":
      return { label: "运行中", cls: "text-[var(--wv-accent)]" };
    case "queued":
      return { label: "排队中", cls: "text-[var(--wv-ink-muted)]" };
    case "failed":
      return { label: "失败", cls: "text-[var(--wv-danger)] font-medium" };
    case "paused_revoked":
      return { label: "所有者失权已停", cls: "text-[var(--wv-warn)] font-medium" };
    case "cancelled":
      return { label: "已取消", cls: "text-[var(--wv-ink-muted)]" };
  }
}

export function JobsOpsPage({ user, spaces }: JobsOpsPageProps) {
  const isAdmin = user.system_role === "admin";
  const manageableSpaces = useMemo(
    () => spaces.filter((s) => isAdmin || s.user_role === "manager"),
    [spaces, isAdmin],
  );
  const canAccess = manageableSpaces.length > 0 || isAdmin;

  const [overview, setOverview] = useState<OpsOverviewResponse | null>(null);
  const [jobs, setJobs] = useState<JobItem[]>([]);
  const [statusFilter, setStatusFilter] = useState("all");
  const [selectedJob, setSelectedJob] = useState<JobItem | null>(null);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(
    null,
  );

  // 定时只读助手任务表单
  const [agents, setAgents] = useState<AgentItem[]>([]);
  const [schedAgentId, setSchedAgentId] = useState("");
  const [schedKbId, setSchedKbId] = useState(manageableSpaces[0]?.kb_id ?? "");
  const [schedQuery, setSchedQuery] = useState("");
  const [schedMode, setSchedMode] = useState<"once" | "recurring">("once");
  const [schedInterval, setSchedInterval] = useState(3600);

  async function loadAll(filter = statusFilter) {
    if (!canAccess) {
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const [ov, jobList, agtList] = await Promise.all([
        jobsApi.opsOverview(),
        jobsApi.listJobs(filter),
        agentsApi.listAgents().catch(() => []),
      ]);
      setOverview(ov);
      setJobs(jobList);
      setAgents(agtList);
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "加载任务与观测数据失败",
      });
    } finally {
      setLoading(false);
    }
  }

  // 首次与筛选变更时加载一次；无活跃任务时严禁后台轮询（N65）
  useEffect(() => {
    void loadAll(statusFilter);
  }, [user.user_id, statusFilter]);

  // 仅当存在排队中/运行中活跃任务时开启 5 秒按需刷新，任务结束后自动停止
  useEffect(() => {
    if (!canAccess || !overview?.has_active_jobs) return;
    const timer = window.setInterval(() => {
      void loadAll(statusFilter);
    }, 5000);
    return () => window.clearInterval(timer);
  }, [canAccess, overview?.has_active_jobs, statusFilter]);

  if (!canAccess) {
    return (
      <main className="flex-1 flex items-center justify-center p-8 bg-[var(--wv-bg)]">
        <div className="max-w-md rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-6 text-center space-y-2">
          <Lock className="w-6 h-6 text-[var(--wv-ink-muted)] mx-auto" />
          <h1 className="wv-heading">需要知识库管理权限</h1>
          <p className="wv-meta">无权限用户不能查看后台任务队列、错误详情与观测审计。</p>
        </div>
      </main>
    );
  }

  async function handleScheduleAgent(e: FormEvent) {
    e.preventDefault();
    if (!schedAgentId || !schedKbId || !schedQuery.trim()) {
      setNotice({ kind: "err", text: "请选择助手、目标库并填写只读巡检问题" });
      return;
    }
    try {
      const created = await jobsApi.scheduleAgentJob({
        agent_id: schedAgentId,
        kb_id: schedKbId,
        query: schedQuery.trim(),
        trigger_mode: schedMode,
        schedule_interval_sec: schedMode === "recurring" ? schedInterval : 0,
        execute_now: schedMode === "once",
      });
      setSchedQuery("");
      setSelectedJob(created);
      setNotice({ kind: "ok", text: `已创建定时只读助手任务 ${created.job_id}` });
      await loadAll(statusFilter);
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "创建定时任务失败",
      });
    }
  }

  const summary = overview?.summary;

  return (
    <main className="flex-1 overflow-y-auto bg-[var(--wv-bg)]">
      <div className="max-w-6xl mx-auto px-5 sm:px-8 py-6 space-y-6">
        <header className="flex flex-wrap items-center justify-between gap-3 pb-4 border-b border-[var(--wv-border)]">
          <div className="space-y-1">
            <h1 className="wv-title">任务队列与运行观测</h1>
            <p className="wv-meta">
              集中查看 SQLite 持久任务、同步与助手调用事件、失败重试与脱敏错误；无运行中任务时不自动轮询。
            </p>
          </div>
          <div className="flex items-center gap-2.5">
            {overview?.has_active_jobs && (
              <span className="wv-meta text-[var(--wv-accent)]">
                有活跃任务，每 5 秒自动刷新
              </span>
            )}
            <button
              type="button"
              onClick={() => void loadAll(statusFilter)}
              className="wv-btn-secondary"
            >
              <RefreshCw className="w-4 h-4" />
              手动刷新
            </button>
          </div>
        </header>

        {notice && (
          <div
            role="status"
            className={`rounded-xl border px-4 py-3 text-[length:var(--wv-ui)] flex items-center justify-between gap-3 ${
              notice.kind === "ok"
                ? "bg-[var(--wv-accent-soft)] border-[var(--wv-accent-border)] text-[var(--wv-ink)]"
                : "bg-[var(--wv-danger-soft)] border-[var(--wv-danger-border)] text-[var(--wv-danger)]"
            }`}
          >
            <span>{notice.text}</span>
            <button
              type="button"
              onClick={() => setNotice(null)}
              className="wv-meta underline cursor-pointer"
            >
              知道了
            </button>
          </div>
        )}

        {/* 观测总览指标（未知费用明确展示「未知」） */}
        {summary && (
          <section
            aria-label="运行观测汇总"
            className="grid grid-cols-2 lg:grid-cols-4 gap-3.5"
          >
            <div className="rounded-xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 space-y-1">
              <div className="wv-meta">任务总数 / 活跃 / 失败</div>
              <div className="text-[20px] font-semibold text-[var(--wv-ink)] tabular-nums">
                {summary.total_jobs} / {summary.active_jobs} /{" "}
                <span className={summary.failed_jobs > 0 ? "text-[var(--wv-danger)]" : ""}>
                  {summary.failed_jobs}
                </span>
              </div>
            </div>
            <div className="rounded-xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 space-y-1">
              <div className="wv-meta">助手运行 / 失败</div>
              <div className="text-[20px] font-semibold text-[var(--wv-ink)] tabular-nums">
                {summary.total_agent_runs} / {summary.failed_agent_runs}
              </div>
            </div>
            <div className="rounded-xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 space-y-1">
              <div className="wv-meta">累计工具调用 / Tokens</div>
              <div className="text-[20px] font-semibold text-[var(--wv-ink)] tabular-nums">
                {summary.total_tool_calls} / {summary.total_tokens}
              </div>
            </div>
            <div className="rounded-xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 space-y-1">
              <div className="wv-meta">累计模型费用</div>
              <div className="text-[20px] font-semibold text-[var(--wv-ink)]">
                {summary.estimated_cost === null ? "未知" : `$${summary.estimated_cost}`}
              </div>
              <div className="wv-meta truncate" title={summary.cost_note}>
                {summary.cost_note}
              </div>
            </div>
          </section>
        )}

        {/* 定时只读助手任务创建 */}
        <form
          onSubmit={handleScheduleAgent}
          className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 space-y-3"
        >
          <div className="flex items-center gap-2 text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]">
            <Clock className="w-4 h-4 text-[var(--wv-accent)]" />
            <span>调度只读助手任务（仅允许只读工具，绝不后台无人审批写入）</span>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
            <select
              aria-label="选择定时助手"
              value={schedAgentId}
              onChange={(e) => setSchedAgentId(e.target.value)}
              className="wv-input px-3 py-1.5"
            >
              <option value="">选择助手…</option>
              {agents.map((a) => (
                <option key={a.agent_id} value={a.agent_id}>
                  {a.name}
                </option>
              ))}
            </select>
            <select
              aria-label="选择定时知识库"
              value={schedKbId}
              onChange={(e) => setSchedKbId(e.target.value)}
              className="wv-input px-3 py-1.5"
            >
              {manageableSpaces.map((s) => (
                <option key={s.kb_id} value={s.kb_id}>
                  {s.name}
                </option>
              ))}
            </select>
            <input
              type="text"
              value={schedQuery}
              onChange={(e) => setSchedQuery(e.target.value)}
              placeholder="巡检问题（如：汇总近期变更要点）"
              className="wv-input px-3 py-1.5"
            />
            <div className="flex gap-2">
              <select
                aria-label="调度模式"
                value={schedMode}
                onChange={(e) => setSchedMode(e.target.value as "once" | "recurring")}
                className="wv-input px-2.5 py-1.5"
              >
                <option value="once">立即执行一次</option>
                <option value="recurring">周期调度</option>
              </select>
              {schedMode === "recurring" && (
                <input
                  type="number"
                  min={60}
                  value={schedInterval}
                  onChange={(e) => setSchedInterval(Number(e.target.value))}
                  aria-label="间隔秒数"
                  className="wv-input w-20 px-2 py-1.5"
                />
              )}
              <button type="submit" className="wv-btn-primary shrink-0">
                创建
              </button>
            </div>
          </div>
        </form>

        {/* 任务列表 + 事件下钻 */}
        <div className="grid grid-cols-1 lg:grid-cols-5 gap-5 items-start">
          <section className="lg:col-span-3 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-[length:var(--wv-ui)] font-semibold text-[var(--wv-ink)]">
                <Activity className="w-4 h-4 text-[var(--wv-accent)]" />
                <span>后台任务列表（{jobs.length}）</span>
              </div>
              <select
                aria-label="筛选任务状态"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="wv-input px-3 py-1"
              >
                <option value="all">全部状态</option>
                <option value="queued">排队中</option>
                <option value="running">运行中</option>
                <option value="succeeded">成功</option>
                <option value="failed">失败</option>
                <option value="paused_revoked">所有者失权已停</option>
              </select>
            </div>

            {loading ? (
              <div className="h-24 rounded-xl bg-[var(--wv-surface-subtle)] animate-pulse" />
            ) : jobs.length === 0 ? (
              <div className="rounded-xl border border-[var(--wv-border)] bg-white p-6 text-center wv-meta">
                暂无符合条件的后台任务。
              </div>
            ) : (
              <div className="rounded-xl border border-[var(--wv-border)] bg-white divide-y divide-[var(--wv-border)]">
                {jobs.map((j) => {
                  const st = jobStatusText(j.status);
                  const active = selectedJob?.job_id === j.job_id;
                  return (
                    <div
                      key={j.job_id}
                      className={`p-3.5 space-y-1.5 ${
                        active ? "bg-[var(--wv-accent-soft)]" : "hover:bg-[var(--wv-surface-subtle)]"
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <button
                          type="button"
                          onClick={async () => {
                            const detail = await jobsApi.getJob(j.job_id);
                            setSelectedJob(detail);
                          }}
                          className="text-left text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)] hover:text-[var(--wv-accent)] cursor-pointer"
                        >
                          {j.job_type === "source_sync" ? "数据源同步" : "定时助手"} ·{" "}
                          {j.resource_key}
                        </button>
                        <span className={`wv-meta ${st.cls}`}>{st.label}</span>
                      </div>
                      <div className="wv-meta flex flex-wrap items-center justify-between gap-2 tabular-nums">
                        <span>
                          {j.job_id} · 尝试 {j.attempt}/{j.max_attempts} · {j.elapsed_ms} ms
                        </span>
                        <div className="flex items-center gap-1.5">
                          {(j.status === "queued" || j.status === "running") && (
                            <button
                              type="button"
                              onClick={async () => {
                                const res = await jobsApi.cancelJob(j.job_id);
                                setSelectedJob(res);
                                await loadAll(statusFilter);
                              }}
                              className="wv-btn-ghost px-2 py-0.5 text-[var(--wv-danger)]"
                            >
                              <XCircle className="w-3.5 h-3.5" />
                              取消
                            </button>
                          )}
                          {(j.status === "failed" || j.status === "cancelled") && (
                            <button
                              type="button"
                              onClick={async () => {
                                const res = await jobsApi.retryJob(j.job_id);
                                setSelectedJob(res);
                                await loadAll(statusFilter);
                              }}
                              className="wv-btn-ghost px-2 py-0.5 text-[var(--wv-accent)]"
                            >
                              <RotateCcw className="w-3.5 h-3.5" />
                              重试
                            </button>
                          )}
                        </div>
                      </div>
                      {j.error_message && (
                        <div className="wv-meta text-[var(--wv-danger)] flex items-start gap-1">
                          <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                          <span>{j.error_message}</span>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          {/* 右侧：任务事件时间线与最近审计 */}
          <section className="lg:col-span-2 space-y-4">
            <div className="rounded-xl border border-[var(--wv-border)] bg-white p-4 space-y-3">
              <h2 className="text-[length:var(--wv-ui)] font-semibold text-[var(--wv-ink)]">
                任务步骤与脱敏日志
              </h2>
              {!selectedJob ? (
                <p className="wv-meta">点击左侧任意任务查看关联步骤、错误原因与恢复动作。</p>
              ) : (
                <div className="space-y-2.5">
                  <div className="wv-meta">
                    任务：{selectedJob.job_id}（{jobStatusText(selectedJob.status).label}）
                  </div>
                  <div className="divide-y divide-[var(--wv-border)] border-t border-[var(--wv-border)]">
                    {(selectedJob.events ?? []).map((ev) => (
                      <div key={ev.event_id} className="py-2 space-y-0.5 wv-meta">
                        <div className="flex items-center justify-between gap-2">
                          <span
                            className={`font-medium ${
                              ev.level === "error"
                                ? "text-[var(--wv-danger)]"
                                : ev.level === "warn"
                                  ? "text-[var(--wv-warn)]"
                                  : "text-[var(--wv-ink)]"
                            }`}
                          >
                            [{ev.stage}] {ev.message}
                          </span>
                          <span className="tabular-nums shrink-0">{ev.elapsed_ms} ms</span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>

            {overview && overview.recent_audits.length > 0 && (
              <div className="rounded-xl border border-[var(--wv-border)] bg-white p-4 space-y-2">
                <h2 className="text-[length:var(--wv-ui)] font-semibold text-[var(--wv-ink)]">
                  最近操作审计（{overview.recent_audits.length}）
                </h2>
                <div className="divide-y divide-[var(--wv-border)] max-h-56 overflow-y-auto">
                  {overview.recent_audits.slice(0, 10).map((a) => (
                    <div
                      key={a.id}
                      className="py-1.5 flex items-center justify-between gap-2 wv-meta"
                    >
                      <span className="truncate text-[var(--wv-ink)]">
                        {a.action} · {a.resource_id}
                      </span>
                      <span className="shrink-0">{a.outcome}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </section>
        </div>
      </div>
    </main>
  );
}
