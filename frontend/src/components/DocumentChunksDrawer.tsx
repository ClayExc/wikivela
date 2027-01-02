import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Eye,
  Layers,
  Lock,
  Pencil,
  RefreshCw,
  RotateCcw,
  X,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { knowledgeV09Api, type ChunkRevisionsResponse } from "../features/graph/api";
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
  const [editingChunkId, setEditingChunkId] = useState<string | null>(null);
  const [chunkRevInfo, setChunkRevInfo] = useState<ChunkRevisionsResponse | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [editNote, setEditNote] = useState("");
  const [editBusy, setEditBusy] = useState(false);
  const [editMsg, setEditMsg] = useState<string | null>(null);

  async function openChunkEditor(chunkId: string) {
    setEditingChunkId(chunkId);
    setEditMsg(null);
    setEditBusy(true);
    try {
      const rev = await knowledgeV09Api.getChunkRevisions(chunkId);
      setChunkRevInfo(rev);
      setEditDraft(rev.current_content);
      setEditNote("");
    } catch (err) {
      setEditMsg(err instanceof ApiError ? err.message : "读取分块修订失败");
    } finally {
      setEditBusy(false);
    }
  }

  async function saveChunkEdit() {
    if (!editingChunkId || !chunkRevInfo || !version) return;
    setEditBusy(true);
    setEditMsg(null);
    try {
      const updated = await knowledgeV09Api.editChunk(editingChunkId, {
        content: editDraft,
        expected_revision: chunkRevInfo.current_revision,
        change_note: editNote.trim() || "人工微调分块",
      });
      setChunkRevInfo(updated);
      setEditDraft(updated.current_content);
      setEditMsg(`已保存修订 v${updated.current_revision} 并局部重建索引`);
      await loadPage(version.version_id, 0, false);
    } catch (err) {
      setEditMsg(err instanceof ApiError ? err.message : "保存分块修订失败");
    } finally {
      setEditBusy(false);
    }
  }

  async function handleChunkRollback() {
    if (!editingChunkId || !chunkRevInfo || !version) return;
    setEditBusy(true);
    setEditMsg(null);
    try {
      const updated = await knowledgeV09Api.rollbackChunk(editingChunkId, {
        target_revision: 0,
        expected_revision: chunkRevInfo.current_revision,
      });
      setChunkRevInfo(updated);
      setEditDraft(updated.current_content);
      setEditMsg("已回滚至导入原文并更新索引");
      await loadPage(version.version_id, 0, false);
    } catch (err) {
      setEditMsg(err instanceof ApiError ? err.message : "回滚失败");
    } finally {
      setEditBusy(false);
    }
  }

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
              {!isNotReady && !loading && !error
                ? ` · 共 ${total} 段（${canManage ? "可微调" : "只读"}）`
                : ""}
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
                  <div className="flex items-center gap-1 shrink-0">
                    {canManage && (
                      <button
                        type="button"
                        onClick={() => void openChunkEditor(item.chunk_id)}
                        className="wv-btn-ghost px-2 py-1 text-[length:var(--wv-meta)] text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-subtle)]"
                      >
                        <Pencil className="w-3.5 h-3.5" />
                        编辑
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => onOpenChunk(item.chunk_id)}
                      className="wv-btn-ghost px-2 py-1 text-[length:var(--wv-meta)] text-[var(--wv-accent)] hover:bg-[var(--wv-accent-soft)] font-medium"
                    >
                      <Eye className="w-3.5 h-3.5" />
                      查看原文
                    </button>
                  </div>
                </div>
                {item.section_path && (
                  <div className="wv-meta truncate" title={item.section_path}>
                    {item.section_path}
                  </div>
                )}
                <p className="wv-ui text-[var(--wv-ink-secondary)] line-clamp-3 whitespace-pre-wrap break-words">
                  {item.excerpt}
                </p>
                {editingChunkId === item.chunk_id && (
                  <div className="mt-2 rounded-xl border border-[var(--wv-accent-border)] bg-[var(--wv-surface-subtle)] p-3 space-y-2">
                    <div className="flex items-center justify-between wv-meta">
                      <span>
                        分块在线修订（当前 v{chunkRevInfo?.current_revision ?? 0}）
                      </span>
                      <button
                        type="button"
                        onClick={() => setEditingChunkId(null)}
                        className="underline cursor-pointer"
                      >
                        收起
                      </button>
                    </div>
                    <textarea
                      aria-label="分块编辑正文"
                      rows={4}
                      value={editDraft}
                      onChange={(e) => setEditDraft(e.target.value)}
                      className="wv-input w-full px-2.5 py-1.5 text-[length:var(--wv-meta)]"
                    />
                    <input
                      type="text"
                      value={editNote}
                      onChange={(e) => setEditNote(e.target.value)}
                      placeholder="修订说明（可选）"
                      className="wv-input w-full px-2.5 py-1 text-[length:var(--wv-meta)]"
                    />
                    {editMsg && <div className="wv-meta text-[var(--wv-accent)]">{editMsg}</div>}
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        disabled={editBusy}
                        onClick={() => void saveChunkEdit()}
                        className="wv-btn-primary min-h-[30px] px-2.5 py-1 text-[length:var(--wv-meta)]"
                      >
                        {editBusy ? "保存中…" : "保存并重建局部索引"}
                      </button>
                      {(chunkRevInfo?.current_revision ?? 0) > 0 && (
                        <button
                          type="button"
                          disabled={editBusy}
                          onClick={() => void handleChunkRollback()}
                          className="wv-btn-secondary min-h-[30px] px-2.5 py-1 text-[length:var(--wv-meta)]"
                        >
                          <RotateCcw className="w-3.5 h-3.5" />
                          回滚原文
                        </button>
                      )}
                    </div>
                  </div>
                )}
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
