import { useEffect, useState, type FormEvent } from "react";
import {
  ArrowLeft,
  ChevronRight,
  ClipboardCheck,
  Eye,
  FileUp,
  History,
  MessageSquarePlus,
  RefreshCw,
  Search,
  Tag,
  Trash2,
  Upload,
  UserMinus,
  UserPlus,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { getLibraryVisual } from "../lib/workspaceVisuals";
import type {
  BatchUploadResponse,
  DocumentVersionSummary,
  InSpaceSearchHit,
  PolicyRuleView,
  SpaceMember,
  SpaceSummary,
  SupportedFormatItem,
  TagCountItem,
  UserProfile,
} from "../types";
import { ProvenanceDrawer } from "./ProvenanceDrawer";

export interface LibraryViewState {
  subTab: "docs" | "search" | "members";
  filterQuery: string;
  statusFilter: string;
  tagFilter: string;
  sortBy: string;
  searchInput: string;
}

interface LibraryDetailProps {
  user: UserProfile;
  space: SpaceSummary;
  initialOpenImport?: boolean;
  viewState: LibraryViewState;
  onViewStateChange: (next: LibraryViewState) => void;
  onBackHome: () => void;
  onAskThisLibrary: () => void;
  onSpacesChanged: () => Promise<void>;
}

function formatBytes(size: number): string {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

export function LibraryDetail({
  user,
  space,
  initialOpenImport = false,
  viewState,
  onViewStateChange,
  onBackHome,
  onAskThisLibrary,
  onSpacesChanged,
}: LibraryDetailProps) {
  const isAdmin = user.system_role === "admin";
  const canManage = isAdmin || space.user_role === "manager";
  const effectiveSubTab: "docs" | "search" | "members" =
    !canManage && viewState.subTab === "members" ? "docs" : viewState.subTab;

  const [docs, setDocs] = useState<DocumentVersionSummary[]>([]);
  const [tags, setTags] = useState<TagCountItem[]>([]);
  const [formats, setFormats] = useState<SupportedFormatItem[]>([]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const [previewChunkId, setPreviewChunkId] = useState<string | null>(null);
  const [previewVersionId, setPreviewVersionId] = useState<string | null>(null);

  const [showImport, setShowImport] = useState(initialOpenImport && canManage);
  const [importFiles, setImportFiles] = useState<File[]>([]);
  const [importTags, setImportTags] = useState("");
  const [importing, setImporting] = useState(false);
  const [batchResult, setBatchResult] = useState<BatchUploadResponse | null>(null);

  const [updatingDoc, setUpdatingDoc] = useState<DocumentVersionSummary | null>(null);
  const [updateFile, setUpdateFile] = useState<File | null>(null);
  const [updateTitle, setUpdateTitle] = useState("");
  const [updating, setUpdating] = useState(false);

  const [editingTagsDoc, setEditingTagsDoc] = useState<DocumentVersionSummary | null>(null);
  const [tagsDraft, setTagsDraft] = useState("");

  const [historyDoc, setHistoryDoc] = useState<DocumentVersionSummary | null>(null);
  const [historyVersions, setHistoryVersions] = useState<DocumentVersionSummary[]>([]);

  const [retryingVersion, setRetryingVersion] = useState<DocumentVersionSummary | null>(null);
  const [retryFile, setRetryFile] = useState<File | null>(null);
  const [retryEffFrom, setRetryEffFrom] = useState("");

  const [rulesVersion, setRulesVersion] = useState<DocumentVersionSummary | null>(null);
  const [rules, setRules] = useState<PolicyRuleView[]>([]);

  const [searchHits, setSearchHits] = useState<InSpaceSearchHit[]>([]);
  const [searching, setSearching] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);

  const [members, setMembers] = useState<SpaceMember[]>([]);
  const [allUsers, setAllUsers] = useState<UserProfile[]>([]);
  const [grantUserId, setGrantUserId] = useState("");
  const [grantRole, setGrantRole] = useState<"reader" | "manager">("reader");
  const [showNewUser, setShowNewUser] = useState(false);
  const [newUserName, setNewUserName] = useState("");
  const [newUserDisplay, setNewUserDisplay] = useState("");
  const [newUserDept, setNewUserDept] = useState("业务部门");
  const [newUserPassword, setNewUserPassword] = useState("");

  useEffect(() => {
    if (initialOpenImport && canManage) {
      setShowImport(true);
    }
  }, [initialOpenImport, canManage, space.kb_id]);

  async function loadDocuments() {
    setLoadingDocs(true);
    try {
      const [docList, tagList] = await Promise.all([
        api.listDocuments(space.kb_id, {
          q: viewState.filterQuery,
          status: viewState.statusFilter,
          tag: viewState.tagFilter,
          sort: viewState.sortBy,
        }),
        api.listSpaceTags(space.kb_id),
      ]);
      setDocs(docList);
      setTags(tagList);
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "加载文档列表失败，请刷新重试",
      });
    } finally {
      setLoadingDocs(false);
    }
  }

  async function loadMembers() {
    if (!canManage) return;
    try {
      const mems = await api.listMembers(space.kb_id);
      setMembers(mems);
      if (isAdmin) {
        const users = await api.listUsers();
        setAllUsers(users);
      }
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "加载成员列表失败，请刷新重试",
      });
    }
  }

  useEffect(() => {
    void loadDocuments();
  }, [
    space.kb_id,
    viewState.filterQuery,
    viewState.statusFilter,
    viewState.tagFilter,
    viewState.sortBy,
  ]);

  useEffect(() => {
    if (effectiveSubTab === "members" && canManage) {
      void loadMembers();
    }
  }, [effectiveSubTab, space.kb_id, canManage]);

  useEffect(() => {
    api.listFormats().then(setFormats).catch(() => {});
  }, []);

  useEffect(() => {
    const hasPending = docs.some((d) =>
      ["queued", "parsing", "indexing"].includes(d.index_status),
    );
    if (!hasPending) return;
    const timer = window.setInterval(() => {
      void loadDocuments();
    }, 2000);
    return () => window.clearInterval(timer);
  }, [docs]);

  async function handleBatchUpload(e: FormEvent) {
    e.preventDefault();
    if (importFiles.length === 0) return;
    setImporting(true);
    setNotice(null);
    try {
      const res = await api.batchUploadDocuments(
        space.kb_id,
        importFiles,
        importTags,
      );
      setBatchResult(res);
      setImportFiles([]);
      setImportTags("");
      await loadDocuments();
      await onSpacesChanged();
      setNotice({
        kind: res.failed_count + res.rejected_count > 0 ? "err" : "ok",
        text: `导入完成：${res.ready_count} 份可用，${res.failed_count} 份解析失败，${res.duplicate_count} 份内容重复已跳过，${res.rejected_count} 份格式暂不支持`,
      });
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "导入失败，请检查文件后重试",
      });
    } finally {
      setImporting(false);
    }
  }

  async function handleUpdateDocSubmit(e: FormEvent) {
    e.preventDefault();
    if (!updatingDoc || !updateFile) return;
    setUpdating(true);
    setNotice(null);
    try {
      const updated = await api.updateDocument(updatingDoc.doc_id, updateFile, {
        title: updateTitle.trim() || updatingDoc.title,
      });
      setUpdatingDoc(null);
      setUpdateFile(null);
      await loadDocuments();
      await onSpacesChanged();
      if (updated.index_status === "ready") {
        setNotice({
          kind: "ok",
          text: `已更新「${updated.title}」至 ${updated.version_label}，当前可用。`,
        });
      } else {
        const fallbackNote = updated.active_ready_version_label
          ? `原版本 ${updated.active_ready_version_label} 仍可查阅，请替换文件后重新解析。`
          : "请检查文件内容后重新解析。";
        setNotice({
          kind: "err",
          text: `新版本解析失败：${updated.error_message || "文件内容无法解析"}。${fallbackNote}`,
        });
      }
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "更新文档失败，请稍后重试",
      });
    } finally {
      setUpdating(false);
    }
  }

  async function handleRetrySubmit(e: FormEvent) {
    e.preventDefault();
    if (!retryingVersion) return;
    setNotice(null);
    try {
      const updated = await api.retryVersion(retryingVersion.version_id, {
        file: retryFile,
        effective_from: retryEffFrom,
      });
      setRetryingVersion(null);
      setRetryFile(null);
      await loadDocuments();
      await onSpacesChanged();
      if (historyDoc && historyDoc.doc_id === updated.doc_id) {
        const list = await api.listDocumentVersions(historyDoc.doc_id);
        setHistoryVersions(list);
      }
      setNotice({
        kind: updated.index_status === "ready" ? "ok" : "err",
        text:
          updated.index_status === "ready"
            ? `重新解析完成，「${updated.title}」${updated.version_label} 已可用。`
            : `重新解析失败：${updated.error_message || "请替换正确的文件后再试"}`,
      });
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "重新解析失败，请稍后重试",
      });
    }
  }

  async function handleSaveTags(e: FormEvent) {
    e.preventDefault();
    if (!editingTagsDoc) return;
    const parsed = tagsDraft
      .replace(/，/g, ",")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    try {
      await api.updateDocumentTags(editingTagsDoc.doc_id, parsed);
      setEditingTagsDoc(null);
      await loadDocuments();
      setNotice({ kind: "ok", text: "已保存标签" });
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "保存标签失败，请重试",
      });
    }
  }

  async function openHistory(doc: DocumentVersionSummary) {
    setHistoryDoc(doc);
    try {
      const list = await api.listDocumentVersions(doc.doc_id);
      setHistoryVersions(list);
    } catch {
      setHistoryVersions([]);
    }
  }

  async function handleDeleteDoc(doc: DocumentVersionSummary) {
    if (!window.confirm(`确认删除「${doc.title}」及其所有版本？删除后无法恢复。`)) {
      return;
    }
    try {
      await api.deleteDocument(doc.doc_id);
      if (previewVersionId === doc.version_id) setPreviewVersionId(null);
      if (historyDoc?.doc_id === doc.doc_id) setHistoryDoc(null);
      await loadDocuments();
      await onSpacesChanged();
      setNotice({ kind: "ok", text: `已删除「${doc.title}」` });
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "删除失败，请重试",
      });
    }
  }

  async function handleInSpaceSearch(e: FormEvent) {
    e.preventDefault();
    if (!viewState.searchInput.trim()) return;
    setSearching(true);
    setHasSearched(true);
    try {
      const hits = await api.searchInSpace(
        space.kb_id,
        viewState.searchInput,
        viewState.tagFilter || undefined,
      );
      setSearchHits(hits);
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "搜索失败，请稍后重试",
      });
    } finally {
      setSearching(false);
    }
  }

  async function handleGrantMember(e: FormEvent) {
    e.preventDefault();
    if (!grantUserId) return;
    try {
      const updated = await api.grantMember(space.kb_id, grantUserId, grantRole);
      setMembers(updated);
      setGrantUserId("");
      await onSpacesChanged();
      setNotice({ kind: "ok", text: "已添加成员权限" });
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "添加成员失败，请重试",
      });
    }
  }

  async function handleRevokeMember(targetUserId: string, name: string) {
    try {
      const updated = await api.revokeMember(space.kb_id, targetUserId);
      setMembers(updated);
      await onSpacesChanged();
      setNotice({
        kind: "ok",
        text: `已移除 ${name} 的访问权限，对方将无法继续查阅本库内容。`,
      });
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "移除权限失败，请重试",
      });
    }
  }

  async function handleCreateUser(e: FormEvent) {
    e.preventDefault();
    if (!newUserName.trim() || !newUserDisplay.trim() || newUserPassword.length < 8) {
      setNotice({ kind: "err", text: "请填写账号、姓名，并设置不少于 8 位的密码" });
      return;
    }
    try {
      const created = await api.createUser({
        username: newUserName.trim(),
        password: newUserPassword,
        display_name: newUserDisplay.trim(),
        department: newUserDept.trim() || "业务部门",
        system_role: "member",
      });
      setNewUserName("");
      setNewUserDisplay("");
      setNewUserPassword("");
      setShowNewUser(false);
      await loadMembers();
      setGrantUserId(created.user_id);
      setNotice({
        kind: "ok",
        text: `已创建账号「${created.display_name}」，可以直接为其分配权限。`,
      });
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "创建账号失败，请重试",
      });
    }
  }

  async function openRulesModal(ver: DocumentVersionSummary) {
    setRulesVersion(ver);
    try {
      const list = await api.listRules(ver.version_id);
      setRules(list);
    } catch {
      setRules([]);
    }
  }

  async function toggleRule(rule: PolicyRuleView) {
    if (!rulesVersion) return;
    try {
      const res = await api.confirmRule(
        rulesVersion.version_id,
        rule.rule_id,
        !rule.confirmed,
      );
      setRules((prev) =>
        prev.map((r) =>
          r.rule_id === rule.rule_id ? { ...r, confirmed: res.confirmed } : r,
        ),
      );
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "更新规则失败，请重试",
      });
    }
  }

  const supportedFormatsText = formats
    .filter((f) => f.status === "supported")
    .map((f) => `.${f.extension}`)
    .join("、");
  const spaceVisual = getLibraryVisual(space.kb_id);
  const SpaceIcon = spaceVisual.Icon;

  return (
    <div className="flex-1 flex min-h-0 overflow-hidden bg-white">
      <div className="flex-1 flex flex-col min-w-0 min-h-0">
        {/* 顶栏：面包屑、主操作、下划线子标签 */}
        <div className="border-b border-slate-200/80 px-4 sm:px-8 pt-5 pb-0 bg-white">
          <div className="max-w-5xl mx-auto">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="min-w-0 flex-1 space-y-1.5">
                <div className="flex items-center gap-1.5 text-xs text-slate-500">
                  <button
                    type="button"
                    onClick={onBackHome}
                    className="inline-flex items-center gap-1 hover:text-teal-800 cursor-pointer shrink-0"
                  >
                    <ArrowLeft className="w-3.5 h-3.5" />
                    知识库
                  </button>
                  <ChevronRight className="w-3.5 h-3.5 text-slate-300 shrink-0" />
                  <span title={space.name} className="text-slate-800 font-medium truncate">
                    {space.name}
                  </span>
                </div>
                <div className="flex items-center gap-3 min-w-0">
                  <span
                    aria-hidden="true"
                    className={`w-9 h-9 rounded-xl flex items-center justify-center shrink-0 ${spaceVisual.iconBg} ${spaceVisual.iconColor}`}
                  >
                    <SpaceIcon className="w-4 h-4" />
                  </span>
                  <div className="min-w-0">
                    <h1 title={space.name} className="text-lg font-semibold text-slate-900 truncate">
                      {space.name}
                    </h1>
                    {space.description.trim() && (
                      <p title={space.description} className="text-xs text-slate-500 truncate">
                        {space.description}
                      </p>
                    )}
                  </div>
                </div>
              </div>

              <div className="flex items-center gap-2">
                {canManage && (
                  <button
                    type="button"
                    onClick={() => {
                      onViewStateChange({ ...viewState, subTab: "docs" });
                      setShowImport((v) => !v);
                    }}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-teal-300 bg-teal-50/70 hover:bg-teal-100/80 text-teal-900 text-[13px] font-medium px-3.5 py-2 cursor-pointer"
                  >
                    <FileUp className="w-4 h-4" />
                    添加文档
                  </button>
                )}
                <button
                  type="button"
                  onClick={onAskThisLibrary}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-[13px] font-medium px-3.5 py-2 cursor-pointer"
                >
                  <MessageSquarePlus className="w-4 h-4" />
                  新对话
                </button>
              </div>
            </div>

            <div className="flex items-center gap-6 mt-4">
              <button
                type="button"
                onClick={() => onViewStateChange({ ...viewState, subTab: "docs" })}
                className={`pb-2.5 text-[13px] border-b-2 transition-colors cursor-pointer ${
                  effectiveSubTab === "docs"
                    ? "border-teal-700 text-teal-900 font-medium"
                    : "border-transparent text-slate-500 hover:text-slate-800"
                }`}
              >
                文档
              </button>
              <button
                type="button"
                onClick={() => onViewStateChange({ ...viewState, subTab: "search" })}
                className={`pb-2.5 text-[13px] border-b-2 transition-colors cursor-pointer ${
                  effectiveSubTab === "search"
                    ? "border-teal-700 text-teal-900 font-medium"
                    : "border-transparent text-slate-500 hover:text-slate-800"
                }`}
              >
                库内搜索
              </button>
              {canManage && (
                <button
                  type="button"
                  onClick={() =>
                    onViewStateChange({ ...viewState, subTab: "members" })
                  }
                  className={`pb-2.5 text-[13px] border-b-2 transition-colors cursor-pointer ${
                    effectiveSubTab === "members"
                      ? "border-teal-700 text-teal-900 font-medium"
                      : "border-transparent text-slate-500 hover:text-slate-800"
                  }`}
                >
                  成员与权限
                </button>
              )}
            </div>
          </div>
        </div>

        {/* 主内容区 */}
        <div className="flex-1 overflow-y-auto px-5 sm:px-8 py-6">
          <div className="max-w-5xl mx-auto space-y-5">
            {notice && (
              <div
                role="status"
                className={`rounded-xl border px-4 py-3 text-[13px] flex items-center justify-between gap-3 ${
                  notice.kind === "ok"
                    ? "bg-[#f3faf8] border-teal-200 text-teal-900"
                    : "bg-rose-50 border-rose-200 text-rose-800"
                }`}
              >
                <span>{notice.text}</span>
                <button
                  type="button"
                  onClick={() => setNotice(null)}
                  className="text-xs underline shrink-0 cursor-pointer"
                >
                  知道了
                </button>
              </div>
            )}

            {/* Tab 1：文档 */}
            {effectiveSubTab === "docs" && (
              <>
                {showImport && canManage && (
                  <section className="rounded-xl border border-teal-200 bg-[#f7fbfa] p-4 space-y-3">
                    <div className="flex items-center justify-between">
                      <h2 className="text-sm font-semibold text-slate-900">
                        添加文档
                      </h2>
                      <button
                        type="button"
                        onClick={() => setShowImport(false)}
                        className="text-xs text-slate-500 hover:text-slate-800 cursor-pointer"
                      >
                        收起
                      </button>
                    </div>
                    <p className="text-xs text-slate-600">
                      支持 {supportedFormatsText || ".md、.txt、.pdf、.docx"}，可一次选择多个文件。图片扫描件 PDF 若提取不到文字会标为解析失败，不会生成空索引。
                    </p>
                    <form onSubmit={handleBatchUpload} className="space-y-3">
                      <div className="flex flex-wrap items-center gap-3">
                        <input
                          aria-label="选择文档文件"
                          type="file"
                          multiple
                          accept=".md,.txt,.pdf,.docx,.pptx,.xlsx"
                          onChange={(e) =>
                            setImportFiles(Array.from(e.target.files ?? []))
                          }
                          className="text-xs file:mr-3 file:rounded-lg file:border-0 file:bg-teal-100/80 file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-teal-900 hover:file:bg-teal-100"
                        />
                        <input
                          type="text"
                          value={importTags}
                          onChange={(e) => setImportTags(e.target.value)}
                          placeholder="标签（可选，逗号分隔）"
                          className="flex-1 min-w-[180px] rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
                        />
                        <button
                          type="submit"
                          disabled={importFiles.length === 0 || importing}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-medium px-4 py-2 cursor-pointer"
                        >
                          <Upload className="w-3.5 h-3.5" />
                          {importing
                            ? "导入中…"
                            : `开始导入${importFiles.length > 0 ? ` (${importFiles.length})` : ""}`}
                        </button>
                      </div>
                    </form>

                    {batchResult && (
                      <div className="pt-2 border-t border-teal-200/70 divide-y divide-slate-200/70">
                        {batchResult.items.map((item, idx) => (
                          <div
                            key={`${item.filename}-${idx}`}
                            className="py-2 flex flex-wrap items-center justify-between gap-2 text-xs"
                          >
                            <div className="min-w-0 flex-1">
                              <span className="font-medium text-slate-900">
                                {item.filename}
                              </span>
                              {item.error_message && (
                                <div className="text-[11px] text-rose-700 mt-0.5">
                                  {item.error_message}
                                </div>
                              )}
                            </div>
                            <div className="flex items-center gap-2 shrink-0">
                              <span
                                className={`text-xs font-medium ${
                                  item.outcome === "ready"
                                    ? "text-teal-800"
                                    : item.outcome === "duplicate"
                                      ? "text-amber-800"
                                      : "text-rose-700"
                                }`}
                              >
                                {item.outcome === "ready"
                                  ? `可用（${item.chunk_count} 段）`
                                  : item.outcome === "duplicate"
                                    ? "已跳过（内容重复）"
                                    : item.outcome === "rejected"
                                      ? "格式暂不支持"
                                      : "解析失败"}
                              </span>
                              {item.outcome === "failed" && item.version && (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setRetryingVersion(item.version);
                                    setRetryFile(null);
                                    setRetryEffFrom(
                                      item.version?.effective_from ?? "",
                                    );
                                  }}
                                  className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-amber-50 hover:bg-amber-100 text-amber-900 px-2.5 py-1 text-[11px] font-medium cursor-pointer"
                                >
                                  <RefreshCw className="w-3 h-3" />
                                  重新解析
                                </button>
                              )}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </section>
                )}

                {/* 搜索、状态、排序与标签筛选 */}
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center gap-2.5">
                    <div className="relative flex-1 min-w-[200px]">
                      <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                      <input
                        type="text"
                        aria-label="按文件名或标题筛选"
                        value={viewState.filterQuery}
                        onChange={(e) =>
                          onViewStateChange({
                            ...viewState,
                            filterQuery: e.target.value,
                          })
                        }
                        placeholder="筛选文件名或文档标题…"
                        className="w-full rounded-lg border border-slate-300 bg-white pl-8 pr-3 py-1.5 text-[13px] focus:border-teal-600 focus:outline-none"
                      />
                    </div>
                    {canManage && (
                      <select
                        aria-label="按状态筛选"
                        value={viewState.statusFilter}
                        onChange={(e) =>
                          onViewStateChange({
                            ...viewState,
                            statusFilter: e.target.value,
                          })
                        }
                        className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-[13px]"
                      >
                        <option value="all">全部状态</option>
                        <option value="ready">可用</option>
                        <option value="failed">解析失败</option>
                        <option value="processing">处理中</option>
                      </select>
                    )}
                    <select
                      aria-label="排序方式"
                      value={viewState.sortBy}
                      onChange={(e) =>
                        onViewStateChange({
                          ...viewState,
                          sortBy: e.target.value,
                        })
                      }
                      className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-[13px]"
                    >
                      <option value="updated_desc">最近更新</option>
                      <option value="updated_asc">最早更新</option>
                      <option value="name_asc">名称 A-Z</option>
                      <option value="name_desc">名称 Z-A</option>
                      <option value="size_desc">文件大小</option>
                    </select>
                  </div>

                  {tags.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-xs text-slate-400 inline-flex items-center gap-1 mr-1">
                        <Tag className="w-3 h-3" />
                        标签
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          onViewStateChange({ ...viewState, tagFilter: "" })
                        }
                        className={`px-2.5 py-0.5 rounded-full text-xs cursor-pointer ${
                          !viewState.tagFilter
                            ? "bg-teal-700 text-white"
                            : "bg-slate-100 text-slate-600 hover:bg-slate-200/70"
                        }`}
                      >
                        全部
                      </button>
                      {tags.map((t) => (
                        <button
                          key={t.tag}
                          type="button"
                          onClick={() =>
                            onViewStateChange({
                              ...viewState,
                              tagFilter:
                                viewState.tagFilter === t.tag ? "" : t.tag,
                            })
                          }
                          className={`px-2.5 py-0.5 rounded-full text-xs cursor-pointer ${
                            viewState.tagFilter === t.tag
                              ? "bg-teal-700 text-white"
                              : "bg-slate-100 text-slate-700 hover:bg-slate-200/70"
                          }`}
                        >
                          {t.tag} ({t.count})
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                {/* 文档列表（细分隔线，扁平列表） */}
                {loadingDocs ? (
                  <div className="py-12 text-center text-xs text-slate-500">
                    正在加载文档…
                  </div>
                ) : docs.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-slate-300 py-12 px-6 text-center space-y-2.5">
                    <div className="text-sm font-medium text-slate-900">
                      {viewState.filterQuery ||
                      viewState.tagFilter ||
                      viewState.statusFilter !== "all"
                        ? "当前筛选条件下没有匹配的文档"
                        : "这个知识库里还没有文档"}
                    </div>
                    <p className="text-xs text-slate-500">
                      {viewState.filterQuery ||
                      viewState.tagFilter ||
                      viewState.statusFilter !== "all"
                        ? "可以清空搜索词或切换筛选条件后查看。"
                        : canManage
                          ? "添加 Markdown、TXT、文字型 PDF 或 DOCX 文档后，即可搜索或提问。"
                          : "请联系知识库管理员添加文档。"}
                    </p>
                    {canManage &&
                      !showImport &&
                      !viewState.filterQuery &&
                      !viewState.tagFilter && (
                        <button
                          type="button"
                          onClick={() => setShowImport(true)}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-teal-700 hover:bg-teal-800 text-white text-xs font-medium px-4 py-2 cursor-pointer"
                        >
                          <FileUp className="w-3.5 h-3.5" />
                          添加文档
                        </button>
                      )}
                  </div>
                ) : (
                  <div className="border-t border-slate-200/80 divide-y divide-slate-200/70">
                    {docs.map((doc) => (
                      <div
                        key={doc.version_id}
                        className="py-4 flex flex-wrap items-start justify-between gap-4 hover:bg-slate-50/50 transition-colors"
                      >
                        <div className="min-w-0 flex-1 space-y-1.5">
                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              disabled={doc.index_status !== "ready"}
                              onClick={() => {
                                setPreviewChunkId(null);
                                setPreviewVersionId(doc.version_id);
                              }}
                              className="text-[15px] font-medium text-slate-900 hover:text-teal-800 disabled:hover:text-slate-900 text-left cursor-pointer disabled:cursor-default"
                            >
                              {doc.title}
                            </button>
                            <span className="text-[11px] uppercase text-slate-400 font-medium">
                              {doc.file_format}
                            </span>
                            <span className="text-[11px] text-slate-400">
                              {doc.version_label}
                            </span>
                            {doc.source_origin === "saved_answer" && (
                              <span className="text-[11px] text-teal-800 bg-teal-50 px-1.5 py-0.5 rounded">
                                来自回答
                              </span>
                            )}
                            {doc.index_status === "ready" ? (
                              <span className="text-[11px] text-teal-700 font-medium">
                                可用
                              </span>
                            ) : doc.index_status === "failed" ? (
                              <span className="text-[11px] text-rose-700 font-medium">
                                解析失败
                              </span>
                            ) : (
                              <span className="text-[11px] text-amber-700">
                                处理中
                              </span>
                            )}
                          </div>

                          <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-slate-500">
                            <span>{doc.filename}</span>
                            <span>{formatBytes(doc.file_size)}</span>
                            <span>{doc.chunk_count} 段</span>
                            {doc.effective_from && (
                              <span>
                                生效：{doc.effective_from} ~{" "}
                                {doc.effective_to || "长期"}
                              </span>
                            )}
                            <span>
                              更新于 {new Date(doc.updated_at).toLocaleString("zh-CN")}
                            </span>
                          </div>

                          {doc.summary && doc.index_status === "ready" && (
                            <p className="text-xs text-slate-600 line-clamp-1">
                              {doc.summary}
                            </p>
                          )}

                          {doc.error_message && (
                            <div className="text-xs text-rose-700 space-y-0.5 pt-0.5">
                              <div>{doc.error_message}</div>
                              {doc.active_ready_version_label && (
                                <div className="text-teal-800">
                                  原版本 {doc.active_ready_version_label} 仍可查阅，请替换文件后点击「重新解析」。
                                </div>
                              )}
                            </div>
                          )}

                          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                            {doc.tags.map((t) => (
                              <span
                                key={t}
                                className="px-2 py-0.5 rounded bg-slate-100 text-slate-600 text-[11px]"
                              >
                                {t}
                              </span>
                            ))}
                            {canManage && (
                              <button
                                type="button"
                                onClick={() => {
                                  setEditingTagsDoc(doc);
                                  setTagsDraft(doc.tags.join(", "));
                                }}
                                className="text-[11px] text-teal-700 hover:underline cursor-pointer"
                              >
                                {doc.tags.length > 0 ? "编辑标签" : "+ 标签"}
                              </button>
                            )}
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                          {doc.index_status === "ready" && (
                            <button
                              type="button"
                              onClick={() => {
                                setPreviewChunkId(null);
                                setPreviewVersionId(doc.version_id);
                              }}
                              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 hover:border-teal-400 hover:text-teal-800 px-2.5 py-1.5 text-xs text-slate-700 cursor-pointer"
                            >
                              <Eye className="w-3.5 h-3.5" />
                              查看原文
                            </button>
                          )}
                          {canManage && (
                            <button
                              type="button"
                              onClick={() => {
                                setUpdatingDoc(doc);
                                setUpdateTitle(doc.title);
                                setUpdateFile(null);
                              }}
                              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 hover:bg-slate-100 px-2.5 py-1.5 text-xs text-slate-700 cursor-pointer"
                            >
                              <Upload className="w-3.5 h-3.5" />
                              更新
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => void openHistory(doc)}
                            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 hover:bg-slate-100 px-2.5 py-1.5 text-xs text-slate-700 cursor-pointer"
                          >
                            <History className="w-3.5 h-3.5" />
                            版本
                            {doc.revision_count && doc.revision_count > 1
                              ? ` (${doc.revision_count})`
                              : ""}
                          </button>
                          {canManage && doc.index_status === "failed" && (
                            <button
                              type="button"
                              onClick={() => {
                                setRetryingVersion(doc);
                                setRetryFile(null);
                                setRetryEffFrom(doc.effective_from ?? "");
                              }}
                              className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-amber-50 hover:bg-amber-100 px-2.5 py-1.5 text-xs font-medium text-amber-900 cursor-pointer"
                            >
                              <RefreshCw className="w-3.5 h-3.5" />
                              重新解析
                            </button>
                          )}
                          {canManage && (
                            <button
                              type="button"
                              onClick={() => void handleDeleteDoc(doc)}
                              aria-label={`删除 ${doc.title}`}
                              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 text-slate-500 hover:border-rose-200 hover:text-rose-700 hover:bg-rose-50 px-2 py-1.5 text-xs cursor-pointer"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                {/* 原地更新文档 */}
                {updatingDoc && (
                  <section className="rounded-xl border border-teal-300 bg-[#f7fbfa] p-4 space-y-3">
                    <div className="flex items-center justify-between">
                      <h3 className="text-sm font-semibold text-slate-900">
                        更新文档：{updatingDoc.title}
                      </h3>
                      <button
                        type="button"
                        onClick={() => setUpdatingDoc(null)}
                        className="text-xs text-slate-500 hover:text-slate-800 cursor-pointer"
                      >
                        取消
                      </button>
                    </div>
                    <p className="text-xs text-slate-600">
                      上传新版本替换当前内容。如果新文件解析失败，系统会保留原可用版本，不影响查阅。
                    </p>
                    <form
                      onSubmit={handleUpdateDocSubmit}
                      className="flex flex-wrap items-center gap-3"
                    >
                      <input
                        type="text"
                        value={updateTitle}
                        onChange={(e) => setUpdateTitle(e.target.value)}
                        placeholder="文档标题"
                        className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs min-w-[200px]"
                      />
                      <input
                        aria-label="选择更新文件"
                        type="file"
                        accept=".md,.txt,.pdf,.docx"
                        onChange={(e) => setUpdateFile(e.target.files?.[0] ?? null)}
                        className="text-xs"
                      />
                      <button
                        type="submit"
                        disabled={!updateFile || updating}
                        className="rounded-lg bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-medium px-4 py-1.5 cursor-pointer"
                      >
                        {updating ? "更新中…" : "确认更新"}
                      </button>
                    </form>
                  </section>
                )}

                {/* 标签编辑 */}
                {editingTagsDoc && (
                  <section className="rounded-xl border border-slate-300 bg-white p-4 space-y-2.5">
                    <div className="flex items-center justify-between">
                      <h3 className="text-xs font-semibold text-slate-900">
                        编辑标签：{editingTagsDoc.title}
                      </h3>
                      <button
                        type="button"
                        onClick={() => setEditingTagsDoc(null)}
                        className="text-xs text-slate-500 hover:text-slate-800 cursor-pointer"
                      >
                        取消
                      </button>
                    </div>
                    <form
                      onSubmit={handleSaveTags}
                      className="flex flex-wrap items-center gap-2"
                    >
                      <input
                        type="text"
                        value={tagsDraft}
                        onChange={(e) => setTagsDraft(e.target.value)}
                        placeholder="多个标签用逗号分隔，例如：部署, 故障排查"
                        className="flex-1 min-w-[220px] rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                      />
                      <button
                        type="submit"
                        className="rounded-lg bg-teal-700 hover:bg-teal-800 text-white text-xs font-medium px-3.5 py-1.5 cursor-pointer"
                      >
                        保存标签
                      </button>
                    </form>
                  </section>
                )}

                {/* 单项重新解析 */}
                {retryingVersion && (
                  <section className="rounded-xl border border-amber-300 bg-amber-50/50 p-4 space-y-3">
                    <div className="flex items-center justify-between">
                      <h3 className="text-sm font-semibold text-slate-900">
                        重新解析：{retryingVersion.filename} ({retryingVersion.version_label})
                      </h3>
                      <button
                        type="button"
                        onClick={() => setRetryingVersion(null)}
                        className="text-xs text-slate-600 hover:text-slate-900 cursor-pointer"
                      >
                        取消
                      </button>
                    </div>
                    {retryingVersion.error_message && (
                      <p className="text-xs text-rose-700">
                        {retryingVersion.error_message}
                      </p>
                    )}
                    <form
                      onSubmit={handleRetrySubmit}
                      className="flex flex-wrap items-center gap-3"
                    >
                      <input
                        aria-label="上传替换文件（可选）"
                        type="file"
                        accept=".md,.txt,.pdf,.docx"
                        onChange={(e) => setRetryFile(e.target.files?.[0] ?? null)}
                        className="text-xs"
                      />
                      {retryingVersion.has_explicit_policy_code && (
                        <input
                          type="text"
                          value={retryEffFrom}
                          onChange={(e) => setRetryEffFrom(e.target.value)}
                          placeholder="修正生效日 YYYY-MM-DD（可选）"
                          className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                        />
                      )}
                      <button
                        type="submit"
                        className="rounded-lg bg-teal-700 hover:bg-teal-800 text-white text-xs font-medium px-4 py-1.5 cursor-pointer"
                      >
                        重新解析
                      </button>
                    </form>
                  </section>
                )}

                {/* 版本记录 */}
                {historyDoc && (
                  <section className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
                    <div className="flex items-center justify-between">
                      <h3 className="text-sm font-semibold text-slate-900">
                        版本记录：{historyDoc.title}
                      </h3>
                      <button
                        type="button"
                        onClick={() => setHistoryDoc(null)}
                        className="text-xs text-slate-500 hover:text-slate-800 cursor-pointer"
                      >
                        关闭
                      </button>
                    </div>
                    <div className="divide-y divide-slate-200/70">
                      {historyVersions.map((ver) => (
                        <div
                          key={ver.version_id}
                          className="py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs"
                        >
                          <div className="space-y-0.5">
                            <div className="flex items-center gap-2">
                              <span className="font-medium text-slate-900">
                                {ver.version_label}
                              </span>
                              <span className="text-slate-600">{ver.filename}</span>
                              {ver.index_status === "ready" && ver.is_active && (
                                <span className="text-[11px] text-teal-700 font-medium">
                                  当前版本
                                </span>
                              )}
                              {ver.index_status === "ready" && !ver.is_active && (
                                <span className="text-[11px] text-slate-400">
                                  历史版本
                                </span>
                              )}
                              {ver.index_status === "failed" && (
                                <span className="text-[11px] text-rose-700 font-medium">
                                  解析失败
                                </span>
                              )}
                            </div>
                            {ver.error_message && (
                              <div className="text-[11px] text-rose-700">
                                {ver.error_message}
                              </div>
                            )}
                            <div className="text-[11px] text-slate-400">
                              {ver.chunk_count} 段 ·{" "}
                              {new Date(ver.updated_at).toLocaleString("zh-CN")}
                            </div>
                          </div>
                          <div className="flex items-center gap-2">
                            {ver.index_status === "ready" && (
                              <button
                                type="button"
                                onClick={() => {
                                  setPreviewChunkId(null);
                                  setPreviewVersionId(ver.version_id);
                                }}
                                className="rounded-lg border border-slate-200 px-2.5 py-1 text-[11px] hover:border-teal-400 hover:text-teal-800 cursor-pointer"
                              >
                                查看原文
                              </button>
                            )}
                            {ver.index_status === "ready" && ver.rule_count > 0 && (
                              <button
                                type="button"
                                onClick={() => void openRulesModal(ver)}
                                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-[11px] hover:bg-slate-100 cursor-pointer"
                              >
                                <ClipboardCheck className="w-3 h-3" />
                                规则 ({ver.rule_count})
                              </button>
                            )}
                            {canManage && ver.index_status === "failed" && (
                              <button
                                type="button"
                                onClick={() => {
                                  setRetryingVersion(ver);
                                  setRetryFile(null);
                                  setRetryEffFrom(ver.effective_from ?? "");
                                }}
                                className="rounded-lg border border-amber-300 bg-amber-50 text-amber-900 px-2.5 py-1 text-[11px] cursor-pointer"
                              >
                                重新解析
                              </button>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  </section>
                )}

                {/* 可选规则查看（仅当文档提取出规则且用户主动打开时展示） */}
                {rulesVersion && (
                  <section className="rounded-xl border border-teal-200 bg-white p-4 space-y-3">
                    <div className="flex items-center justify-between">
                      <h3 className="text-sm font-semibold text-slate-900">
                        已提取规则：{rulesVersion.title} ({rulesVersion.version_label})
                      </h3>
                      <button
                        type="button"
                        onClick={() => setRulesVersion(null)}
                        className="text-xs text-slate-500 hover:text-slate-800 cursor-pointer"
                      >
                        关闭
                      </button>
                    </div>
                    <div className="divide-y divide-slate-200/70">
                      {rules.map((r) => (
                        <div
                          key={r.rule_id}
                          className="py-2.5 flex flex-wrap items-start justify-between gap-2 text-xs"
                        >
                          <div className="space-y-0.5 flex-1">
                            <div className="font-medium text-slate-900">
                              {r.clause_code} · {r.subject}
                            </div>
                            <div className="text-slate-600">{r.source_excerpt}</div>
                          </div>
                          {canManage && (
                            <button
                              type="button"
                              onClick={() => void toggleRule(r)}
                              className={`rounded-lg px-2.5 py-1 text-[11px] border cursor-pointer ${
                                r.confirmed
                                  ? "bg-teal-50 border-teal-200 text-teal-800"
                                  : "bg-slate-100 border-slate-300 text-slate-600"
                              }`}
                            >
                              {r.confirmed ? "已启用" : "已停用"}
                            </button>
                          )}
                        </div>
                      ))}
                    </div>
                  </section>
                )}
              </>
            )}

            {/* Tab 2：不用模型的库内搜索 */}
            {effectiveSubTab === "search" && (
              <section className="space-y-4">
                <form
                  onSubmit={handleInSpaceSearch}
                  className="flex flex-wrap items-center gap-2.5"
                >
                  <div className="relative flex-1 min-w-[220px]">
                    <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                    <input
                      type="text"
                      aria-label="库内搜索关键词"
                      value={viewState.searchInput}
                      onChange={(e) =>
                        onViewStateChange({
                          ...viewState,
                          searchInput: e.target.value,
                        })
                      }
                      placeholder="输入关键词，直接搜索本库原文（无需接入大模型）…"
                      className="w-full rounded-xl border border-slate-300 bg-white pl-9 pr-3 py-2 text-sm focus:border-teal-600 focus:outline-none"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={!viewState.searchInput.trim() || searching}
                    className="rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-[13px] font-medium px-4 py-2 cursor-pointer"
                  >
                    {searching ? "搜索中…" : "搜索"}
                  </button>
                </form>

                {hasSearched && searchHits.length === 0 && !searching && (
                  <div className="rounded-xl border border-slate-200/80 py-10 px-6 text-center text-[13px] text-slate-500">
                    未找到相关资料，请换个关键词或选择其他知识库。
                  </div>
                )}

                {searchHits.length > 0 && (
                  <div className="border-t border-slate-200/80 divide-y divide-slate-200/70">
                    {searchHits.map((hit) => (
                      <div key={hit.chunk_id} className="py-4 space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-[14px] font-medium text-slate-900">
                              {hit.doc_title}
                            </span>
                            <span className="text-xs text-teal-800">
                              {hit.location_label}
                            </span>
                            <span className="text-[11px] uppercase text-slate-400">
                              {hit.file_format}
                            </span>
                          </div>
                          <button
                            type="button"
                            onClick={() => {
                              setPreviewVersionId(null);
                              setPreviewChunkId(hit.chunk_id);
                            }}
                            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 hover:border-teal-400 hover:text-teal-800 px-2.5 py-1 text-xs font-medium text-slate-700 cursor-pointer"
                          >
                            <Eye className="w-3.5 h-3.5" />
                            查看原文
                          </button>
                        </div>
                        <p className="text-[13px] text-slate-700 leading-relaxed whitespace-pre-wrap">
                          {hit.snippet}
                        </p>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            )}

            {/* Tab 3：成员与权限 */}
            {effectiveSubTab === "members" && canManage && (
              <section className="space-y-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-sm font-semibold text-slate-900">
                      成员与权限
                    </h2>
                    <p className="text-xs text-slate-500 mt-0.5">
                      只读成员可浏览、搜索和提问；管理员可添加、更新文档并调整权限。移除权限后立即生效。
                    </p>
                  </div>
                  {isAdmin && (
                    <button
                      type="button"
                      onClick={() => setShowNewUser((v) => !v)}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-200 hover:bg-slate-100 px-3 py-1.5 text-xs text-slate-700 cursor-pointer"
                    >
                      <UserPlus className="w-3.5 h-3.5" />
                      新建成员账号
                    </button>
                  )}
                </div>

                {showNewUser && isAdmin && (
                  <form
                    onSubmit={handleCreateUser}
                    className="rounded-xl border border-teal-200 bg-[#f7fbfa] p-4 space-y-3"
                  >
                    <div className="text-xs font-semibold text-slate-800">
                      新建成员账号
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                      <input
                        type="text"
                        value={newUserName}
                        onChange={(e) => setNewUserName(e.target.value)}
                        placeholder="登录账号（如 lina）"
                        className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                      />
                      <input
                        type="text"
                        value={newUserDisplay}
                        onChange={(e) => setNewUserDisplay(e.target.value)}
                        placeholder="姓名（如 李娜）"
                        className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                      />
                      <input
                        type="text"
                        value={newUserDept}
                        onChange={(e) => setNewUserDept(e.target.value)}
                        placeholder="部门"
                        className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                      />
                      <input
                        type="password"
                        value={newUserPassword}
                        onChange={(e) => setNewUserPassword(e.target.value)}
                        placeholder="初始密码（至少 8 位）"
                        className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                      />
                    </div>
                    <div className="flex justify-end gap-2">
                      <button
                        type="button"
                        onClick={() => setShowNewUser(false)}
                        className="text-xs text-slate-600 px-2 py-1 cursor-pointer"
                      >
                        取消
                      </button>
                      <button
                        type="submit"
                        className="rounded-lg bg-teal-700 hover:bg-teal-800 text-white text-xs font-medium px-3 py-1.5 cursor-pointer"
                      >
                        创建账号
                      </button>
                    </div>
                  </form>
                )}

                <div className="border-t border-slate-200/80 divide-y divide-slate-200/70">
                  {members.map((m) => (
                    <div
                      key={m.user_id}
                      className="py-3 flex flex-wrap items-center justify-between gap-2 text-[13px]"
                    >
                      <div>
                        <span className="font-medium text-slate-900">
                          {m.display_name}
                        </span>
                        <span className="text-xs text-slate-500 ml-2">
                          {m.department}
                        </span>
                      </div>
                      <div className="flex items-center gap-3">
                        <span className="text-xs text-slate-500">
                          {m.role === "manager" ? "知识库管理员" : "只读成员"}
                        </span>
                        {m.user_id !== user.user_id && (
                          <button
                            type="button"
                            onClick={() =>
                              void handleRevokeMember(m.user_id, m.display_name)
                            }
                            className="inline-flex items-center gap-1 rounded-lg border border-rose-200 hover:bg-rose-50 text-rose-700 px-2.5 py-1 text-xs cursor-pointer"
                          >
                            <UserMinus className="w-3.5 h-3.5" />
                            移除权限
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>

                {isAdmin && (
                  <form
                    onSubmit={handleGrantMember}
                    className="pt-4 border-t border-slate-200/80 flex flex-wrap items-center gap-2.5"
                  >
                    <select
                      aria-label="选择要授权的成员"
                      value={grantUserId}
                      onChange={(e) => setGrantUserId(e.target.value)}
                      className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
                    >
                      <option value="">选择要加入的成员…</option>
                      {allUsers.map((u) => (
                        <option key={u.user_id} value={u.user_id}>
                          {u.display_name}（{u.department}）
                        </option>
                      ))}
                    </select>
                    <select
                      aria-label="成员权限角色"
                      value={grantRole}
                      onChange={(e) =>
                        setGrantRole(e.target.value as "reader" | "manager")
                      }
                      className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
                    >
                      <option value="reader">只读成员</option>
                      <option value="manager">知识库管理员</option>
                    </select>
                    <button
                      type="submit"
                      disabled={!grantUserId}
                      className="inline-flex items-center gap-1 rounded-lg bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-medium px-3.5 py-1.5 cursor-pointer"
                    >
                      <UserPlus className="w-3.5 h-3.5" />
                      添加成员
                    </button>
                  </form>
                )}
              </section>
            )}
          </div>
        </div>
      </div>

      {/* 侧面原文核对面板 */}
      <ProvenanceDrawer
        chunkId={previewChunkId}
        versionId={previewVersionId}
        backLabel="返回文档列表"
        onClose={() => {
          setPreviewChunkId(null);
          setPreviewVersionId(null);
        }}
      />
    </div>
  );
}
