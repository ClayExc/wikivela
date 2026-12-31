import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Eye,
  Layers,
  Lock,
  RefreshCw,
  X,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { ChunkPage, DocumentVersionSummary } from "../types";

interface DocumentChunksDrawerProps {
  version: DocumentVersionSummary | null;
  canManage: boolean;
  onClose: () => void;
  onOpenChunk: (chunkId: string) => void;
  onRetryVersion?: (version: DocumentVersionSummary) => void;
}

export function DocumentChunksDrawer({
  version,
  canManage,
  onClose,
  onOpenChunk,
  onRetryVersion,
}: DocumentChunksDrawerProps) {
  const [items, setItems] = useState<ChunkPage["items"]>([]);
  const [total, setTotal] = useState(0);
  const [indexStatus, setIndexStatus] = useState<string>("");
  const [nextCursor, setNextCursor] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<{ status: number; message: string } | null>(
    null,
  );

  async function loadPage(targetVersionId: string, cursor: number, append: boolean) {
    if (append) {
      setLoadingMore(true);
    } else {
      setLoading(true);
      setError(null);
      setItems([]);
      setTotal(0);
      setNextCursor(null);
    }
    try {
      const page = await api.listDocumentChunks(targetVersionId, cursor);
      setIndexStatus(page.index_status);
      setTotal(page.total);
      setNextCursor(page.next_cursor);
      setItems((prev) => (append ? [...prev, ...page.items] : page.items));
    } catch (err) {
      if (err instanceof ApiError) {
        setError({ status: err.status, message: err.message });
      } else {
        setError({ status: 500, message: "读取分块列表失败，请稍后重试。" });
      }
    } finally {
      setLoading(false);
      setLoadingMore(false);
    }
  }

  useEffect(() => {
    if (!version) return;
    if (version.index_status !== "ready") {
      setIndexStatus(version.index_status);
      setItems([]);
      setTotal(0);
      setNextCursor(null);
      setError(null);
      setLoading(false);
      return;
    }
    void loadPage(version.version_id, 0, false);
  }, [version?.version_id, version?.index_status]);

  if (!version) return null;

  const isNotReady =
    version.index_status !== "ready" ||
    (indexStatus !== "" && indexStatus !== "ready");

  return (
    <aside
      aria-label={`分块预览：${version.title}`}
      className="fixed inset-0 z-40 lg:static lg:inset-auto lg:z-auto w-full lg:w-[440px] shrink-0 bg-white lg:border-l border-[var(--wv-border)] flex flex-col h-full overflow-hidden"
    >
      <div className="px-5 py-3.5 border-b border-[var(--wv-border)] flex items-start justify-between gap-2.5 bg-white shrink-0">
        <div className="flex items-start gap-2.5 min-w-0">
          <span className="w-8 h-8 rounded-lg bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] flex items-center justify-center shrink-0 mt-0.5">
            <Layers className="w-4 h-4" />
          </span>
          <div className="min-w-0 space-y-0.5">
            <h3 className="text-[15px] leading-[21px] font-semibold text-[var(--wv-ink)] truncate" title={version.title}>
              分块预览：{version.title}
            </h3>
            <p className="wv-meta">
              {version.file_format.toUpperCase()} · {version.version_label}
              {!isNotReady && !loading && !error ? ` · 共 ${total} 段（只读）` : ""}
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={onClose}
          aria-label="关闭分块预览"
          className="wv-btn-ghost px-2.5 py-1.5 text-[length:var(--wv-meta)] shrink-0"
        >
          <X className="w-4 h-4" />
          关闭
        </button>
      </div>

      <div className="flex-1 overflow-y-auto px-5 py-4 space-y-3 bg-[var(--wv-surface-subtle)]">

      {/* 未解析完成 / 解析失败：明确状态，不展示误导性空白分块 */}
      {isNotReady ? (
        <div className="rounded-xl border border-[var(--wv-warn-border)] bg-[var(--wv-warn-soft)] px-4 py-3.5 space-y-2">
          <div className="flex items-center gap-2 text-[var(--wv-warn)] font-medium text-[length:var(--wv-ui)]">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            {version.index_status === "failed"
              ? "当前版本解析失败，尚未生成可用分块"
              : "当前版本正在处理中，完成后可查看分块"}
          </div>
          {version.error_message && (
            <p className="wv-meta text-[var(--wv-danger)]">
              原因：{version.error_message}
            </p>
          )}
          {canManage && version.index_status === "failed" && onRetryVersion && (
            <button
              type="button"
              onClick={() => onRetryVersion(version)}
              className="wv-btn-secondary min-h-[34px] px-3 py-1 text-[length:var(--wv-meta)]"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              重新解析
            </button>
          )}
        </div>
      ) : loading ? (
        <div aria-busy="true" className="space-y-2.5">
          {[0, 1, 2].map((i) => (
            <div
              key={i}
              className="h-16 rounded-xl bg-white border border-[var(--wv-border)] animate-pulse"
            />
          ))}
        </div>
      ) : error ? (
        <div
          role="alert"
          className="rounded-xl border border-[var(--wv-danger-border)] bg-[var(--wv-danger-soft)] px-4 py-3.5 space-y-2"
        >
          <div className="flex items-center gap-2 text-[var(--wv-danger)] font-medium text-[length:var(--wv-ui)]">
            {error.status === 403 ? (
              <Lock className="w-4 h-4 shrink-0" />
            ) : (
              <AlertTriangle className="w-4 h-4 shrink-0" />
            )}
            {error.status === 403
              ? "无权查看该文档的分块内容"
              : error.status === 404 || error.status === 501
                ? "分块预览接口尚未接通（未验证）"
                : "加载分块失败"}
          </div>
          <p className="wv-meta text-[var(--wv-ink-secondary)]">
            {error.message}
          </p>
          {error.status !== 403 && (
            <button
              type="button"
              onClick={() => void loadPage(version.version_id, 0, false)}
              className="wv-btn-secondary min-h-[34px] px-3 py-1 text-[length:var(--wv-meta)]"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              重试
            </button>
          )}
        </div>
      ) : items.length === 0 ? (
        <div className="rounded-xl border border-[var(--wv-border)] bg-white px-4 py-6 text-center wv-meta">
          当前版本没有可预览的分块。
        </div>
      ) : (
        <>
          <div className="rounded-xl border border-[var(--wv-border)] bg-white divide-y divide-[var(--wv-border)]">
            {items.map((item) => (
              <div
                key={item.chunk_id}
                className="p-3.5 space-y-1.5 hover:bg-[var(--wv-surface-subtle)] transition-colors"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 min-w-0 text-[length:var(--wv-meta)]">
                    <span className="font-semibold text-[var(--wv-accent)] tabular-nums">
                      #{item.chunk_index + 1}
                    </span>
                    <span className="font-medium text-[var(--wv-ink)]">
                      {item.location_label}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => onOpenChunk(item.chunk_id)}
                    className="wv-btn-ghost px-2 py-1 text-[length:var(--wv-meta)] text-[var(--wv-accent)] hover:bg-[var(--wv-accent-soft)] font-medium shrink-0"
                  >
                    <Eye className="w-3.5 h-3.5" />
                    查看原文
                  </button>
                </div>
                {item.section_path && (
                  <div className="wv-meta truncate" title={item.section_path}>
                    {item.section_path}
                  </div>
                )}
                <p className="wv-ui text-[var(--wv-ink-secondary)] line-clamp-3 whitespace-pre-wrap break-words">
                  {item.excerpt}
                </p>
              </div>
            ))}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <span className="wv-meta tabular-nums">
              已显示 {items.length} / {total} 段
            </span>
            {nextCursor !== null && (
              <button
                type="button"
                disabled={loadingMore}
                onClick={() =>
                  void loadPage(version.version_id, nextCursor, true)
                }
                className="wv-btn-secondary min-h-[36px] px-3.5 py-1.5"
              >
                {loadingMore ? "加载中…" : "加载更多分块"}
              </button>
            )}
          </div>
        </>
      )}
      </div>
    </aside>
  );
}
