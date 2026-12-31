import { useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Eye,
  FileEdit,
  GitCompare,
  Link2,
  Save,
  Send,
  Sparkles,
  X,
} from "lucide-react";
import { ApiError } from "../../lib/api";
import type { CitationItem, DocumentVersionSummary } from "../../types";
import { AnswerRenderer } from "../AnswerRenderer";
import {
  isWikiUnavailableError,
  validateWikiCitations,
  type WikiClient,
  type WikiPageDetail,
  type WikiPageSummary,
  type WikiSourceRef,
} from "./wikiClient";
import { WikiDiffPreview } from "./WikiDiffPreview";
import { WikiSourcePicker } from "./WikiSourcePicker";

interface WikiEditorProps {
  kbId: string;
  initialPage: WikiPageDetail | null;
  allPages: WikiPageSummary[];
  readyDocs: DocumentVersionSummary[];
  modelConfigured: boolean;
  client: WikiClient;
  onCancel: () => void;
  onSaved: (page: WikiPageDetail, published: boolean) => void;
  onReloadLatest?: (pageId: string) => Promise<void>;
  onOpenChunk: (chunkId: string) => void;
}

function toCitations(kbId: string, refs: WikiSourceRef[]): CitationItem[] {
  return refs.map((r) => ({
    citation_index: r.ref_index,
    chunk_id: r.chunk_id,
    version_id: r.version_id,
    doc_id: r.doc_id,
    kb_id: kbId,
    doc_title: r.doc_title,
    policy_code: "",
    version_label: r.version_label,
    effective_from: null,
    effective_to: null,
    clause_code: r.location_label,
    section_path: r.section_path,
    line_start: 1,
    line_end: 1,
    excerpt: r.excerpt,
  }));
}

