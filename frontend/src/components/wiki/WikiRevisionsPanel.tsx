import { useEffect, useState } from "react";
import { AlertTriangle, GitCompare, History, Lock, RotateCcw, X } from "lucide-react";
import { ApiError } from "../../lib/api";
import { formatFullTime } from "../../lib/workspaceVisuals";
import {
  isWikiUnavailableError,
  type WikiClient,
  type WikiPageDetail,
  type WikiRevisionItem,
} from "./wikiClient";
import { WikiDiffPreview } from "./WikiDiffPreview";

interface WikiRevisionsPanelProps {
  page: WikiPageDetail;
  canManage: boolean;
  client: WikiClient;
  onClose: () => void;
  onRestored: (nextPage: WikiPageDetail) => void;
}

export function WikiRevisionsPanel({
  page,
  canManage,
  client,
  onClose,
  onRestored,
}: WikiRevisionsPanelProps) {
  const [revisions, setRevisions] = useState<WikiRevisionItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [compareRev, setCompareRev] = useState<WikiRevisionItem | null>(null);
  const [restoringRev, setRestoringRev] = useState<number | null>(null);
  const [restoreError, setRestoreError] = useState<string | null>(null);

  async function loadRevisions() {
    setLoading(true);
    setError(null);
    try {
      const list = await client.listWikiRevisions(page.page_id);
      setRevisions(list);
    } catch (err) {
      if (isWikiUnavailableError(err)) {
        setError("修订历史接口（listWikiRevisions）尚未接通（未验证）。");
      } else if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("加载修订历史失败，请稍后重试。");
      }
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadRevisions();
    setCompareRev(null);
    setRestoreError(null);
  }, [page.page_id, page.revision]);

  async function handleRestore(rev: WikiRevisionItem) {
    if (!canManage || restoringRev !== null) return;
    setRestoringRev(rev.revision);
    setRestoreError(null);
    try {
      const restored = await client.restoreWikiDraft(
        page.page_id,
        rev.revision,
        page.revision,
      );
      onRestored(restored);
    } catch (err) {
      if (isWikiUnavailableError(err)) {
        setRestoreError("恢复草稿接口（restoreWikiDraft）尚未接通（未验证）。");
      } else if (err instanceof ApiError) {
        setRestoreError(err.message);
      } else {
        setRestoreError("恢复历史修订失败，请检查关联来源是否仍可访问。");
      }
    } finally {
      setRestoringRev(null);
    }
  }

  return (
    <section
      aria-label="Wiki 修订历史"
      className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-5 space-y-4"
    >
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <History className="w-4 h-4 text-[var(--wv-accent)]" />
          <h3 className="wv-heading">修订历史（{page.title}）</h3>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="wv-btn-ghost px-2.5 py-1 text-[length:var(--wv-meta)]"
        >
          <X className="w-4 h-4" />
          关闭
        </button>
      </div>

      {restoreError && (
        <div
          role="alert"
          className="rounded-xl border border-[var(--wv-danger-border)] bg-[var(--wv-danger-soft)] px-4 py-3 text-[length:var(--wv-ui)] text-[var(--wv-danger)] flex items-start gap-2"
        >
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          <span>{restoreError}</span>
        </div>
      )}

      {loading ? (
        <div aria-busy="true" className="space-y-2">
          <div className="h-12 rounded-xl bg-white border border-[var(--wv-border)] animate-pulse" />
          <div className="h-12 rounded-xl bg-white border border-[var(--wv-border)] animate-pulse" />
        </div>
      ) : error ? (
        <div
          role="status"
          className="rounded-xl border border-[var(--wv-border)] bg-white px-4 py-4 text-[length:var(--wv-ui)] text-[var(--wv-ink-secondary)]"
        >
          {error}
        </div>
      ) : revisions.length === 0 ? (
        <div className="rounded-xl border border-[var(--wv-border)] bg-white px-4 py-5 text-center wv-meta">
          暂无历史修订记录。
        </div>
      ) : (
        <div className="rounded-xl border border-[var(--wv-border)] bg-white divide-y divide-[var(--wv-border)]">
          {revisions.map((rev) => {
            const isBlocked = rev.status === "blocked";
            const isCurrent = rev.revision === page.revision;
            return (
              <div
                key={rev.revision}
                className="px-4 py-3 flex flex-wrap items-center justify-between gap-3"
              >
                <div className="min-w-0 flex-1 space-y-0.5">
                  <div className="flex flex-wrap items-center gap-2 text-[length:var(--wv-ui)]">
                    <span className="font-semibold text-[var(--wv-ink)] tabular-nums">
                      r{rev.revision}
                    </span>
                    <span className="truncate font-medium text-[var(--wv-ink)]">
                      {isBlocked ? "来源受限修订" : rev.title}
                    </span>
                    {rev.status === "published" && (
                      <span className="wv-meta text-[var(--wv-accent)] font-medium">
                        已发布
                      </span>
                    )}
                    {rev.status === "draft" && (
                      <span className="wv-meta text-[var(--wv-warn)]">草稿</span>
                    )}
                    {isBlocked && (
                      <span className="inline-flex items-center gap-1 wv-meta text-[var(--wv-danger)] font-medium">
                        <Lock className="w-3 h-3" />
                        来源失效已阻断
                      </span>
                    )}
                    {isCurrent && (
                      <span className="wv-meta text-[var(--wv-ink-muted)]">
                        当前
                      </span>
                    )}
                  </div>
                  <div className="wv-meta flex flex-wrap items-center gap-x-2 gap-y-0.5 tabular-nums">
                    <span>{rev.source_count} 处来源</span>
                    {rev.editor_name && (
                      <>
                        <span aria-hidden="true">·</span>
                        <span>{rev.editor_name}</span>
                      </>
                    )}
                    <span aria-hidden="true">·</span>
                    <span>{formatFullTime(rev.created_at) || rev.created_at}</span>
                  </div>
                  {isBlocked && rev.blocked_reason && (
                    <div className="wv-meta text-[var(--wv-danger)]">
                      {rev.blocked_reason}
                    </div>
                  )}
                </div>

                <div className="flex items-center gap-1.5 shrink-0">
                  {!isBlocked && rev.content !== undefined && !isCurrent && (
                    <button
                      type="button"
                      onClick={() =>
                        setCompareRev((prev) =>
                          prev?.revision === rev.revision ? null : rev,
                        )
                      }
                      className="wv-btn-ghost px-2.5 py-1 text-[length:var(--wv-meta)] text-[var(--wv-accent)] hover:bg-[var(--wv-accent-soft)]"
                    >
                      <GitCompare className="w-3.5 h-3.5" />
                      {compareRev?.revision === rev.revision ? "收起对比" : "对比"}
                    </button>
                  )}
                  {canManage && !isBlocked && !isCurrent && (
                    <button
                      type="button"
                      disabled={restoringRev !== null}
                      onClick={() => void handleRestore(rev)}
                      className="wv-btn-secondary min-h-[32px] px-2.5 py-1 text-[length:var(--wv-meta)]"
                    >
                      <RotateCcw className="w-3.5 h-3.5" />
                      {restoringRev === rev.revision
                        ? "恢复中…"
                        : "恢复为新草稿"}
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {compareRev && compareRev.status !== "blocked" && (
        <WikiDiffPreview
          beforeLabel={`历史修订 r${compareRev.revision}`}
          afterLabel={`当前版本 r${page.revision}`}
          beforeTitle={compareRev.title}
          afterTitle={page.title}
          beforeSummary={compareRev.summary}
          afterSummary={page.summary}
          beforeContent={compareRev.content ?? ""}
          afterContent={page.content}
        />
      )}
    </section>
  );
}
