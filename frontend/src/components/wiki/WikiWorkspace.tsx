import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  BookMarked,
  Eye,
  FileEdit,
  History,
  Link2,
  Lock,
  Plus,
  RefreshCw,
  Search,
} from "lucide-react";
import { ApiError } from "../../lib/api";
import { formatRelativeTime } from "../../lib/workspaceVisuals";
import type { CitationItem, DocumentVersionSummary, SpaceSummary } from "../../types";
import { AnswerRenderer } from "../AnswerRenderer";
import {
  defaultWikiClient,
  groupWikiSources,
  isWikiUnavailableError,
  type WikiClient,
  type WikiImpactReport,
  type WikiPageDetail,
  type WikiPageStatus,
  type WikiPageSummary,
  type WikiSourceRef,
} from "./wikiClient";
import { WikiEditor } from "./WikiEditor";
import { WikiOrganizer } from "./WikiOrganizer";
import { WikiRevisionsPanel } from "./WikiRevisionsPanel";

interface WikiWorkspaceProps {
  initialPageId?: string;
  space: SpaceSummary;
  canManage: boolean;
  readyDocs: DocumentVersionSummary[];
  modelConfigured: boolean;
  onOpenChunk: (chunkId: string) => void;
  client?: WikiClient;
}

function statusMeta(status: WikiPageStatus): { label: string; cls: string } {
  switch (status) {
    case "published":
      return { label: "已发布", cls: "text-[var(--wv-accent)]" };
    case "draft":
      return { label: "草稿", cls: "text-[var(--wv-ink-muted)]" };
    case "needs_review":
      return { label: "待复核", cls: "text-[var(--wv-warn)] font-medium" };
    case "blocked":
      return { label: "来源受限", cls: "text-[var(--wv-danger)] font-medium" };
  }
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

export function WikiWorkspace({
  initialPageId,
  space,
  canManage,
  readyDocs,
  modelConfigured,
  onOpenChunk,
  client = defaultWikiClient,
}: WikiWorkspaceProps) {
  const [pages, setPages] = useState<WikiPageSummary[]>([]);
  const [loadingList, setLoadingList] = useState(true);
  const [unavailable, setUnavailable] = useState(false);
  const [listError, setListError] = useState<string | null>(null);

  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("all");

  const [selectedPageId, setSelectedPageId] = useState<string | null>(null);
  const [activePage, setActivePage] = useState<WikiPageDetail | null>(null);
  const [loadingPage, setLoadingPage] = useState(false);
  const [pageError, setPageError] = useState<{
    status: number;
    message: string;
  } | null>(null);

  const [editing, setEditing] = useState<"new" | "existing" | null>(null);
  const [showRevisions, setShowRevisions] = useState(false);

  const [impact, setImpact] = useState<WikiImpactReport | null>(null);
  const [showImpact, setShowImpact] = useState(false);
  const [loadingImpact, setLoadingImpact] = useState(false);
  const [impactError, setImpactError] = useState<string | null>(null);

  // 窄屏下目录与正文单列切换
  const [mobileDetailOpen, setMobileDetailOpen] = useState(false);

  async function loadPages(preferredId?: string | null) {
    setLoadingList(true);
    setListError(null);
    setUnavailable(false);
    try {
      const raw = await client.listWikiPages(space.kb_id);
      // 防御性权限隔离：只读成员绝不展示草稿项
      const visible = canManage ? raw : raw.filter((p) => p.status !== "draft");
      setPages(visible);

      const nextId =
        preferredId && visible.some((p) => p.page_id === preferredId)
          ? preferredId
          : selectedPageId && visible.some((p) => p.page_id === selectedPageId)
            ? selectedPageId
            : visible[0]?.page_id ?? null;
      setSelectedPageId(nextId);
      if (nextId) {
        await loadPageDetail(nextId);
      } else {
        setActivePage(null);
      }
    } catch (err) {
      if (isWikiUnavailableError(err, true)) {
        setUnavailable(true);
      } else if (err instanceof ApiError) {
        setListError(err.message);
      } else {
        setListError("加载团队 Wiki 目录失败，请稍后重试。");
      }
      setPages([]);
      setActivePage(null);
    } finally {
      setLoadingList(false);
    }
  }

  async function loadPageDetail(pageId: string) {
    setLoadingPage(true);
    setPageError(null);
    try {
      const detail = await client.getWikiPage(pageId);
      if (!canManage && detail.status === "draft") {
        setActivePage(null);
        setPageError({ status: 403, message: "草稿仅管理员可见。" });
        return;
      }
      setActivePage(detail);
    } catch (err) {
      setActivePage(null);
      if (isWikiUnavailableError(err)) {
        setUnavailable(true);
      } else if (err instanceof ApiError) {
        setPageError({ status: err.status, message: err.message });
      } else {
        setPageError({ status: 500, message: "加载主题页内容失败，请稍后重试。" });
      }
    } finally {
      setLoadingPage(false);
    }
  }

  async function loadImpactReport() {
    if (!canManage) return;
    setLoadingImpact(true);
    setImpactError(null);
    try {
      const report = await client.getWikiImpact(space.kb_id);
      setImpact(report);
      setShowImpact(true);
    } catch (err) {
      if (isWikiUnavailableError(err)) {
        setImpactError("来源变更影响检查接口（getWikiImpact）尚未接通（未验证）。");
      } else if (err instanceof ApiError) {
        setImpactError(err.message);
      } else {
        setImpactError("加载受影响页面列表失败，请稍后重试。");
      }
      setShowImpact(true);
    } finally {
      setLoadingImpact(false);
    }
  }

  useEffect(() => {
    setEditing(null);
    setShowRevisions(false);
    setShowImpact(false);
    setImpact(null);
    setMobileDetailOpen(Boolean(initialPageId));
    void loadPages(initialPageId);
  }, [space.kb_id, canManage, client, initialPageId]);

  const filteredPages = useMemo(() => {
    const q = query.trim().toLowerCase();
    return pages.filter((p) => {
      if (statusFilter !== "all" && p.status !== statusFilter) return false;
      if (!q) return true;
      return (
        p.title.toLowerCase().includes(q) ||
        p.summary.toLowerCase().includes(q)
      );
    });
  }, [pages, query, statusFilter]);

  const needsReviewCount = useMemo(
    () => pages.filter((p) => p.status === "needs_review").length,
    [pages],
  );

  const groupedSources = useMemo(
    () => (activePage ? groupWikiSources(activePage.source_refs) : []),
    [activePage],
  );

  const pageCitations = useMemo(
    () => (activePage ? toCitations(space.kb_id, activePage.source_refs) : []),
    [activePage, space.kb_id],
  );

  function handleSelectPage(pageId: string) {
    setEditing(null);
    setShowRevisions(false);
    setSelectedPageId(pageId);
    setMobileDetailOpen(true);
    void loadPageDetail(pageId);
  }

  function handleStartCreate() {
    if (!canManage) return;
    setShowRevisions(false);
    setEditing("new");
    setMobileDetailOpen(true);
  }

  function handleStartEdit() {
    if (!canManage || !activePage) return;
    setShowRevisions(false);
    setEditing("existing");
    setMobileDetailOpen(true);
  }

  // 诚实未接通状态（后端 v0.4 尚未落地时绝不伪造内容）
  if (unavailable) {
    return (
      <section
        aria-label="团队 Wiki 接口未接通"
        className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-6 sm:p-8 text-center space-y-3"
      >
        <div className="w-10 h-10 rounded-xl bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] mx-auto flex items-center justify-center">
          <BookMarked className="w-5 h-5" />
        </div>
        <h2 className="wv-heading">团队 Wiki 后端接口尚未接通（未验证）</h2>
        <p className="text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] text-[var(--wv-ink-muted)] max-w-xl mx-auto">
          前端已完成团队 Wiki 目录、阅读、同库来源选取、差异发布、待复核影响与历史恢复界面；待服务端接通
          listWikiPages / getWikiPage / saveWikiDraft / publishWikiPage 等接口后即可直接使用。
        </p>
        <button
          type="button"
          onClick={() => void loadPages(selectedPageId)}
          className="wv-btn-secondary"
        >
          <RefreshCw className="w-4 h-4" />
          重新检查接口
        </button>
      </section>
    );
  }

  if (listError) {
    return (
      <div
        role="alert"
        className="rounded-2xl border border-[var(--wv-danger-border)] bg-[var(--wv-danger-soft)] p-5 space-y-3"
      >
        <div className="text-[length:var(--wv-ui)] font-medium text-[var(--wv-danger)]">
          {listError}
        </div>
        <button
          type="button"
          onClick={() => void loadPages(selectedPageId)}
          className="wv-btn-secondary"
        >
          <RefreshCw className="w-4 h-4" />
          重试
        </button>
      </div>
    );
  }

  const organizer = canManage && !editing && (
    <WikiOrganizer key={space.kb_id} kbId={space.kb_id} refresh={id => void loadPages(id)} />
  );

  // 空库状态（非编辑态）
  if (!loadingList && pages.length === 0 && editing !== "new") {
    return (
      <section
        aria-label="团队 Wiki 空状态"
        className="rounded-2xl border border-dashed border-[var(--wv-border-strong)] bg-[var(--wv-surface-subtle)] py-12 px-6 text-center space-y-3.5"
      >
        <div className="w-11 h-11 rounded-xl bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] mx-auto flex items-center justify-center">
          <BookMarked className="w-5 h-5" />
        </div>
        <h2 className="wv-heading">
          {canManage
            ? "这个知识库还没有主题页"
            : "当前知识库还没有已发布的主题页"}
        </h2>
        <p className="text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] text-[var(--wv-ink-muted)] max-w-lg mx-auto">
          {canManage
            ? "可将同库多份资料整理成可浏览、可追溯原文出处的主题页，无需启用模型也能直接手工创建与发布。"
            : "管理员发布主题页后将在这里展示，目前您可以先在「文档」或「库内搜索」查阅资料。"}
        </p>
        {canManage && (
          <button
            type="button"
            onClick={handleStartCreate}
            className="wv-btn-primary"
          >
            <Plus className="w-4 h-4" />
            新建首篇主题页
          </button>
        )}
        <div>{organizer}</div>
      </section>
    );
  }

  return (
    <div className="space-y-4">
      {/* 管理员来源变更待复核提醒栏 */}
      {canManage && (needsReviewCount > 0 || showImpact) && (
        <div className="rounded-xl border border-[var(--wv-warn-border)] bg-[var(--wv-warn-soft)] px-4 py-3 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-[length:var(--wv-ui)] text-[var(--wv-warn)] font-medium">
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span>
                {needsReviewCount > 0
                  ? `有 ${needsReviewCount} 篇主题页关联的源文档已更新，需要复核证据与结论。`
                  : "来源变更影响检查结果"}
              </span>
            </div>
            <button
              type="button"
              disabled={loadingImpact}
              onClick={() =>
                showImpact ? setShowImpact(false) : void loadImpactReport()
              }
              className="wv-btn-secondary min-h-[32px] px-3 py-1 text-[length:var(--wv-meta)]"
            >
              {loadingImpact
                ? "检查中…"
                : showImpact
                  ? "收起受影响页面"
                  : "查看受影响页面"}
            </button>
          </div>

          {showImpact && (
            <div className="rounded-lg border border-[var(--wv-border)] bg-white p-3.5 space-y-2">
              {impactError ? (
                <p className="wv-meta text-[var(--wv-danger)]">{impactError}</p>
              ) : impact && impact.affected_pages.length > 0 ? (
                <div className="divide-y divide-[var(--wv-border)]">
                  {impact.affected_pages.map((item) => (
                    <div
                      key={item.page_id}
                      className="py-2 first:pt-0 last:pb-0 flex flex-wrap items-center justify-between gap-2"
                    >
                      <div className="space-y-0.5 min-w-0">
                        <div className="text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]">
                          {item.title}
                        </div>
                        <div className="wv-meta">
                          变化资料：
                          {item.changed_docs
                            .map(
                              (d) =>
                                `${d.doc_title}${
                                  d.new_version_label
                                    ? `（→ ${d.new_version_label}）`
                                    : ""
                                }`,
                            )
                            .join("、")}
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => handleSelectPage(item.page_id)}
                        className="wv-btn-ghost px-2.5 py-1 text-[length:var(--wv-meta)] text-[var(--wv-accent)] hover:bg-[var(--wv-accent-soft)]"
                      >
                        打开复核
                      </button>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="wv-meta">当前没有受源文档变更影响的主题页。</p>
              )}
            </div>
          )}
        </div>
      )}

      {/* 桌面双栏 / 窄屏单列切换主体 */}
      <div className="flex flex-col lg:flex-row gap-6 items-start">
        {/* 左栏：Wiki 目录 */}
        <aside
          aria-label="Wiki 主题目录"
          className={`w-full lg:w-[272px] shrink-0 space-y-3 ${
            mobileDetailOpen ? "hidden lg:block" : "block"
          }`}
        >
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-[length:var(--wv-ui)] font-semibold text-[var(--wv-ink)]">
              主题目录（{pages.length}）
            </h2>
            {canManage && (
              <button
                type="button"
                onClick={handleStartCreate}
                className="wv-btn-primary min-h-[32px] px-3 py-1 text-[length:var(--wv-meta)]"
              >
                <Plus className="w-3.5 h-3.5" />
                新建
              </button>
            )}
          </div>

          {organizer}
          <div className="relative">
            <Search className="w-4 h-4 text-[var(--wv-ink-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="text"
              aria-label="搜索主题页标题"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="按标题筛选主题页…"
              className="wv-input w-full pl-9 pr-3 py-1.5"
            />
          </div>

          {canManage && (
            <div className="flex flex-wrap items-center gap-1.5">
              {[
                { key: "all", label: "全部" },
                { key: "published", label: "已发布" },
                { key: "needs_review", label: "待复核" },
                { key: "draft", label: "草稿" },
              ].map((opt) => (
                <button
                  key={opt.key}
                  type="button"
                  onClick={() => setStatusFilter(opt.key)}
                  className={`px-2.5 py-1 rounded-lg text-[length:var(--wv-meta)] transition-colors cursor-pointer ${
                    statusFilter === opt.key
                      ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] font-medium"
                      : "text-[var(--wv-ink-muted)] hover:bg-[var(--wv-surface-hover)]"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          )}

          {loadingList ? (
            <div aria-busy="true" className="space-y-2">
              {[0, 1, 2].map((i) => (
                <div
                  key={i}
                  className="h-14 rounded-xl bg-[var(--wv-surface-subtle)] animate-pulse"
                />
              ))}
            </div>
          ) : filteredPages.length === 0 ? (
            <div className="rounded-xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] px-4 py-6 text-center space-y-2">
              <p className="wv-meta">当前筛选条件下没有匹配的主题页</p>
              <button
                type="button"
                onClick={() => {
                  setQuery("");
                  setStatusFilter("all");
                }}
                className="wv-btn-ghost px-2.5 py-1 text-[length:var(--wv-meta)] text-[var(--wv-accent)]"
              >
                清空筛选
              </button>
            </div>
          ) : (
            <nav
              aria-label="主题页列表"
              className="border-t border-[var(--wv-border)] divide-y divide-[var(--wv-border)]"
            >
              {filteredPages.map((p) => {
                const selected =
                  editing !== "new" && selectedPageId === p.page_id;
                const badge = statusMeta(p.status);
                const rel = formatRelativeTime(p.updated_at);
                return (
                  <button
                    key={p.page_id}
                    type="button"
                    onClick={() => handleSelectPage(p.page_id)}
                    aria-current={selected ? "page" : undefined}
                    className={`w-full text-left px-3 py-3 transition-colors cursor-pointer space-y-1 ${
                      selected
                        ? "bg-[var(--wv-accent-soft)] rounded-xl my-1 border-transparent"
                        : "hover:bg-[var(--wv-surface-subtle)]"
                    }`}
                  >
                    <div
                      title={p.title}
                      className={`text-[14px] leading-[21px] break-words line-clamp-2 ${
                        selected
                          ? "font-semibold text-[var(--wv-accent)]"
                          : "font-medium text-[var(--wv-ink)]"
                      }`}
                    >
                      {p.title}
                    </div>
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 wv-meta tabular-nums">
                      <span>{p.source_count} 处来源</span>
                      <span aria-hidden="true">·</span>
                      <span className={badge.cls}>{badge.label}</span>
                      {rel && (
                        <>
                          <span aria-hidden="true">·</span>
                          <span>{rel}</span>
                        </>
                      )}
                    </div>
                  </button>
                );
              })}
            </nav>
          )}
        </aside>

        {/* 右栏：阅读或编辑主区 */}
        <div
          className={`flex-1 min-w-0 w-full ${
            mobileDetailOpen ? "block" : "hidden lg:block"
          }`}
        >
          {/* 窄屏返回目录入口 */}
          <button
            type="button"
            onClick={() => {
              setMobileDetailOpen(false);
              setEditing(null);
            }}
            className="lg:hidden inline-flex items-center gap-1.5 wv-meta text-[var(--wv-accent)] mb-3 cursor-pointer"
          >
            <ArrowLeft className="w-4 h-4" />
            返回主题目录
          </button>

          {editing ? (
            <WikiEditor
              kbId={space.kb_id}
              initialPage={editing === "existing" ? activePage : null}
              allPages={pages}
              readyDocs={readyDocs}
              modelConfigured={modelConfigured}
              client={client}
              onCancel={() => {
                setEditing(null);
                if (!selectedPageId) setMobileDetailOpen(false);
              }}
              onSaved={(savedPage, published) => {
                setActivePage(savedPage);
                setSelectedPageId(savedPage.page_id);
                if (published) {
                  setEditing(null);
                }
                void loadPages(savedPage.page_id);
              }}
              onReloadLatest={async (pid) => {
                setEditing(null);
                await loadPageDetail(pid);
              }}
              onOpenChunk={onOpenChunk}
            />
          ) : loadingPage ? (
            <div aria-busy="true" className="space-y-3 py-4">
              <div className="h-7 w-72 max-w-[80%] rounded bg-[var(--wv-surface-hover)] animate-pulse" />
              <div className="h-4 w-full rounded bg-[var(--wv-surface-hover)] animate-pulse" />
              <div className="h-4 w-5/6 rounded bg-[var(--wv-surface-hover)] animate-pulse" />
            </div>
          ) : pageError ? (
            <div
              role="alert"
              className="rounded-2xl border border-[var(--wv-danger-border)] bg-[var(--wv-danger-soft)] p-5 space-y-2"
            >
              <div className="flex items-center gap-2 font-medium text-[var(--wv-danger)] text-[length:var(--wv-ui)]">
                {pageError.status === 403 ? (
                  <Lock className="w-4 h-4" />
                ) : (
                  <AlertTriangle className="w-4 h-4" />
                )}
                <span>{pageError.message}</span>
              </div>
            </div>
          ) : !activePage ? (
            <div className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] py-12 px-6 text-center wv-meta">
              请从左侧目录选择一篇主题页开始阅读。
            </div>
          ) : activePage.status === "blocked" ? (
            /* 来源删除或权限丢失：严格阻断依赖正文、摘要与预览展示 */
            <section
              aria-label="主题页内容已阻断"
              className="rounded-2xl border border-[var(--wv-danger-border)] bg-[var(--wv-danger-soft)] p-6 space-y-3"
            >
              <div className="flex items-start gap-3">
                <Lock className="w-5 h-5 text-[var(--wv-danger)] shrink-0 mt-0.5" />
                <div className="space-y-1">
                  <h2 className="wv-heading text-[var(--wv-danger)]">
                    {activePage.title}
                  </h2>
                  <p className="text-[length:var(--wv-ui)] text-[var(--wv-ink)]">
                    依赖来源已删除或当前账号已失去访问权限，系统已阻断正文、摘要与历史预览展示。
                  </p>
                  {activePage.blocked_reason && (
                    <p className="wv-meta text-[var(--wv-danger)]">
                      原因：{activePage.blocked_reason}
                    </p>
                  )}
                </div>
              </div>
              {canManage && (
                <div className="flex items-center gap-2 pt-1">
                  <button
                    type="button"
                    onClick={handleStartEdit}
                    className="wv-btn-secondary"
                  >
                    <FileEdit className="w-4 h-4" />
                    替换来源并重新修订
                  </button>
                </div>
              )}
            </section>
          ) : (
            <article className="space-y-6">
              {/* 主题页头部 */}
              <header className="pb-4 border-b border-[var(--wv-border)] space-y-2.5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-1">
                    <h2
                      title={activePage.title}
                      className="text-[20px] leading-[28px] font-semibold text-[var(--wv-ink)] break-words"
                    >
                      {activePage.title}
                    </h2>
                    {activePage.summary && (
                      <p className="text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] text-[var(--wv-ink-muted)]">
                        {activePage.summary}
                      </p>
                    )}
                  </div>

                  {canManage && (
                    <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        onClick={handleStartEdit}
                        className="wv-btn-secondary min-h-[34px] px-3 py-1"
                      >
                        <FileEdit className="w-4 h-4" />
                        {activePage.has_draft ? "继续编辑草稿" : "编辑"}
                      </button>
                      <button
                        type="button"
                        onClick={() => setShowRevisions((v) => !v)}
                        className="wv-btn-ghost px-2.5 py-1.5"
                      >
                        <History className="w-4 h-4" />
                        历史
                      </button>
                    </div>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 wv-meta tabular-nums">
                  <span className={statusMeta(activePage.status).cls}>
                    {statusMeta(activePage.status).label}
                  </span>
                  <span aria-hidden="true">·</span>
                  <span>修订 r{activePage.revision}</span>
                  <span aria-hidden="true">·</span>
                  <span>{activePage.source_refs.length} 处原文来源</span>
                  {activePage.updated_at && (
                    <>
                      <span aria-hidden="true">·</span>
                      <span>
                        更新于 {formatRelativeTime(activePage.updated_at)}
                      </span>
                    </>
                  )}
                </div>
              </header>

              {/* 待复核提醒 */}
              {activePage.status === "needs_review" && (
                <div
                  role="status"
                  className="rounded-xl border border-[var(--wv-warn-border)] bg-[var(--wv-warn-soft)] px-4 py-3.5 flex flex-wrap items-start justify-between gap-3"
                >
                  <div className="space-y-1 text-[length:var(--wv-ui)]">
                    <div className="flex items-center gap-2 font-medium text-[var(--wv-warn)]">
                      <AlertTriangle className="w-4 h-4 shrink-0" />
                      关联源资料已更新，本页内容待复核
                    </div>
                    {activePage.outdated_docs &&
                      activePage.outdated_docs.length > 0 && (
                        <p className="wv-meta text-[var(--wv-ink-secondary)]">
                          变更文档：
                          {activePage.outdated_docs
                            .map(
                              (d) =>
                                `${d.doc_title}${
                                  d.old_version_label && d.new_version_label
                                    ? `（${d.old_version_label} → ${d.new_version_label}）`
                                    : ""
                                }`,
                            )
                            .join("、")}
                        </p>
                      )}
                  </div>
                  {canManage && (
                    <button
                      type="button"
                      onClick={handleStartEdit}
                      className="wv-btn-secondary min-h-[34px] px-3 py-1 text-[length:var(--wv-meta)]"
                    >
                      核对证据并修订
                    </button>
                  )}
                </div>
              )}

              {/* 历史版本面板 */}
              {showRevisions && (
                <WikiRevisionsPanel
                  page={activePage}
                  canManage={canManage}
                  client={client}
                  onClose={() => setShowRevisions(false)}
                  onRestored={(restoredPage) => {
                    setActivePage(restoredPage);
                    setShowRevisions(false);
                    setEditing("existing");
                    void loadPages(restoredPage.page_id);
                  }}
                />
              )}

              {/* 正文安全渲染（复用 AnswerRenderer：skipHtml + GFM + [n] 原文定位） */}
              <div className="text-[var(--wv-ink)]">
                <AnswerRenderer
                  text={activePage.content}
                  citations={pageCitations}
                  onOpenCitation={(c) => onOpenChunk(c.chunk_id)}
                />
              </div>

              {/* 参考来源：同文档多片段合并分组，保留每条独立定位 */}
              {groupedSources.length > 0 && (
                <section
                  aria-label="参考来源"
                  className="pt-5 border-t border-[var(--wv-border)] space-y-3"
                >
                  <h3 className="text-[length:var(--wv-ui)] font-semibold text-[var(--wv-ink)]">
                    参考来源（{activePage.source_refs.length}）
                  </h3>
                  <div className="rounded-xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] divide-y divide-[var(--wv-border)]">
                    {groupedSources.map((group) => (
                      <div key={group.key} className="px-4 py-3 space-y-2">
                        <div className="flex flex-wrap items-center gap-2 text-[length:var(--wv-ui)]">
                          <span className="font-medium text-[var(--wv-ink)]">
                            {group.doc_title}
                          </span>
                          <span className="wv-meta">{group.version_label}</span>
                          {group.hasOutdated && (
                            <span className="wv-meta text-[var(--wv-warn)] font-medium">
                              已有新版本
                            </span>
                          )}
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                          {group.refs.map((ref) => (
                            <button
                              key={`${ref.chunk_id}-${ref.ref_index}`}
                              type="button"
                              onClick={() => onOpenChunk(ref.chunk_id)}
                              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-white border border-[var(--wv-border)] text-[length:var(--wv-meta)] text-[var(--wv-accent)] hover:bg-[var(--wv-accent-soft)] hover:border-[var(--wv-accent-border)] transition-colors cursor-pointer"
                            >
                              <Eye className="w-3.5 h-3.5" />
                              <span className="font-semibold tabular-nums">
                                [{ref.ref_index}]
                              </span>
                              <span>{ref.location_label}</span>
                            </button>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* 相关页面 */}
              {activePage.related_pages.length > 0 && (
                <section
                  aria-label="相关页面"
                  className="pt-5 border-t border-[var(--wv-border)] space-y-2.5"
                >
                  <h3 className="text-[length:var(--wv-ui)] font-semibold text-[var(--wv-ink)] flex items-center gap-1.5">
                    <Link2 className="w-4 h-4 text-[var(--wv-accent)]" />
                    相关页面
                  </h3>
                  <div className="flex flex-wrap gap-2">
                    {activePage.related_pages.map((rel) => (
                      <button
                        key={rel.page_id}
                        type="button"
                        onClick={() => handleSelectPage(rel.page_id)}
                        className="px-3 py-1.5 rounded-lg border border-[var(--wv-border)] bg-white text-[length:var(--wv-ui)] text-[var(--wv-accent)] hover:bg-[var(--wv-accent-soft)] hover:border-[var(--wv-accent-border)] transition-colors cursor-pointer"
                      >
                        {rel.title}
                      </button>
                    ))}
                  </div>
                </section>
              )}
            </article>
          )}
        </div>
      </div>
    </div>
  );
}
