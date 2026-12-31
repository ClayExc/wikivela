import { useMemo, useState } from "react";
import {
  Activity,
  BookMarked,
  Bot,
  Database,
  LogOut,
  MessageSquarePlus,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  X,
} from "lucide-react";
import { isMacPlatform } from "../lib/workspaceVisuals";
import type { SessionSummary, UserProfile } from "../types";
import { BrandMark } from "./BrandMark";

interface AppSidebarProps {
  user: UserProfile;
  activeView:
    | "libraries"
    | "chat"
    | "agents"
    | "integrations"
    | "jobs"
    | "models"
    | "enterprise";
  spacesCount: number;
  sessions: SessionSummary[];
  activeSessionId: string | null;
  collapsed: boolean;
  mobileOpen: boolean;
  onToggleCollapsed: () => void;
  onCloseMobile: () => void;
  onOpenSearch: (triggerEl?: HTMLElement | null) => void;
  onNewChat: () => void;
  onOpenLibraries: () => void;
  onOpenAgents?: () => void;
  onOpenIntegrations?: () => void;
  onOpenJobs?: () => void;
  onOpenModels?: () => void;
  onOpenEnterprise?: () => void;
  onSelectSession: (sessionId: string) => void;
  onDeleteSession: (sessionId: string) => void;
  onLogout: () => void;
}

