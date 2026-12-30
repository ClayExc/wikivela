import { Eye, FileText, RefreshCw } from "lucide-react";
import {
  formatFullTime,
  formatRelativeTime,
} from "../lib/workspaceVisuals";
import type { WorkspaceDocument } from "../types";

interface RecentDocumentsListProps {
  documents: WorkspaceDocument[];
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  onSelectDocument: (
    doc: WorkspaceDocument,
    triggerEl?: HTMLElement | null,
  ) => void;
  onOpenLibrary?: (kbId: string) => void;
}

export function RecentDocumentsList({
  documents,
  loading = false,
  error = null,
  onRetry,
  onSelectDocument,
  onOpenLibrary,
}: RecentDocumentsListProps) {
  const visibleDocs = documents.slice(0, 5);

  if (!loading && !error && visibleDocs.length === 0) {
    return null;
  }

  return (
    <section aria-label="最近更新的资料" className="space-y-2">
      <h2 className="wv-heading">最近更新</h2>

      {loading ? (
        <div
          aria-busy="true"
          className="border-t border-[var(--wv-border)] divide-y divide-[var(--wv-border)]"
        >
          {[0, 1, 2].map((idx) => (
            <div
              key={idx}
              className="min-h-[var(--wv-row-min-height)] py-3 flex items-center justify-between gap-4"
            >
              <div className="h-4 w-52 max-w-[60%] rounded bg-[var(--wv-surface-hover)] animate-pulse" />
              <div className="h-3.5 w-28 rounded bg-[var(--wv-surface-hover)] animate-pulse" />
            </div>
          ))}
        </div>
      ) : error ? (
        <div
          role="alert"
          className="rounded-xl border border-[var(--wv-danger-border)] bg-[var(--wv-danger-soft)] px-4 py-3 flex flex-wrap items-center justify-between gap-2 text-[length:var(--wv-ui)] text-[var(--wv-danger)]"
        >
          <span>最近更新加载失败：{error}</span>
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              className="inline-flex items-center gap-1 font-medium underline cursor-pointer"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              重试
            </button>
          )}
        </div>
      ) : (
        /* 直接铺在白底上的细分隔线紧凑列表，行高约 52px，减少套框与胶囊堆叠 */
        <div className="border-t border-[var(--wv-border)] divide-y divide-[var(--wv-border)]">
          {visibleDocs.map((doc) => {
            const relTime = formatRelativeTime(doc.updated_at);
            const fullTime = formatFullTime(doc.updated_at);
            return (
              <div
                key={`${doc.kb_id}-${doc.version_id}`}
                className="group min-h-[var(--wv-row-min-height)] py-3 px-2 -mx-2 rounded-lg flex items-center justify-between gap-4 hover:bg-[var(--wv-surface-subtle)] transition-colors"
              >
                <button
                  type="button"
                  onClick={(e) => onSelectDocument(doc, e.currentTarget)}
                  title={`${doc.title}（${doc.kb_name}）`}
                  className="min-w-0 flex-1 flex items-center gap-3 text-left cursor-pointer"
                >
                  <FileText className="w-4 h-4 text-[var(--wv-accent)] shrink-0" />
                  <span className="min-w-0 flex-1">
                    <span className="block text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] font-medium text-[var(--wv-ink)] group-hover:text-[var(--wv-accent)] truncate transition-colors">
                      {doc.title}
                    </span>
                    <span className="block sm:hidden wv-meta truncate mt-0.5">
                      {doc.kb_name}
                      {relTime ? ` · ${relTime}` : ""}
                    </span>
                  </span>
                </button>

                <div className="shrink-0 flex items-center gap-3">
                  <div className="hidden sm:flex items-center gap-2 wv-meta">
                    {onOpenLibrary ? (
                      <button
                        type="button"
                        onClick={() => onOpenLibrary(doc.kb_id)}
                        title={`进入知识库：${doc.kb_name}`}
                        className="max-w-[160px] truncate hover:text-[var(--wv-accent)] transition-colors cursor-pointer"
                      >
                        {doc.kb_name}
                      </button>
                    ) : (
                      <span title={doc.kb_name} className="max-w-[160px] truncate">
                        {doc.kb_name}
                      </span>
                    )}
                    {relTime && (
                      <>
                        <span aria-hidden="true">·</span>
                        <span
                          title={fullTime}
                          className="tabular-nums whitespace-nowrap"
                        >
                          {relTime}
                        </span>
                      </>
                    )}
                  </div>

                  <button
                    type="button"
                    onClick={(e) => onSelectDocument(doc, e.currentTarget)}
                    aria-label={`查看原文：${doc.title}`}
                    className="wv-btn-ghost px-2.5 py-1.5 text-[var(--wv-accent)] hover:bg-[var(--wv-accent-soft)] whitespace-nowrap shrink-0"
                  >
                    <Eye className="w-4 h-4" />
                    <span className="hidden md:inline">查看原文</span>
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
