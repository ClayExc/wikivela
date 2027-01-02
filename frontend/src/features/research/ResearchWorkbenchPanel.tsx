import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FileDiff,
  GitCompare,
  PauseCircle,
  PlayCircle,
  RefreshCw,
} from "lucide-react";
import {
  researchApi,
  type CompareReportsResponse,
  type ResearchOverviewResponse,
} from "./api";

interface ResearchWorkbenchPanelProps {
  kbId: string;
  canManage: boolean;
}

export function ResearchWorkbenchPanel({
  kbId,
  canManage,
}: ResearchWorkbenchPanelProps) {
  const [overview, setOverview] = useState<ResearchOverviewResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [oldDocId, setOldDocId] = useState("");
  const [newDocId, setNewDocId] = useState("");
  const [comparing, setComparing] = useState(false);
  const [compareResult, setCompareResult] = useState<CompareReportsResponse | null>(null);

  const [noteDrafts, setNoteDrafts] = useState<Record<string, string>>({});

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await researchApi.getOverview(kbId);
      setOverview(data);
      const drafts: Record<string, string> = {};
      for (const b of data.briefs) {
        for (const s of b.sections) {
          drafts[s.section_id] = s.researcher_notes || "";
        }
      }
      setNoteDrafts(drafts);
      if (data.documents.length >= 2 && !oldDocId && !newDocId) {
        setOldDocId(data.documents[data.documents.length - 1].doc_id);
        setNewDocId(data.documents[0].doc_id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载投研变更数据失败");
    } finally {
      setLoading(false);
    }
  }, [kbId, oldDocId, newDocId]);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  async function handleCompare() {
    if (!oldDocId || !newDocId || oldDocId === newDocId) {
      setError("请选择两份不同的新旧研报进行比对");
      return;
    }
    setComparing(true);
    setError(null);
    setNotice(null);
    try {
      const res = await researchApi.compareReports(oldDocId, newDocId);
      setCompareResult(res);
      await loadOverview();
      setNotice(
        res.same_team
          ? `比对完成：生成 ${res.review_tasks.length} 条精准复核任务，跳过 ${res.skipped_materials.length} 份无关材料。`
          : res.team_divergence_note || "跨研究团队观点分歧，不触发改口提醒。",
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "研报比对失败");
    } finally {
      setComparing(false);
    }
  }

  async function handleResolveTask(taskId: string, status: "reviewed" | "updated" | "dismissed") {
    setError(null);
    try {
      await researchApi.resolveReviewTask(taskId, status);
      await loadOverview();
      setNotice("已更新复核任务状态");
    } catch (err) {
      setError(err instanceof Error ? err.message : "更新复核状态失败");
    }
  }

  async function handleResumeFaq(faqId: string) {
    setError(null);
    try {
      await researchApi.resumePausedFaq(faqId);
      await loadOverview();
      setNotice("已恢复该 FAQ 直答");
    } catch (err) {
      setError(err instanceof Error ? err.message : "恢复 FAQ 失败");
    }
  }

  async function handleSaveNotes(briefId: string, sectionId: string) {
    setError(null);
    try {
      await researchApi.updateBriefNotes(briefId, sectionId, noteDrafts[sectionId] ?? "");
      await loadOverview();
      setNotice("已保存研究员批注");
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存批注失败");
    }
  }

  async function handleApplyBriefCorrection(briefId: string, sourceDocId: string) {
    setError(null);
    try {
      const res = await researchApi.applyCorrectionToBrief(briefId, sourceDocId);
      await loadOverview();
      setNotice(
        `已定向更新 ${res.updated_section_ids.length} 个关联段落，保留 ${res.untouched_section_ids.length} 个未关联段落与 ${res.preserved_notes_count} 条研究员批注。`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "简报应用更正失败");
    }
  }

  const pendingTasks = (overview?.review_tasks ?? []).filter((t) => t.status === "pending");

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="wv-heading">投研变更追踪与精准复核</h2>
          <p className="wv-meta mt-0.5">
            按（公司 · 研究团队 · 预测期）比对研报预测值与评级，沿段落引用血缘生成精准复核清单，保护研究员批注与更正期 FAQ 安全。
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadOverview()}
          disabled={loading}
          className="wv-btn-secondary"
        >
          <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
          刷新
        </button>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-[var(--wv-danger-border)] bg-[var(--wv-danger-soft)] px-4 py-3 text-[length:var(--wv-ui)] text-[var(--wv-danger)]">
          {error}
        </div>
      )}
      {notice && (
        <div role="status" className="rounded-xl border border-[var(--wv-accent-border)] bg-[var(--wv-accent-soft)] px-4 py-3 text-[length:var(--wv-ui)] text-[var(--wv-ink)]">
          {notice}
        </div>
      )}

      {/* 1. 新旧研报程序比对 */}
      <section className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface)] p-5 space-y-4">
        <div className="flex items-center gap-2">
          <GitCompare className="w-4 h-4 text-[var(--wv-accent)]" />
          <h3 className="font-medium text-[length:var(--wv-ui)] text-[var(--wv-ink)]">
            研报观点比对与复核清单生成
          </h3>
        </div>
        {overview && overview.documents.length >= 2 ? (
          <div className="flex flex-wrap items-center gap-3">
            <select
              aria-label="选择旧版研报"
              value={oldDocId}
              onChange={(e) => setOldDocId(e.target.value)}
              className="wv-input flex-1 min-w-[200px]"
            >
              {overview.documents.map((d) => (
                <option key={d.doc_id} value={d.doc_id}>
                  旧：{d.title}（{d.company} · {d.research_team || "通用"} · {d.published_at}）
                </option>
              ))}
            </select>
            <select
              aria-label="选择新版研报"
              value={newDocId}
              onChange={(e) => setNewDocId(e.target.value)}
              className="wv-input flex-1 min-w-[200px]"
            >
              {overview.documents.map((d) => (
                <option key={d.doc_id} value={d.doc_id}>
                  新：{d.title}（{d.company} · {d.research_team || "通用"} · {d.published_at}）
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => void handleCompare()}
              disabled={comparing}
              className="wv-btn-primary"
            >
              {comparing ? "比对中…" : "执行比对"}
            </button>
          </div>
        ) : (
          <p className="wv-meta">
            当前知识库已登记研究元信息的研报不足 2 份。登记新旧研报后即可在此按公司、研究团队与预测期逐项比对。
          </p>
        )}

        {compareResult && (
          <div className="space-y-3 pt-3 border-t border-[var(--wv-border)]">
            {compareResult.diffs.length > 0 && (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-[length:var(--wv-meta)] border-collapse">
                  <thead>
                    <tr className="border-b border-[var(--wv-border)] text-[var(--wv-ink-muted)]">
                      <th className="py-2 pr-3">预测期</th>
                      <th className="py-2 pr-3">字段</th>
                      <th className="py-2 pr-3">旧值</th>
                      <th className="py-2 pr-3">新值</th>
                      <th className="py-2">变化</th>
                    </tr>
                  </thead>
                  <tbody>
                    {compareResult.diffs.map((d, i) => (
                      <tr key={i} className="border-b border-[var(--wv-border)]">
                        <td className="py-2 pr-3">{d.forecast_period}</td>
                        <td className="py-2 pr-3 font-medium">{d.metric_name}</td>
                        <td className="py-2 pr-3">{d.old_value}{d.unit}</td>
                        <td className="py-2 pr-3">{d.new_value}{d.unit}</td>
                        <td className="py-2">
                          <span className={d.direction === "down" ? "text-[var(--wv-danger)] font-medium" : "text-[var(--wv-ink-muted)]"}>
                            {d.direction === "down"
                              ? `下调 (${d.pct_change ?? ""}%)`
                              : d.direction === "up"
                                ? `上调 (+${d.pct_change ?? ""}%)`
                                : d.direction === "unchanged"
                                  ? "维持不变"
                                  : "已变更"}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {compareResult.skipped_materials.length > 0 && (
              <div className="rounded-xl bg-[var(--wv-surface-subtle)] p-3 space-y-1">
                <div className="text-[length:var(--wv-meta)] font-medium text-[var(--wv-ink-secondary)]">
                  已精准跳过的无关材料（{compareResult.skipped_materials.length} 份）
                </div>
                {compareResult.skipped_materials.map((s) => (
                  <div key={s.target_id} className="wv-meta">
                    • {s.target_title}：{s.skipped_reason}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </section>

      {/* 2. 待复核清单 */}
      <section className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface)] p-5 space-y-3">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <FileDiff className="w-4 h-4 text-[var(--wv-accent)]" />
            <h3 className="font-medium text-[length:var(--wv-ui)] text-[var(--wv-ink)]">
              精准复核清单（待处理 {pendingTasks.length}）
            </h3>
          </div>
        </div>
        {(overview?.review_tasks ?? []).length === 0 ? (
          <p className="wv-meta">暂无待复核材料。</p>
        ) : (
          <div className="divide-y divide-[var(--wv-border)]">
            {(overview?.review_tasks ?? []).map((t) => (
              <div key={t.task_id} className="py-3 flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-medium text-[length:var(--wv-ui)] text-[var(--wv-ink)]">
                      {t.target_title || t.target_id}
                    </span>
                    <span className="text-xs px-2 py-0.5 rounded-full bg-[var(--wv-accent-soft)] text-[var(--wv-accent)]">
                      {t.target_type}
                    </span>
                    {t.is_archived_target && (
                      <span className="text-xs px-2 py-0.5 rounded-full bg-amber-50 text-amber-800 border border-amber-200">
                        留档原件保护
                      </span>
                    )}
                    <span className="wv-meta">{t.status}</span>
                  </div>
                  <div className="wv-meta mt-0.5">
                    {t.company} · {t.research_team || "研究团队"} · 触发原因：{t.reason_code}
                  </div>
                </div>
                {t.status === "pending" && (
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => void handleResolveTask(t.task_id, "reviewed")}
                      className="wv-btn-secondary px-3 py-1 text-[length:var(--wv-meta)]"
                    >
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      标记已复核
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </section>

      {/* 3. 更正期暂停的 FAQ */}
      {(overview?.paused_faqs ?? []).length > 0 && (
        <section className="rounded-2xl border border-amber-200 bg-amber-50/40 p-5 space-y-3">
          <div className="flex items-center gap-2">
            <PauseCircle className="w-4 h-4 text-amber-700" />
            <h3 className="font-medium text-[length:var(--wv-ui)] text-amber-900">
              财报更正期间已暂停直答的 FAQ（{overview!.paused_faqs.length}）
            </h3>
          </div>
          <div className="divide-y divide-amber-200/70">
            {overview!.paused_faqs.map((pf) => (
              <div key={pf.faq_id} className="py-2.5 flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0 flex-1">
                  <div className="font-medium text-[length:var(--wv-ui)] text-[var(--wv-ink)]">
                    {pf.standard_question}
                  </div>
                  <div className="wv-meta">{pf.reason}</div>
                </div>
                {canManage && (
                  <button
                    type="button"
                    onClick={() => void handleResumeFaq(pf.faq_id)}
                    className="wv-btn-secondary px-3 py-1 text-[length:var(--wv-meta)]"
                  >
                    <PlayCircle className="w-3.5 h-3.5" />
                    复核后恢复直答
                  </button>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      {/* 4. 路演简报与研究员批注保护 */}
      {(overview?.briefs ?? []).length > 0 && (
        <section className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface)] p-5 space-y-4">
          <h3 className="font-medium text-[length:var(--wv-ui)] text-[var(--wv-ink)]">
            路演简报与研究员批注（更正时仅更新关联段落）
          </h3>
          {overview!.briefs.map((b) => (
            <div key={b.brief_id} className="rounded-xl border border-[var(--wv-border)] p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="font-medium text-[length:var(--wv-ui)]">{b.title}</span>
                  <span className="wv-meta ml-2">v{b.revision} · {b.company}</span>
                </div>
                {b.sections.some((s) => s.source_doc_id) && (
                  <button
                    type="button"
                    onClick={() => {
                      const src = b.sections.find((s) => s.source_doc_id)?.source_doc_id;
                      if (src) void handleApplyBriefCorrection(b.brief_id, src);
                    }}
                    className="wv-btn-secondary px-3 py-1 text-[length:var(--wv-meta)]"
                  >
                    同步源文档更正（保留批注）
                  </button>
                )}
              </div>
              <div className="space-y-3">
                {b.sections.map((sec) => (
                  <div key={sec.section_id} className="rounded-lg bg-[var(--wv-surface-subtle)] p-3 space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-[length:var(--wv-meta)]">{sec.heading}</span>
                      {sec.has_conflict && (
                        <span className="inline-flex items-center gap-1 text-xs text-amber-800">
                          <AlertTriangle className="w-3.5 h-3.5" />
                          源文已刷新，请复核批注
                        </span>
                      )}
                    </div>
                    <p className="wv-meta whitespace-pre-wrap">{sec.body}</p>
                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        type="text"
                        aria-label={`研究员批注-${sec.heading}`}
                        value={noteDrafts[sec.section_id] ?? ""}
                        onChange={(e) =>
                          setNoteDrafts((prev) => ({ ...prev, [sec.section_id]: e.target.value }))
                        }
                        placeholder="添加研究员批注…"
                        className="wv-input flex-1 min-w-[200px] text-[length:var(--wv-meta)]"
                      />
                      <button
                        type="button"
                        onClick={() => void handleSaveNotes(b.brief_id, sec.section_id)}
                        className="wv-btn-secondary px-3 py-1 text-[length:var(--wv-meta)]"
                      >
                        保存批注
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </section>
      )}

      {/* 5. 推荐模型预设与双索引切换审计 */}
      {overview && (
        <section className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 flex flex-wrap items-center justify-between gap-3 wv-meta">
          <div>
            推荐模型预设：
            <span className="font-medium text-[var(--wv-ink)] ml-1">
              {Object.values(overview.presets.chat_presets).map((p) => p.model).join(" / ")}
            </span>
            {" · 精排："}
            <span className="font-medium text-[var(--wv-ink)]">
              {Object.values(overview.presets.reranker_presets).map((p) => p.model).join(" / ")}
            </span>
          </div>
          <div>双索引原子切换记录：{overview.dual_index_snapshots.length} 次</div>
        </section>
      )}
    </div>
  );
}
