import { useState, type FormEvent } from "react";
import { BookmarkPlus, X } from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { CitationItem, DocumentVersionSummary, SpaceSummary } from "../types";

interface SaveAnswerModalProps {
  sessionId: string;
  messageId: string;
  defaultTitle: string;
  defaultContent: string;
  citations: CitationItem[];
  targetSpace: SpaceSummary;
  onClose: () => void;
  onSaved: (created: DocumentVersionSummary) => void;
}

export function SaveAnswerModal({
  sessionId,
  messageId,
  defaultTitle,
  defaultContent,
  citations,
  targetSpace,
  onClose,
  onSaved,
}: SaveAnswerModalProps) {
  const [title, setTitle] = useState(defaultTitle.slice(0, 80));
  const [content, setContent] = useState(() =>
    defaultContent.replace(/\s*\[\d+\]/g, "").trim(),
  );
  const [tagsInput, setTagsInput] = useState("整理笔记");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!title.trim() || !content.trim()) {
      setError("请填写文档标题和正文内容");
      return;
    }
    setError(null);
    setSaving(true);
    try {
      const tags = tagsInput
        .replace(/，/g, ",")
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);
      const created = await api.saveAnswerAsDocument({
        target_kb_id: targetSpace.kb_id,
        session_id: sessionId,
        message_id: messageId,
        title: title.trim(),
        content: content.trim(),
        tags,
      });
      onSaved(created);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "保存失败，请检查内容后重试",
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="保存为文档"
      className="fixed inset-0 z-50 bg-slate-900/35 flex items-center justify-center p-4"
    >
      <div className="w-full max-w-2xl bg-white rounded-2xl border border-slate-200 shadow-lg overflow-hidden flex flex-col max-h-[90vh]">
        <div className="px-5 py-3.5 border-b border-slate-200/80 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <BookmarkPlus className="w-4 h-4 text-teal-700" />
            <h3 className="text-sm font-semibold text-slate-900">保存为文档</h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭窗口"
            className="p-1 rounded-lg text-slate-500 hover:bg-slate-100 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-5 overflow-y-auto space-y-4">
          <div className="rounded-xl border border-teal-200/80 bg-[#f7fbfa] px-3.5 py-2.5 text-xs text-slate-700 space-y-1">
            <div>
              目标知识库：<strong className="text-slate-900">{targetSpace.name}</strong>
            </div>
            <div className="text-slate-500">
              保存后会成为可搜索、可更新的普通文档，并自动附带以下 {citations.length} 处来源：
            </div>
            <ul className="text-slate-600 list-disc pl-4 space-y-0.5">
              {citations.slice(0, 5).map((c) => (
                <li key={c.chunk_id}>
                  [{c.citation_index}] {c.doc_title}（{c.version_label} · {c.clause_code}）
                </li>
              ))}
            </ul>
          </div>

          <div>
            <label
              htmlFor="wv-save-title"
              className="block text-xs font-medium text-slate-700 mb-1"
            >
              文档标题
            </label>
            <input
              id="wv-save-title"
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
            />
          </div>

          <div>
            <label
              htmlFor="wv-save-content"
              className="block text-xs font-medium text-slate-700 mb-1"
            >
              文档正文（可先修改再保存）
            </label>
            <textarea
              id="wv-save-content"
              rows={8}
              value={content}
              onChange={(e) => setContent(e.target.value)}
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-[13px] leading-relaxed focus:border-teal-600 focus:outline-none"
            />
          </div>

          <div>
            <label
              htmlFor="wv-save-tags"
              className="block text-xs font-medium text-slate-700 mb-1"
            >
              标签（逗号分隔）
            </label>
            <input
              id="wv-save-tags"
              type="text"
              value={tagsInput}
              onChange={(e) => setTagsInput(e.target.value)}
              placeholder="例如 整理笔记, 常见问题"
              className="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-xs focus:border-teal-600 focus:outline-none"
            />
          </div>

          {error && (
            <div
              role="alert"
              className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700"
            >
              {error}
            </div>
          )}

          <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-200 hover:bg-slate-100 px-4 py-2 text-xs text-slate-700 cursor-pointer"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={saving}
              className="rounded-lg bg-teal-700 hover:bg-teal-800 disabled:opacity-60 text-white px-4 py-2 text-xs font-medium cursor-pointer"
            >
              {saving ? "保存中…" : "确认保存"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
