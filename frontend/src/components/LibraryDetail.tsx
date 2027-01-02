import { lazy, Suspense, useEffect, useState, type FormEvent } from "react";
import {
  ArrowLeft,
  ClipboardCheck,
  Eye,
  FileUp,
  History,
  Layers,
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
import {
  formatFullTime,
  formatRelativeTime,
  getLibraryVisual,
} from "../lib/workspaceVisuals";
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
import { DocumentChunksDrawer } from "./DocumentChunksDrawer";
import { ProvenanceDrawer } from "./ProvenanceDrawer";
import {
  RetrievalInspector,
  type RetrievalInspectState,
} from "./RetrievalInspector";

const WikiWorkspace = lazy(() =>
  import("./wiki/WikiWorkspace").then((m) => ({ default: m.WikiWorkspace })),
);
const FaqManager = lazy(() =>
  import("../features/faq/FaqManager").then((m) => ({ default: m.FaqManager })),
);
const KnowledgeGraphPanel = lazy(() =>
  import("../features/graph/KnowledgeGraphPanel").then((m) => ({
    default: m.KnowledgeGraphPanel,
  })),
);
const ResearchWorkbenchPanel = lazy(() =>
  import("../features/research/ResearchWorkbenchPanel").then((m) => ({
    default: m.ResearchWorkbenchPanel,
  })),
);

export interface LibraryViewState {
  wikiPageId?: string;
  subTab: "docs" | "wiki" | "faq" | "graph" | "research" | "search" | "inspect" | "members";
  filterQuery: string;
  statusFilter: string;
  tagFilter: string;
  sortBy: string;
  searchInput: string;
  inspectState?: RetrievalInspectState;
}

interface LibraryDetailProps {
  user: UserProfile;
  space: SpaceSummary;
  manageableSpaces?: SpaceSummary[];
  embeddingRemote?: boolean;
  modelConfigured?: boolean;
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
  manageableSpaces,
  embeddingRemote = false,
  modelConfigured = false,
  initialOpenImport = false,
  viewState,
  onViewStateChange,
  onBackHome,
  onAskThisLibrary,
  onSpacesChanged,
}: LibraryDetailProps) {
  const isAdmin = user.system_role === "admin";
  const canManage = isAdmin || space.user_role === "manager";
  const effectiveSubTab: "docs" | "wiki" | "faq" | "graph" | "research" | "search" | "inspect" | "members" =
    !canManage && (viewState.subTab === "members" || viewState.subTab === "inspect")
      ? "docs"
      : viewState.subTab;

  const [docs, setDocs] = useState<DocumentVersionSummary[]>([]);
  const [tags, setTags] = useState<TagCountItem[]>([]);
  const [formats, setFormats] = useState<SupportedFormatItem[]>([]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const [previewChunkId, setPreviewChunkId] = useState<string | null>(null);
  const [previewVersionId, setPreviewVersionId] = useState<string | null>(null);
  const [chunksVersion, setChunksVersion] = useState<DocumentVersionSummary | null>(null);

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
    setChunksVersion(null);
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
      if (chunksVersion?.doc_id === doc.doc_id) setChunksVersion(null);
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
  const description = space.description.trim();

  return (
    <div className="flex-1 flex min-h-0 overflow-hidden bg-[var(--wv-bg)]">
      <div className="flex-1 flex flex-col min-w-0 min-h-0">
        {/* 顶栏：单一清晰返回入口 + 24px 标题（去重面包屑标题）+ 主次分明按钮 + 14px 下划线标签 */}
        <header className="border-b border-[var(--wv-border)] px-5 sm:px-8 pt-5 pb-0 bg-[var(--wv-bg)]">
          <div className="max-w-5xl mx-auto">
            <button
              type="button"
              onClick={onBackHome}
              className="inline-flex items-center gap-1.5 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] text-[var(--wv-ink-muted)] hover:text-[var(--wv-accent)] transition-colors cursor-pointer mb-3"
            >
              <ArrowLeft className="w-4 h-4" />
              知识库
            </button>

            <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-4">
              <div className="flex items-start gap-3.5 min-w-0 flex-1">
                <span
                  aria-hidden="true"
                  className={`w-10 h-10 rounded-xl flex items-center justify-center shrink-0 mt-0.5 ${spaceVisual.iconBg} ${spaceVisual.iconColor}`}
                >
                  <SpaceIcon className="w-5 h-5" />
                </span>
                <div className="min-w-0 flex-1 space-y-1">
                  <h1
                    title={space.name}
                    className="wv-title break-words line-clamp-2"
                  >
                    {space.name}
                  </h1>
                  {description && (
                    <p
                      title={description}
                      className="text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] text-[var(--wv-ink-muted)]"
                    >
                      {description}
                    </p>
                  )}
                </div>
              </div>

              <div className="flex items-center gap-2.5 shrink-0 flex-wrap">
                {canManage && (
                  <button
                    type="button"
                    onClick={() => {
                      onViewStateChange({ ...viewState, subTab: "docs" });
                      setShowImport((v) => !v);
                    }}
                    className="wv-btn-primary"
                  >
                    <FileUp className="w-4 h-4" />
                    添加文档
                  </button>
                )}
                <button
                  type="button"
                  onClick={onAskThisLibrary}
                  className={canManage ? "wv-btn-secondary" : "wv-btn-primary"}
                >
                  <MessageSquarePlus className="w-4 h-4" />
                  新对话
                </button>
              </div>
            </div>

            <nav
              aria-label="知识库栏目"
              className="flex items-center gap-6 sm:gap-7 mt-5 overflow-x-auto"
            >
              <button
                type="button"
                onClick={() => onViewStateChange({ ...viewState, subTab: "docs" })}
                aria-current={effectiveSubTab === "docs" ? "page" : undefined}
                className={`pb-3 shrink-0 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] border-b-2 transition-colors cursor-pointer ${
                  effectiveSubTab === "docs"
                    ? "border-[var(--wv-accent)] text-[var(--wv-accent)] font-medium"
                    : "border-transparent text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
                }`}
              >
                文档
              </button>
              <button
                type="button"
                onClick={() => onViewStateChange({ ...viewState, subTab: "wiki" })}
                aria-current={effectiveSubTab === "wiki" ? "page" : undefined}
                className={`pb-3 shrink-0 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] border-b-2 transition-colors cursor-pointer ${
                  effectiveSubTab === "wiki"
                    ? "border-[var(--wv-accent)] text-[var(--wv-accent)] font-medium"
                    : "border-transparent text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
                }`}
              >
                Wiki
              </button>
              <button
                type="button"
                onClick={() => onViewStateChange({ ...viewState, subTab: "faq" })}
                aria-current={effectiveSubTab === "faq" ? "page" : undefined}
                className={`pb-3 shrink-0 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] border-b-2 transition-colors cursor-pointer ${
                  effectiveSubTab === "faq"
                    ? "border-[var(--wv-accent)] text-[var(--wv-accent)] font-medium"
                    : "border-transparent text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
                }`}
              >
                FAQ
              </button>
              <button
                type="button"
                onClick={() => onViewStateChange({ ...viewState, subTab: "graph" })}
                aria-current={effectiveSubTab === "graph" ? "page" : undefined}
                className={`pb-3 shrink-0 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] border-b-2 transition-colors cursor-pointer ${
                  effectiveSubTab === "graph"
                    ? "border-[var(--wv-accent)] text-[var(--wv-accent)] font-medium"
                    : "border-transparent text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
                }`}
              >
                图谱
              </button>
              <button
                type="button"
                onClick={() => onViewStateChange({ ...viewState, subTab: "research" })}
                aria-current={effectiveSubTab === "research" ? "page" : undefined}
                className={`pb-3 shrink-0 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] border-b-2 transition-colors cursor-pointer ${
                  effectiveSubTab === "research"
                    ? "border-[var(--wv-accent)] text-[var(--wv-accent)] font-medium"
                    : "border-transparent text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
                }`}
              >
                投研复核
              </button>
              <button
                type="button"
                onClick={() => onViewStateChange({ ...viewState, subTab: "search" })}
                aria-current={effectiveSubTab === "search" ? "page" : undefined}
                className={`pb-3 shrink-0 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] border-b-2 transition-colors cursor-pointer ${
                  effectiveSubTab === "search"
                    ? "border-[var(--wv-accent)] text-[var(--wv-accent)] font-medium"
                    : "border-transparent text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
                }`}
              >
                库内搜索
              </button>
              {canManage && (
                <button
                  type="button"
                  onClick={() =>
                    onViewStateChange({ ...viewState, subTab: "inspect" })
                  }
                  aria-current={effectiveSubTab === "inspect" ? "page" : undefined}
                  className={`pb-3 shrink-0 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] border-b-2 transition-colors cursor-pointer ${
                    effectiveSubTab === "inspect"
                      ? "border-[var(--wv-accent)] text-[var(--wv-accent)] font-medium"
                      : "border-transparent text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
                  }`}
                >
                  检索检查
                </button>
              )}
              {canManage && (
                <button
                  type="button"
                  onClick={() =>
                    onViewStateChange({ ...viewState, subTab: "members" })
                  }
                  aria-current={effectiveSubTab === "members" ? "page" : undefined}
                  className={`pb-3 shrink-0 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] border-b-2 transition-colors cursor-pointer ${
                    effectiveSubTab === "members"
                      ? "border-[var(--wv-accent)] text-[var(--wv-accent)] font-medium"
                      : "border-transparent text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
                  }`}
                >
                  成员与权限
                </button>
              )}
            </nav>
          </div>
        </header>

        {/* 主内容区 */}
        <div className="flex-1 overflow-y-auto px-5 sm:px-8 py-6">
          <div className="max-w-5xl mx-auto space-y-6">
            {notice && (
              <div
                role="status"
                className={`rounded-xl border px-4 py-3 text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] flex items-center justify-between gap-3 ${
                  notice.kind === "ok"
                    ? "bg-[var(--wv-accent-soft)] border-[var(--wv-accent-border)] text-[var(--wv-ink)]"
                    : "bg-[var(--wv-danger-soft)] border-[var(--wv-danger-border)] text-[var(--wv-danger)]"
                }`}
              >
                <span>{notice.text}</span>
                <button
                  type="button"
                  onClick={() => setNotice(null)}
                  className="text-[length:var(--wv-meta)] font-medium underline shrink-0 cursor-pointer"
                >
                  知道了
                </button>
              </div>
            )}

            {/* Tab 1：文档 */}
            {effectiveSubTab === "docs" && (
              <>
                {showImport && canManage && (
                  <section className="rounded-2xl border border-[var(--wv-accent-border)] bg-[var(--wv-surface-subtle)] p-5 space-y-4">
                    <div className="flex items-center justify-between gap-2">
                      <h2 className="wv-heading">添加文档</h2>
                      <button
                        type="button"
                        onClick={() => setShowImport(false)}
                        className="wv-btn-ghost px-2.5 py-1 text-[length:var(--wv-meta)]"
                      >
                        收起
                      </button>
                    </div>
                    <p className="wv-meta">
                      普通快速导入支持 {supportedFormatsText || ".md、.txt、.pdf、.docx"}，可一次选择多个文件；如需批量导入 Excel (.xlsx)、PowerPoint (.pptx)、CSV、HTML 或图片（OCR/VLM），请使用侧栏「企业治理 → 异步多格式导入」。图片扫描件 PDF 未配 OCR 时不会生成空索引。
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
                          className="text-[length:var(--wv-ui)] text-[var(--wv-ink-secondary)] file:mr-3 file:rounded-lg file:border-0 file:bg-[var(--wv-accent-soft)] file:px-3.5 file:py-2 file:text-[length:var(--wv-ui)] file:font-medium file:text-[var(--wv-accent)] hover:file:bg-[var(--wv-accent-soft-hover)] file:cursor-pointer"
                        />
                        <input
                          type="text"
                          value={importTags}
                          onChange={(e) => setImportTags(e.target.value)}
                          placeholder="标签（可选，逗号分隔）"
                          className="wv-input flex-1 min-w-[200px] px-3.5 py-1.5"
                        />
                        <button
                          type="submit"
                          disabled={importFiles.length === 0 || importing}
                          className="wv-btn-primary"
                        >
                          <Upload className="w-4 h-4" />
                          {importing
                            ? "导入中…"
                            : `开始导入${importFiles.length > 0 ? ` (${importFiles.length})` : ""}`}
                        </button>
                      </div>
                    </form>

                    {batchResult && (
                      <div className="pt-3 border-t border-[var(--wv-border)] divide-y divide-[var(--wv-border)]">
                        {batchResult.items.map((item, idx) => (
                          <div
                            key={`${item.filename}-${idx}`}
                            className="py-2.5 flex flex-wrap items-center justify-between gap-2 text-[length:var(--wv-ui)]"
                          >
                            <div className="min-w-0 flex-1">
                              <span className="font-medium text-[var(--wv-ink)]">
                                {item.filename}
                              </span>
                              {item.error_message && (
                                <div className="wv-meta text-[var(--wv-danger)] mt-0.5">
                                  {item.error_message}
                                </div>
                              )}
                            </div>
                            <div className="flex items-center gap-3 shrink-0">
                              <span
                                className={`text-[length:var(--wv-meta)] font-medium ${
                                  item.outcome === "ready"
                                    ? "text-[var(--wv-accent)]"
                                    : item.outcome === "duplicate"
                                      ? "text-[var(--wv-warn)]"
                                      : "text-[var(--wv-danger)]"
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
                                  className="wv-btn-secondary min-h-[34px] px-3 py-1 text-[length:var(--wv-meta)]"
                                >
                                  <RefreshCw className="w-3.5 h-3.5" />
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

                {/* 筛选、状态、排序与标签 */}
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center gap-2.5">
                    <div className="relative flex-1 min-w-[220px]">
                      <Search className="w-4 h-4 text-[var(--wv-ink-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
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
                        className="wv-input w-full pl-9 pr-3.5 py-1.5"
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
                        className="wv-input px-3 py-1.5"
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
                      className="wv-input px-3 py-1.5"
                    >
                      <option value="updated_desc">最近更新</option>
                      <option value="updated_asc">最早更新</option>
                      <option value="name_asc">名称 A-Z</option>
                      <option value="name_desc">名称 Z-A</option>
                      <option value="size_desc">文件大小</option>
                    </select>
                  </div>

                  {tags.length > 0 && (
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="wv-meta inline-flex items-center gap-1 mr-1">
                        <Tag className="w-3.5 h-3.5" />
                        标签
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          onViewStateChange({ ...viewState, tagFilter: "" })
                        }
                        className={`px-2.5 py-1 rounded-lg text-[length:var(--wv-meta)] transition-colors cursor-pointer ${
                          !viewState.tagFilter
                            ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] font-medium"
                            : "text-[var(--wv-ink-muted)] hover:bg-[var(--wv-surface-hover)] hover:text-[var(--wv-ink)]"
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
                          className={`px-2.5 py-1 rounded-lg text-[length:var(--wv-meta)] transition-colors cursor-pointer ${
                            viewState.tagFilter === t.tag
                              ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] font-medium"
                              : "text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)]"
                          }`}
                        >
                          {t.tag} ({t.count})
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                {/* 文档列表：紧凑清晰、52-56px 行节奏、主要操作常显且无框线堆叠 */}
                {loadingDocs ? (
                  <div
                    aria-busy="true"
                    className="border-t border-[var(--wv-border)] divide-y divide-[var(--wv-border)]"
                  >
                    {[0, 1, 2].map((idx) => (
                      <div key={idx} className="py-4 space-y-2">
                        <div className="h-4 w-64 max-w-[70%] rounded bg-[var(--wv-surface-hover)] animate-pulse" />
                        <div className="h-3.5 w-44 rounded bg-[var(--wv-surface-hover)] animate-pulse" />
                      </div>
                    ))}
                  </div>
                ) : docs.length === 0 ? (
                  <div className="rounded-2xl border border-dashed border-[var(--wv-border-strong)] bg-[var(--wv-surface-subtle)] py-12 px-6 text-center space-y-3">
                    <div className="wv-heading">
                      {viewState.filterQuery ||
                      viewState.tagFilter ||
                      viewState.statusFilter !== "all"
                        ? "当前筛选条件下没有匹配的文档"
                        : "这个知识库里还没有文档"}
                    </div>
                    <p className="text-[length:var(--wv-ui)] text-[var(--wv-ink-muted)]">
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
                          className="wv-btn-primary"
                        >
                          <FileUp className="w-4 h-4" />
                          添加文档
                        </button>
                      )}
                  </div>
                ) : (
                  <div className="border-t border-[var(--wv-border)] divide-y divide-[var(--wv-border)]">
                    {docs.map((doc) => {
                      const relTime = formatRelativeTime(doc.updated_at);
                      const fullTime = formatFullTime(doc.updated_at);
                      return (
                        <div
                          key={doc.version_id}
                          className="min-h-[var(--wv-row-min-height)] py-3.5 px-2 -mx-2 rounded-lg flex flex-col md:flex-row md:items-start md:justify-between gap-2.5 md:gap-4 hover:bg-[var(--wv-surface-subtle)] transition-colors"
                        >
                          <div className="min-w-0 flex-1 space-y-1">
                            <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
                              <button
                                type="button"
                                disabled={doc.index_status !== "ready"}
                                onClick={() => {
                                  setPreviewChunkId(null);
                                  setPreviewVersionId(doc.version_id);
                                }}
                                title={doc.title}
                                className="text-[15px] leading-[22px] font-medium text-[var(--wv-ink)] hover:text-[var(--wv-accent)] disabled:hover:text-[var(--wv-ink)] text-left break-words cursor-pointer disabled:cursor-default"
                              >
                                {doc.title}
                              </button>
                              <span className="wv-meta uppercase">
                                {doc.file_format} · {doc.version_label}
                              </span>
                              {doc.source_origin === "saved_answer" && (
                                <span className="text-[length:var(--wv-meta)] text-[var(--wv-accent)] font-medium">
                                  来自回答
                                </span>
                              )}
                              {doc.index_status === "ready" ? (
                                <span className="text-[length:var(--wv-meta)] text-[var(--wv-accent)]">
                                  可用
                                </span>
                              ) : doc.index_status === "failed" ? (
                                <span className="text-[length:var(--wv-meta)] text-[var(--wv-danger)] font-medium">
                                  解析失败
                                </span>
                              ) : (
                                <span className="text-[length:var(--wv-meta)] text-[var(--wv-warn)]">
                                  处理中
                                </span>
                              )}
                            </div>

                            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 wv-meta">
                              <span className="truncate max-w-[260px]">
                                {doc.filename}
                              </span>
                              <span aria-hidden="true">·</span>
                              <span className="tabular-nums">
                                {formatBytes(doc.file_size)}
                              </span>
                              <span aria-hidden="true">·</span>
                              <span className="tabular-nums">
                                {doc.chunk_count} 段
                              </span>
                              {doc.effective_from && (
                                <>
                                  <span aria-hidden="true">·</span>
                                  <span>
                                    生效 {doc.effective_from} ~{" "}
                                    {doc.effective_to || "长期"}
                                  </span>
                                </>
                              )}
                              {relTime && (
                                <>
                                  <span aria-hidden="true">·</span>
                                  <span
                                    title={fullTime}
                                    className="tabular-nums"
                                  >
                                    更新于 {relTime}
                                  </span>
                                </>
                              )}
                            </div>

                            {doc.error_message && (
                              <div className="text-[length:var(--wv-meta)] text-[var(--wv-danger)] space-y-0.5 pt-1">
                                <div>{doc.error_message}</div>
                                {doc.active_ready_version_label && (
                                  <div className="text-[var(--wv-accent)]">
                                    原版本 {doc.active_ready_version_label} 仍可查阅，请替换文件后点击「重新解析」。
                                  </div>
                                )}
                              </div>
                            )}

                            {(doc.tags.length > 0 || canManage) && (
                              <div className="flex flex-wrap items-center gap-2 pt-0.5">
                                {doc.tags.map((t) => (
                                  <span
                                    key={t}
                                    className="text-[length:var(--wv-meta)] text-[var(--wv-ink-muted)]"
                                  >
                                    #{t}
                                  </span>
                                ))}
                                {canManage && (
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setEditingTagsDoc(doc);
                                      setTagsDraft(doc.tags.join(", "));
                                    }}
                                    className="text-[length:var(--wv-meta)] text-[var(--wv-accent)] hover:underline cursor-pointer"
                                  >
                                    {doc.tags.length > 0 ? "编辑标签" : "+ 标签"}
                                  </button>
                                )}
                              </div>
                            )}
                          </div>

                          {/* 常显简洁操作栏：主动作墨蓝，次要动作无重边框 */}
                          <div className="flex flex-wrap items-center gap-1 shrink-0">
                            {doc.index_status === "ready" && (
                              <button
                                type="button"
                                onClick={() => {
                                  setChunksVersion(null);
                                  setPreviewChunkId(null);
                                  setPreviewVersionId(doc.version_id);
                                }}
                                className="wv-btn-ghost px-2.5 py-1.5 text-[var(--wv-accent)] hover:bg-[var(--wv-accent-soft)] font-medium"
                              >
                                <Eye className="w-4 h-4" />
                                查看原文
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => {
                                setPreviewChunkId(null);
                                setPreviewVersionId(null);
                                setChunksVersion(doc);
                              }}
                              className="wv-btn-ghost px-2.5 py-1.5"
                            >
                              <Layers className="w-4 h-4" />
                              分块
                            </button>
                            {canManage && (
                              <button
                                type="button"
                                onClick={() => {
                                  setUpdatingDoc(doc);
                                  setUpdateTitle(doc.title);
                                  setUpdateFile(null);
                                }}
                                className="wv-btn-ghost px-2.5 py-1.5"
                              >
                                <Upload className="w-4 h-4" />
                                更新
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => void openHistory(doc)}
                              className="wv-btn-ghost px-2.5 py-1.5"
                            >
                              <History className="w-4 h-4" />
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
                                className="wv-btn-secondary min-h-[34px] px-3 py-1 text-[var(--wv-warn)] border-[var(--wv-warn-border)] bg-[var(--wv-warn-soft)]"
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
                                title="删除文档"
                                className="wv-btn-ghost px-2 py-1.5 text-[var(--wv-ink-muted)] hover:text-[var(--wv-danger)] hover:bg-[var(--wv-danger-soft)]"
                              >
                                <Trash2 className="w-4 h-4" />
                              </button>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}

                {/* 原地更新文档 */}
                {updatingDoc && (
                  <section className="rounded-2xl border border-[var(--wv-accent-border)] bg-[var(--wv-surface-subtle)] p-5 space-y-3.5">
                    <div className="flex items-center justify-between gap-2">
                      <h3 className="wv-heading">
                        更新文档：{updatingDoc.title}
                      </h3>
                      <button
                        type="button"
                        onClick={() => setUpdatingDoc(null)}
                        className="wv-btn-ghost px-2.5 py-1 text-[length:var(--wv-meta)]"
                      >
                        取消
                      </button>
                    </div>
                    <p className="wv-meta">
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
                        className="wv-input px-3.5 py-1.5 min-w-[220px]"
                      />
                      <input
                        aria-label="选择更新文件"
                        type="file"
                        accept=".md,.txt,.pdf,.docx"
                        onChange={(e) => setUpdateFile(e.target.files?.[0] ?? null)}
                        className="text-[length:var(--wv-ui)]"
                      />
                      <button
                        type="submit"
                        disabled={!updateFile || updating}
                        className="wv-btn-primary"
                      >
                        {updating ? "更新中…" : "确认更新"}
                      </button>
                    </form>
                  </section>
                )}

                {/* 标签编辑 */}
                {editingTagsDoc && (
                  <section className="rounded-2xl border border-[var(--wv-border-strong)] bg-[var(--wv-surface-subtle)] p-5 space-y-3">
                    <div className="flex items-center justify-between gap-2">
                      <h3 className="wv-heading">
                        编辑标签：{editingTagsDoc.title}
                      </h3>
                      <button
                        type="button"
                        onClick={() => setEditingTagsDoc(null)}
                        className="wv-btn-ghost px-2.5 py-1 text-[length:var(--wv-meta)]"
                      >
                        取消
                      </button>
                    </div>
                    <form
                      onSubmit={handleSaveTags}
                      className="flex flex-wrap items-center gap-2.5"
                    >
                      <input
                        type="text"
                        value={tagsDraft}
                        onChange={(e) => setTagsDraft(e.target.value)}
                        placeholder="多个标签用逗号分隔，例如：部署, 故障排查"
                        className="wv-input flex-1 min-w-[220px] px-3.5 py-1.5"
                      />
                      <button type="submit" className="wv-btn-primary">
                        保存标签
                      </button>
                    </form>
                  </section>
                )}

                {/* 单项重新解析 */}
                {retryingVersion && (
                  <section className="rounded-2xl border border-[var(--wv-warn-border)] bg-[var(--wv-warn-soft)] p-5 space-y-3.5">
                    <div className="flex items-center justify-between gap-2">
                      <h3 className="wv-heading">
                        重新解析：{retryingVersion.filename} ({retryingVersion.version_label})
                      </h3>
                      <button
                        type="button"
                        onClick={() => setRetryingVersion(null)}
                        className="wv-btn-ghost px-2.5 py-1 text-[length:var(--wv-meta)]"
                      >
                        取消
                      </button>
                    </div>
                    {retryingVersion.error_message && (
                      <p className="text-[length:var(--wv-ui)] text-[var(--wv-danger)]">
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
                        className="text-[length:var(--wv-ui)]"
                      />
                      {retryingVersion.has_explicit_policy_code && (
                        <input
                          type="text"
                          value={retryEffFrom}
                          onChange={(e) => setRetryEffFrom(e.target.value)}
                          placeholder="修正生效日 YYYY-MM-DD（可选）"
                          className="wv-input px-3 py-1.5"
                        />
                      )}
                      <button type="submit" className="wv-btn-primary">
                        重新解析
                      </button>
                    </form>
                  </section>
                )}

                {/* 版本记录 */}
                {historyDoc && (
                  <section className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-5 space-y-3">
                    <div className="flex items-center justify-between gap-2">
                      <h3 className="wv-heading">
                        版本记录：{historyDoc.title}
                      </h3>
                      <button
                        type="button"
                        onClick={() => setHistoryDoc(null)}
                        className="wv-btn-ghost px-2.5 py-1 text-[length:var(--wv-meta)]"
                      >
                        关闭
                      </button>
                    </div>
                    <div className="divide-y divide-[var(--wv-border)]">
                      {historyVersions.map((ver) => (
                        <div
                          key={ver.version_id}
                          className="py-3 flex flex-wrap items-center justify-between gap-3"
                        >
                          <div className="space-y-0.5">
                            <div className="flex flex-wrap items-center gap-2 text-[length:var(--wv-ui)]">
                              <span className="font-medium text-[var(--wv-ink)]">
                                {ver.version_label}
                              </span>
                              <span className="text-[var(--wv-ink-secondary)]">
                                {ver.filename}
                              </span>
                              {ver.index_status === "ready" && ver.is_active && (
                                <span className="text-[length:var(--wv-meta)] text-[var(--wv-accent)] font-medium">
                                  当前版本
                                </span>
                              )}
                              {ver.index_status === "ready" && !ver.is_active && (
                                <span className="wv-meta">历史版本</span>
                              )}
                              {ver.index_status === "failed" && (
                                <span className="text-[length:var(--wv-meta)] text-[var(--wv-danger)] font-medium">
                                  解析失败
                                </span>
                              )}
                            </div>
                            {ver.error_message && (
                              <div className="wv-meta text-[var(--wv-danger)]">
                                {ver.error_message}
                              </div>
                            )}
                            <div className="wv-meta tabular-nums">
                              {ver.chunk_count} 段 ·{" "}
                              {new Date(ver.updated_at).toLocaleString("zh-CN")}
                            </div>
                          </div>
                          <div className="flex items-center gap-1.5">
                            {ver.index_status === "ready" && (
                              <button
                                type="button"
                                onClick={() => {
                                  setChunksVersion(null);
                                  setPreviewChunkId(null);
                                  setPreviewVersionId(ver.version_id);
                                }}
                                className="wv-btn-ghost px-2.5 py-1.5 text-[var(--wv-accent)] hover:bg-[var(--wv-accent-soft)]"
                              >
                                查看原文
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => {
                                setPreviewChunkId(null);
                                setPreviewVersionId(null);
                                setChunksVersion(ver);
                              }}
                              className="wv-btn-ghost px-2.5 py-1.5"
                            >
                              <Layers className="w-4 h-4" />
                              分块
                            </button>
                            {ver.index_status === "ready" && ver.rule_count > 0 && (
                              <button
                                type="button"
                                onClick={() => void openRulesModal(ver)}
                                className="wv-btn-ghost px-2.5 py-1.5"
                              >
                                <ClipboardCheck className="w-4 h-4" />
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
                                className="wv-btn-secondary min-h-[34px] px-3 py-1 text-[length:var(--wv-meta)]"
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

                {/* 可选规则查看 */}
                {rulesVersion && (
                  <section className="rounded-2xl border border-[var(--wv-accent-border)] bg-[var(--wv-surface-subtle)] p-5 space-y-3">
                    <div className="flex items-center justify-between gap-2">
                      <h3 className="wv-heading">
                        已提取规则：{rulesVersion.title} ({rulesVersion.version_label})
                      </h3>
                      <button
                        type="button"
                        onClick={() => setRulesVersion(null)}
                        className="wv-btn-ghost px-2.5 py-1 text-[length:var(--wv-meta)]"
                      >
                        关闭
                      </button>
                    </div>
                    <div className="divide-y divide-[var(--wv-border)]">
                      {rules.map((r) => (
                        <div
                          key={r.rule_id}
                          className="py-3 flex flex-wrap items-start justify-between gap-3"
                        >
                          <div className="space-y-0.5 flex-1">
                            <div className="text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]">
                              {r.clause_code} · {r.subject}
                            </div>
                            <div className="wv-meta">{r.source_excerpt}</div>
                          </div>
                          {canManage && (
                            <button
                              type="button"
                              onClick={() => void toggleRule(r)}
                              className={`rounded-lg px-3 py-1.5 text-[length:var(--wv-meta)] font-medium cursor-pointer ${
                                r.confirmed
                                  ? "bg-[var(--wv-accent-soft)] text-[var(--wv-accent)]"
                                  : "bg-white border border-[var(--wv-border-strong)] text-[var(--wv-ink-muted)]"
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

            {/* Tab 1.5：团队 Wiki */}
            {effectiveSubTab === "wiki" && (
              <Suspense
                fallback={
                  <div aria-busy="true" className="py-10 text-center wv-meta">
                    正在加载团队 Wiki…
                  </div>
                }
              >
                <WikiWorkspace
                  initialPageId={viewState.wikiPageId}
                  space={space}
                  canManage={canManage}
                  readyDocs={docs.filter((d) => d.index_status === "ready")}
                  modelConfigured={modelConfigured}
                  onOpenChunk={(chunkId) => {
                    setChunksVersion(null);
                    setPreviewVersionId(null);
                    setPreviewChunkId(chunkId);
                  }}
                />
              </Suspense>
            )}

            {/* Tab 1.6：FAQ 标准问答库 */}
            {effectiveSubTab === "faq" && (
              <Suspense
                fallback={
                  <div aria-busy="true" className="py-10 text-center wv-meta">
                    正在加载 FAQ 标准问答…
                  </div>
                }
              >
                <FaqManager kbId={space.kb_id} canManage={canManage} />
              </Suspense>
            )}

            {/* Tab 1.7：实体关系图谱与知识巡检（v0.9 B2/B3） */}
            {effectiveSubTab === "graph" && (
              <Suspense
                fallback={
                  <div aria-busy="true" className="py-10 text-center wv-meta">
                    正在加载实体关系图谱…
                  </div>
                }
              >
                <KnowledgeGraphPanel
                  kbId={space.kb_id}
                  canManage={canManage}
                  onOpenChunk={(chunkId) => {
                    setChunksVersion(null);
                    setPreviewVersionId(null);
                    setPreviewChunkId(chunkId);
                  }}
                />
              </Suspense>
            )}

            {/* Tab 1.8：投研变更追踪与精准复核（E3/E4/E6） */}
            {effectiveSubTab === "research" && (
              <Suspense
                fallback={
                  <div aria-busy="true" className="py-10 text-center wv-meta">
                    正在加载投研复核面板…
                  </div>
                }
              >
                <ResearchWorkbenchPanel kbId={space.kb_id} canManage={canManage} />
              </Suspense>
            )}

            {/* Tab 2：不用模型的库内搜索 */}
            {effectiveSubTab === "search" && (
              <section className="space-y-5">
                <form
                  onSubmit={handleInSpaceSearch}
                  className="flex flex-wrap items-center gap-2.5"
                >
                  <div className="relative flex-1 min-w-[220px]">
                    <Search className="w-4 h-4 text-[var(--wv-ink-muted)] absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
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
                      placeholder="输入关键词，直接搜索本库原文…"
                      className="wv-input w-full pl-10 pr-3.5 py-2"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={!viewState.searchInput.trim() || searching}
                    className="wv-btn-primary"
                  >
                    {searching ? "搜索中…" : "搜索"}
                  </button>
                </form>

                {hasSearched && searchHits.length === 0 && !searching && (
                  <div className="rounded-2xl border border-[var(--wv-border)] py-10 px-6 text-center text-[length:var(--wv-ui)] text-[var(--wv-ink-muted)]">
                    未找到相关资料，请换个关键词或选择其他知识库。
                  </div>
                )}

                {searchHits.length > 0 && (
                  <div className="border-t border-[var(--wv-border)] divide-y divide-[var(--wv-border)]">
                    {searchHits.map((hit) => (
                      <div key={hit.chunk_id} className="py-4 space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-baseline gap-2.5">
                            <span className="text-[15px] leading-[22px] font-medium text-[var(--wv-ink)]">
                              {hit.doc_title}
                            </span>
                            <span className="wv-meta text-[var(--wv-accent)]">
                              {hit.location_label}
                            </span>
                            <span className="wv-meta uppercase">
                              {hit.file_format}
                            </span>
                          </div>
                          <button
                            type="button"
                            onClick={() => {
                              setPreviewVersionId(null);
                              setPreviewChunkId(hit.chunk_id);
                            }}
                            className="wv-btn-ghost px-2.5 py-1.5 text-[var(--wv-accent)] hover:bg-[var(--wv-accent-soft)] font-medium"
                          >
                            <Eye className="w-4 h-4" />
                            查看原文
                          </button>
                        </div>
                        <p className="text-[length:var(--wv-ui)] leading-[24px] text-[var(--wv-ink-secondary)] whitespace-pre-wrap">
                          {hit.snippet}
                        </p>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            )}

            {/* Tab 2.5：管理员检索检查 */}
            {effectiveSubTab === "inspect" && canManage && (
              <RetrievalInspector
                space={space}
                manageableSpaces={
                  manageableSpaces && manageableSpaces.length > 0
                    ? manageableSpaces
                    : [space]
                }
                readyDocs={docs.filter((d) => d.index_status === "ready")}
                embeddingRemote={embeddingRemote}
                state={
                  viewState.inspectState ?? {
                    query: "",
                    kbIds: [space.kb_id],
                    documentIds: [],
                    applyDate: "",
                  }
                }
                onStateChange={(nextInspect) =>
                  onViewStateChange({ ...viewState, inspectState: nextInspect })
                }
                onOpenChunk={(chunkId) => {
                  setChunksVersion(null);
                  setPreviewVersionId(null);
                  setPreviewChunkId(chunkId);
                }}
                onGoToDocs={() =>
                  onViewStateChange({ ...viewState, subTab: "docs" })
                }
              />
            )}

            {/* Tab 3：成员与权限 */}
            {effectiveSubTab === "members" && canManage && (
              <section className="space-y-6">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1">
                    <h2 className="wv-heading">成员与权限</h2>
                    <p className="wv-meta">
                      只读成员可浏览、搜索和提问；管理员可维护文档与权限，移除后立即生效。
                    </p>
                  </div>
                  {isAdmin && (
                    <button
                      type="button"
                      onClick={() => setShowNewUser((v) => !v)}
                      className="wv-btn-secondary"
                    >
                      <UserPlus className="w-4 h-4" />
                      新建成员账号
                    </button>
                  )}
                </div>

                {showNewUser && isAdmin && (
                  <form
                    onSubmit={handleCreateUser}
                    className="rounded-2xl border border-[var(--wv-accent-border)] bg-[var(--wv-surface-subtle)] p-5 space-y-4"
                  >
                    <div className="wv-heading">新建成员账号</div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                      <input
                        type="text"
                        value={newUserName}
                        onChange={(e) => setNewUserName(e.target.value)}
                        placeholder="登录账号（如 lina）"
                        className="wv-input px-3 py-1.5"
                      />
                      <input
                        type="text"
                        value={newUserDisplay}
                        onChange={(e) => setNewUserDisplay(e.target.value)}
                        placeholder="姓名（如 李娜）"
                        className="wv-input px-3 py-1.5"
                      />
                      <input
                        type="text"
                        value={newUserDept}
                        onChange={(e) => setNewUserDept(e.target.value)}
                        placeholder="部门"
                        className="wv-input px-3 py-1.5"
                      />
                      <input
                        type="password"
                        value={newUserPassword}
                        onChange={(e) => setNewUserPassword(e.target.value)}
                        placeholder="初始密码（至少 8 位）"
                        className="wv-input px-3 py-1.5"
                      />
                    </div>
                    <div className="flex justify-end gap-2">
                      <button
                        type="button"
                        onClick={() => setShowNewUser(false)}
                        className="wv-btn-ghost px-3 py-1.5"
                      >
                        取消
                      </button>
                      <button type="submit" className="wv-btn-primary">
                        创建账号
                      </button>
                    </div>
                  </form>
                )}

                <div className="border-t border-[var(--wv-border)] divide-y divide-[var(--wv-border)]">
                  {members.map((m) => (
                    <div
                      key={m.user_id}
                      className="min-h-[var(--wv-row-min-height)] py-3 flex flex-wrap items-center justify-between gap-3"
                    >
                      <div className="flex flex-wrap items-baseline gap-2.5">
                        <span className="text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]">
                          {m.display_name}
                        </span>
                        <span className="wv-meta">{m.department}</span>
                      </div>
                      <div className="flex items-center gap-3">
                        <span className="wv-meta">
                          {m.role === "manager" ? "知识库管理员" : "只读成员"}
                        </span>
                        {m.user_id !== user.user_id && (
                          <button
                            type="button"
                            onClick={() =>
                              void handleRevokeMember(m.user_id, m.display_name)
                            }
                            className="wv-btn-ghost px-2.5 py-1.5 text-[var(--wv-danger)] hover:bg-[var(--wv-danger-soft)]"
                          >
                            <UserMinus className="w-4 h-4" />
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
                    className="pt-4 border-t border-[var(--wv-border)] flex flex-wrap items-center gap-3"
                  >
                    <select
                      aria-label="选择要授权的成员"
                      value={grantUserId}
                      onChange={(e) => setGrantUserId(e.target.value)}
                      className="wv-input px-3 py-1.5"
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
                      className="wv-input px-3 py-1.5"
                    >
                      <option value="reader">只读成员</option>
                      <option value="manager">知识库管理员</option>
                    </select>
                    <button
                      type="submit"
                      disabled={!grantUserId}
                      className="wv-btn-primary"
                    >
                      <UserPlus className="w-4 h-4" />
                      添加成员
                    </button>
                  </form>
                )}
              </section>
            )}
          </div>
        </div>
      </div>

      {/* 侧面分块只读预览面板 */}
      <DocumentChunksDrawer
        version={chunksVersion}
        canManage={canManage}
        onClose={() => setChunksVersion(null)}
        onOpenChunk={(chunkId) => {
          setChunksVersion(null);
          setPreviewVersionId(null);
          setPreviewChunkId(chunkId);
        }}
        onRetryVersion={
          canManage
            ? (ver) => {
                setChunksVersion(null);
                onViewStateChange({ ...viewState, subTab: "docs" });
                setRetryingVersion(ver);
                setRetryFile(null);
                setRetryEffFrom(ver.effective_from ?? "");
              }
            : undefined
        }
      />

      {/* 侧面原文核对面板 */}
      <ProvenanceDrawer
        chunkId={previewChunkId}
        versionId={previewVersionId}
        backLabel={effectiveSubTab === "wiki" ? "返回 Wiki" : "返回文档列表"}
        onClose={() => {
          setPreviewChunkId(null);
          setPreviewVersionId(null);
        }}
      />
    </div>
  );
}
