import { useState, type FormEvent } from "react";
import { Globe, RefreshCw } from "lucide-react";
import { ApiError } from "../../lib/api";
import type { SpaceSummary } from "../../types";
import {
  enterpriseApi,
  type WebImportPreviewPage,
  type WebImportSyncResponse,
} from "../enterprise/api";

interface WebImportPanelProps {
  manageableSpaces: SpaceSummary[];
  onNotice: (notice: { kind: "ok" | "err"; text: string }) => void;
}

const PAGE_STATUS_LABEL: Record<string, string> = {
  new: "新页面",
  updated: "待更新",
  unchanged: "未变化",
};

const ITEM_STATUS_LABEL: Record<string, string> = {
  imported: "已新增",
  updated: "已产生新版本",
  skipped: "无变化已跳过",
  failed: "失败",
};

export function WebImportPanel({ manageableSpaces, onNotice }: WebImportPanelProps) {
  const [kbId, setKbId] = useState(manageableSpaces[0]?.kb_id ?? "");
  const [rootUrl, setRootUrl] = useState("");
  const [allowedPrefix, setAllowedPrefix] = useState("");
  const [maxPages, setMaxPages] = useState(10);
  const [maxDepth, setMaxDepth] = useState(1);

  const [previewing, setPreviewing] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [previewPages, setPreviewPages] = useState<WebImportPreviewPage[]>([]);
  const [previewErrors, setPreviewErrors] = useState<Array<{ url: string; reason: string }>>([]);
  const [selectedUrls, setSelectedUrls] = useState<Record<string, boolean>>({});
  const [syncResult, setSyncResult] = useState<WebImportSyncResponse | null>(null);

  async function handlePreview(e: FormEvent) {
    e.preventDefault();
    if (!kbId || !rootUrl.trim()) {
      onNotice({ kind: "err", text: "请选择目标知识库并填写授权网页起始 URL" });
      return;
    }
    setPreviewing(true);
    setSyncResult(null);
    try {
      const res = await enterpriseApi.previewWebImport({
        kb_id: kbId,
        root_url: rootUrl.trim(),
        allowed_prefix: allowedPrefix.trim(),
        max_pages: maxPages,
        max_depth: maxDepth,
      });
      setPreviewPages(res.pages);
      setPreviewErrors(res.errors);
      const sel: Record<string, boolean> = {};
      for (const p of res.pages) sel[p.url] = true;
      setSelectedUrls(sel);
      onNotice({
        kind: "ok",
        text: `网页预读完成：发现 ${res.pages.length} 个授权页面${res.errors.length ? `，拦截/跳过 ${res.errors.length} 条异常` : ""}`,
      });
    } catch (err) {
      onNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "网页预读失败",
      });
    } finally {
      setPreviewing(false);
    }
  }

  async function runSync(urlsOverride?: string[]) {
    if (!kbId || !rootUrl.trim()) return;
    const picked =
      urlsOverride ??
      previewPages.filter((p) => selectedUrls[p.url]).map((p) => p.url);
    setSyncing(true);
    try {
      const res = await enterpriseApi.syncWebImport({
        kb_id: kbId,
        root_url: rootUrl.trim(),
        allowed_prefix: allowedPrefix.trim(),
        max_pages: maxPages,
        max_depth: maxDepth,
        selected_urls: picked.length > 0 ? picked : undefined,
      });
      setSyncResult(res);
      onNotice({
        kind: (res.failed ?? 0) > 0 ? "err" : "ok",
        text: `网页导入完成：新增 ${res.imported} · 更新版本 ${res.updated ?? 0} · 跳过未变 ${res.skipped} · 失败 ${res.failed ?? 0}`,
      });
    } catch (err) {
      onNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "授权网页导入失败",
      });
    } finally {
      setSyncing(false);
    }
  }

  const failedUrls = (syncResult?.items ?? [])
    .filter((i) => i.status === "failed")
    .map((i) => i.url);

  return (
    <section
      aria-label="授权网页导入"
      className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-5 space-y-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Globe className="w-4 h-4 text-[var(--wv-accent)]" />
          <h2 className="wv-heading">授权网页导入</h2>
        </div>
        <span className="wv-meta">
          逐跳校验站点与路径前缀 · 同一页面更新自动产生新版本 · 页面消失不静默删档
        </span>
      </div>

      <form onSubmit={handlePreview} className="space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <select
            aria-label="网页导入目标知识库"
            value={kbId}
            onChange={(e) => setKbId(e.target.value)}
            className="wv-input px-3 py-1.5"
          >
            {manageableSpaces.map((s) => (
              <option key={s.kb_id} value={s.kb_id}>
                {s.name}
              </option>
            ))}
          </select>
          <input
            type="url"
            aria-label="授权网页起始 URL"
            value={rootUrl}
            onChange={(e) => setRootUrl(e.target.value)}
            placeholder="起始 URL（如：https://docs.example.com/guide/）"
            className="wv-input px-3 py-1.5 sm:col-span-2"
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-3">
            <input
              type="text"
              aria-label="允许路径前缀"
              value={allowedPrefix}
              onChange={(e) => setAllowedPrefix(e.target.value)}
              placeholder="路径前缀（可选，如 /docs/）"
              className="wv-input w-48 px-3 py-1.5"
            />
            <label className="wv-meta flex items-center gap-1.5">
              最大页数
              <input
                type="number"
                min={1}
                max={30}
                value={maxPages}
                onChange={(e) => setMaxPages(Number(e.target.value) || 10)}
                className="wv-input w-16 px-2 py-1 text-center"
              />
            </label>
            <label className="wv-meta flex items-center gap-1.5">
              抓取深度
              <select
                aria-label="抓取深度"
                value={maxDepth}
                onChange={(e) => setMaxDepth(Number(e.target.value))}
                className="wv-input px-2 py-1"
              >
                <option value={0}>仅当前页 (0)</option>
                <option value={1}>当前页及子链接 (1)</option>
                <option value={2}>两层子链接 (2)</option>
              </select>
            </label>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="submit"
              disabled={previewing || syncing}
              className="wv-btn-secondary"
            >
              {previewing ? "预读中…" : "预读预览"}
            </button>
            <button
              type="button"
              disabled={syncing || previewing || !rootUrl.trim()}
              onClick={() => void runSync()}
              className="wv-btn-primary"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${syncing ? "animate-spin" : ""}`} />
              {syncing
                ? "导入中…"
                : previewPages.length > 0
                  ? "导入选中页面"
                  : "直接同步"}
            </button>
          </div>
        </div>
      </form>

      {previewPages.length > 0 && (
        <div className="rounded-xl border border-[var(--wv-border)] bg-white p-3.5 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]">
              预读发现 {previewPages.length} 个页面（可勾选范围）
            </span>
            <button
              type="button"
              disabled={syncing}
              onClick={() => void runSync()}
              className="wv-btn-secondary min-h-[30px] px-2.5 py-1 text-[length:var(--wv-meta)]"
            >
              再次同步选中项
            </button>
          </div>
          <div className="divide-y divide-[var(--wv-border)] max-h-52 overflow-y-auto">
            {previewPages.map((p) => (
              <label
                key={p.url}
                className="py-2 flex items-center justify-between gap-3 cursor-pointer wv-meta"
              >
                <span className="flex items-center gap-2 min-w-0">
                  <input
                    type="checkbox"
                    checked={Boolean(selectedUrls[p.url])}
                    onChange={(e) =>
                      setSelectedUrls((prev) => ({
                        ...prev,
                        [p.url]: e.target.checked,
                      }))
                    }
                  />
                  <span className="text-[var(--wv-ink)] font-medium truncate">
                    {p.title}
                  </span>
                  <span className="truncate opacity-75">{p.url}</span>
                </span>
                <span className="shrink-0 tabular-nums">
                  {PAGE_STATUS_LABEL[p.page_status ?? "new"] ?? "新页面"} · {p.byte_size} B · #{p.content_sha256}
                </span>
              </label>
            ))}
          </div>
        </div>
      )}

      {previewErrors.length > 0 && (
        <div className="rounded-xl border border-[var(--wv-warn-border)] bg-[var(--wv-warn-soft)] px-3.5 py-2.5 space-y-1 wv-meta">
          <div className="font-medium text-[var(--wv-warn)]">
            抓取跳过/拦截提示（{previewErrors.length}）
          </div>
          {previewErrors.map((er, i) => (
            <div key={`${er.url}-${i}`}>
              {er.url}：{er.reason}
            </div>
          ))}
        </div>
      )}

      {syncResult && (
        <div
          aria-label="网页导入结果"
          className="rounded-xl border border-[var(--wv-accent-border)] bg-white p-3.5 space-y-2.5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)] tabular-nums">
              同步结果：新增 {syncResult.imported} · 更新版本 {syncResult.updated ?? 0} · 跳过未变 {syncResult.skipped} · 失败 {syncResult.failed ?? 0}
            </div>
            <div className="flex items-center gap-2">
              {failedUrls.length > 0 && (
                <button
                  type="button"
                  disabled={syncing}
                  onClick={() => void runSync(failedUrls)}
                  className="wv-btn-secondary min-h-[30px] px-2.5 py-1 text-[length:var(--wv-meta)] text-[var(--wv-danger)]"
                >
                  重试失败项（{failedUrls.length}）
                </button>
              )}
              <button
                type="button"
                disabled={syncing}
                onClick={() => void runSync()}
                className="wv-btn-secondary min-h-[30px] px-2.5 py-1 text-[length:var(--wv-meta)]"
              >
                再次同步
              </button>
            </div>
          </div>
          {(syncResult.items ?? []).length > 0 && (
            <div className="divide-y divide-[var(--wv-border)] max-h-48 overflow-y-auto">
              {(syncResult.items ?? []).map((it) => (
                <div
                  key={it.url}
                  className="py-1.5 flex items-center justify-between gap-2 wv-meta"
                >
                  <span className="truncate text-[var(--wv-ink)]">
                    {it.title}（{it.url}）
                  </span>
                  <span className="shrink-0 tabular-nums">
                    {ITEM_STATUS_LABEL[it.status] ?? it.status}
                    {it.version_label ? ` · ${it.version_label}` : ""}
                    {it.error ? ` · ${it.error}` : ""}
                  </span>
                </div>
              ))}
            </div>
          )}
          {(syncResult.missing_urls ?? []).length > 0 && (
            <div className="rounded-lg bg-[var(--wv-warn-soft)] px-3 py-2 wv-meta text-[var(--wv-warn)]">
              本次未抓取到以下历史导入页面（已保留原有知识库文档，未静默删除）：
              {(syncResult.missing_urls ?? []).map((m) => m.url).join("、")}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
