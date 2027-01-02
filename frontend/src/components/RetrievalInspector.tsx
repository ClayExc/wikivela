import { useState, type FormEvent } from "react";
import {
  AlertTriangle,
  Calendar,
  ChevronDown,
  ChevronRight,
  Eye,
  FileText,
  Lock,
  RefreshCw,
  Search,
  SlidersHorizontal,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import type {
  DocumentVersionSummary,
  Inspection,
  SpaceSummary,
} from "../types";

export interface RetrievalInspectState {
  query: string;
  kbIds: string[];
  documentIds: string[];
  applyDate: string;
}

interface RetrievalInspectorProps {
  space: SpaceSummary;
  manageableSpaces: SpaceSummary[];
  readyDocs: DocumentVersionSummary[];
  embeddingRemote?: boolean;
  state: RetrievalInspectState;
  onStateChange: (next: RetrievalInspectState) => void;
  onOpenChunk: (chunkId: string) => void;
  onGoToDocs: () => void;
}

function inspectStatusLabel(status: string): string {
  switch (status) {
    case "answered":
    case "matched":
    case "ok":
      return "已命中相关片段";
    case "insufficient_evidence":
      return "未命中足够依据";
    case "needs_clarification":
      return "需要补充生效日期";
    case "version_unavailable":
      return "相关版本暂不可用";
    case "conflict":
      return "命中片段存在分歧";
    default:
      return status;
  }
}

export function RetrievalInspector({
  space,
  manageableSpaces,
  readyDocs,
  embeddingRemote = false,
  state,
  onStateChange,
  onOpenChunk,
  onGoToDocs,
}: RetrievalInspectorProps) {
  const [showFilters, setShowFilters] = useState(
    state.documentIds.length > 0 || Boolean(state.applyDate),
  );
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<Inspection | null>(null);
  const [error, setError] = useState<{ status: number; message: string } | null>(
    null,
  );

  // 确保传入后端的 kbIds 始终非空且都在管理者可管理范围内
  const allowedManageableIds = new Set(manageableSpaces.map((s) => s.kb_id));
  const effectiveKbIds = (() => {
    const valid = state.kbIds.filter((id) => allowedManageableIds.has(id));
    return valid.length > 0 ? valid : [space.kb_id];
  })();
  const isSingleCurrentKb =
    effectiveKbIds.length === 1 && effectiveKbIds[0] === space.kb_id;

  async function runInspect(e?: FormEvent) {
    e?.preventDefault();
    const q = state.query.trim();
    if (!q || effectiveKbIds.length === 0) return;

    setRunning(true);
    setError(null);
    try {
      // 按 V03_PLAN 约定：不限定文档时省略 documentIds
      const scopedDocs =
        isSingleCurrentKb && state.documentIds.length > 0
          ? state.documentIds
          : undefined;
      const res = await api.inspectRetrieval(
        q,
        effectiveKbIds,
        scopedDocs,
        state.applyDate.trim() || null,
      );
      setResult(res);
    } catch (err) {
      setResult(null);
      if (err instanceof ApiError) {
        setError({ status: err.status, message: err.message });
      } else {
        setError({ status: 500, message: "检索检查请求失败，请稍后重试。" });
      }
    } finally {
      setRunning(false);
    }
  }

  function toggleKb(kbId: string) {
    const exists = effectiveKbIds.includes(kbId);
    if (exists && effectiveKbIds.length === 1) return; // 至少保留一个知识库
    const nextKbs = exists
      ? effectiveKbIds.filter((id) => id !== kbId)
      : [...effectiveKbIds, kbId];
    const stillOnlyCurrent =
      nextKbs.length === 1 && nextKbs[0] === space.kb_id;
    onStateChange({
      ...state,
      kbIds: nextKbs,
      documentIds: stillOnlyCurrent ? state.documentIds : [],
    });
  }

  function toggleDoc(docId: string) {
    const exists = state.documentIds.includes(docId);
    onStateChange({
      ...state,
      documentIds: exists
        ? state.documentIds.filter((id) => id !== docId)
        : [...state.documentIds, docId],
    });
  }

  const trace = result?.retrieval_trace ?? null;

  return (
    <section aria-label="检索检查" className="space-y-6">
      <div className="space-y-1.5">
        <h2 className="wv-heading">检索检查</h2>
        <p className="wv-meta">
          复用实际问答的权限过滤、版本筛选与混合召回流程，不调用生成模型，不写入对话历史。
          {embeddingRemote && (
            <span className="text-[var(--wv-warn)] font-medium ml-1.5">
              当前使用远程向量服务，运行检查会产生一次向量查询。
            </span>
          )}
        </p>
      </div>

      {/* 查询表单与可选范围筛选 */}
      <form onSubmit={runInspect} className="space-y-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="relative flex-1 min-w-[220px]">
            <Search className="w-4 h-4 text-[var(--wv-ink-muted)] absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="text"
              aria-label="检索检查问题"
              value={state.query}
              onChange={(e) =>
                onStateChange({ ...state, query: e.target.value })
              }
              placeholder="输入要排查的问题，查看实际召回范围、候选排序与命中片段…"
              className="wv-input w-full pl-10 pr-3.5 py-2"
            />
          </div>

          <button
            type="button"
            onClick={() => setShowFilters((v) => !v)}
            className="wv-btn-secondary"
          >
            <SlidersHorizontal className="w-4 h-4" />
            范围筛选
            {(state.documentIds.length > 0 ||
              state.applyDate ||
              effectiveKbIds.length > 1) && (
              <span className="text-[var(--wv-accent)]">· 已设</span>
            )}
            {showFilters ? (
              <ChevronDown className="w-3.5 h-3.5" />
            ) : (
              <ChevronRight className="w-3.5 h-3.5" />
            )}
          </button>

          <button
            type="submit"
            disabled={!state.query.trim() || running}
            className="wv-btn-primary"
          >
            <RefreshCw className={`w-4 h-4 ${running ? "animate-spin" : ""}`} />
            {running ? "检查中…" : result ? "用原问题复测" : "运行检查"}
          </button>
        </div>

        {showFilters && (
          <div className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 space-y-4">
            {/* 知识库范围（仅展示当前用户有管理权的知识库） */}
            {manageableSpaces.length > 1 && (
              <div className="space-y-1.5">
                <div className="wv-meta font-medium">
                  检查知识库范围（至少选 1 个）
                </div>
                <div className="flex flex-wrap gap-2">
                  {manageableSpaces.map((sp) => {
                    const checked = effectiveKbIds.includes(sp.kb_id);
                    return (
                      <label
                        key={sp.kb_id}
                        className={`inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-[length:var(--wv-meta)] cursor-pointer transition-colors ${
                          checked
                            ? "border-[var(--wv-accent-border)] bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] font-medium"
                            : "border-[var(--wv-border)] bg-white text-[var(--wv-ink-secondary)]"
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleKb(sp.kb_id)}
                          className="rounded"
                        />
                        <span>{sp.name}</span>
                      </label>
                    );
                  })}
                </div>
              </div>
            )}

            {/* 指定文档筛选（仅单库时可选；不选时严格省略 documentIds） */}
            {isSingleCurrentKb && readyDocs.length > 0 && (
              <div className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="wv-meta font-medium">
                    限定文档（可选，不勾选则检查整库）
                  </span>
                  {state.documentIds.length > 0 && (
                    <button
                      type="button"
                      onClick={() =>
                        onStateChange({ ...state, documentIds: [] })
                      }
                      className="wv-meta text-[var(--wv-accent)] hover:underline cursor-pointer"
                    >
                      清空文档限定
                    </button>
                  )}
                </div>
                <div className="flex flex-wrap gap-2 max-h-32 overflow-y-auto">
                  {readyDocs.map((doc) => {
                    const checked = state.documentIds.includes(doc.doc_id);
                    return (
                      <label
                        key={doc.doc_id}
                        className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[length:var(--wv-meta)] cursor-pointer ${
                          checked
                            ? "border-[var(--wv-accent-border)] bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] font-medium"
                            : "border-[var(--wv-border)] bg-white text-[var(--wv-ink-secondary)]"
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleDoc(doc.doc_id)}
                          className="rounded"
                        />
                        <span className="max-w-[220px] truncate">
                          {doc.title}
                        </span>
                      </label>
                    );
                  })}
                </div>
              </div>
            )}

            {/* 可选生效日期 */}
            <div className="flex flex-wrap items-center gap-2.5">
              <label
                htmlFor="wv-inspect-date"
                className="wv-meta inline-flex items-center gap-1.5 font-medium"
              >
                <Calendar className="w-3.5 h-3.5" />
                生效日期（可选）
              </label>
              <input
                id="wv-inspect-date"
                type="date"
                value={state.applyDate}
                onChange={(e) =>
                  onStateChange({ ...state, applyDate: e.target.value })
                }
                className="wv-input px-3 py-1"
              />
              {state.applyDate && (
                <button
                  type="button"
                  onClick={() => onStateChange({ ...state, applyDate: "" })}
                  className="wv-meta text-[var(--wv-accent)] hover:underline cursor-pointer"
                >
                  清除日期
                </button>
              )}
            </div>
          </div>
        )}
      </form>

      {/* 异常反馈 */}
      {error && (
        <div
          role="alert"
          className="rounded-2xl border border-[var(--wv-danger-border)] bg-[var(--wv-danger-soft)] p-5 space-y-2.5"
        >
          <div className="flex items-center gap-2 text-[var(--wv-danger)] font-semibold text-[length:var(--wv-ui)]">
            {error.status === 403 ? (
              <Lock className="w-4 h-4 shrink-0" />
            ) : (
              <AlertTriangle className="w-4 h-4 shrink-0" />
            )}
            {error.status === 403
              ? "无权执行检索检查（仅知识库管理者可用）"
              : error.status === 404 || error.status === 501
                ? "检索检查接口尚未接通（未验证）"
                : "检索检查执行失败"}
          </div>
          <p className="wv-meta text-[var(--wv-ink-secondary)]">
            {error.message}
          </p>
          {error.status !== 403 && (
            <button
              type="button"
              onClick={() => void runInspect()}
              className="wv-btn-secondary min-h-[34px] px-3 py-1 text-[length:var(--wv-meta)]"
            >
              重试检查
            </button>
          )}
        </div>
      )}

      {/* 检查结果 */}
      {result && (
        <div className="space-y-6">
          {/* 概览指标条 */}
          <div className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2.5">
                <span className="wv-heading">
                  {inspectStatusLabel(result.status)}
                </span>
                <span className="wv-meta tabular-nums">
                  总耗时 {result.elapsed_ms} ms
                </span>
              </div>
              <button
                type="button"
                onClick={onGoToDocs}
                className="wv-btn-ghost px-2.5 py-1 text-[var(--wv-accent)] font-medium"
              >
                <FileText className="w-4 h-4" />
                返回文档列表修改资料
              </button>
            </div>

            {result.effective_query &&
              result.effective_query !== result.query && (
                <div className="wv-meta">
                  实际检索词：
                  <code className="text-[var(--wv-ink)]">
                    {result.effective_query}
                  </code>
                </div>
              )}

            {trace && (
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 wv-meta tabular-nums">
                <span>
                  生效范围：{trace.scoped_version_count} 个版本 /{" "}
                  {trace.scoped_chunk_count} 段分块
                </span>
                <span>模式：{trace.retrieval_mode}</span>
                <span>向量后端：{trace.embedding_backend}</span>
                <span>BM25：{trace.bm25_ms} ms</span>
                <span>向量：{trace.dense_ms} ms</span>
                {trace.rerank_applied && (
                  <span className="text-[var(--wv-accent)] font-medium">
                    精排已生效（{trace.rerank_model} · {trace.rerank_ms ?? 0} ms）
                  </span>
                )}
                {trace.rewritten_query && (
                  <span>改写词：{trace.rewritten_query}</span>
                )}
                {typeof trace.token_cache_hits === "number" && (
                  <span>词元缓存命中：{trace.token_cache_hits}</span>
                )}
              </div>
            )}

            {trace?.faq_match && (
              <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-xs text-emerald-900">
                FAQ 命中诊断：
                {String(trace.faq_match.match_type ?? "exact")} ·{" "}
                {String(trace.faq_match.standard_question ?? trace.faq_match.reason ?? "")}
              </div>
            )}

            {/* 降级原因警示 */}
            {trace?.degradation && (
              <div
                role="alert"
                className="rounded-xl border border-[var(--wv-warn-border)] bg-[var(--wv-warn-soft)] px-3.5 py-2.5 text-[length:var(--wv-meta)] text-[var(--wv-warn)] flex items-start gap-2"
              >
                <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" />
                <span>检索降级提示：{trace.degradation}</span>
              </div>
            )}

            {/* 缺失主题提示 */}
            {result.missing_topics.length > 0 && (
              <div className="wv-meta text-[var(--wv-warn)]">
                未覆盖主题：{result.missing_topics.join("、")}
              </div>
            )}

            {/* 零命中或空范围排查引导 */}
            {result.citations.length === 0 && (
              <div className="rounded-xl border border-[var(--wv-border)] bg-white px-4 py-3 wv-meta space-y-1">
                <div className="font-medium text-[var(--wv-ink)]">
                  排查建议
                </div>
                {trace && trace.scoped_chunk_count === 0 ? (
                  <p>
                    当前范围内有 0 个可用分块，请先回到「文档」列表确认资料是否已解析就绪或是否因生效日期被过滤。
                  </p>
                ) : (
                  <p>
                    当前范围内共有 {trace?.scoped_chunk_count ?? 0} 段分块，但未达到召回阈值。可对照下方候选排名，或在「文档」中点开「分块」确认原文是否包含目标关键词，修正资料后点「用原问题复测」。
                  </p>
                )}
              </div>
            )}
          </div>

          {/* 最终采用的引用片段 */}
          {result.citations.length > 0 && (
            <div className="space-y-2.5">
              <h3 className="wv-heading">
                最终采用片段（{result.citations.length}）
              </h3>
              <div className="border-t border-[var(--wv-border)] divide-y divide-[var(--wv-border)]">
                {result.citations.map((cit) => (
                  <div
                    key={cit.chunk_id}
                    className="py-3.5 flex flex-col sm:flex-row sm:items-start sm:justify-between gap-2.5"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-baseline gap-2 text-[length:var(--wv-ui)]">
                        <span className="font-semibold text-[var(--wv-accent)]">
                          [{cit.citation_index}]
                        </span>
                        <span className="font-medium text-[var(--wv-ink)]">
                          {cit.doc_title}
                        </span>
                        <span className="wv-meta">
                          {cit.version_label} · {cit.clause_code}
                        </span>
                      </div>
                      <p className="wv-meta text-[var(--wv-ink-secondary)] line-clamp-2">
                        {cit.excerpt}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => onOpenChunk(cit.chunk_id)}
                      className="wv-btn-ghost px-2.5 py-1.5 text-[var(--wv-accent)] hover:bg-[var(--wv-accent-soft)] font-medium shrink-0 self-start"
                    >
                      <Eye className="w-4 h-4" />
                      查看原文
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* 候选排名明细表（局部横向滚动，不破坏整页宽度） */}
          {trace && trace.candidates.length > 0 && (
            <div className="space-y-2.5">
              <h3 className="wv-heading">
                候选排序明细（前 {trace.candidates.length} 项）
              </h3>
              <div className="rounded-xl border border-[var(--wv-border)] overflow-x-auto bg-white">
                <table className="w-full text-left border-collapse text-[length:var(--wv-meta)]">
                  <thead>
                    <tr className="border-b border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] text-[var(--wv-ink-muted)]">
                      <th className="py-2.5 px-3 font-medium whitespace-nowrap">
                        排名
                      </th>
                      <th className="py-2.5 px-3 font-medium min-w-[200px]">
                        文档与位置
                      </th>
                      <th className="py-2.5 px-3 font-medium whitespace-nowrap">
                        BM25
                      </th>
                      <th className="py-2.5 px-3 font-medium whitespace-nowrap">
                        向量
                      </th>
                      <th className="py-2.5 px-3 font-medium whitespace-nowrap">
                        综合分
                      </th>
                      {trace.rerank_applied && (
                        <th className="py-2.5 px-3 font-medium whitespace-nowrap">
                          精排对照
                        </th>
                      )}
                      <th className="py-2.5 px-3 font-medium whitespace-nowrap text-right">
                        原文
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--wv-border)]">
                    {trace.candidates.map((c, idx) => (
                      <tr
                        key={c.chunk_id}
                        className="hover:bg-[var(--wv-surface-subtle)]"
                      >
                        <td className="py-2.5 px-3 tabular-nums font-medium text-[var(--wv-ink)]">
                          {c.final_rank ? `#${c.final_rank}` : `#${idx + 1}`}
                        </td>
                        <td className="py-2.5 px-3 space-y-0.5">
                          <div className="text-[var(--wv-ink)] font-medium">
                            {c.doc_title}{" "}
                            <span className="font-normal text-[var(--wv-ink-muted)]">
                              {c.version_label} · {c.section_path || c.clause_code}
                            </span>
                          </div>
                          {c.excerpt && (
                            <div className="text-[var(--wv-ink-muted)] line-clamp-1 max-w-[420px]">
                              {c.excerpt}
                            </div>
                          )}
                        </td>
                        <td className="py-2.5 px-3 tabular-nums whitespace-nowrap text-[var(--wv-ink-secondary)]">
                          {c.bm25_rank
                            ? `#${c.bm25_rank} (${c.bm25_score})`
                            : "-"}
                        </td>
                        <td className="py-2.5 px-3 tabular-nums whitespace-nowrap text-[var(--wv-ink-secondary)]">
                          {c.dense_rank
                            ? `#${c.dense_rank} (${c.dense_score})`
                            : "-"}
                        </td>
                        <td className="py-2.5 px-3 tabular-nums whitespace-nowrap font-medium text-[var(--wv-ink)]">
                          {c.rrf_score}
                        </td>
                        {trace.rerank_applied && (
                          <td className="py-2.5 px-3 tabular-nums whitespace-nowrap text-[var(--wv-accent)] font-medium">
                            {c.initial_rank ? `#${c.initial_rank} → #${idx + 1}` : `#${idx + 1}`}
                            {typeof c.rerank_score === "number" ? ` (${c.rerank_score.toFixed(3)})` : ""}
                          </td>
                        )}
                        <td className="py-2.5 px-3 text-right whitespace-nowrap">
                          <button
                            type="button"
                            onClick={() => onOpenChunk(c.chunk_id)}
                            className="inline-flex items-center gap-1 text-[var(--wv-accent)] hover:underline font-medium cursor-pointer"
                          >
                            <Eye className="w-3.5 h-3.5" />
                            查看原文
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
