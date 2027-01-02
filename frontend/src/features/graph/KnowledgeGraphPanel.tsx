import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Eye, GitFork, RefreshCw, Trash2 } from "lucide-react";
import { ApiError } from "../../lib/api";
import {
  knowledgeV09Api,
  type SpaceGraphResponse,
  type SpacePatrolResponse,
} from "./api";

interface KnowledgeGraphPanelProps {
  kbId: string;
  canManage: boolean;
  onOpenChunk: (chunkId: string) => void;
}

export function KnowledgeGraphPanel({
  kbId,
  canManage,
  onOpenChunk,
}: KnowledgeGraphPanelProps) {
  const [graph, setGraph] = useState<SpaceGraphResponse | null>(null);
  const [patrol, setPatrol] = useState<SpacePatrolResponse | null>(null);
  const [entityQ, setEntityQ] = useState("");
  const [relType, setRelType] = useState("");
  const [loading, setLoading] = useState(true);
  const [rebuilding, setRebuilding] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [g, p] = await Promise.all([
        knowledgeV09Api.getGraph(kbId, { q: entityQ, relation_type: relType }),
        knowledgeV09Api.getPatrol(kbId),
      ]);
      setGraph(g);
      setPatrol(p);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "加载图谱与巡检信息失败");
    } finally {
      setLoading(false);
    }
  }, [kbId, entityQ, relType]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  async function handleRebuild() {
    setRebuilding(true);
    setNotice(null);
    setError(null);
    try {
      const res = await knowledgeV09Api.rebuildGraph(kbId);
      setNotice(
        `已完成图谱重建：处理 ${res.versions_processed} 个活跃版本，抽取 ${res.entities} 个实体、${res.relations} 条可溯源关系`,
      );
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "图谱重建失败");
    } finally {
      setRebuilding(false);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <GitFork className="w-4 h-4 text-[var(--wv-accent)]" />
          <h2 className="wv-heading">实体关系图谱与知识巡检</h2>
          {graph && (
            <span className="wv-meta tabular-nums">
              {graph.node_count} 实体 · {graph.edge_count} 条可溯源关系
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            aria-label="筛选实体名称"
            value={entityQ}
            onChange={(e) => setEntityQ(e.target.value)}
            placeholder="按实体名或别名筛选…"
            className="wv-input w-44 px-3 py-1.5"
          />
          <select
            aria-label="筛选关系类型"
            value={relType}
            onChange={(e) => setRelType(e.target.value)}
            className="wv-input px-2.5 py-1.5"
          >
            <option value="">全部关系类型</option>
            {(graph?.relation_types ?? []).map((rt) => (
              <option key={rt} value={rt}>
                {rt}
              </option>
            ))}
          </select>
          {canManage && (
            <button
              type="button"
              disabled={rebuilding}
              onClick={() => void handleRebuild()}
              className="wv-btn-secondary"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${rebuilding ? "animate-spin" : ""}`} />
              {rebuilding ? "重建中…" : "刷新图谱"}
            </button>
          )}
        </div>
      </div>

      {notice && (
        <div className="rounded-xl border border-[var(--wv-accent-border)] bg-[var(--wv-accent-soft)] px-4 py-2.5 wv-ui">
          {notice}
        </div>
      )}
      {error && (
        <div className="rounded-xl border border-[var(--wv-danger-border)] bg-[var(--wv-danger-soft)] px-4 py-2.5 wv-ui text-[var(--wv-danger)]">
          {error}
        </div>
      )}

      {loading ? (
        <div className="h-32 rounded-2xl bg-[var(--wv-surface-subtle)] animate-pulse" />
      ) : (
        <>
          {/* 核心实体标签云 */}
          <section className="rounded-2xl border border-[var(--wv-border)] bg-white p-4 space-y-2.5">
            <div className="wv-meta font-medium text-[var(--wv-ink)]">
              已授权实体节点（点击快速筛选关联关系）
            </div>
            {!graph || graph.nodes.length === 0 ? (
              <p className="wv-meta">当前空间暂无图谱节点，上传或刷新文档后将自动抽取。</p>
            ) : (
              <div className="flex flex-wrap gap-2">
                {graph.nodes.slice(0, 32).map((n) => (
                  <button
                    key={n.entity_id}
                    type="button"
                    onClick={() => setEntityQ(entityQ === n.name ? "" : n.name)}
                    className={`px-2.5 py-1 rounded-lg border text-[length:var(--wv-meta)] cursor-pointer transition-colors ${
                      entityQ === n.name
                        ? "border-[var(--wv-accent)] bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] font-medium"
                        : "border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] text-[var(--wv-ink)] hover:border-[var(--wv-accent-border)]"
                    }`}
                  >
                    {n.name}
                    {n.disambiguator ? `（${n.disambiguator}）` : ""}
                    <span className="ml-1 opacity-60 tabular-nums">{n.degree}</span>
                  </button>
                ))}
              </div>
            )}
          </section>

          {/* 可溯源关系列表 */}
          <section className="rounded-2xl border border-[var(--wv-border)] bg-white divide-y divide-[var(--wv-border)]">
            {!graph || graph.edges.length === 0 ? (
              <div className="p-6 text-center wv-meta">未命中符合条件的实体关系。</div>
            ) : (
              graph.edges.slice(0, 40).map((e) => (
                <div key={e.relation_id} className="p-3.5 space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5 text-[length:var(--wv-ui)]">
                      <span className="font-semibold text-[var(--wv-ink)]">{e.source_name}</span>
                      <span className="px-2 py-0.5 rounded bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] text-[length:var(--wv-meta)]">
                        —{e.relation_type}→
                      </span>
                      <span className="font-semibold text-[var(--wv-ink)]">{e.target_name}</span>
                      <span className="wv-meta">
                        · {e.doc_title} {e.version_label}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        onClick={() => onOpenChunk(e.source_chunk_id)}
                        className="wv-btn-ghost px-2 py-1 text-[length:var(--wv-meta)] text-[var(--wv-accent)]"
                      >
                        <Eye className="w-3.5 h-3.5" />
                        回源原文
                      </button>
                      {canManage && (
                        <button
                          type="button"
                          onClick={async () => {
                            await knowledgeV09Api.revokeRelation(e.relation_id);
                            setNotice(`已撤销错误关系「${e.source_name} → ${e.target_name}」`);
                            await loadData();
                          }}
                          className="wv-btn-ghost px-2 py-1 text-[length:var(--wv-meta)] text-[var(--wv-danger)]"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                          撤销
                        </button>
                      )}
                    </div>
                  </div>
                  {e.evidence_excerpt && (
                    <p className="wv-meta line-clamp-2">{e.evidence_excerpt}</p>
                  )}
                </div>
              ))
            )}
          </section>

          {/* 知识巡检 */}
          {patrol && (
            <section
              aria-label="知识库健康巡检"
              className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 space-y-3"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 font-medium text-[length:var(--wv-ui)] text-[var(--wv-ink)]">
                  {patrol.open_issues > 0 ? (
                    <AlertTriangle className="w-4 h-4 text-[var(--wv-warn)]" />
                  ) : (
                    <CheckCircle2 className="w-4 h-4 text-[var(--wv-accent)]" />
                  )}
                  知识巡检（待处理 {patrol.open_issues} · 已处理 {patrol.resolved_issues}）
                </div>
              </div>
              {patrol.issues.length === 0 ? (
                <p className="wv-meta">当前空间未发现过时 Wiki、失效来源、过期版本或 FAQ 冲突。</p>
              ) : (
                <div className="rounded-xl border border-[var(--wv-border)] bg-white divide-y divide-[var(--wv-border)]">
                  {patrol.issues.map((iss) => (
                    <div
                      key={iss.issue_id}
                      className="px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2"
                    >
                      <div className="space-y-0.5 min-w-0">
                        <div className="text-[length:var(--wv-ui)] text-[var(--wv-ink)]">
                          {iss.title}
                        </div>
                        <div className="wv-meta">{iss.detail}</div>
                      </div>
                      {iss.resolved ? (
                        <span className="wv-meta text-[var(--wv-accent)]">已复核处理</span>
                      ) : canManage ? (
                        <button
                          type="button"
                          onClick={async () => {
                            await knowledgeV09Api.resolvePatrol(kbId, {
                              issue_id: iss.issue_id,
                              issue_type: iss.issue_type,
                              target_id: iss.target_id,
                              resolution_note: "管理员已复核确认",
                            });
                            await loadData();
                          }}
                          className="wv-btn-secondary min-h-[30px] px-2.5 py-1 text-[length:var(--wv-meta)]"
                        >
                          标记已复核
                        </button>
                      ) : null}
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}
        </>
      )}
    </div>
  );
}
