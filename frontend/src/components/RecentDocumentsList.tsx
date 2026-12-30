import { Eye, FileText, RefreshCw } from "lucide-react";
import {
  formatFullTime,
  formatRelativeTime,
  getLibraryVisual,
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
    <section aria-label="最近更新的资料" className="space-y-2.5">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-[13px] font-semibold text-slate-800">最近更新</h2>
        {!loading && !error && (
          <span className="text-xs text-slate-400">点击打开原文</span>
        )}
      </div>

      {loading ? (
        <div
          aria-busy="true"
          className="rounded-2xl border border-slate-200/80 bg-white divide-y divide-slate-100"
        >
          {[0, 1, 2].map((idx) => (
            <div
              key={idx}
              className="px-4 py-3 flex items-center justify-between gap-4"
            >
              <div className="h-4 w-48 max-w-[60%] rounded bg-slate-100 animate-pulse" />
              <div className="h-3.5 w-24 rounded bg-slate-100 animate-pulse" />
            </div>
          ))}
        </div>
      ) : error ? (
        <div
          role="alert"
          className="rounded-xl border border-rose-200 bg-rose-50/70 px-4 py-3 flex flex-wrap items-center justify-between gap-2 text-xs text-rose-800"
        >
          <span>最近更新加载失败：{error}</span>
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              className="inline-flex items-center gap-1 font-medium underline cursor-pointer"
            >
              <RefreshCw className="w-3 h-3" />
              重试
            </button>
          )}
        </div>
      ) : (
        <div className="rounded-2xl border border-slate-200/85 bg-white divide-y divide-slate-200/70 overflow-hidden">
          {visibleDocs.map((doc) => {
            const visual = getLibraryVisual(doc.kb_id);
            const relTime = formatRelativeTime(doc.updated_at);
            const fullTime = formatFullTime(doc.updated_at);
            return (
              <div
                key={`${doc.kb_id}-${doc.version_id}`}
                className="group px-4 py-2.5 flex items-center justify-between gap-3 hover:bg-[#f7fbfa] transition-colors"
              >
                <button
                  type="button"
                  onClick={(e) => onSelectDocument(doc, e.currentTarget)}
                  title={`${doc.title}（${doc.kb_name}）`}
                  className="min-w-0 flex-1 flex items-center gap-2.5 text-left cursor-pointer"
                >
                  <FileText className="w-4 h-4 text-slate-400 group-hover:text-teal-700 shrink-0 transition-colors" />
                  <span className="min-w-0 flex-1">
                    <span className="block text-[13.5px] font-medium text-slate-800 group-hover:text-teal-900 truncate">
                      {doc.title}
                    </span>
                    <span className="block sm:hidden text-[11px] text-slate-400 truncate mt-0.5">
                      {doc.kb_name}
                    </span>
                  </span>
                </button>

                <div className="shrink-0 flex items-center gap-2.5">
                  {onOpenLibrary ? (
                    <button
                      type="button"
                      onClick={() => onOpenLibrary(doc.kb_id)}
                      title={`进入知识库：${doc.kb_name}`}
                      className={`hidden sm:inline-block max-w-[140px] truncate rounded-md px-2 py-0.5 text-[11px] font-medium ${visual.badgeBg} ${visual.badgeText} hover:opacity-85 transition-opacity cursor-pointer`}
                    >
                      {doc.kb_name}
                    </button>
                  ) : (
                    <span
                      title={doc.kb_name}
                      className={`hidden sm:inline-block max-w-[140px] truncate rounded-md px-2 py-0.5 text-[11px] font-medium ${visual.badgeBg} ${visual.badgeText}`}
                    >
                      {doc.kb_name}
                    </span>
                  )}

                  {relTime && (
                    <span
                      title={fullTime}
                      className="text-xs text-slate-400 tabular-nums whitespace-nowrap"
                    >
                      {relTime}
                    </span>
                  )}

                  <button
                    type="button"
                    onClick={(e) => onSelectDocument(doc, e.currentTarget)}
                    aria-label={`查看原文：${doc.title}`}
                    className="inline-flex items-center gap-1 rounded-lg border border-transparent group-hover:border-slate-200 group-hover:bg-white px-2 py-1 text-xs text-slate-500 group-hover:text-teal-800 transition-colors cursor-pointer"
                  >
                    <Eye className="w-3.5 h-3.5" />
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
