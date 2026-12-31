import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { Menu, MessageSquarePlus, Search } from "lucide-react";
import { AppSidebar } from "./components/AppSidebar";
import { BrandMark } from "./components/BrandMark";
import { ChatWorkspace } from "./components/ChatWorkspace";
import { LibrariesHome } from "./components/LibrariesHome";
import { LibraryDetail, type LibraryViewState } from "./components/LibraryDetail";
import { LoginPage } from "./components/LoginPage";
import { ModelSettingsPage } from "./components/ModelSettingsPage";
import { WorkspacePreview, WorkspaceSearch } from "./components/WorkspaceSearch";

const AgentsPage = lazy(() =>
  import("./features/agents/AgentsPage").then((m) => ({ default: m.AgentsPage })),
);
const IntegrationsPage = lazy(() =>
  import("./features/integrations/IntegrationsPage").then((m) => ({
    default: m.IntegrationsPage,
  })),
);
const JobsOpsPage = lazy(() =>
  import("./features/jobs/JobsOpsPage").then((m) => ({ default: m.JobsOpsPage })),
);
const EnterprisePage = lazy(() =>
  import("./features/enterprise/EnterprisePage").then((m) => ({
    default: m.EnterprisePage,
  })),
);
import { api, ApiError, getStoredToken, setStoredToken } from "./lib/api";
import { DEFAULT_HOME_VIEW, type HomeViewState } from "./lib/workspaceVisuals";
import type {
  HealthInfo,
  SessionSummary,
  SpaceSummary,
  UserProfile,
  WorkspaceDocument,
} from "./types";

const SIDEBAR_COLLAPSED_KEY = "wikivela_sidebar_collapsed";

const DEFAULT_LIB_VIEW: LibraryViewState = {
  subTab: "docs",
  filterQuery: "",
  statusFilter: "all",
  tagFilter: "",
  sortBy: "updated_desc",
  searchInput: "",
};

