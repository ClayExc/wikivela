import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  BookOpen,
  FolderPlus,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import {
  isMacPlatform,
  sortSpaces,
  type HomeSortBy,
  type HomeViewState,
} from "../lib/workspaceVisuals";
import type { SpaceSummary, UserProfile, WorkspaceDocument } from "../types";
import { LibraryCard } from "./LibraryCard";
import { RecentDocumentsList } from "./RecentDocumentsList";

interface LibrariesHomeProps {
  user: UserProfile;
  spaces: SpaceSummary[];
  loadingSpaces?: boolean;
  loadError?: string | null;
  recentDocuments?: WorkspaceDocument[];
  loadingRecent?: boolean;
  recentError?: string | null;
  compactGrid?: boolean;
  viewState: HomeViewState;
  onViewStateChange: (next: HomeViewState) => void;
  onOpenSearch: (triggerEl?: HTMLElement | null) => void;
  onSelectRecentDocument: (
    doc: WorkspaceDocument,
    triggerEl?: HTMLElement | null,
  ) => void;
  onOpenLibrary: (kbId: string) => void;
  onAskLibrary: (kbId: string) => void;
  onSpacesChanged: () => Promise<void>;
  onRetryRecent?: () => void;
}

export function LibrariesHome({
  user,
  spaces,
  loadingSpaces = false,
  loadError = null,
  recentDocuments = [],
  loadingRecent = false,
  recentError = null,
  compactGrid = false,
  viewState,
  onViewStateChange,
  onOpenSearch,
  onSelectRecentDocument,
  onOpenLibrary,
  onAskLibrary,
  onSpacesChanged,
  onRetryRecent,
}: LibrariesHomeProps) {
  const isAdmin = user.system_role === "admin";
  const [showCreate, setShowCreate] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [visibility, setVisibility] = useState<"public_org" | "restricted">(
    "restricted",
  );
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const scrollRef = useRef<HTMLElement | null>(null);
  const shortcutLabel = useMemo(() => (isMacPlatform() ? "⌘K" : "Ctrl K"), []);

  // 从详情返回首页时恢复滚动位置
  useEffect(() => {
    const el = scrollRef.current;
    if (el && viewState.scrollTop > 0) {
      el.scrollTop = viewState.scrollTop;
    }
  }, []);

  function rememberScrollAndRun(action: () => void) {
    const top = scrollRef.current?.scrollTop ?? 0;
    if (top !== viewState.scrollTop) {
      onViewStateChange({ ...viewState, scrollTop: top });
    }
    action();
  }

  const visibleSpaces = useMemo(() => {
    const q = viewState.filterQuery.trim().toLowerCase();
    const filtered = q
      ? spaces.filter(
          (sp) =>
            sp.name.toLowerCase().includes(q) ||
            sp.description.toLowerCase().includes(q),
        )
      : spaces;
    return sortSpaces(filtered, viewState.sortBy);
  }, [spaces, viewState.filterQuery, viewState.sortBy]);

  async function handleCreate(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    setError(null);
    setCreating(true);
    try {
      const created = await api.createSpace({
        name: name.trim(),
        description: description.trim(),
        visibility,
      });
      setName("");
      setDescription("");
      setShowCreate(false);
      await onSpacesChanged();
      onOpenLibrary(created.kb_id);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "创建知识库失败，请稍后重试",
      );
    } finally {
      setCreating(false);
    }
  }

  const isSingleSpace = spaces.length === 1;
  const isMultiSpace = spaces.length >= 2;

  return (
    <main ref={scrollRef} className="flex-1 overflow-y-auto bg-white">
      <div className="max-w-5xl mx-auto px-4 sm:px-8 py-6 sm:py-8 space-y-6">
        {/* 顶部栏：标题 + 查找 + 新建 */}
        <header className="flex flex-wrap items-center justify-between gap-3 pb-5 border-b border-slate-200/80">
          <div className="min-w-0">
            <h1 className="text-xl font-semibold text-slate-900 tracking-tight">
              知识库
            </h1>
            {spaces.length > 0 && (
              <p className="text-[13px] text-slate-500 mt-0.5 tabular-nums">
                可访问 {spaces.length} 个知识库
              </p>
            )}
          </div>

          <div className="flex items-center gap-2.5 flex-wrap">
            {spaces.length > 0 && (
              <button
                type="button"
                onClick={(e) => onOpenSearch(e.currentTarget)}
                className="hidden md:inline-flex items-center gap-2 rounded-xl border border-slate-200/90 bg-white hover:border-teal-400 px-3 py-2 text-[13px] text-slate-600 hover:text-slate-900 transition-colors cursor-pointer"
              >
                <Search className="w-3.5 h-3.5 text-slate-400" />
                <span>查找文档</span>
                <kbd className="inline-block rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[10px] font-sans text-slate-400">
                  {shortcutLabel}
                </kbd>
              </button>
            )}

            {isAdmin && (
              <button
                type="button"
                onClick={() => setShowCreate((v) => !v)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-[13px] font-medium px-3.5 py-2 transition-colors cursor-pointer"
              >
                <FolderPlus className="w-4 h-4" />
                新建知识库
              </button>
            )}
          </div>
        </header>

        {/* 加载出错提示 */}
        {loadError && (
          <div
            role="alert"
            className="rounded-xl border border-rose-200 bg-rose-50/80 px-4 py-3 flex flex-wrap items-center justify-between gap-2 text-[13px] text-rose-800"
          >
            <span>{loadError}</span>
            <button
              type="button"
              onClick={() => void onSpacesChanged()}
              className="inline-flex items-center gap-1 font-medium underline cursor-pointer"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              重新加载
            </button>
          </div>
        )}

        {/* 新建知识库表单 */}
        {showCreate && isAdmin && (
          <form
            onSubmit={handleCreate}
            className="rounded-2xl border border-teal-200 bg-[#f7fbfa] p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-900">
                新建知识库
              </h2>
              <button
                type="button"
                onClick={() => setShowCreate(false)}
                className="text-xs text-slate-500 hover:text-slate-800 cursor-pointer"
              >
                取消
              </button>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              <input
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="知识库名称，例如：产品操作手册"
                className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
              />
              <input
                type="text"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="简短说明用途（可选）"
                className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
              />
              <select
                aria-label="访问范围"
                value={visibility}
                onChange={(e) =>
                  setVisibility(e.target.value as "public_org" | "restricted")
                }
                className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
              >
                <option value="restricted">受限（仅授权成员可见）</option>
                <option value="public_org">团队共享（按授权访问）</option>
              </select>
            </div>
            {error && (
              <div role="alert" className="text-xs text-rose-700">
                {error}
              </div>
            )}
            <div className="flex justify-end">
              <button
                type="submit"
                disabled={creating || !name.trim()}
                className="rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-medium px-4 py-2 cursor-pointer"
              >
                {creating ? "创建中…" : "创建知识库"}
              </button>
            </div>
          </form>
        )}

        {/* 加载骨架 */}
        {loadingSpaces && spaces.length === 0 ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {[0, 1, 2].map((idx) => (
              <div
                key={idx}
                className="h-40 rounded-2xl border border-slate-200/80 bg-slate-50/60 animate-pulse"
              />
            ))}
          </div>
        ) : spaces.length === 0 ? (
          /* 空库状态：按角色提供清晰下一步 */
          <section className="max-w-xl mx-auto mt-4 rounded-2xl border border-dashed border-slate-300 bg-[#fafcfc] px-6 py-12 text-center space-y-3.5">
            <div className="w-11 h-11 rounded-2xl bg-[#e7f5f2] text-teal-700 flex items-center justify-center mx-auto">
              <BookOpen className="w-5 h-5" />
            </div>
            <div className="text-base font-semibold text-slate-900">
              {isAdmin ? "还没有知识库" : "当前暂无可访问的知识库"}
            </div>
            <p className="text-[13px] text-slate-500 max-w-md mx-auto leading-relaxed">
              {isAdmin
                ? "新建第一个知识库并添加文档后，团队成员就可以在这里搜索资料、核对原文或直接提问。"
                : "请联系管理员为您分配对应知识库的访问权限，授权后重新加载即可查看。"}
            </p>
            <div className="pt-1 flex items-center justify-center gap-2.5">
              {isAdmin ? (
                !showCreate && (
                  <button
                    type="button"
                    onClick={() => setShowCreate(true)}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-[13px] font-medium px-4 py-2.5 cursor-pointer"
                  >
                    <FolderPlus className="w-4 h-4" />
                    新建知识库
                  </button>
                )
              ) : (
                <button
                  type="button"
                  onClick={() => void onSpacesChanged()}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white hover:border-teal-400 text-slate-700 text-[13px] font-medium px-4 py-2 cursor-pointer"
                >
                  <RefreshCw className="w-3.5 h-3.5" />
                  重新加载
                </button>
              )}
            </div>
          </section>
        ) : (
          <>
            {/* 中部：最近更新紧凑列表（最多 5 条，无数据时自动隐藏） */}
            <RecentDocumentsList
              documents={recentDocuments}
              loading={loadingRecent}
              error={recentError}
              onRetry={onRetryRecent}
              onSelectDocument={(doc, triggerEl) =>
                rememberScrollAndRun(() =>
                  onSelectRecentDocument(doc, triggerEl),
                )
              }
              onOpenLibrary={(kbId) =>
                rememberScrollAndRun(() => onOpenLibrary(kbId))
              }
            />

            {/* 下方：单库聚焦视图 vs 多库筛选与卡片网格 */}
            {isSingleSpace ? (
              <section aria-label="当前知识库" className="space-y-2.5">
                <h2 className="text-[13px] font-semibold text-slate-800">
                  全部知识库
                </h2>
                <div className="max-w-2xl">
                  <LibraryCard
                    space={spaces[0]}
                    isAdmin={isAdmin}
                    variant="featured"
                    onOpenLibrary={(id) =>
                      rememberScrollAndRun(() => onOpenLibrary(id))
                    }
                    onAskLibrary={(id) =>
                      rememberScrollAndRun(() => onAskLibrary(id))
                    }
                  />
                </div>
              </section>
            ) : (
              isMultiSpace && (
                <section aria-label="全部知识库" className="space-y-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-2.5">
                    <h2 className="text-[13px] font-semibold text-slate-800">
                      全部知识库
                    </h2>

                    <div className="flex flex-wrap items-center gap-2 w-full sm:w-auto">
                      <div className="relative flex-1 sm:w-56">
                        <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                        <input
                          type="text"
                          aria-label="按名称查找知识库"
                          value={viewState.filterQuery}
                          onChange={(e) =>
                            onViewStateChange({
                              ...viewState,
                              filterQuery: e.target.value,
                            })
                          }
                          placeholder="按名称查找知识库…"
                          className="w-full rounded-xl border border-slate-200/90 bg-white pl-8 pr-7 py-1.5 text-[13px] text-slate-800 placeholder:text-slate-400 focus:border-teal-600 focus:outline-none"
                        />
                        {viewState.filterQuery && (
                          <button
                            type="button"
                            onClick={() =>
                              onViewStateChange({
                                ...viewState,
                                filterQuery: "",
                              })
                            }
                            aria-label="清空知识库筛选"
                            className="absolute right-1.5 top-1/2 -translate-y-1/2 p-1 rounded text-slate-400 hover:text-slate-700 cursor-pointer"
                          >
                            <X className="w-3.5 h-3.5" />
                          </button>
                        )}
                      </div>

                      <select
                        aria-label="知识库排序"
                        value={viewState.sortBy}
                        onChange={(e) =>
                          onViewStateChange({
                            ...viewState,
                            sortBy: e.target.value as HomeSortBy,
                          })
                        }
                        className="rounded-xl border border-slate-200/90 bg-white px-2.5 py-1.5 text-[13px] text-slate-700 focus:border-teal-600 focus:outline-none"
                      >
                        <option value="updated_desc">按最近更新</option>
                        <option value="name_asc">按名称 A-Z</option>
                        <option value="docs_desc">按资料数量</option>
                      </select>
                    </div>
                  </div>

                  {visibleSpaces.length === 0 ? (
                    <div className="rounded-2xl border border-slate-200/80 py-10 px-6 text-center space-y-2">
                      <p className="text-[13px] text-slate-600">
                        未找到包含「{viewState.filterQuery}」的知识库。
                      </p>
                      <button
                        type="button"
                        onClick={() =>
                          onViewStateChange({ ...viewState, filterQuery: "" })
                        }
                        className="text-xs font-medium text-teal-700 hover:underline cursor-pointer"
                      >
                        清空筛选
                      </button>
                    </div>
                  ) : (
                    <div
                      className={`grid gap-4 ${
                        compactGrid
                          ? "grid-cols-1 xl:grid-cols-2"
                          : "grid-cols-1 sm:grid-cols-2 xl:grid-cols-3"
                      }`}
                    >
                      {visibleSpaces.map((sp) => (
                        <LibraryCard
                          key={sp.kb_id}
                          space={sp}
                          isAdmin={isAdmin}
                          onOpenLibrary={(id) =>
                            rememberScrollAndRun(() => onOpenLibrary(id))
                          }
                          onAskLibrary={(id) =>
                            rememberScrollAndRun(() => onAskLibrary(id))
                          }
                        />
                      ))}
                    </div>
                  )}
                </section>
              )
            )}
          </>
        )}
      </div>
    </main>
  );
}
