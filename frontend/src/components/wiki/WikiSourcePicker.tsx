import { useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  Check,
  ChevronDown,
  ChevronUp,
  Layers,
  Plus,
  Trash2,
} from "lucide-react";
import { api, ApiError } from "../../lib/api";
import type { ChunkPage, DocumentVersionSummary } from "../../types";
import type { WikiSourceRef } from "./wikiClient";

interface WikiSourcePickerProps {
  readyDocs: DocumentVersionSummary[];
  selectedRefs: WikiSourceRef[];
  onChangeRefs: (next: WikiSourceRef[]) => void;
  onInsertMarker: (refIndex: number) => void;
}

export function WikiSourcePicker({
  readyDocs,
  selectedRefs,
  onChangeRefs,
  onInsertMarker,
}: WikiSourcePickerProps) {
  const [browserOpen, setBrowserOpen] = useState(false);
  const [selectedDocVersionId, setSelectedDocVersionId] = useState<string>("");
  const [chunks, setChunks] = useState<ChunkPage["items"]>([]);
  const [totalChunks, setTotalChunks] = useState(0);
  const [nextCursor, setNextCursor] = useState<number | null>(null);
  const [loadingChunks, setLoadingChunks] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [chunkError, setChunkError] = useState<string | null>(null);

  const activeDoc =
    readyDocs.find((d) => d.version_id === selectedDocVersionId) ?? null;
  const selectedChunkIds = new Set(selectedRefs.map((r) => r.chunk_id));

  async function loadDocChunks(
    versionId: string,
    cursor: number,
    append: boolean,
  ) {
    if (!versionId) return;
    if (append) setLoadingMore(true);
    else {
      setLoadingChunks(true);
      setChunkError(null);
      setChunks([]);
      setNextCursor(null);
      setTotalChunks(0);
    }
    try {
      const page = await api.listDocumentChunks(versionId, cursor);
      setTotalChunks(page.total);
      setNextCursor(page.next_cursor);
      setChunks((prev) => (append ? [...prev, ...page.items] : page.items));
    } catch (err) {
      setChunkError(
        err instanceof ApiError ? err.message : "加载文档分块失败，请稍后重试",
      );
    } finally {
      setLoadingChunks(false);
      setLoadingMore(false);
    }
  }

  function handleSelectDoc(versionId: string) {
    setSelectedDocVersionId(versionId);
    if (versionId) {
      void loadDocChunks(versionId, 0, false);
    } else {
      setChunks([]);
      setNextCursor(null);
      setTotalChunks(0);
    }
  }

  function handleAddChunk(item: ChunkPage["items"][number]) {
    if (!activeDoc || selectedChunkIds.has(item.chunk_id)) return;
    const nextIndex =
      selectedRefs.reduce((max, r) => Math.max(max, r.ref_index), 0) + 1;
    const added: WikiSourceRef = {
      ref_index: nextIndex,
      doc_id: activeDoc.doc_id,
      version_id: activeDoc.version_id,
      chunk_id: item.chunk_id,
      doc_title: activeDoc.title,
      version_label: activeDoc.version_label,
      location_label: item.location_label,
      section_path: item.section_path,
      excerpt: item.excerpt,
      status: "ok",
    };
    onChangeRefs([...selectedRefs, added]);
  }

  function handleRemoveRef(chunkId: string) {
    onChangeRefs(selectedRefs.filter((r) => r.chunk_id !== chunkId));
  }

  return (
    <section
      aria-label="同库来源证据选择"
      className="rounded-xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="space-y-0.5">
          <div className="flex items-center gap-2">
            <BookOpen className="w-4 h-4 text-[var(--wv-accent)]" />
            <h4 className="text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]">
              已选同库来源（{selectedRefs.length}）
            </h4>
          </div>
          <p className="wv-meta">
            仅可选择当前知识库中的就绪文档片段；在正文使用 [编号] 标注出处。
          </p>
        </div>

        <button
          type="button"
          onClick={() => setBrowserOpen((v) => !v)}
          disabled={readyDocs.length === 0}
          className="wv-btn-secondary min-h-[34px] px-3 py-1 text-[length:var(--wv-meta)]"
        >
          <Layers className="w-3.5 h-3.5" />
          {browserOpen ? "收起片段列表" : "从本库选择片段"}
          {browserOpen ? (
            <ChevronUp className="w-3.5 h-3.5" />
          ) : (
            <ChevronDown className="w-3.5 h-3.5" />
          )}
        </button>
      </div>

      {readyDocs.length === 0 && (
        <p className="wv-meta text-[var(--wv-warn)]">
          当前知识库暂无可用文档，请先在「文档」页签上传资料后再关联原文证据。
        </p>
      )}

      {/* 已选来源列表 */}
      {selectedRefs.length > 0 ? (
        <div className="rounded-lg border border-[var(--wv-border)] bg-white divide-y divide-[var(--wv-border)]">
          {selectedRefs.map((ref) => (
            <div
              key={`${ref.chunk_id}-${ref.ref_index}`}
              className="px-3.5 py-2.5 flex flex-wrap items-start justify-between gap-2"
            >
              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="flex flex-wrap items-center gap-2 text-[length:var(--wv-meta)]">
                  <span className="font-semibold text-[var(--wv-accent)] tabular-nums">
                    [{ref.ref_index}]
                  </span>
                  <span className="font-medium text-[var(--wv-ink)]">
                    {ref.doc_title}
                  </span>
                  <span>
                    {ref.version_label} · {ref.location_label}
                  </span>
                  {ref.status === "outdated" && (
                    <span className="inline-flex items-center gap-1 text-[var(--wv-warn)] font-medium">
                      <AlertTriangle className="w-3 h-3" />
                      源文档已更新
                    </span>
                  )}
                  {ref.status === "unavailable" && (
                    <span className="inline-flex items-center gap-1 text-[var(--wv-danger)] font-medium">
                      <AlertTriangle className="w-3 h-3" />
                      来源不可访问
                    </span>
                  )}
                </div>
                {ref.excerpt && (
                  <p className="wv-meta text-[var(--wv-ink-secondary)] line-clamp-2">
                    {ref.excerpt}
                  </p>
                )}
              </div>

              <div className="flex items-center gap-1 shrink-0">
                <button
                  type="button"
                  onClick={() => onInsertMarker(ref.ref_index)}
                  className="wv-btn-ghost px-2 py-1 text-[length:var(--wv-meta)] text-[var(--wv-accent)] hover:bg-[var(--wv-accent-soft)]"
                >
                  插入 [{ref.ref_index}]
                </button>
                <button
                  type="button"
                  aria-label={`移除来源 [${ref.ref_index}]`}
                  onClick={() => handleRemoveRef(ref.chunk_id)}
                  className="wv-btn-ghost px-1.5 py-1 text-[var(--wv-ink-muted)] hover:text-[var(--wv-danger)] hover:bg-[var(--wv-danger-soft)]"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="rounded-lg border border-dashed border-[var(--wv-border-strong)] bg-white px-3.5 py-3 wv-meta text-center">
          尚未添加原文来源片段，点击右上角「从本库选择片段」添加。
        </div>
      )}

      {/* 同库文档分块浏览器 */}
      {browserOpen && readyDocs.length > 0 && (
        <div className="rounded-xl border border-[var(--wv-accent-border)] bg-white p-3.5 space-y-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <label
              htmlFor="wv-wiki-source-doc"
              className="wv-meta font-medium text-[var(--wv-ink)] shrink-0"
            >
              选择本库文档
            </label>
            <select
              id="wv-wiki-source-doc"
              value={selectedDocVersionId}
              onChange={(e) => handleSelectDoc(e.target.value)}
              className="wv-input flex-1 min-w-[200px] px-3 py-1.5"
            >
              <option value="">请选择文档…</option>
              {readyDocs.map((doc) => (
                <option key={doc.version_id} value={doc.version_id}>
                  {doc.title}（{doc.version_label} · {doc.chunk_count} 段）
                </option>
              ))}
            </select>
          </div>

          {chunkError && (
            <div role="alert" className="wv-meta text-[var(--wv-danger)]">
              {chunkError}
            </div>
          )}

          {loadingChunks ? (
            <div aria-busy="true" className="space-y-2">
              <div className="h-12 rounded-lg bg-[var(--wv-surface-hover)] animate-pulse" />
              <div className="h-12 rounded-lg bg-[var(--wv-surface-hover)] animate-pulse" />
            </div>
          ) : chunks.length > 0 ? (
            <div className="space-y-2">
              <div className="max-h-60 overflow-y-auto rounded-lg border border-[var(--wv-border)] divide-y divide-[var(--wv-border)]">
                {chunks.map((item) => {
                  const picked = selectedChunkIds.has(item.chunk_id);
                  return (
                    <div
                      key={item.chunk_id}
                      className="p-2.5 flex items-start justify-between gap-2.5 hover:bg-[var(--wv-surface-subtle)]"
                    >
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="flex flex-wrap items-center gap-1.5 wv-meta">
                          <span className="font-semibold text-[var(--wv-accent)] tabular-nums">
                            #{item.chunk_index + 1}
                          </span>
                          <span className="text-[var(--wv-ink)] font-medium">
                            {item.location_label}
                          </span>
                          {item.section_path && (
                            <span className="truncate max-w-[240px]">
                              · {item.section_path}
                            </span>
                          )}
                        </div>
                        <p className="wv-meta text-[var(--wv-ink-secondary)] line-clamp-2">
                          {item.excerpt}
                        </p>
                      </div>
                      <button
                        type="button"
                        disabled={picked}
                        onClick={() => handleAddChunk(item)}
                        className={`shrink-0 px-2.5 py-1 rounded-lg text-[length:var(--wv-meta)] font-medium inline-flex items-center gap-1 transition-colors cursor-pointer ${
                          picked
                            ? "bg-[var(--wv-surface-hover)] text-[var(--wv-ink-muted)] cursor-default"
                            : "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] hover:bg-[var(--wv-accent)] hover:text-white"
                        }`}
                      >
                        {picked ? (
                          <>
                            <Check className="w-3.5 h-3.5" />
                            已选
                          </>
                        ) : (
                          <>
                            <Plus className="w-3.5 h-3.5" />
                            添加来源
                          </>
                        )}
                      </button>
                    </div>
                  );
                })}
              </div>

              <div className="flex items-center justify-between wv-meta">
                <span className="tabular-nums">
                  已显示 {chunks.length} / {totalChunks} 段
                </span>
                {nextCursor !== null && (
                  <button
                    type="button"
                    disabled={loadingMore}
                    onClick={() =>
                      void loadDocChunks(selectedDocVersionId, nextCursor, true)
                    }
                    className="wv-btn-ghost px-2.5 py-1 text-[var(--wv-accent)]"
                  >
                    {loadingMore ? "加载中…" : "加载更多分块"}
                  </button>
                )}
              </div>
            </div>
          ) : selectedDocVersionId ? (
            <p className="wv-meta text-center py-3">该文档暂无可选分块。</p>
          ) : null}
        </div>
      )}
    </section>
  );
}
