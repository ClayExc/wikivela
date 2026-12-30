import { useMemo, useState } from "react";
import {
  BookMarked,
  LogOut,
  MessageSquarePlus,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { isMacPlatform } from "../lib/workspaceVisuals";
import type { SessionSummary, UserProfile } from "../types";
import { BrandMark } from "./BrandMark";

interface AppSidebarProps {
  user: UserProfile;
  activeView: "libraries" | "chat";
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
  onSelectSession,
  onDeleteSession,
  onLogout,
}: AppSidebarProps) {
  const [sessionFilter, setSessionFilter] = useState("");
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
      <div className="flex h-full flex-col bg-[#f6f9f8] text-slate-800 select-none">
        {/* 品牌与收起/关闭按钮 */}
        <div className="flex items-center justify-between px-3.5 pt-3.5 pb-2.5">
          <button
            type="button"
            onClick={() => {
              onOpenLibraries();
              if (isMobileDrawer) onCloseMobile();
            }}
            className="flex items-center gap-2.5 text-left cursor-pointer rounded-lg px-1 py-0.5 hover:bg-slate-200/40 transition-colors"
          >
            <BrandMark size={26} />
            <span className="text-[15px] font-bold tracking-tight text-[#143638]">
              WikiVela
            </span>
            <span className="text-xs text-teal-800">维拉</span>
          </button>

          {isMobileDrawer ? (
            <button
              type="button"
              onClick={onCloseMobile}
              aria-label="关闭侧栏"
              className="p-1.5 rounded-lg text-slate-500 hover:bg-slate-200/60 hover:text-slate-900 cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          ) : (
            <button
              type="button"
              onClick={onToggleCollapsed}
              aria-label="收起侧栏"
              title="收起侧栏"
              className="p-1.5 rounded-lg text-slate-500 hover:bg-slate-200/60 hover:text-slate-900 transition-colors cursor-pointer"
            >
              <PanelLeftClose className="w-4 h-4" />
            </button>
          )}
        </div>

        {/* 核心入口：新对话、搜索、知识库 */}
        <div className="px-3 pb-3 space-y-1.5">
          <button
            type="button"
            onClick={() => {
              onNewChat();
              if (isMobileDrawer) onCloseMobile();
            }}
            aria-current={isFreshChat ? "page" : undefined}
            className={`w-full inline-flex items-center justify-center gap-2 rounded-xl text-[13px] font-medium px-3 py-2.5 transition-colors cursor-pointer ${
              isFreshChat
                ? "bg-teal-800 text-white shadow-xs ring-2 ring-teal-700/20"
                : "bg-teal-700 hover:bg-teal-800 text-white"
            }`}
          >
            <MessageSquarePlus className="w-4 h-4" />
            新对话
          </button>

          <button
            type="button"
            onClick={(e) => {
              if (isMobileDrawer) onCloseMobile();
              onOpenSearch(e.currentTarget);
            }}
            className="w-full flex items-center justify-between gap-2 rounded-xl border border-slate-200/90 bg-white hover:border-teal-400/80 px-3 py-2 text-[13px] text-slate-500 hover:text-slate-800 transition-colors cursor-pointer"
          >
            <span className="inline-flex items-center gap-2 min-w-0">
              <Search className="w-3.5 h-3.5 text-slate-400 shrink-0" />
              <span className="truncate">查找文档</span>
            </span>
            <kbd className="hidden sm:inline-block rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[10px] font-sans text-slate-400 shrink-0">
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
            className={`w-full flex items-center justify-between rounded-xl px-3 py-2 text-[13px] font-medium transition-colors cursor-pointer ${
              activeView === "libraries"
                ? "bg-teal-50 text-teal-900 ring-1 ring-teal-200/85"
                : "text-slate-700 hover:bg-slate-200/50"
            }`}
          >
            <span className="inline-flex items-center gap-2">
              <BookMarked className="w-4 h-4 text-teal-700" />
              知识库
            </span>
            {spacesCount > 0 && (
              <span className="text-[11px] text-slate-500 tabular-nums">
                {spacesCount}
              </span>
            )}
          </button>
        </div>

        <div className="mx-3 border-t border-slate-200/80" />

        {/* 最近会话 + 标题筛选 */}
        <div className="flex-1 min-h-0 flex flex-col px-3 pt-3 pb-2">
          <div className="px-2 pb-1.5 flex items-center justify-between gap-2">
            <span className="text-[11px] font-medium text-slate-400">
              最近会话
            </span>
            {sessions.length > 0 && (
              <span className="text-[11px] text-slate-400 tabular-nums">
                {filteredSessions.length}
              </span>
            )}
          </div>

          {sessions.length > 0 && (
            <div className="relative mb-2">
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                aria-label="筛选会话标题"
                value={sessionFilter}
                onChange={(e) => setSessionFilter(e.target.value)}
                placeholder="筛选会话标题…"
                className="w-full rounded-lg border border-slate-200/90 bg-white/90 pl-8 pr-7 py-1.5 text-xs text-slate-800 placeholder:text-slate-400 focus:border-teal-600 focus:bg-white focus:outline-none"
              />
              {sessionFilter && (
                <button
                  type="button"
                  onClick={() => setSessionFilter("")}
                  aria-label="清空会话筛选"
                  className="absolute right-1.5 top-1/2 -translate-y-1/2 p-1 rounded text-slate-400 hover:text-slate-700 cursor-pointer"
                >
                  <X className="w-3 h-3" />
                </button>
              )}
            </div>
          )}

          <div className="flex-1 overflow-y-auto space-y-0.5 pr-0.5">
            {sessions.length === 0 ? (
              <p className="px-2 py-1.5 text-xs text-slate-400">暂无最近会话</p>
            ) : filteredSessions.length === 0 ? (
              <div className="px-2 py-3 text-xs text-slate-400 space-y-1.5">
                <p>未找到匹配的会话</p>
                <button
                  type="button"
                  onClick={() => setSessionFilter("")}
                  className="text-teal-700 hover:underline cursor-pointer"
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
                    className={`group flex items-center justify-between gap-1 rounded-lg px-2.5 py-2 text-[13px] transition-colors ${
                      isActive
                        ? "bg-white text-teal-900 ring-1 ring-slate-200/90 font-medium shadow-2xs"
                        : "text-slate-700 hover:bg-slate-200/50"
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
                      className="opacity-0 group-hover:opacity-100 focus:opacity-100 p-1 text-slate-400 hover:text-rose-600 transition-opacity cursor-pointer shrink-0"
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
        <div className="mt-auto border-t border-slate-200/80 px-3 py-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="w-8 h-8 rounded-full bg-[#dff1ec] text-[#143638] text-xs font-semibold flex items-center justify-center shrink-0">
                {initial}
              </div>
              <div className="min-w-0 leading-tight">
                <div
                  title={user.display_name}
                  className="text-[13px] font-medium text-slate-900 truncate"
                >
                  {user.display_name}
                </div>
                <div
                  title={user.department}
                  className="text-[11px] text-slate-500 truncate"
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
              className="inline-flex items-center gap-1 rounded-lg px-2 py-1.5 text-xs text-slate-600 hover:bg-slate-200/60 hover:text-slate-900 transition-colors shrink-0 cursor-pointer"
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
      <div className="flex h-full flex-col items-center bg-[#f6f9f8] py-3.5 text-slate-700 select-none">
        <button
          type="button"
          onClick={onOpenLibraries}
          title="WikiVela 维拉 · 知识库"
          aria-label="回到知识库首页"
          className="rounded-lg p-1 hover:bg-slate-200/50 transition-colors cursor-pointer"
        >
          <BrandMark size={26} />
        </button>

        <button
          type="button"
          onClick={onToggleCollapsed}
          aria-label="展开侧栏"
          title="展开侧栏"
          className="mt-2.5 p-2 rounded-xl text-slate-500 hover:bg-slate-200/60 hover:text-slate-900 transition-colors cursor-pointer"
        >
          <PanelLeftOpen className="w-4 h-4" />
        </button>

        <div className="my-3 w-7 border-t border-slate-200/80" />

        <div className="flex flex-col items-center gap-2">
          <button
            type="button"
            onClick={onNewChat}
            aria-label="新对话"
            title="新对话"
            aria-current={isFreshChat ? "page" : undefined}
            className="w-10 h-10 rounded-xl bg-teal-700 hover:bg-teal-800 text-white flex items-center justify-center transition-colors cursor-pointer"
          >
            <MessageSquarePlus className="w-4 h-4" />
          </button>

          <button
            type="button"
            onClick={(e) => onOpenSearch(e.currentTarget)}
            aria-label="查找文档"
            title={`查找文档（${shortcutLabel}）`}
            className="w-10 h-10 rounded-xl border border-slate-200/90 bg-white hover:border-teal-400 text-slate-600 hover:text-teal-800 flex items-center justify-center transition-colors cursor-pointer"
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
                ? "bg-teal-50 text-teal-800 ring-1 ring-teal-200"
                : "text-slate-600 hover:bg-slate-200/60"
            }`}
          >
            <BookMarked className="w-4 h-4" />
          </button>
        </div>

        <div className="mt-auto flex flex-col items-center gap-2 pt-3 border-t border-slate-200/80 w-full">
          <div
            title={`${user.display_name}（${user.department}）`}
            className="w-8 h-8 rounded-full bg-[#dff1ec] text-[#143638] text-xs font-semibold flex items-center justify-center"
          >
            {initial}
          </div>
          <button
            type="button"
            onClick={onLogout}
            aria-label="切换账号"
            title="退出并切换账号"
            className="w-9 h-9 rounded-lg text-slate-500 hover:bg-slate-200/60 hover:text-slate-900 flex items-center justify-center transition-colors cursor-pointer"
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
        className={`hidden md:flex shrink-0 border-r border-slate-200/80 flex-col h-full transition-[width] duration-200 ${
          collapsed ? "w-[64px]" : "w-[260px]"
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
          <div className="w-[280px] max-w-[85vw] h-full border-r border-slate-200 shadow-xl">
            {renderExpandedRail(true)}
          </div>
          <button
            type="button"
            aria-label="关闭侧栏遮罩"
            onClick={onCloseMobile}
            className="flex-1 bg-slate-900/25"
          />
        </div>
      )}
    </>
  );
}
