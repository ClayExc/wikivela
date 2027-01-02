import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  CheckCircle2,
  Download,
  History,
  Plus,
  Search,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { ApiError, getStoredToken } from "../../lib/api";
import {
  faqApi,
  type FaqEntry,
  type FaqImportResult,
  type FaqRevisionItem,
} from "./api";

interface FaqManagerProps {
  kbId: string;
  canManage: boolean;
}

function splitLines(raw: string): string[] {
  return raw
    .split(/\n/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function FaqManager({ kbId, canManage }: FaqManagerProps) {
  const [items, setItems] = useState<FaqEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // 新建/编辑表单状态
  const [showEditor, setShowEditor] = useState(false);
  const [editing, setEditing] = useState<FaqEntry | null>(null);
  const [stdQ, setStdQ] = useState("");
  const [simText, setSimText] = useState("");
  const [negText, setNegText] = useState("");
  const [answer, setAnswer] = useState("");
  const [sourceNote, setSourceNote] = useState("");
  const [reviewStatus, setReviewStatus] = useState<"draft" | "approved" | "rejected">("approved");
  const [saving, setSaving] = useState(false);

  // 修订抽屉与批量导入结果
  const [revTarget, setRevTarget] = useState<FaqEntry | null>(null);
  const [revisions, setRevisions] = useState<FaqRevisionItem[]>([]);
  const [importRes, setImportRes] = useState<FaqImportResult | null>(null);

  const loadList = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await faqApi.list(kbId, {
        q: query.trim() || undefined,
        review_status: statusFilter || undefined,
      });
      setItems(res.items);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "加载 FAQ 列表失败");
    } finally {
      setLoading(false);
    }
  }, [kbId, query, statusFilter]);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  function openCreate() {
    setEditing(null);
    setStdQ("");
    setSimText("");
    setNegText("");
    setAnswer("");
    setSourceNote("");
    setReviewStatus("approved");
    setShowEditor(true);
    setError(null);
    setNotice(null);
  }

  function openEdit(item: FaqEntry) {
    setEditing(item);
    setStdQ(item.standard_question);
    setSimText(item.similar_questions.join("\n"));
    setNegText(item.negative_examples.join("\n"));
    setAnswer(item.answer);
    setSourceNote(item.source_note);
    setReviewStatus(item.review_status);
    setShowEditor(true);
    setError(null);
    setNotice(null);
  }

  async function handleSave(e: FormEvent) {
    e.preventDefault();
    if (!stdQ.trim() || !answer.trim()) return;
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      if (editing) {
        await faqApi.update(editing.faq_id, {
          expected_revision: editing.revision,
          standard_question: stdQ.trim(),
          similar_questions: splitLines(simText),
          negative_examples: splitLines(negText),
          answer: answer.trim(),
          source_note: sourceNote.trim(),
          review_status: reviewStatus,
          change_note: "编辑 FAQ 内容与审核状态",
        });
        setNotice("FAQ 已更新并生成新修订版本");
      } else {
        await faqApi.create(kbId, {
          standard_question: stdQ.trim(),
          similar_questions: splitLines(simText),
          negative_examples: splitLines(negText),
          answer: answer.trim(),
          source_note: sourceNote.trim(),
          review_status: reviewStatus,
          enabled: true,
        });
        setNotice("FAQ 条目已创建");
      }
      setShowEditor(false);
      await loadList();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "保存 FAQ 失败");
    } finally {
      setSaving(false);
    }
  }

  async function handleToggleEnabled(item: FaqEntry) {
    setError(null);
    try {
      await faqApi.update(item.faq_id, {
        expected_revision: item.revision,
        enabled: !item.enabled,
        change_note: item.enabled ? "禁用 FAQ" : "启用 FAQ",
      });
      setNotice(item.enabled ? "已禁用该 FAQ，不再触发直接回答" : "已重新启用该 FAQ");
      await loadList();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "切换状态失败");
    }
  }

  async function handleApprove(item: FaqEntry) {
    setError(null);
    try {
      await faqApi.update(item.faq_id, {
        expected_revision: item.revision,
        review_status: "approved",
        change_note: "审核通过",
      });
      setNotice("已审核通过，精确匹配时可生效");
      await loadList();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "审核操作失败");
    }
  }

  async function handleDelete(item: FaqEntry) {
    setError(null);
    try {
      await faqApi.remove(item.faq_id);
      setNotice("已删除 FAQ 条目");
      await loadList();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "删除 FAQ 失败");
    }
  }

  async function handleOpenRevisions(item: FaqEntry) {
    setRevTarget(item);
    try {
      const res = await faqApi.revisions(item.faq_id);
      setRevisions(res.revisions);
    } catch {
      setRevisions([]);
    }
  }

  async function handleImportFile(file: File | null) {
    if (!file) return;
    setError(null);
    setNotice(null);
    try {
      const res = await faqApi.importFile(kbId, file);
      setImportRes(res);
      setNotice(
        `批量导入完成：成功 ${res.imported_count} 条，失败 ${res.failed_count} 条`,
      );
      await loadList();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "导入失败");
    }
  }

  async function handleExportCsv() {
    const token = getStoredToken();
    const resp = await fetch(`/api/v1/spaces/${encodeURIComponent(kbId)}/faqs/export`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!resp.ok) {
      setError("导出 CSV 失败");
      return;
    }
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `faqs_${kbId}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <section aria-label="FAQ 标准问答库" className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="wv-heading">FAQ 标准问答</h2>
          <p className="wv-meta mt-1">
            仅当条目已审核、已启用、无反例命中且单意图精确匹配唯一条目时直接回答；相似问法与跨库冲突仅作候选参与综合检索。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void handleExportCsv()}
            className="wv-btn-secondary"
          >
            <Download className="w-4 h-4" />
            导出 CSV
          </button>
          {canManage && (
            <>
              <label className="wv-btn-secondary cursor-pointer">
                <Upload className="w-4 h-4" />
                导入 CSV/XLSX
                <input
                  type="file"
                  accept=".csv,.xlsx"
                  className="hidden"
                  onChange={(e) => {
                    void handleImportFile(e.target.files?.[0] ?? null);
                    e.target.value = "";
                  }}
                />
              </label>
              <button
                type="button"
                onClick={openCreate}
                className="wv-btn-primary"
              >
                <Plus className="w-4 h-4" />
                新建 FAQ
              </button>
            </>
          )}
        </div>
      </div>

      {notice && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-900">
          {notice}
        </div>
      )}
      {error && (
        <div
          role="alert"
          className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-sm text-rose-800"
        >
          {error}
        </div>
      )}

      {importRes && importRes.failed_rows.length > 0 && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-xs space-y-1 text-amber-900">
          <div className="font-medium">
            导入失败行明细（共 {importRes.failed_count} 行）：
          </div>
          {importRes.failed_rows.map((fr) => (
            <div key={`${fr.row}-${fr.reason}`}>
              • 第 {fr.row} 行：{fr.reason}
            </div>
          ))}
        </div>
      )}

      {/* 筛选条 */}
      <div className="flex flex-wrap items-center gap-2.5">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="w-4 h-4 text-[var(--wv-ink-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索标准问、同义问或答案内容…"
            className="wv-input w-full pl-9 pr-3 py-1.5"
          />
        </div>
        <select
          aria-label="筛选审核状态"
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="wv-input px-3 py-1.5 bg-white"
        >
          <option value="">全部状态</option>
          <option value="approved">已审核</option>
          <option value="draft">草稿</option>
          <option value="rejected">已驳回</option>
        </select>
      </div>

      {/* 新建 / 编辑表单 */}
      {showEditor && canManage && (
        <form
          onSubmit={(e) => void handleSave(e)}
          className="rounded-2xl border border-[var(--wv-accent-border)] bg-[var(--wv-surface-subtle)] p-5 space-y-3.5"
        >
          <div className="flex items-center justify-between">
            <h3 className="font-semibold text-[#101f38]">
              {editing ? `编辑 FAQ（当前修订 v${editing.revision}）` : "新建标准问答"}
            </h3>
            <button
              type="button"
              onClick={() => setShowEditor(false)}
              className="p-1 text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)] cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
          <div>
            <label className="block text-xs font-medium text-[#101f38] mb-1">
              标准问题 *
            </label>
            <input
              value={stdQ}
              onChange={(e) => setStdQ(e.target.value)}
              placeholder="例如：如何申请开通企业 VPN？"
              required
              className="wv-input w-full px-3 py-2"
            />
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium text-[#101f38] mb-1">
                同义问法（每行一条，精确匹配也可直出）
              </label>
              <textarea
                rows={3}
                value={simText}
                onChange={(e) => setSimText(e.target.value)}
                placeholder={"VPN怎么开\n内网远程接入申请流程"}
                className="wv-input w-full p-2.5 text-xs"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-[#101f38] mb-1">
                反例 / 排除问法（每行一条，命中则禁止直出）
              </label>
              <textarea
                rows={3}
                value={negText}
                onChange={(e) => setNegText(e.target.value)}
                placeholder={"VPN断连报错怎么排查"}
                className="wv-input w-full p-2.5 text-xs"
              />
            </div>
          </div>
          <div>
            <label className="block text-xs font-medium text-[#101f38] mb-1">
              标准答案 *
            </label>
            <textarea
              rows={3}
              value={answer}
              onChange={(e) => setAnswer(e.target.value)}
              required
              placeholder="填写经核实的统一口径答案…"
              className="wv-input w-full p-2.5 text-sm"
            />
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <input
              value={sourceNote}
              onChange={(e) => setSourceNote(e.target.value)}
              placeholder="出处说明（如：IT 手册第 3 章，可选）"
              className="wv-input px-3 py-2 text-sm"
            />
            <select
              aria-label="审核状态"
              value={reviewStatus}
              onChange={(e) =>
                setReviewStatus(e.target.value as "draft" | "approved" | "rejected")
              }
              className="wv-input px-3 py-2 text-sm bg-white"
            >
              <option value="approved">已审核（可生效）</option>
              <option value="draft">草稿（暂不直出）</option>
              <option value="rejected">已驳回</option>
            </select>
          </div>
          <div className="flex items-center gap-2">
            <button type="submit" disabled={saving} className="wv-btn-primary">
              {saving ? "保存中…" : "保存 FAQ"}
            </button>
            <button
              type="button"
              onClick={() => setShowEditor(false)}
              className="wv-btn-ghost"
            >
              取消
            </button>
          </div>
        </form>
      )}

      {/* FAQ 列表 */}
      {loading ? (
        <div className="py-8 text-center wv-meta">正在加载 FAQ…</div>
      ) : items.length === 0 ? (
        <div className="rounded-2xl border border-[var(--wv-border)] bg-white p-8 text-center wv-meta">
          当前知识库暂无 FAQ 条目。
        </div>
      ) : (
        <div className="space-y-3">
          {items.map((it) => (
            <div
              key={it.faq_id}
              className="rounded-2xl border border-[var(--wv-border)] bg-white p-4 space-y-2"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="space-y-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-[#101f38]">
                      {it.standard_question}
                    </span>
                    <span
                      className={`text-[11px] px-2 py-0.5 rounded-full font-medium ${
                        it.review_status === "approved" && it.enabled
                          ? "bg-emerald-50 text-emerald-800 border border-emerald-200"
                          : "bg-slate-100 text-slate-600"
                      }`}
                    >
                      {it.review_status === "approved"
                        ? it.enabled
                          ? "已审核 · 启用中"
                          : "已审核 · 已禁用"
                        : it.review_status === "draft"
                          ? "草稿"
                          : "已驳回"}
                    </span>
                    <span className="wv-meta">v{it.revision}</span>
                  </div>
                  <p className="text-sm text-[var(--wv-ink-secondary)] whitespace-pre-wrap">
                    {it.answer}
                  </p>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => void handleOpenRevisions(it)}
                    className="wv-btn-ghost text-xs px-2 py-1"
                    title="查看修订记录"
                  >
                    <History className="w-3.5 h-3.5" />
                    修订
                  </button>
                  {canManage && (
                    <>
                      {it.review_status !== "approved" && (
                        <button
                          type="button"
                          onClick={() => void handleApprove(it)}
                          className="wv-btn-ghost text-xs px-2 py-1 text-emerald-700"
                        >
                          <CheckCircle2 className="w-3.5 h-3.5" />
                          通过
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => void handleToggleEnabled(it)}
                        className="wv-btn-ghost text-xs px-2 py-1"
                      >
                        {it.enabled ? "禁用" : "启用"}
                      </button>
                      <button
                        type="button"
                        onClick={() => openEdit(it)}
                        className="wv-btn-ghost text-xs px-2 py-1"
                      >
                        编辑
                      </button>
                      <button
                        type="button"
                        aria-label={`删除 FAQ ${it.standard_question}`}
                        onClick={() => void handleDelete(it)}
                        className="p-1.5 text-[var(--wv-ink-muted)] hover:text-[var(--wv-danger)] cursor-pointer"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </>
                  )}
                </div>
              </div>

              {(it.similar_questions.length > 0 ||
                it.negative_examples.length > 0 ||
                it.source_note) && (
                <div className="flex flex-wrap gap-x-4 gap-y-1 pt-1 border-t border-[var(--wv-border)] wv-meta">
                  {it.similar_questions.length > 0 && (
                    <span>同义问：{it.similar_questions.join(" / ")}</span>
                  )}
                  {it.negative_examples.length > 0 && (
                    <span>反例排除：{it.negative_examples.join(" / ")}</span>
                  )}
                  {it.source_note && <span>出处：{it.source_note}</span>}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* 修订历史面板 */}
      {revTarget && (
        <div className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-sm font-semibold text-[#101f38]">
              修订记录：{revTarget.standard_question}
            </span>
            <button
              type="button"
              onClick={() => setRevTarget(null)}
              className="wv-btn-ghost text-xs px-2 py-1"
            >
              关闭
            </button>
          </div>
          {revisions.map((r) => (
            <div
              key={r.rev_id}
              className="rounded-lg bg-white border border-[var(--wv-border)] px-3 py-2 text-xs flex flex-wrap justify-between gap-2"
            >
              <span>
                v{r.revision} · {r.change_note} · 状态 {r.snapshot.review_status} /{" "}
                {r.snapshot.enabled ? "启用" : "禁用"}
              </span>
              <span className="wv-meta">{r.created_at.slice(0, 19)}</span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