export function AppSidebar({
  user,
  activeView,
  spacesCount,
  sessions,
  activeSessionId,
  collapsed,
  mobileOpen,
  onToggleCollapsed,
  onCloseMobile,
  onOpenSearch,
  onNewChat,
  onOpenLibraries,
  onOpenAgents,
  onOpenIntegrations,
  onOpenJobs,
  onOpenModels,
  onOpenEnterprise,
  onSelectSession,
  onDeleteSession,
  onLogout,
}: AppSidebarProps) {
  const [sessionFilter, setSessionFilter] = useState("");
  const isAdmin = user.system_role === "admin";
  const initial = (user.display_name || user.username || "用").slice(0, 1);
  const shortcutLabel = useMemo(() => (isMacPlatform() ? "⌘K" : "Ctrl K"), []);
  const isFreshChat = activeView === "chat" && !activeSessionId;

  const filteredSessions = useMemo(() => {
    const q = sessionFilter.trim().toLowerCase();
    if (!q) return sessions;
    return sessions.filter((s) => s.title.toLowerCase().includes(q));
  }, [sessions, sessionFilter]);

  function renderExpandedRail(isMobileDrawer: boolean) {
    return (
      <div className="flex h-full flex-col bg-[var(--wv-sidebar-bg)] text-[var(--wv-ink)] select-none">
        {/* 品牌与收起/关闭按钮 */}
        <div className="flex items-center justify-between px-4 pt-4 pb-3">
          <button
            type="button"
            onClick={() => {
              onOpenLibraries();
              if (isMobileDrawer) onCloseMobile();
            }}
            className="flex items-center gap-2.5 text-left cursor-pointer rounded-lg px-1 py-0.5 hover:bg-[var(--wv-surface-hover)] transition-colors"
          >
            <BrandMark size={26} />
            <span className="text-[16px] leading-6 font-semibold tracking-tight text-[#101f38]">
              WikiVela
            </span>
            <span className="wv-meta text-[var(--wv-accent)] font-medium">
              维拉
            </span>
          </button>

          {isMobileDrawer ? (
            <button
              type="button"
              onClick={onCloseMobile}
              aria-label="关闭侧栏"
              className="p-2 rounded-lg text-[var(--wv-ink-muted)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)] cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          ) : (
            <button
              type="button"
              onClick={onToggleCollapsed}
              aria-label="收起侧栏"
              title="收起侧栏"
              className="p-2 rounded-lg text-[var(--wv-ink-muted)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)] transition-colors cursor-pointer"
            >
              <PanelLeftClose className="w-4 h-4" />
            </button>
          )}
        </div>

        {/* 核心入口：新对话（主强调）、查找文档、知识库 */}
        <div className="px-3 pb-3 space-y-1">
          <button
            type="button"
            onClick={() => {
              onNewChat();
              if (isMobileDrawer) onCloseMobile();
            }}
            aria-current={isFreshChat ? "page" : undefined}
            className={`wv-btn-primary w-full mb-1.5 ${
              isFreshChat ? "ring-2 ring-[#233d70]/20" : ""
            }`}
          >
            <MessageSquarePlus className="w-4 h-4 shrink-0" />
            新对话
          </button>

          <button
            type="button"
            onClick={(e) => {
              if (isMobileDrawer) onCloseMobile();
              onOpenSearch(e.currentTarget);
            }}
            className="w-full min-h-[40px] flex items-center justify-between gap-2 rounded-xl px-3 py-2 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)] transition-colors cursor-pointer"
          >
            <span className="inline-flex items-center gap-2.5 min-w-0">
              <Search className="w-4 h-4 text-[var(--wv-ink-muted)] shrink-0" />
              <span className="truncate">查找文档</span>
            </span>
            <kbd className="hidden sm:inline-block rounded-md bg-white/80 px-1.5 py-0.5 text-[12px] leading-4 text-[var(--wv-ink-muted)] shrink-0">
              {shortcutLabel}
            </kbd>
          </button>

          <button
            type="button"
            onClick={() => {
              onOpenLibraries();
              if (isMobileDrawer) onCloseMobile();
            }}
            aria-current={activeView === "libraries" ? "page" : undefined}
            className={`w-full min-h-[40px] flex items-center justify-between rounded-xl px-3 py-2 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] transition-colors cursor-pointer ${
              activeView === "libraries"
                ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] font-medium"
                : "text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)]"
            }`}
          >
            <span className="inline-flex items-center gap-2.5">
              <BookMarked
                className={`w-4 h-4 shrink-0 ${
                  activeView === "libraries"
                    ? "text-[var(--wv-accent)]"
                    : "text-[var(--wv-ink-muted)]"
                }`}
              />
              知识库
            </span>
            {spacesCount > 0 && (
              <span className="wv-meta tabular-nums">{spacesCount}</span>
            )}
          </button>

          {onOpenAgents && (
            <button
              type="button"
              onClick={() => {
                onOpenAgents();
                if (isMobileDrawer) onCloseMobile();
              }}
              aria-current={activeView === "agents" ? "page" : undefined}
              className={`w-full min-h-[40px] flex items-center justify-between rounded-xl px-3 py-2 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] transition-colors cursor-pointer ${
                activeView === "agents"
                  ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] font-medium"
                  : "text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)]"
              }`}
            >
              <span className="inline-flex items-center gap-2.5">
                <Bot
                  className={`w-4 h-4 shrink-0 ${
                    activeView === "agents"
                      ? "text-[var(--wv-accent)]"
                      : "text-[var(--wv-ink-muted)]"
                  }`}
                />
                业务助手
              </span>
            </button>
          )}

          {onOpenIntegrations && (
            <button
              type="button"
              onClick={() => {
                onOpenIntegrations();
                if (isMobileDrawer) onCloseMobile();
              }}
              aria-current={activeView === "integrations" ? "page" : undefined}
              className={`w-full min-h-[40px] flex items-center justify-between rounded-xl px-3 py-2 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] transition-colors cursor-pointer ${
                activeView === "integrations"
                  ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] font-medium"
                  : "text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)]"
              }`}
            >
              <span className="inline-flex items-center gap-2.5">
                <Database
                  className={`w-4 h-4 shrink-0 ${
                    activeView === "integrations"
                      ? "text-[var(--wv-accent)]"
                      : "text-[var(--wv-ink-muted)]"
                  }`}
                />
                数据源与渠道
              </span>
            </button>
          )}

          {onOpenJobs && (
            <button
              type="button"
              onClick={() => {
                onOpenJobs();
                if (isMobileDrawer) onCloseMobile();
              }}
              aria-current={activeView === "jobs" ? "page" : undefined}
              className={`w-full min-h-[40px] flex items-center justify-between rounded-xl px-3 py-2 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] transition-colors cursor-pointer ${
                activeView === "jobs"
                  ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] font-medium"
                  : "text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)]"
              }`}
            >
              <span className="inline-flex items-center gap-2.5">
                <Activity
                  className={`w-4 h-4 shrink-0 ${
                    activeView === "jobs"
                      ? "text-[var(--wv-accent)]"
                      : "text-[var(--wv-ink-muted)]"
                  }`}
                />
                任务与观测
              </span>
            </button>
          )}

          {isAdmin && onOpenModels && (
            <button
              type="button"
              onClick={() => {
                onOpenModels();
                if (isMobileDrawer) onCloseMobile();
              }}
              aria-current={activeView === "models" ? "page" : undefined}
              className={`w-full min-h-[40px] flex items-center justify-between rounded-xl px-3 py-2 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] transition-colors cursor-pointer ${
                activeView === "models"
                  ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] font-medium"
                  : "text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)]"
              }`}
            >
              <span className="inline-flex items-center gap-2.5">
                <SlidersHorizontal
                  className={`w-4 h-4 shrink-0 ${
                    activeView === "models"
                      ? "text-[var(--wv-accent)]"
                      : "text-[var(--wv-ink-muted)]"
                  }`}
                />
                模型设置
              </span>
            </button>
          )}

          {isAdmin && onOpenEnterprise && (
            <button
              type="button"
              onClick={() => {
                onOpenEnterprise();
                if (isMobileDrawer) onCloseMobile();
              }}
              aria-current={activeView === "enterprise" ? "page" : undefined}
              className={`w-full min-h-[40px] flex items-center justify-between rounded-xl px-3 py-2 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] transition-colors cursor-pointer ${
                activeView === "enterprise"
                  ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] font-medium"
                  : "text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)]"
              }`}
            >
              <span className="inline-flex items-center gap-2.5">
                <ShieldCheck
                  className={`w-4 h-4 shrink-0 ${
                    activeView === "enterprise"
                      ? "text-[var(--wv-accent)]"
                      : "text-[var(--wv-ink-muted)]"
                  }`}
                />
                企业治理
              </span>
            </button>
          )}
        </div>

        <div className="mx-3 border-t border-[var(--wv-border)]" />

        {/* 最近会话 + 标题筛选 */}
        <div className="flex-1 min-h-0 flex flex-col px-3 pt-3.5 pb-2">
          <div className="px-2 pb-2 flex items-center justify-between gap-2">
            <span className="wv-meta font-medium">最近会话</span>
            {sessions.length > 0 && (
              <span className="wv-meta tabular-nums">
                {filteredSessions.length}
              </span>
            )}
          </div>

          {sessions.length > 0 && (
            <div className="relative mb-2">
              <Search className="w-3.5 h-3.5 text-[var(--wv-ink-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                aria-label="筛选会话标题"
                value={sessionFilter}
                onChange={(e) => setSessionFilter(e.target.value)}
                placeholder="筛选会话标题…"
                className="w-full min-h-[36px] rounded-lg border border-[var(--wv-border-strong)] bg-white pl-8 pr-7 py-1.5 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] text-[var(--wv-ink)] placeholder:text-[var(--wv-ink-muted)] focus:border-[var(--wv-accent)] focus:outline-none"
              />
              {sessionFilter && (
                <button
                  type="button"
                  onClick={() => setSessionFilter("")}
                  aria-label="清空会话筛选"
                  className="absolute right-1.5 top-1/2 -translate-y-1/2 p-1 rounded text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)] cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
          )}

          <div className="flex-1 overflow-y-auto space-y-0.5 pr-0.5">
            {sessions.length === 0 ? (
              <p className="px-2 py-1.5 wv-meta">暂无最近会话</p>
            ) : filteredSessions.length === 0 ? (
              <div className="px-2 py-3 wv-meta space-y-1.5">
                <p>未找到匹配的会话</p>
                <button
                  type="button"
                  onClick={() => setSessionFilter("")}
                  className="text-[var(--wv-accent)] hover:underline cursor-pointer"
                >
                  清空筛选
                </button>
              </div>
            ) : (
              filteredSessions.map((s) => {
                const isActive =
                  activeView === "chat" && activeSessionId === s.session_id;
                return (
                  <div
                    key={s.session_id}
                    className={`group min-h-[38px] flex items-center justify-between gap-1 rounded-xl px-3 py-2 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] transition-colors ${
                      isActive
                        ? "bg-white text-[var(--wv-accent)] font-medium shadow-[0_1px_2px_rgba(28,38,55,0.06)]"
                        : "text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)]"
                    }`}
                  >
                    <button
                      type="button"
                      title={s.title}
                      aria-current={isActive ? "page" : undefined}
                      onClick={() => {
                        onSelectSession(s.session_id);
                        if (isMobileDrawer) onCloseMobile();
                      }}
                      className="flex-1 text-left truncate cursor-pointer min-w-0"
                    >
                      {s.title}
                    </button>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onDeleteSession(s.session_id);
                      }}
                      aria-label={`删除会话 ${s.title}`}
                      className="opacity-0 group-hover:opacity-100 focus:opacity-100 p-1 rounded text-[var(--wv-ink-muted)] hover:text-[var(--wv-danger)] transition-opacity cursor-pointer shrink-0"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                );
              })
            )}
          </div>
        </div>

        {/* 底部账户区 */}
        <div className="mt-auto border-t border-[var(--wv-border)] px-3 py-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="w-9 h-9 rounded-full bg-[#e3eafa] text-[#101f38] text-[length:var(--wv-ui)] font-semibold flex items-center justify-center shrink-0">
                {initial}
              </div>
              <div className="min-w-0">
                <div
                  title={user.display_name}
                  className="text-[length:var(--wv-ui)] leading-5 font-medium text-[var(--wv-ink)] truncate"
                >
                  {user.display_name}
                </div>
                <div
                  title={user.department}
                  className="wv-meta truncate"
                >
                  {user.department}
                  {user.system_role === "admin" ? " · 管理员" : ""}
                </div>
              </div>
            </div>
            <button
              type="button"
              onClick={onLogout}
              title="退出并切换账号"
              className="wv-btn-ghost px-2.5 py-1.5 text-[length:var(--wv-meta)] shrink-0"
            >
              <LogOut className="w-3.5 h-3.5" />
              <span>切换</span>
            </button>
          </div>
        </div>
      </div>
    );
  }

  function renderCollapsedRail() {
    return (
      <div className="flex h-full flex-col items-center bg-[var(--wv-sidebar-bg)] py-4 text-[var(--wv-ink-secondary)] select-none">
        <button
          type="button"
          onClick={onOpenLibraries}
          title="WikiVela 维拉 · 知识库"
          aria-label="回到知识库首页"
          className="rounded-lg p-1 hover:bg-[var(--wv-surface-hover)] transition-colors cursor-pointer"
        >
          <BrandMark size={26} />
        </button>

        <button
          type="button"
          onClick={onToggleCollapsed}
          aria-label="展开侧栏"
          title="展开侧栏"
          className="mt-2.5 p-2 rounded-xl text-[var(--wv-ink-muted)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)] transition-colors cursor-pointer"
        >
          <PanelLeftOpen className="w-4 h-4" />
        </button>

        <div className="my-3 w-7 border-t border-[var(--wv-border)]" />

        <div className="flex flex-col items-center gap-2">
          <button
            type="button"
            onClick={onNewChat}
            aria-label="新对话"
            title="新对话"
            aria-current={isFreshChat ? "page" : undefined}
            className="w-10 h-10 rounded-xl bg-[var(--wv-accent)] hover:bg-[var(--wv-accent-hover)] text-white flex items-center justify-center transition-colors cursor-pointer"
          >
            <MessageSquarePlus className="w-4 h-4" />
          </button>

          <button
            type="button"
            onClick={(e) => onOpenSearch(e.currentTarget)}
            aria-label="查找文档"
            title={`查找文档（${shortcutLabel}）`}
            className="w-10 h-10 rounded-xl text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)] flex items-center justify-center transition-colors cursor-pointer"
          >
            <Search className="w-4 h-4" />
          </button>

          <button
            type="button"
            onClick={onOpenLibraries}
            aria-label="知识库"
            title="知识库"
            aria-current={activeView === "libraries" ? "page" : undefined}
            className={`w-10 h-10 rounded-xl flex items-center justify-center transition-colors cursor-pointer ${
              activeView === "libraries"
                ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)]"
                : "text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)]"
            }`}
          >
            <BookMarked className="w-4 h-4" />
          </button>

          {onOpenAgents && (
            <button
              type="button"
              onClick={onOpenAgents}
              aria-label="业务助手"
              title="业务助手"
              aria-current={activeView === "agents" ? "page" : undefined}
              className={`w-10 h-10 rounded-xl flex items-center justify-center transition-colors cursor-pointer ${
                activeView === "agents"
                  ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)]"
                  : "text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)]"
              }`}
            >
              <Bot className="w-4 h-4" />
            </button>
          )}

          {onOpenIntegrations && (
            <button
              type="button"
              onClick={onOpenIntegrations}
              aria-label="数据源与渠道"
              title="数据源与渠道"
              aria-current={activeView === "integrations" ? "page" : undefined}
              className={`w-10 h-10 rounded-xl flex items-center justify-center transition-colors cursor-pointer ${
                activeView === "integrations"
                  ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)]"
                  : "text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)]"
              }`}
            >
              <Database className="w-4 h-4" />
            </button>
          )}

          {onOpenJobs && (
            <button
              type="button"
              onClick={onOpenJobs}
              aria-label="任务与观测"
              title="任务与观测"
              aria-current={activeView === "jobs" ? "page" : undefined}
              className={`w-10 h-10 rounded-xl flex items-center justify-center transition-colors cursor-pointer ${
                activeView === "jobs"
                  ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)]"
                  : "text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)]"
              }`}
            >
              <Activity className="w-4 h-4" />
            </button>
          )}

          {isAdmin && onOpenModels && (
            <button
              type="button"
              onClick={onOpenModels}
              aria-label="模型设置"
              title="模型设置"
              aria-current={activeView === "models" ? "page" : undefined}
              className={`w-10 h-10 rounded-xl flex items-center justify-center transition-colors cursor-pointer ${
                activeView === "models"
                  ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)]"
                  : "text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)]"
              }`}
            >
              <SlidersHorizontal className="w-4 h-4" />
            </button>
          )}

          {isAdmin && onOpenEnterprise && (
            <button
              type="button"
              onClick={onOpenEnterprise}
              aria-label="企业治理"
              title="企业治理"
              aria-current={activeView === "enterprise" ? "page" : undefined}
              className={`w-10 h-10 rounded-xl flex items-center justify-center transition-colors cursor-pointer ${
                activeView === "enterprise"
                  ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)]"
                  : "text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)]"
              }`}
            >
              <ShieldCheck className="w-4 h-4" />
            </button>
          )}
        </div>

        <div className="mt-auto flex flex-col items-center gap-2 pt-3 border-t border-[var(--wv-border)] w-full">
          <div
            title={`${user.display_name}（${user.department}）`}
            className="w-9 h-9 rounded-full bg-[#e3eafa] text-[#101f38] text-[length:var(--wv-ui)] font-semibold flex items-center justify-center"
          >
            {initial}
          </div>
          <button
            type="button"
            onClick={onLogout}
            aria-label="切换账号"
            title="退出并切换账号"
            className="w-9 h-9 rounded-lg text-[var(--wv-ink-muted)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)] flex items-center justify-center transition-colors cursor-pointer"
          >
            <LogOut className="w-4 h-4" />
          </button>
        </div>
      </div>
    );
  }

  return (
    <>
      <aside
        aria-label="主侧栏"
        data-collapsed={collapsed ? "true" : "false"}
        className={`hidden md:flex shrink-0 border-r border-[var(--wv-border)] flex-col h-full transition-[width] duration-200 ${
          collapsed
            ? "w-[var(--wv-sidebar-collapsed)]"
            : "w-[var(--wv-sidebar-width)]"
        }`}
      >
        {collapsed ? renderCollapsedRail() : renderExpandedRail(false)}
      </aside>

      {mobileOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="导航菜单"
          className="fixed inset-0 z-40 md:hidden flex"
        >
          <div className="w-[280px] max-w-[85vw] h-full border-r border-[var(--wv-border)] shadow-lg">
            {renderExpandedRail(true)}
          </div>
          <button
            type="button"
            aria-label="关闭侧栏遮罩"
            onClick={onCloseMobile}
            className="flex-1 bg-[#1c2637]/25"
          />
        </div>
      )}
    </>
  );
}