export function WikiEditor({
  kbId,
  initialPage,
  allPages,
  readyDocs,
  modelConfigured,
  client,
  onCancel,
  onSaved,
  onReloadLatest,
  onOpenChunk,
}: WikiEditorProps) {
  const [pageId, setPageId] = useState<string | null>(
    initialPage?.page_id ?? null,
  );
  const [baseRevision, setBaseRevision] = useState<number>(
    initialPage?.revision ?? 0,
  );
  const [title, setTitle] = useState(initialPage?.title ?? "");
  const [summary, setSummary] = useState(initialPage?.summary ?? "");
  const [content, setContent] = useState(initialPage?.content ?? "");
  const [sourceRefs, setSourceRefs] = useState<WikiSourceRef[]>(
    initialPage?.source_refs ?? [],
  );
  const [relatedPageIds, setRelatedPageIds] = useState<string[]>(
    initialPage?.related_pages.map((p) => p.page_id) ?? [],
  );
  const [generatedByModel, setGeneratedByModel] = useState(
    Boolean(initialPage?.generated_by_model),
  );
  const [humanReviewed, setHumanReviewed] = useState(false);

  const [mode, setMode] = useState<"edit" | "preview">("edit");
  const [showPublishReview, setShowPublishReview] = useState(false);

  const [saving, setSaving] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [conflictMsg, setConflictMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saveNotice, setSaveNotice] = useState<string | null>(null);

  // M3 按需模型辅助生成草稿状态（明确范围与费用确认、可取消、失败保留手稿）
  const [showGenConfirm, setShowGenConfirm] = useState(false);
  const [genInstruction, setGenInstruction] = useState("");
  const [generating, setGenerating] = useState(false);
  const [genWarnings, setGenWarnings] = useState<string[]>([]);
  const genAbortRef = useRef<AbortController | null>(null);

  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const otherPages = useMemo(
    () => allPages.filter((p) => p.page_id !== pageId && p.status !== "blocked"),
    [allPages, pageId],
  );

  const citationAudit = useMemo(
    () => validateWikiCitations(content, sourceRefs),
    [content, sourceRefs],
  );

  const hasUnavailableRefs = sourceRefs.some((r) => r.status === "unavailable");

  const publishBlockReason = useMemo(() => {
    if (!title.trim()) return "请填写主题页标题后再发布。";
    if (!content.trim()) return "请填写正文内容后再发布。";
    if (hasUnavailableRefs) {
      return "草稿包含不可访问或已删除的来源，请移除或替换为当前有效片段后再发布。";
    }
    if (citationAudit.outOfBoundsIndices.length > 0) {
      return `正文中存在未关联来源的越界引用编号 [${citationAudit.outOfBoundsIndices.join("]、[")}]，请修正编号或补充对应来源后再发布。`;
    }
    if (citationAudit.referencedIndices.length === 0) {
      return "请先在正文中插入至少一处有效的原文引用。";
    }
    if (generatedByModel && !humanReviewed) {
      return "模型辅助生成的草稿需勾选「我已人工核对正文结论与引用出处」后方可发布。";
    }
    return null;
  }, [
    title,
    content,
    hasUnavailableRefs,
    citationAudit,
    generatedByModel,
    humanReviewed,
  ]);

  function handleInsertMarker(refIndex: number) {
    const marker = `[${refIndex}]`;
    const el = textareaRef.current;
    if (!el) {
      setContent((prev) => (prev ? `${prev} ${marker}` : marker));
      return;
    }
    const start = el.selectionStart ?? content.length;
    const end = el.selectionEnd ?? content.length;
    const next = `${content.slice(0, start)}${marker}${content.slice(end)}`;
    setContent(next);
    window.requestAnimationFrame(() => {
      el.focus();
      const pos = start + marker.length;
      el.setSelectionRange(pos, pos);
    });
  }

  function toggleRelatedPage(targetId: string) {
    setRelatedPageIds((prev) =>
      prev.includes(targetId)
        ? prev.filter((id) => id !== targetId)
        : [...prev, targetId],
    );
  }

  async function persistDraft(): Promise<WikiPageDetail | null> {
    if (!title.trim()) {
      setError("请填写主题页标题。");
      return null;
    }
    setSaving(true);
    setError(null);
    setConflictMsg(null);
    setSaveNotice(null);
    try {
      const saved = await client.saveWikiDraft({
        page_id: pageId,
        kb_id: kbId,
        title: title.trim(),
        summary: summary.trim(),
        content,
        base_revision: baseRevision,
        source_refs: sourceRefs.map((r) => ({
          ref_index: r.ref_index,
          doc_id: r.doc_id,
          version_id: r.version_id,
          chunk_id: r.chunk_id,
        })),
        related_page_ids: relatedPageIds,
        generated_by_model: generatedByModel,
      });
      setPageId(saved.page_id);
      setBaseRevision(saved.revision);
      setSaveNotice(`草稿已保存（修订 r${saved.revision}）。`);
      return saved;
    } catch (err) {
      if (isWikiUnavailableError(err)) {
        setError("保存草稿接口（saveWikiDraft）尚未接通（未验证），本地草稿已保留。");
      } else if (err instanceof ApiError && err.status === 409) {
        setConflictMsg(
          `保存冲突：服务器已有更新的修订版本，您的本地草稿已完整保留且未覆盖新版。（${err.message}）`,
        );
      } else if (err instanceof ApiError) {
        setError(`${err.message}（本地草稿已保留）`);
      } else {
        setError("网络异常导致保存失败，您的本地草稿已保留，请稍后重试。");
      }
      return null;
    } finally {
      setSaving(false);
    }
  }

  async function handleSaveDraftClick() {
    if (saving || publishing) return;
    const saved = await persistDraft();
    if (saved) {
      onSaved(saved, false);
    }
  }

  async function handleConfirmPublish() {
    if (publishing || saving || publishBlockReason) return;
    setPublishing(true);
    setError(null);
    setConflictMsg(null);
    try {
      const saved = await persistDraft();
      if (!saved) return;
      const published = await client.publishWikiPage(saved.page_id, {
        revision: saved.revision,
        reviewed: generatedByModel ? humanReviewed : true,
      });
      setBaseRevision(published.revision);
      setShowPublishReview(false);
      onSaved(published, true);
    } catch (err) {
      if (isWikiUnavailableError(err)) {
        setError("发布接口（publishWikiPage）尚未接通（未验证），本地草稿已保留。");
      } else if (err instanceof ApiError && err.status === 409) {
        setConflictMsg(
          `发布冲突：当前修订已过时，系统已阻止覆盖新版并保留您的本地草稿。（${err.message}）`,
        );
      } else if (err instanceof ApiError) {
        setError(`${err.message}（本地草稿已保留）`);
      } else {
        setError("发布失败，本地草稿已保留，请检查网络后重试。");
      }
    } finally {
      setPublishing(false);
    }
  }

  async function handleGenerateDraft() {
    if (generating) return;
    if (sourceRefs.length === 0) {
      setError("请先在下方选择至少 1 条本库原文来源，再请求模型辅助起草。");
      setShowGenConfirm(false);
      return;
    }
    const controller = new AbortController();
    genAbortRef.current = controller;
    setGenerating(true);
    setError(null);
    setGenWarnings([]);
    try {
      const res = await client.generateWikiDraft(
        {
          kb_id: kbId,
          page_id: pageId,
          topic: title.trim() || "未命名主题页",
          instruction: genInstruction.trim() || undefined,
          source_refs: sourceRefs.map((r) => ({
            ref_index: r.ref_index,
            doc_id: r.doc_id,
            version_id: r.version_id,
            chunk_id: r.chunk_id,
          })),
        },
        controller.signal,
      );
      if (res.title?.trim()) setTitle(res.title.trim());
      if (res.summary !== undefined) setSummary(res.summary);
      setContent(res.content);
      if (res.source_refs && res.source_refs.length > 0) {
        setSourceRefs(res.source_refs);
      }
      setGeneratedByModel(true);
      setHumanReviewed(false);
      setGenWarnings(res.warnings ?? []);
      setShowGenConfirm(false);
      setSaveNotice(
        `已生成模型辅助草稿${res.model_used ? `（${res.model_used}）` : ""}，请人工核对正文与 [编号] 出处后再保存或发布。`,
      );
    } catch (err) {
      if (controller.signal.aborted) {
        setSaveNotice("已取消模型生成，原有手稿完整保留。");
      } else if (isWikiUnavailableError(err)) {
        setError("按需生成接口（generateWikiDraft）尚未接通（未验证），原有手稿完整保留。");
      } else if (err instanceof ApiError) {
        setError(`模型生成失败，原有手稿完整保留：${err.message}`);
      } else {
        setError("模型生成失败，原有手稿完整保留，请继续手工编辑或稍后重试。");
      }
    } finally {
      setGenerating(false);
      genAbortRef.current = null;
    }
  }

  function handleCancelGeneration() {
    genAbortRef.current?.abort();
    setShowGenConfirm(false);
  }

  const previewCitations = useMemo(
    () => toCitations(kbId, sourceRefs),
    [kbId, sourceRefs],
  );

  return (
    <div className="space-y-5">
      {/* 顶部操作栏 */}
      <div className="flex flex-wrap items-center justify-between gap-3 pb-4 border-b border-[var(--wv-border)]">
        <div className="space-y-0.5">
          <h2 className="wv-heading">
            {pageId ? `编辑主题页（基于 r${baseRevision}）` : "新建主题页"}
          </h2>
          <p className="wv-meta">
            支持纯手工整理 Markdown 与同库出处；发布前可核对与线上版本的差异。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onCancel}
            className="wv-btn-ghost px-3 py-1.5"
          >
            取消
          </button>
          <button
            type="button"
            disabled={saving || publishing}
            onClick={() => void handleSaveDraftClick()}
            className="wv-btn-secondary"
          >
            <Save className="w-4 h-4" />
            {saving ? "保存中…" : "保存草稿"}
          </button>
          <button
            type="button"
            disabled={saving || publishing}
            onClick={() => setShowPublishReview((v) => !v)}
            className="wv-btn-primary"
          >
            <GitCompare className="w-4 h-4" />
            {showPublishReview ? "收起差异预览" : "预览差异并发布"}
          </button>
        </div>
      </div>

      {/* 409 并发冲突横幅（保留本地草稿） */}
      {conflictMsg && (
        <div
          role="alert"
          className="rounded-xl border border-[var(--wv-warn-border)] bg-[var(--wv-warn-soft)] px-4 py-3.5 space-y-2"
        >
          <div className="flex items-start gap-2 text-[var(--wv-warn)] font-medium text-[length:var(--wv-ui)]">
            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{conflictMsg}</span>
          </div>
          {pageId && onReloadLatest && (
            <button
              type="button"
              onClick={() => {
                if (
                  window.confirm(
                    "重新加载最新修订将放弃当前未保存的本地更改，确认继续？",
                  )
                ) {
                  void onReloadLatest(pageId);
                }
              }}
              className="wv-btn-secondary min-h-[32px] px-3 py-1 text-[length:var(--wv-meta)]"
            >
              放弃本地更改并加载最新版本
            </button>
          )}
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-[var(--wv-danger-border)] bg-[var(--wv-danger-soft)] px-4 py-3 text-[length:var(--wv-ui)] text-[var(--wv-danger)] flex items-start gap-2"
        >
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          <span>{error}</span>
        </div>
      )}

      {saveNotice && (
        <div
          role="status"
          className="rounded-xl border border-[var(--wv-accent-border)] bg-[var(--wv-accent-soft)] px-4 py-3 text-[length:var(--wv-ui)] text-[var(--wv-ink)] flex items-center justify-between gap-2"
        >
          <span className="inline-flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-[var(--wv-accent)] shrink-0" />
            {saveNotice}
          </span>
          <button
            type="button"
            onClick={() => setSaveNotice(null)}
            className="wv-meta underline shrink-0 cursor-pointer"
          >
            知道了
          </button>
        </div>
      )}

      {/* 发布前差异预览与校验区 */}
      {showPublishReview && (
        <section
          aria-label="发布前差异核对"
          className="rounded-2xl border border-[var(--wv-accent-border)] bg-[var(--wv-surface-subtle)] p-5 space-y-4"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="wv-heading">发布前差异核对</h3>
            <button
              type="button"
              onClick={() => setShowPublishReview(false)}
              className="wv-btn-ghost px-2 py-1 text-[length:var(--wv-meta)]"
            >
              <X className="w-4 h-4" />
              关闭
            </button>
          </div>

          <WikiDiffPreview
            beforeLabel={
              initialPage?.published_revision
                ? `已发布版本 r${initialPage.published_revision}`
                : "首次发布（空）"
            }
            afterLabel="当前草稿"
            beforeTitle={initialPage?.published_title ?? ""}
            afterTitle={title.trim()}
            beforeSummary={initialPage?.published_summary ?? ""}
            afterSummary={summary.trim()}
            beforeContent={initialPage?.published_content ?? ""}
            afterContent={content}
          />

          <div className="wv-meta flex flex-wrap items-center gap-x-4 gap-y-1">
            <span>已关联来源：{sourceRefs.length} 处</span>
            <span>正文引用编号：{citationAudit.referencedIndices.length} 个</span>
            {citationAudit.unusedIndices.length > 0 && (
              <span className="text-[var(--wv-ink-muted)]">
                未在正文引用的来源：[{citationAudit.unusedIndices.join("]、[")}]
              </span>
            )}
          </div>

          {generatedByModel && (
            <label className="flex items-start gap-2.5 text-[length:var(--wv-ui)] text-[var(--wv-ink)] cursor-pointer">
              <input
                type="checkbox"
                checked={humanReviewed}
                onChange={(e) => setHumanReviewed(e.target.checked)}
                className="mt-1 accent-[var(--wv-accent)]"
              />
              <span>
                我已人工核对正文结论与引用出处（模型辅助草稿不会自动发布）。
              </span>
            </label>
          )}

          {publishBlockReason && (
            <div
              role="alert"
              className="rounded-xl border border-[var(--wv-warn-border)] bg-[var(--wv-warn-soft)] px-3.5 py-2.5 text-[length:var(--wv-meta)] text-[var(--wv-warn)] flex items-start gap-2"
            >
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{publishBlockReason}</span>
            </div>
          )}

          <div className="flex items-center justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowPublishReview(false)}
              className="wv-btn-ghost px-3 py-1.5"
            >
              继续修改
            </button>
            <button
              type="button"
              disabled={Boolean(publishBlockReason) || publishing || saving}
              onClick={() => void handleConfirmPublish()}
              className="wv-btn-primary"
            >
              <Send className="w-4 h-4" />
              {publishing ? "发布中…" : "确认发布"}
            </button>
          </div>
        </section>
      )}

      {/* 标题与摘要 */}
      <div className="space-y-3.5">
        <div>
          <label
            htmlFor="wv-wiki-title"
            className="block text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)] mb-1.5"
          >
            主题页标题
          </label>
          <input
            id="wv-wiki-title"
            type="text"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="例如：定影组件 E-42 告警排查与保修指南"
            className="wv-input w-full px-3.5 py-2"
          />
        </div>

        <div>
          <label
            htmlFor="wv-wiki-summary"
            className="block text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)] mb-1.5"
          >
            一句话导览摘要（可选）
          </label>
          <input
            id="wv-wiki-summary"
            type="text"
            value={summary}
            onChange={(e) => setSummary(e.target.value)}
            placeholder="帮助新成员快速了解本主题页覆盖的适用范围与结论"
            className="wv-input w-full px-3.5 py-2"
          />
        </div>
      </div>

      {/* 同库来源证据选择 */}
      <WikiSourcePicker
        readyDocs={readyDocs}
        selectedRefs={sourceRefs}
        onChangeRefs={setSourceRefs}
        onInsertMarker={handleInsertMarker}
      />

      {/* M3 可选按需模型辅助起草 */}
      <section
        aria-label="模型辅助起草"
        className="rounded-xl border border-[var(--wv-border)] bg-white px-4 py-3 space-y-3"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-[length:var(--wv-meta)] text-[var(--wv-ink-secondary)]">
            <Sparkles className="w-4 h-4 text-[var(--wv-accent)] shrink-0" />
            {modelConfigured ? (
              <span>
                已启用对话模型：可基于上方已选同库来源按需生成草稿（不会自动发布）。
              </span>
            ) : (
              <span>
                当前未启用对话模型，可直接手工撰写、预览并发布主题页。
              </span>
            )}
          </div>

          {modelConfigured && !showGenConfirm && (
            <button
              type="button"
              disabled={generating || sourceRefs.length === 0}
              onClick={() => setShowGenConfirm(true)}
              className="wv-btn-secondary min-h-[34px] px-3 py-1 text-[length:var(--wv-meta)]"
            >
              <Sparkles className="w-3.5 h-3.5" />
              按所选来源生成草稿
            </button>
          )}
        </div>

        {generatedByModel && (
          <div className="rounded-lg border border-[var(--wv-accent-border)] bg-[var(--wv-accent-soft)] px-3 py-2 wv-meta text-[var(--wv-ink)] space-y-1">
            <div>
              当前内容含模型辅助起草，请按不可信文本逐条核对结论与 [编号] 出处后再发布。
            </div>
            {genWarnings.map((w, i) => (
              <div key={i} className="text-[var(--wv-warn)]">
                · {w}
              </div>
            ))}
          </div>
        )}

        {showGenConfirm && modelConfigured && (
          <div className="rounded-xl border border-[var(--wv-accent-border)] bg-[var(--wv-surface-subtle)] p-4 space-y-3">
            <div className="space-y-1">
              <div className="text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]">
                确认发送范围与费用提示
              </div>
              <p className="wv-meta">
                将向当前已启用的对话模型发送以下 {sourceRefs.length}{" "}
                处同库来源片段，可能产生少量模型调用费用。生成结果仅写入编辑区草稿，若失败或取消，您现有的手稿将完整保留。
              </p>
              <ul className="list-disc pl-5 wv-meta text-[var(--wv-ink-secondary)] space-y-0.5">
                {sourceRefs.map((r) => (
                  <li key={`${r.chunk_id}-${r.ref_index}`}>
                    [{r.ref_index}] {r.doc_title}（{r.version_label} ·{" "}
                    {r.location_label}）
                  </li>
                ))}
              </ul>
            </div>

            <input
              type="text"
              aria-label="补充起草要求（可选）"
              value={genInstruction}
              onChange={(e) => setGenInstruction(e.target.value)}
              placeholder="补充整理重点（可选，例如：按排查步骤列出清单）"
              className="wv-input w-full px-3 py-1.5"
            />

            <div className="flex flex-wrap items-center justify-end gap-2">
              <button
                type="button"
                onClick={handleCancelGeneration}
                className="wv-btn-ghost px-3 py-1.5 text-[length:var(--wv-meta)]"
              >
                {generating ? "取消生成" : "取消"}
              </button>
              <button
                type="button"
                disabled={generating}
                onClick={() => void handleGenerateDraft()}
                className="wv-btn-primary"
              >
                <Sparkles className="w-4 h-4" />
                {generating ? "正在生成草稿…" : "确认生成草稿"}
              </button>
            </div>
          </div>
        )}
      </section>

      {/* Markdown 正文编辑 / 实时预览 */}
      <section className="space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1 rounded-lg bg-[var(--wv-surface-subtle)] p-1 border border-[var(--wv-border)]">
            <button
              type="button"
              onClick={() => setMode("edit")}
              className={`px-3 py-1 rounded-md text-[length:var(--wv-meta)] font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer ${
                mode === "edit"
                  ? "bg-white text-[var(--wv-accent)] shadow-xs"
                  : "text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
              }`}
            >
              <FileEdit className="w-3.5 h-3.5" />
              编辑 Markdown
            </button>
            <button
              type="button"
              onClick={() => setMode("preview")}
              className={`px-3 py-1 rounded-md text-[length:var(--wv-meta)] font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer ${
                mode === "preview"
                  ? "bg-white text-[var(--wv-accent)] shadow-xs"
                  : "text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
              }`}
            >
              <Eye className="w-3.5 h-3.5" />
              阅读预览
            </button>
          </div>
          {citationAudit.outOfBoundsIndices.length > 0 && (
            <span className="wv-meta text-[var(--wv-warn)] font-medium">
              存在未关联来源编号：[{citationAudit.outOfBoundsIndices.join("]、[")}]
            </span>
          )}
        </div>

        {mode === "edit" ? (
          <textarea
            ref={textareaRef}
            aria-label="主题页 Markdown 正文"
            rows={14}
            value={content}
            onChange={(e) => setContent(e.target.value)}
            placeholder={
              "使用 Markdown 撰写主题页，支持标题、表格、代码块，并使用 [1]、[2] 标注对应同库来源片段…"
            }
            className="wv-input w-full px-4 py-3 font-mono text-[14px] leading-[23px] min-h-[280px]"
          />
        ) : (
          <div className="rounded-xl border border-[var(--wv-border)] bg-white p-5 min-h-[280px]">
            {content.trim() ? (
              <AnswerRenderer
                text={content}
                citations={previewCitations}
                onOpenCitation={(c) => onOpenChunk(c.chunk_id)}
              />
            ) : (
              <p className="wv-meta text-center py-10">
                正文为空，切换回「编辑 Markdown」开始撰写。
              </p>
            )}
          </div>
        )}
      </section>

      {/* 同库相关页面显式关联 */}
      {otherPages.length > 0 && (
        <section
          aria-label="同库相关页面"
          className="rounded-xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 space-y-2.5"
        >
          <div className="flex items-center gap-2">
            <Link2 className="w-4 h-4 text-[var(--wv-accent)]" />
            <h4 className="text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]">
              同库相关页面（可选）
            </h4>
          </div>
          <div className="flex flex-wrap gap-2">
            {otherPages.map((p) => {
              const checked = relatedPageIds.includes(p.page_id);
              return (
                <label
                  key={p.page_id}
                  className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-[length:var(--wv-meta)] cursor-pointer transition-colors ${
                    checked
                      ? "border-[var(--wv-accent-border)] bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] font-medium"
                      : "border-[var(--wv-border)] bg-white text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)]"
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => toggleRelatedPage(p.page_id)}
                    className="accent-[var(--wv-accent)]"
                  />
                  <span className="truncate max-w-[220px]">{p.title}</span>
                </label>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