function readInitialSidebarCollapsed(): boolean {
  try {
    return window.localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
}

export function App() {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [spaces, setSpaces] = useState<SpaceSummary[]>([]);
  const [loadingSpaces, setLoadingSpaces] = useState(false);
  const [spacesError, setSpacesError] = useState<string | null>(null);
  const [recentDocuments, setRecentDocuments] = useState<WorkspaceDocument[]>([]);
  const [loadingRecent, setLoadingRecent] = useState(false);
  const [recentError, setRecentError] = useState<string | null>(null);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);

  const [activeTab, setActiveTab] = useState<
    "libraries" | "chat" | "agents" | "integrations" | "jobs" | "models" | "enterprise"
  >("libraries");
  const [activeLibraryId, setActiveLibraryId] = useState<string | null>(null);
  const [autoOpenImportKbId, setAutoOpenImportKbId] = useState<string | null>(null);
  const [homeViewState, setHomeViewState] = useState<HomeViewState>(DEFAULT_HOME_VIEW);
  const [libraryStates, setLibraryStates] = useState<Record<string, LibraryViewState>>({});

  const [chatScopeKbIds, setChatScopeKbIds] = useState<string[] | null>(null);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [chatReturnKbId, setChatReturnKbId] = useState<string | null>(null);
  const [chatResetNonce, setChatResetNonce] = useState(0);

  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(
    readInitialSidebarCollapsed,
  );
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [previewDoc, setPreviewDoc] = useState<WorkspaceDocument | null>(null);
  const [booting, setBooting] = useState(true);

  const searchTriggerRef = useRef<HTMLElement | null>(null);
  const previewTriggerRef = useRef<HTMLElement | null>(null);
  const searchSelectingRef = useRef(false);

  const loadRecentDocs = useCallback(async () => {
    setLoadingRecent(true);
    setRecentError(null);
    try {
      const items = await api.recentDocuments(5);
      setRecentDocuments(items.slice(0, 5));
    } catch (err) {
      setRecentError(
        err instanceof ApiError ? err.message : "加载最近更新失败，请重试",
      );
    } finally {
      setLoadingRecent(false);
    }
  }, []);

  const loadWorkspaceMeta = useCallback(async () => {
    setLoadingSpaces(true);
    setSpacesError(null);
    setRecentError(null);
    try {
      const [spList, sessList, healthInfo, recentResult] = await Promise.all([
        api.listSpaces(),
        api.listSessions().catch(() => []),
        api.health().catch(() => null),
        api
          .recentDocuments(5)
          .then((items) => ({ ok: true as const, items }))
          .catch((err) => ({
            ok: false as const,
            message:
              err instanceof ApiError ? err.message : "加载最近更新失败，请重试",
          })),
      ]);
      setSpaces(spList);
      setSessions(sessList);
      if (recentResult.ok) {
        setRecentDocuments(recentResult.items.slice(0, 5));
      } else {
        setRecentDocuments([]);
        setRecentError(recentResult.message);
      }
      if (healthInfo) setHealth(healthInfo);
      // 权限变更后若当前预览文档所在知识库已不可访问，立即关闭预览
      const allowedKbIds = new Set(spList.map((s) => s.kb_id));
      setPreviewDoc((prev) => (prev && !allowedKbIds.has(prev.kb_id) ? null : prev));
    } catch (err) {
      setSpacesError(
        err instanceof ApiError
          ? err.message
          : "加载知识库列表失败，请稍后重试",
      );
    } finally {
      setLoadingSpaces(false);
    }
  }, []);

  const refreshSessions = useCallback(async () => {
    const list = await api.listSessions().catch(() => []);
    setSessions(list);
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function bootstrap() {
      try {
        const healthInfo = await api.health().catch(() => null);
        if (!cancelled && healthInfo) setHealth(healthInfo);
        if (getStoredToken()) {
          const me = await api.me();
          if (!cancelled) {
            setUser(me);
            const [spList, sessList, recentItems] = await Promise.all([
              api.listSpaces(),
              api.listSessions().catch(() => []),
              api.recentDocuments(5).catch(() => []),
            ]);
            if (!cancelled) {
              setSpaces(spList);
              setSessions(sessList);
              setRecentDocuments(recentItems.slice(0, 5));
            }
          }
        }
      } catch {
        setStoredToken(null);
        if (!cancelled) setUser(null);
      } finally {
        if (!cancelled) setBooting(false);
      }
    }
    void bootstrap();
    return () => {
      cancelled = true;
    };
  }, []);

  const handleOpenSearch = useCallback((triggerEl?: HTMLElement | null) => {
    const activeEl =
      triggerEl ??
      (document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null);
    searchTriggerRef.current = activeEl;
    searchSelectingRef.current = false;
    setSearchOpen(true);
  }, []);

  const handleCloseSearch = useCallback(() => {
    setSearchOpen(false);
    if (searchSelectingRef.current) {
      searchSelectingRef.current = false;
      return;
    }
    const target = searchTriggerRef.current;
    if (target && document.contains(target)) {
      window.requestAnimationFrame(() => target.focus());
    }
  }, []);

  // 全局注册 Ctrl/Cmd + K 查找快捷键
  useEffect(() => {
    if (!user) return;
    function onKeyDown(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (searchOpen) {
          handleCloseSearch();
        } else {
          handleOpenSearch();
        }
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [user, searchOpen, handleOpenSearch, handleCloseSearch]);

  function handleToggleSidebarCollapsed() {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(SIDEBAR_COLLAPSED_KEY, next ? "1" : "0");
      } catch {
        // 忽略受限存储
      }
      return next;
    });
  }

  function resetClientWorkspaceState() {
    setActiveTab("libraries");
    setActiveLibraryId(null);
    setAutoOpenImportKbId(null);
    setHomeViewState(DEFAULT_HOME_VIEW);
    setLibraryStates({});
    setChatScopeKbIds(null);
    setActiveSessionId(null);
    setChatReturnKbId(null);
    setSearchOpen(false);
    setPreviewDoc(null);
    setMobileNavOpen(false);
    setRecentError(null);
    setSpacesError(null);
  }

  async function handleLoggedIn(loggedUser: UserProfile) {
    setUser(loggedUser);
    resetClientWorkspaceState();
    await loadWorkspaceMeta();
  }

  async function handleLogout() {
    await api.logout();
    setUser(null);
    setSpaces([]);
    setRecentDocuments([]);
    setSessions([]);
    resetClientWorkspaceState();
  }

  function handleOpenLibrary(kbId: string, openImport = false) {
    setPreviewDoc(null);
    setActiveLibraryId(kbId);
    setAutoOpenImportKbId(openImport ? kbId : null);
    setActiveTab("libraries");
  }

  function handleOpenLibrariesHome() {
    setPreviewDoc(null);
    setActiveTab("libraries");
    setActiveLibraryId(null);
    setAutoOpenImportKbId(null);
  }

  function handleOpenModels() {
    if (user?.system_role !== "admin") return;
    setPreviewDoc(null);
    setActiveTab("models");
  }

  function handleStartNewChat(kbIds?: string[], returnKbId?: string | null) {
    setPreviewDoc(null);
    setChatScopeKbIds(kbIds && kbIds.length > 0 ? kbIds : null);
    setActiveSessionId(null);
    setChatReturnKbId(returnKbId ?? null);
    setChatResetNonce((n) => n + 1);
    setActiveTab("chat");
  }

  function handleSelectSession(sessionId: string) {
    setPreviewDoc(null);
    setActiveSessionId(sessionId);
    setChatScopeKbIds(null);
    setChatReturnKbId(null);
    setActiveTab("chat");
  }

  async function handleDeleteSession(sessionId: string) {
    try {
      await api.deleteSession(sessionId);
      if (activeSessionId === sessionId) {
        setActiveSessionId(null);
        setChatResetNonce((n) => n + 1);
      }
      await refreshSessions();
    } catch {
      // 删除失败时不打断其他操作
    }
  }

  function handleSelectWorkspaceDocument(
    doc: WorkspaceDocument,
    triggerEl?: HTMLElement | null,
  ) {
    previewTriggerRef.current = triggerEl ?? searchTriggerRef.current;
    setPreviewDoc(doc);
  }

  function handleClosePreview() {
    setPreviewDoc(null);
    const target = previewTriggerRef.current;
    if (target && document.contains(target)) {
      window.requestAnimationFrame(() => target.focus());
    }
  }

  if (booting) {
    return (
      <div className="min-h-dvh flex items-center justify-center bg-[var(--wv-bg)] wv-meta">
        正在连接维拉…
      </div>
    );
  }

  if (!user) {
    return <LoginPage onLoggedIn={(u) => void handleLoggedIn(u)} />;
  }

  const activeLibrary =
    spaces.find((s) => s.kb_id === activeLibraryId) ?? null;
  const returnLibrary =
    spaces.find((s) => s.kb_id === chatReturnKbId) ?? null;
  const manageableSpaces = spaces.filter(
    (s) => user.system_role === "admin" || s.user_role === "manager",
  );
  const embeddingRemote = Boolean(
    health?.embedding_backend &&
      /remote|api|http|openai/i.test(health.embedding_backend),
  );

  return (
    <div className="h-dvh flex overflow-hidden bg-[var(--wv-bg)] text-[var(--wv-ink)]">
      <AppSidebar
        user={user}
        activeView={activeTab}
        spacesCount={spaces.length}
        sessions={sessions}
        activeSessionId={activeSessionId}
        collapsed={sidebarCollapsed}
        mobileOpen={mobileNavOpen}
        onToggleCollapsed={handleToggleSidebarCollapsed}
        onCloseMobile={() => setMobileNavOpen(false)}
        onOpenSearch={handleOpenSearch}
        onNewChat={() => handleStartNewChat()}
        onOpenLibraries={handleOpenLibrariesHome}
        onOpenAgents={() => {
          setPreviewDoc(null);
          setActiveTab("agents");
        }}
        onOpenIntegrations={
          manageableSpaces.length > 0 || user.system_role === "admin"
            ? () => {
                setPreviewDoc(null);
                setActiveTab("integrations");
              }
            : undefined
        }
        onOpenJobs={
          manageableSpaces.length > 0 || user.system_role === "admin"
            ? () => {
                setPreviewDoc(null);
                setActiveTab("jobs");
              }
            : undefined
        }
        onOpenModels={
          user.system_role === "admin" ? handleOpenModels : undefined
        }
        onOpenEnterprise={
          user.system_role === "admin"
            ? () => {
                setPreviewDoc(null);
                setActiveTab("enterprise");
              }
            : undefined
        }
        onSelectSession={handleSelectSession}
        onDeleteSession={(id) => void handleDeleteSession(id)}
        onLogout={() => void handleLogout()}
      />

      <div className="flex-1 flex flex-col min-w-0 min-h-0 bg-[var(--wv-bg)]">
        {/* 窄屏极简顶栏（48px+ 舒适触控目标） */}
        <header className="md:hidden min-h-[52px] shrink-0 border-b border-[var(--wv-border)] bg-[var(--wv-bg)] px-3 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              aria-label="打开导航栏"
              className="p-2 rounded-lg text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] cursor-pointer shrink-0"
            >
              <Menu className="w-5 h-5" />
            </button>
            <BrandMark size={22} />
            <span className="text-[15px] leading-6 font-semibold text-[#101f38] truncate">
              {activeTab === "chat"
                ? "对话"
                : activeTab === "agents"
                  ? "业务助手"
                  : activeTab === "integrations"
                    ? "数据源与渠道"
                    : activeTab === "jobs"
                      ? "任务与观测"
                      : activeTab === "models"
                        ? "模型设置"
                        : activeTab === "enterprise"
                          ? "企业治理"
                          : activeLibrary
                            ? activeLibrary.name
                            : "知识库"}
            </span>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={(e) => handleOpenSearch(e.currentTarget)}
              aria-label="查找文档"
              className="p-2 rounded-lg text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] cursor-pointer"
            >
              <Search className="w-4 h-4" />
            </button>
            <button
              type="button"
              onClick={() => handleStartNewChat()}
              className="wv-btn-primary min-h-[36px] px-3 py-1.5"
            >
              <MessageSquarePlus className="w-4 h-4" />
              新对话
            </button>
          </div>
        </header>

        <div className="flex-1 flex min-w-0 min-h-0 overflow-hidden">
          {activeTab === "agents" ? (
            <Suspense
              fallback={
                <div className="flex-1 flex items-center justify-center wv-meta">
                  正在加载业务助手…
                </div>
              }
            >
              <AgentsPage user={user} spaces={spaces} />
            </Suspense>
          ) : activeTab === "integrations" ? (
            <Suspense
              fallback={
                <div className="flex-1 flex items-center justify-center wv-meta">
                  正在加载数据源与渠道…
                </div>
              }
            >
              <IntegrationsPage user={user} spaces={spaces} />
            </Suspense>
          ) : activeTab === "jobs" ? (
            <Suspense
              fallback={
                <div className="flex-1 flex items-center justify-center wv-meta">
                  正在加载任务与观测…
                </div>
              }
            >
              <JobsOpsPage user={user} spaces={spaces} />
            </Suspense>
          ) : activeTab === "enterprise" ? (
            <Suspense
              fallback={
                <div className="flex-1 flex items-center justify-center wv-meta">
                  正在加载企业治理…
                </div>
              }
            >
              <EnterprisePage
                user={user}
                spaces={spaces}
                onSpacesChanged={loadWorkspaceMeta}
              />
            </Suspense>
          ) : activeTab === "models" ? (
            <ModelSettingsPage
              user={user}
              onBackLibraries={handleOpenLibrariesHome}
              onSettingsChanged={loadWorkspaceMeta}
            />
          ) : activeTab === "libraries" ? (
            activeLibrary ? (
              <LibraryDetail
                user={user}
                space={activeLibrary}
                manageableSpaces={manageableSpaces}
                embeddingRemote={embeddingRemote}
                modelConfigured={Boolean(health?.llm_configured)}
                initialOpenImport={autoOpenImportKbId === activeLibrary.kb_id}
                viewState={libraryStates[activeLibrary.kb_id] ?? DEFAULT_LIB_VIEW}
                onViewStateChange={(next) =>
                  setLibraryStates((prev) => ({
                    ...prev,
                    [activeLibrary.kb_id]: next,
                  }))
                }
                onBackHome={handleOpenLibrariesHome}
                onAskThisLibrary={() =>
                  handleStartNewChat([activeLibrary.kb_id], activeLibrary.kb_id)
                }
                onSpacesChanged={loadWorkspaceMeta}
              />
            ) : (
              <LibrariesHome
                user={user}
                spaces={spaces}
                loadingSpaces={loadingSpaces}
                loadError={spacesError}
                recentDocuments={recentDocuments}
                loadingRecent={loadingRecent}
                recentError={recentError}
                compactGrid={Boolean(previewDoc)}
                viewState={homeViewState}
                onViewStateChange={setHomeViewState}
                onOpenSearch={handleOpenSearch}
                onSelectRecentDocument={handleSelectWorkspaceDocument}
                onOpenLibrary={(kbId) => handleOpenLibrary(kbId, false)}
                onAskLibrary={(kbId) => handleStartNewChat([kbId], kbId)}
                onSpacesChanged={loadWorkspaceMeta}
                onRetryRecent={() => void loadRecentDocs()}
              />
            )
          ) : (
            <ChatWorkspace
              user={user}
              health={health}
              spaces={spaces}
              initialKbIds={chatScopeKbIds}
              activeSessionId={activeSessionId}
              resetNonce={chatResetNonce}
              returnLibrary={returnLibrary}
              onActiveSessionChange={setActiveSessionId}
              onReturnToLibrary={(kbId) => handleOpenLibrary(kbId, false)}
              onWikiDraft={(kbId, pageId) => {
                setLibraryStates(prev => ({
                  ...prev,
                  [kbId]: { ...(prev[kbId] ?? DEFAULT_LIB_VIEW), subTab: "wiki", wikiPageId: pageId },
                }));
                handleOpenLibrary(kbId);
              }}
              onAddDocumentsToLibrary={(kbId) => handleOpenLibrary(kbId, true)}
              onOpenLibrariesHome={handleOpenLibrariesHome}
              onSessionsChanged={refreshSessions}
              onSpacesChanged={loadWorkspaceMeta}
            />
          )}

          {/* 首页最近更新与全局搜索共用 Codex 提供的 WorkspacePreview，关闭回到原页并恢复焦点 */}
          {previewDoc && (
            <WorkspacePreview
              document={previewDoc}
              onClose={handleClosePreview}
            />
          )}
        </div>
      </div>

      {/* 全局 Ctrl/Cmd + K 搜索弹窗（接入 Codex 提供的 WorkspaceSearch） */}
      <WorkspaceSearch
        open={searchOpen}
        spaces={spaces}
        onClose={handleCloseSearch}
        onSelect={(doc) => {
          searchSelectingRef.current = true;
          handleSelectWorkspaceDocument(doc);
        }}
        onSelectLibrary={(kbId) => {
          searchSelectingRef.current = true;
          handleOpenLibrary(kbId, false);
        }}
      />
    </div>
  );
}
