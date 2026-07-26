"use client";

import {
  AlertTriangle,
  BarChart3,
  Clock3,
  FileSearch,
  Gauge,
  Link2,
} from "lucide-react";
import type {
  FilterNotice,
  RetrievalDebug,
  SourceInfo,
} from "@/lib/api";

export interface AnswerDetails {
  sources: SourceInfo[];
  notice?: FilterNotice;
  debug?: RetrievalDebug;
  elapsed?: number;
}

interface RetrievalDetailsProps {
  details?: AnswerDetails;
  debugEnabled: boolean;
  onDebugEnabledChange: (value: boolean) => void;
}

function formatScore(value?: number | null) {
  return typeof value === "number" ? value.toFixed(4) : "—";
}

const INTENT_LABELS = {
  factual: "事实查询",
  summary: "总结归纳",
  comparison: "比较分析",
  reasoning: "推理方案",
  conversational: "日常对话",
} as const;

export function RetrievalDetails({
  details,
  debugEnabled,
  onDebugEnabledChange,
}: RetrievalDetailsProps) {
  return (
    <div className="panel-content detail-panel">
      <div className="panel-heading">
        <div>
          <p className="eyebrow">可解释性</p>
          <h2>来源与检索</h2>
        </div>
      </div>

      <label className="debug-switch">
        <span>
          <strong>检索调试</strong>
          <small>展示排名、分数与阶段耗时</small>
        </span>
        <input
          type="checkbox"
          checked={debugEnabled}
          onChange={(event) => onDebugEnabledChange(event.target.checked)}
        />
        <span className="switch-track" aria-hidden="true" />
      </label>

      {details?.notice ? (
        <div className="notice-card">
          <AlertTriangle size={17} />
          <div>
            <strong>检索范围已调整</strong>
            <p>{details.notice.message}</p>
            <small>
              已忽略：{details.notice.ignored_doc_ids.join("、")} · 命中{" "}
              {details.notice.matched_document_count} 份文档
            </small>
          </div>
        </div>
      ) : null}

      {details?.debug?.timings_ms.rerank_degraded_reason ? (
        <div className="notice-card">
          <AlertTriangle size={17} />
          <div>
            <strong>精排已自动降级</strong>
            <p>
              Reranker（重排模型）未在时间预算内完成，本次已使用
              Hybrid（混合检索）结果继续回答。
            </p>
          </div>
        </div>
      ) : null}

      <section className="detail-section">
        <div className="section-title">
          <Link2 size={15} />
          回答来源
          <span>{details?.sources.length ?? 0}</span>
        </div>
        {details?.sources.length ? (
          <div className="source-list">
            {details.sources.map((source, index) => (
              <article className="source-card" key={`${source.filename}-${index}`}>
                <div className="source-card-head">
                  <span className="source-number">{index + 1}</span>
                  <div>
                    <strong>{source.filename}</strong>
                    <small>
                      {source.location ??
                        (source.page != null
                          ? `第 ${source.page} 页`
                          : "文档片段")}
                    </small>
                  </div>
                </div>
                <p>{source.content}</p>
              </article>
            ))}
          </div>
        ) : (
          <div className="detail-empty">
            <FileSearch size={24} />
            <p>生成回答后，这里会显示引用来源。</p>
          </div>
        )}
      </section>

      {details?.debug ? (
        <>
          <section className="detail-section">
            <div className="section-title">
              <Clock3 size={15} />
              阶段耗时
            </div>
            <div className="timing-grid">
              <div>
                <small>
                  总耗时
                  {details.debug.timings_ms.cache_hit ? " · 缓存命中" : ""}
                </small>
                <strong>{details.debug.timings_ms.total_ms.toFixed(0)} ms</strong>
              </div>
              <div>
                <small>Dense</small>
                <strong>{details.debug.timings_ms.dense_ms.toFixed(0)} ms</strong>
              </div>
              <div>
                <small>BM25</small>
                <strong>{details.debug.timings_ms.sparse_ms.toFixed(0)} ms</strong>
              </div>
              <div>
                <small>融合</small>
                <strong>{details.debug.timings_ms.fusion_ms.toFixed(0)} ms</strong>
              </div>
              <div>
                <small>精排</small>
                <strong>
                  {details.debug.timings_ms.rerank_applied
                    ? `${details.debug.timings_ms.rerank_ms.toFixed(0)} ms`
                    : details.debug.timings_ms.rerank_degraded_reason
                      ? "已降级"
                      : "未启用"}
                </strong>
              </div>
            </div>
          </section>

          {details.debug.context_selection?.input_candidates ? (
            <section className="detail-section">
              <div className="section-title">
                <FileSearch size={15} />
                上下文选择
              </div>
              <div className="timing-grid">
                <div>
                  <small>候选 → 最终</small>
                  <strong>
                    {details.debug.context_selection.input_candidates} →{" "}
                    {details.debug.context_selection.selected_candidates}
                  </strong>
                </div>
                <div>
                  <small>覆盖文档</small>
                  <strong>
                    {details.debug.context_selection.distinct_documents} 份
                  </strong>
                </div>
                <div>
                  <small>近重复移除</small>
                  <strong>
                    {details.debug.context_selection.near_duplicates_removed}
                  </strong>
                </div>
                <div>
                  <small>单文档优先上限</small>
                  <strong>
                    {details.debug.context_selection.max_chunks_per_document}
                  </strong>
                </div>
              </div>
            </section>
          ) : null}

          {details.debug.query_plan ? (
            <section className="detail-section">
              <div className="section-title">
                <Gauge size={15} />
                查询规划
              </div>
              <div className="timing-grid">
                <div>
                  <small>识别意图</small>
                  <strong>
                    {INTENT_LABELS[details.debug.query_plan.intent]}
                  </strong>
                </div>
                <div>
                  <small>多轮改写</small>
                  <strong>
                    {details.debug.query_plan.rewritten ? "已启用" : "未使用"}
                  </strong>
                </div>
                <div>
                  <small>HyDE 假设检索</small>
                  <strong>
                    {details.debug.query_plan.hyde_used ? "已启用" : "未使用"}
                  </strong>
                </div>
                <div>
                  <small>实际检索问题</small>
                  <strong title={details.debug.query}>
                    {details.debug.query.length > 18
                      ? `${details.debug.query.slice(0, 18)}…`
                      : details.debug.query}
                  </strong>
                </div>
              </div>
            </section>
          ) : null}

          <section className="detail-section">
            <div className="section-title">
              <BarChart3 size={15} />
              候选排名
              <span>{details.debug.candidates.length}</span>
            </div>
            <div className="candidate-list">
              {details.debug.candidates.slice(0, 10).map((candidate) => (
                <article className="candidate-row" key={candidate.chunk_id}>
                  <span className="candidate-rank">
                    {candidate.final_rank ?? "—"}
                  </span>
                  <div className="candidate-copy">
                    <strong>{candidate.filename}</strong>
                    <small>
                      Dense {candidate.dense_rank ?? "—"} · BM25{" "}
                      {candidate.bm25_rank ?? "—"}
                    </small>
                  </div>
                  <div className="candidate-score">
                    <Gauge size={13} />
                    {formatScore(
                      candidate.rerank_score ?? candidate.rrf_score,
                    )}
                  </div>
                </article>
              ))}
            </div>
          </section>
        </>
      ) : debugEnabled ? (
        <div className="debug-hint">下一次提问将返回检索排名与耗时。</div>
      ) : null}
    </div>
  );
}
