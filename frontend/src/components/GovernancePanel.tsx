import { useEffect, useState, type FormEvent } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ClipboardCheck,
  FileUp,
  FolderPlus,
  History,
  RefreshCw,
  ShieldAlert,
  Trash2,
  UserMinus,
  UserPlus,
  Users,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import type {
  AuditRecord,
  DocumentVersionSummary,
  IngestionJobSummary,
  PolicyRuleView,
  SpaceMember,
  SpaceSummary,
  SupportedFormatItem,
  UserProfile,
} from "../types";

interface GovernancePanelProps {
  user: UserProfile;
  spaces: SpaceSummary[];
  onSpacesChanged: () => Promise<void>;
}

export function GovernancePanel({
  user,
  spaces,
  onSpacesChanged,
}: GovernancePanelProps) {
  const isAdmin = user.system_role === "admin";
  const [activeKbId, setActiveKbId] = useState<string>(spaces[0]?.kb_id ?? "");
  const [versions, setVersions] = useState<DocumentVersionSummary[]>([]);
  const [members, setMembers] = useState<SpaceMember[]>([]);
  const [allUsers, setAllUsers] = useState<UserProfile[]>([]);
  const [formats, setFormats] = useState<SupportedFormatItem[]>([]);
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  // 新建知识库表单
  const [newKbName, setNewKbName] = useState("");
  const [newKbDesc, setNewKbDesc] = useState("");
  const [newKbVis, setNewKbVis] = useState<"public_org" | "restricted">("restricted");

  // 成员授权表单
  const [grantUserId, setGrantUserId] = useState("");
  const [grantRole, setGrantRole] = useState<"reader" | "manager">("reader");

  // 上传文档表单
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [upPolicyCode, setUpPolicyCode] = useState("");
  const [upVersionLabel, setUpVersionLabel] = useState("");
  const [upEffFrom, setUpEffFrom] = useState("");
  const [upEffTo, setUpEffTo] = useState("");
  const [uploading, setUploading] = useState(false);

  // 重试失败版本面板
  const [retryingVersion, setRetryingVersion] = useState<DocumentVersionSummary | null>(null);
  const [retryJobs, setRetryJobs] = useState<IngestionJobSummary[]>([]);
  const [retryFile, setRetryFile] = useState<File | null>(null);
  const [retryEffFrom, setRetryEffFrom] = useState("");
  const [retryEffTo, setRetryEffTo] = useState("");

  // 提取规则复核面板
  const [rulesVersion, setRulesVersion] = useState<DocumentVersionSummary | null>(null);
  const [rules, setRules] = useState<PolicyRuleView[]>([]);

  // 按需治理审计日志（不自动轮询）
  const [showAudit, setShowAudit] = useState(false);
  const [audits, setAudits] = useState<AuditRecord[]>([]);

  const activeSpace = spaces.find((s) => s.kb_id === activeKbId) ?? spaces[0] ?? null;
  const canManageActive = isAdmin || activeSpace?.user_role === "manager";

  useEffect(() => {
    if (!activeKbId && spaces.length > 0) {
      setActiveKbId(spaces[0].kb_id);
    }
  }, [spaces, activeKbId]);

  useEffect(() => {
    api.listFormats().then(setFormats).catch(() => {});
    if (isAdmin) {
      api.listUsers().then(setAllUsers).catch(() => {});
    }
  }, [isAdmin]);

  useEffect(() => {
    if (!activeSpace) return;
    void loadSpaceData(activeSpace.kb_id);
  }, [activeSpace?.kb_id]);

  // 仅当存在处理中（queued/parsing/indexing）的文档任务时短时刷新，结束后立即停止
  useEffect(() => {
    const hasPending = versions.some((v) =>
      ["queued", "parsing", "indexing"].includes(v.index_status),
    );
    if (!hasPending || !activeSpace) return;
    const timer = window.setInterval(() => {
      void loadSpaceData(activeSpace.kb_id);
    }, 2000);
    return () => window.clearInterval(timer);
  }, [versions, activeSpace?.kb_id]);

  async function loadSpaceData(kbId: string) {
    try {
      const docs = await api.listDocuments(kbId);
      setVersions(docs);
      if (canManageActive) {
        const mems = await api.listMembers(kbId);
        setMembers(mems);
      }
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "加载知识库详情失败",
      });
    }
  }

  async function handleCreateSpace(e: FormEvent) {
    e.preventDefault();
    if (!newKbName.trim()) return;
    setNotice(null);
    try {
      const created = await api.createSpace({
        name: newKbName.trim(),
        description: newKbDesc.trim(),
        visibility: newKbVis,
      });
      setNewKbName("");
      setNewKbDesc("");
      await onSpacesChanged();
      setActiveKbId(created.kb_id);
      setNotice({ kind: "ok", text: `已新建知识库「${created.name}」` });
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "新建知识库失败",
      });
    }
  }

  async function handleGrantMember(e: FormEvent) {
    e.preventDefault();
    if (!activeSpace || !grantUserId) return;
    setNotice(null);
    try {
      const updated = await api.grantMember(activeSpace.kb_id, grantUserId, grantRole);
      setMembers(updated);
      setGrantUserId("");
      await onSpacesChanged();
      setNotice({ kind: "ok", text: "已更新成员授权（服务端即时生效）" });
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "授权失败",
      });
    }
  }

  async function handleRevokeMember(targetUserId: string, displayName: string) {
    if (!activeSpace) return;
    setNotice(null);
    try {
      const updated = await api.revokeMember(activeSpace.kb_id, targetUserId);
      setMembers(updated);
      await onSpacesChanged();
      setNotice({
        kind: "ok",
        text: `已撤销 ${displayName} 对「${activeSpace.name}」的访问权限；其后续提问、旧会话重开与原引用直达均已失效`,
      });
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "撤权失败",
      });
    }
  }

  async function handleUpload(e: FormEvent) {
    e.preventDefault();
    if (!activeSpace || !uploadFile) return;
    setNotice(null);
    setUploading(true);
    try {
      const created = await api.uploadDocument(activeSpace.kb_id, uploadFile, {
        policy_code: upPolicyCode,
        version_label: upVersionLabel,
        effective_from: upEffFrom,
        effective_to: upEffTo,
      });
      setUploadFile(null);
      setUpPolicyCode("");
      setUpVersionLabel("");
      setUpEffFrom("");
      setUpEffTo("");
      await loadSpaceData(activeSpace.kb_id);
      await onSpacesChanged();
      if (created.index_status === "ready") {
        setNotice({
          kind: "ok",
          text: `导入成功：${created.title} (${created.policy_code} ${created.version_label})，共切分 ${created.chunk_count} 条款、提取 ${created.rule_count} 条规则`,
        });
      } else {
        setNotice({
          kind: "err",
          text: `文档已接收但解析失败（未标为生效）：${created.error_message || "未知解析错误"}`,
        });
      }
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "上传文档失败",
      });
    } finally {
      setUploading(false);
    }
  }

  async function openRetryModal(ver: DocumentVersionSummary) {
    setRetryingVersion(ver);
    setRetryFile(null);
    setRetryEffFrom(ver.effective_from ?? "");
    setRetryEffTo(ver.effective_to ?? "");
    try {
      const jobs = await api.listJobs(ver.version_id);
      setRetryJobs(jobs);
    } catch {
      setRetryJobs([]);
    }
  }

  async function handleRetrySubmit(e: FormEvent) {
    e.preventDefault();
    if (!retryingVersion || !activeSpace) return;
    setNotice(null);
    try {
      const updated = await api.retryVersion(retryingVersion.version_id, {
        file: retryFile,
        effective_from: retryEffFrom,
        effective_to: retryEffTo,
      });
      setRetryingVersion(null);
      await loadSpaceData(activeSpace.kb_id);
      await onSpacesChanged();
      if (updated.index_status === "ready") {
        setNotice({
          kind: "ok",
          text: `重试成功：${updated.policy_code} ${updated.version_label} 已转为就绪（第 ${updated.attempt_count} 次尝试）`,
        });
      } else {
        setNotice({
          kind: "err",
          text: `重试后仍失败：${updated.error_message || "请检查文档内容"}`,
        });
      }
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "重试失败",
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

  async function toggleRuleConfirmed(rule: PolicyRuleView) {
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
        text: err instanceof ApiError ? err.message : "更新规则确认状态失败",
      });
    }
  }

  async function handleDeleteVersion(ver: DocumentVersionSummary) {
    if (!activeSpace) return;
    if (!window.confirm(`确认删除 ${ver.title} (${ver.version_label}) 及其索引？`)) {
      return;
    }
    try {
      await api.deleteVersion(ver.version_id);
      await loadSpaceData(activeSpace.kb_id);
      await onSpacesChanged();
      setNotice({ kind: "ok", text: `已删除版本 ${ver.policy_code} ${ver.version_label}` });
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "删除失败",
      });
    }
  }

  async function toggleAuditDrawer() {
    if (!showAudit && isAdmin) {
      try {
        const list = await api.recentAudit(30);
        setAudits(list);
      } catch {
        setAudits([]);
      }
    }
    setShowAudit((v) => !v);
  }

  return (
    <div className="flex-1 flex min-h-0 overflow-hidden bg-slate-50">
      {/* 左侧空间列表 + 新建知识库 */}
      <aside className="w-72 shrink-0 bg-white border-r border-slate-200 flex flex-col min-h-0 overflow-y-auto p-4 space-y-5">
        <div className="space-y-2">
          <h2 className="text-xs font-semibold text-slate-600 uppercase tracking-wide">
            知识库空间 ({spaces.length})
          </h2>
          <div className="space-y-1.5">
            {spaces.map((sp) => (
              <button
                key={sp.kb_id}
                type="button"
                onClick={() => setActiveKbId(sp.kb_id)}
                className={`w-full text-left rounded-xl border px-3 py-2.5 transition-colors cursor-pointer ${
                  activeSpace?.kb_id === sp.kb_id
                    ? "bg-teal-50 border-teal-300 text-teal-950"
                    : "border-slate-200 hover:bg-slate-50 text-slate-800"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold truncate">{sp.name}</span>
                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-white border border-slate-200 text-slate-600">
                    {sp.visibility === "restricted" ? "受限" : "公共"}
                  </span>
                </div>
                <div className="text-[11px] text-slate-500 mt-1">
                  就绪 {sp.ready_versions} · 失败 {sp.failed_versions} · 成员 {sp.member_count}
                </div>
              </button>
            ))}
          </div>
        </div>

        {isAdmin && (
          <form
            onSubmit={handleCreateSpace}
            className="rounded-xl border border-slate-200 bg-slate-50/70 p-3 space-y-2.5"
          >
            <div className="text-xs font-semibold text-slate-800 flex items-center gap-1.5">
              <FolderPlus className="w-3.5 h-3.5 text-teal-700" />
              新建知识库空间
            </div>
            <input
              type="text"
              value={newKbName}
              onChange={(e) => setNewKbName(e.target.value)}
              placeholder="空间名称（如：采购制度库）"
              className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            />
            <input
              type="text"
              value={newKbDesc}
              onChange={(e) => setNewKbDesc(e.target.value)}
              placeholder="用途说明（可选）"
              className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            />
            <select
              value={newKbVis}
              onChange={(e) =>
                setNewKbVis(e.target.value as "public_org" | "restricted")
              }
              className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            >
              <option value="restricted">受限空间（按成员授权）</option>
              <option value="public_org">组织公共空间</option>
            </select>
            <button
              type="submit"
              className="w-full rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-xs font-medium py-1.5 cursor-pointer"
            >
              创建空间
            </button>
          </form>
        )}

        {/* 首版支持格式声明 */}
        <div className="rounded-xl border border-slate-200 p-3 space-y-2">
          <div className="text-xs font-semibold text-slate-700">支持文档格式状态</div>
          <div className="space-y-1.5">
            {formats.map((fmt) => (
              <div key={fmt.extension} className="text-[11px] flex items-start justify-between gap-2">
                <span className="font-medium text-slate-800">{fmt.label}</span>
                <span
                  className={`shrink-0 px-1.5 py-0.2 rounded ${
                    fmt.status === "supported"
                      ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                      : "bg-slate-100 text-slate-500"
                  }`}
                >
                  {fmt.status === "supported" ? "已支持" : "暂未启用"}
                </span>
              </div>
            ))}
          </div>
        </div>
      </aside>

      {/* 右侧主治理区域 */}
      <main className="flex-1 overflow-y-auto p-6 space-y-6">
        {notice && (
          <div
            role="status"
            className={`rounded-xl border px-4 py-3 text-xs flex items-center justify-between gap-2 ${
              notice.kind === "ok"
                ? "bg-emerald-50 border-emerald-200 text-emerald-900"
                : "bg-rose-50 border-rose-200 text-rose-800"
            }`}
          >
            <span>{notice.text}</span>
            <button
              type="button"
              onClick={() => setNotice(null)}
              className="text-xs underline cursor-pointer"
            >
              关闭
            </button>
          </div>
        )}

        {activeSpace ? (
          <>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h1 className="text-lg font-semibold text-slate-900">
                  {activeSpace.name}
                </h1>
                <p className="text-xs text-slate-500 mt-0.5">
                  {activeSpace.description || "企业知识库空间"} · 空间标识{" "}
                  <code className="px-1 py-0.5 rounded bg-slate-100 text-slate-700 font-mono">
                    {activeSpace.kb_id}
                  </code>
                </p>
              </div>
              {isAdmin && (
                <button
                  type="button"
                  onClick={() => void toggleAuditDrawer()}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-100 px-3 py-1.5 text-xs text-slate-700 cursor-pointer"
                >
                  <History className="w-3.5 h-3.5" />
                  {showAudit ? "隐藏治理审计" : "按需查看治理审计"}
                </button>
              )}
            </div>

            {/* 成员授权与一键撤权（管理员可见） */}
            {canManageActive && (
              <section className="rounded-2xl bg-white border border-slate-200 p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold text-slate-900 flex items-center gap-1.5">
                    <Users className="w-4 h-4 text-teal-700" />
                    空间成员与实时授权（RBAC）
                  </h2>
                  <span className="text-[11px] text-slate-500">
                    撤权后即刻阻断检索、历史重开与原引用直达
                  </span>
                </div>

                <div className="divide-y divide-slate-100">
                  {members.map((m) => (
                    <div
                      key={m.user_id}
                      className="py-2 flex flex-wrap items-center justify-between gap-2 text-xs"
                    >
                      <div>
                        <span className="font-medium text-slate-900">{m.display_name}</span>
                        <span className="text-slate-500 ml-2">
                          @{m.username} · {m.department}
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-700 text-[11px]">
                          {m.role === "manager" ? "管理员" : "只读成员"}
                        </span>
                        {m.user_id !== user.user_id && (
                          <button
                            type="button"
                            onClick={() =>
                              void handleRevokeMember(m.user_id, m.display_name)
                            }
                            className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 hover:bg-rose-100 text-rose-700 px-2.5 py-1 text-[11px] font-medium cursor-pointer"
                          >
                            <UserMinus className="w-3 h-3" />
                            撤销权限
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>

                {isAdmin && (
                  <form
                    onSubmit={handleGrantMember}
                    className="pt-2 border-t border-slate-100 flex flex-wrap items-center gap-2"
                  >
                    <select
                      aria-label="选择授权成员"
                      value={grantUserId}
                      onChange={(e) => setGrantUserId(e.target.value)}
                      className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs bg-white"
                    >
                      <option value="">选择要授权的用户...</option>
                      {allUsers.map((u) => (
                        <option key={u.user_id} value={u.user_id}>
                          {u.display_name} (@{u.username})
                        </option>
                      ))}
                    </select>
                    <select
                      value={grantRole}
                      onChange={(e) =>
                        setGrantRole(e.target.value as "reader" | "manager")
                      }
                      className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs bg-white"
                    >
                      <option value="reader">只读成员</option>
                      <option value="manager">空间管理员</option>
                    </select>
                    <button
                      type="submit"
                      disabled={!grantUserId}
                      className="inline-flex items-center gap-1 rounded-lg bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-medium px-3 py-1.5 cursor-pointer"
                    >
                      <UserPlus className="w-3.5 h-3.5" />
                      授予权限
                    </button>
                  </form>
                )}
              </section>
            )}

            {/* 上传结构化 Markdown 文档 */}
            {canManageActive && (
              <section className="rounded-2xl bg-white border border-slate-200 p-4 space-y-3">
                <h2 className="text-sm font-semibold text-slate-900 flex items-center gap-1.5">
                  <FileUp className="w-4 h-4 text-teal-700" />
                  导入制度文档（首版支持 .md，自动提取条款与规则）
                </h2>
                <form onSubmit={handleUpload} className="space-y-3">
                  <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-5 gap-2.5">
                    <input
                      type="file"
                      accept=".md,.pdf,.docx,.txt"
                      onChange={(e) => setUploadFile(e.target.files?.[0] ?? null)}
                      className="md:col-span-2 text-xs file:mr-3 file:rounded-lg file:border-0 file:bg-teal-50 file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-teal-800 hover:file:bg-teal-100"
                    />
                    <input
                      type="text"
                      value={upPolicyCode}
                      onChange={(e) => setUpPolicyCode(e.target.value)}
                      placeholder="文号覆盖（可选）"
                      className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
                    />
                    <input
                      type="text"
                      value={upVersionLabel}
                      onChange={(e) => setUpVersionLabel(e.target.value)}
                      placeholder="版本覆盖如 v2.0（可选）"
                      className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
                    />
                    <input
                      type="text"
                      value={upEffFrom}
                      onChange={(e) => setUpEffFrom(e.target.value)}
                      placeholder="生效日 YYYY-MM-DD（可选）"
                      className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
                    />
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <input
                      type="text"
                      value={upEffTo}
                      onChange={(e) => setUpEffTo(e.target.value)}
                      placeholder="失效日 YYYY-MM-DD（可选，留空表示长期有效）"
                      className="w-72 rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
                    />
                    <button
                      type="submit"
                      disabled={!uploadFile || uploading}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-medium px-4 py-2 cursor-pointer"
                    >
                      <FileUp className="w-3.5 h-3.5" />
                      {uploading ? "解析与索引中..." : "上传并索引"}
                    </button>
                  </div>
                </form>
              </section>
            )}

            {/* 文档版本与任务生命周期表 */}
            <section className="rounded-2xl bg-white border border-slate-200 overflow-hidden">
              <div className="px-4 py-3 border-b border-slate-200 flex items-center justify-between">
                <h2 className="text-sm font-semibold text-slate-900">
                  文档版本与索引状态（业务生效日与索引就绪分离存储）
                </h2>
                <span className="text-[11px] text-slate-500">
                  共 {versions.length} 个版本
                </span>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs border-collapse">
                  <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                    <tr>
                      <th className="px-4 py-2.5 font-medium">制度文号 / 标题</th>
                      <th className="px-3 py-2.5 font-medium">版本</th>
                      <th className="px-3 py-2.5 font-medium">业务生效区间</th>
                      <th className="px-3 py-2.5 font-medium">索引状态</th>
                      <th className="px-3 py-2.5 font-medium">条款 / 规则</th>
                      <th className="px-4 py-2.5 font-medium text-right">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {versions.map((ver) => (
                      <tr key={ver.version_id} className="hover:bg-slate-50/70">
                        <td className="px-4 py-3">
                          <div className="font-medium text-slate-900">{ver.title}</div>
                          <div className="text-[11px] text-slate-500 font-mono">
                            {ver.policy_code} · {ver.filename}
                          </div>
                          {ver.error_message && (
                            <div className="mt-1 text-[11px] text-rose-700 flex items-center gap-1">
                              <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                              {ver.error_message}
                            </div>
                          )}
                        </td>
                        <td className="px-3 py-3 font-mono">{ver.version_label}</td>
                        <td className="px-3 py-3 text-slate-700">
                          {ver.effective_from || "未解析"} ~{" "}
                          {ver.effective_to || "长期有效"}
                          <div className="text-[11px] text-slate-400">
                            按{ver.date_basis}
                          </div>
                        </td>
                        <td className="px-3 py-3 whitespace-nowrap">
                          {ver.index_status === "ready" ? (
                            <span className="inline-flex items-center gap-1 whitespace-nowrap rounded-full bg-emerald-50 border border-emerald-200 text-emerald-800 px-2.5 py-0.5 text-[11px] font-medium">
                              <CheckCircle2 className="w-3 h-3 shrink-0" />
                              已就绪
                            </span>
                          ) : ver.index_status === "failed" ? (
                            <span className="inline-flex items-center gap-1 whitespace-nowrap rounded-full bg-rose-50 border border-rose-200 text-rose-800 px-2.5 py-0.5 text-[11px] font-medium">
                              <ShieldAlert className="w-3 h-3 shrink-0" />
                              解析失败（未生效）
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 whitespace-nowrap rounded-full bg-amber-50 border border-amber-200 text-amber-800 px-2.5 py-0.5 text-[11px]">
                              处理中 ({ver.index_status})
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-3 text-slate-600">
                          {ver.chunk_count} 段 / {ver.rule_count} 条规则
                          <div className="text-[11px] text-slate-400">
                            第 {ver.attempt_count} 次处理
                          </div>
                        </td>
                        <td className="px-4 py-3 text-right space-x-2 whitespace-nowrap">
                          {ver.index_status === "ready" && (
                            <button
                              type="button"
                              onClick={() => void openRulesModal(ver)}
                              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white hover:bg-slate-100 px-2.5 py-1 text-[11px] text-slate-700 cursor-pointer"
                            >
                              <ClipboardCheck className="w-3 h-3" />
                              规则复核
                            </button>
                          )}
                          {canManageActive && ver.index_status === "failed" && (
                            <button
                              type="button"
                              onClick={() => void openRetryModal(ver)}
                              className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-amber-50 hover:bg-amber-100 px-2.5 py-1 text-[11px] font-medium text-amber-900 cursor-pointer"
                            >
                              <RefreshCw className="w-3 h-3" />
                              修复并重试
                            </button>
                          )}
                          {canManageActive && (
                            <button
                              type="button"
                              onClick={() => void handleDeleteVersion(ver)}
                              className="inline-flex items-center gap-1 rounded-lg border border-rose-200 text-rose-700 hover:bg-rose-50 px-2 py-1 text-[11px] cursor-pointer"
                            >
                              <Trash2 className="w-3 h-3" />
                              删除
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            {/* 失败版本修复重试面板 */}
            {retryingVersion && (
              <section className="rounded-2xl bg-amber-50/60 border border-amber-300 p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-amber-950">
                    修复并重试：{retryingVersion.policy_code} {retryingVersion.version_label}
                  </h3>
                  <button
                    type="button"
                    onClick={() => setRetryingVersion(null)}
                    className="text-xs text-slate-600 hover:underline cursor-pointer"
                  >
                    取消
                  </button>
                </div>
                <p className="text-xs text-rose-700">
                  上次失败原因：{retryingVersion.error_message}
                </p>
                {retryJobs.length > 0 && (
                  <div className="text-[11px] text-slate-600 space-y-0.5">
                    {retryJobs.map((j) => (
                      <div key={j.job_id}>
                        第 {j.attempt} 次尝试 · 阶段 `{j.stage}` · 状态 `{j.status}`
                        {j.error_message ? ` · ${j.error_message}` : ""}
                      </div>
                    ))}
                  </div>
                )}
                <form onSubmit={handleRetrySubmit} className="grid grid-cols-1 md:grid-cols-4 gap-2.5">
                  <input
                    type="text"
                    value={retryEffFrom}
                    onChange={(e) => setRetryEffFrom(e.target.value)}
                    placeholder="修正生效日如 2026-07-01"
                    className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                  />
                  <input
                    type="text"
                    value={retryEffTo}
                    onChange={(e) => setRetryEffTo(e.target.value)}
                    placeholder="失效日（可选）"
                    className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                  />
                  <input
                    type="file"
                    accept=".md"
                    onChange={(e) => setRetryFile(e.target.files?.[0] ?? null)}
                    className="text-xs"
                  />
                  <button
                    type="submit"
                    className="rounded-lg bg-teal-700 hover:bg-teal-800 text-white text-xs font-medium px-3 py-1.5 cursor-pointer"
                  >
                    执行重试索引
                  </button>
                </form>
              </section>
            )}

            {/* 结构化提取规则复核面板 */}
            {rulesVersion && (
              <section className="rounded-2xl bg-white border border-teal-300 p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-slate-900">
                    结构化提取规则复核：{rulesVersion.title} ({rulesVersion.version_label})
                  </h3>
                  <button
                    type="button"
                    onClick={() => setRulesVersion(null)}
                    className="text-xs text-slate-500 hover:underline cursor-pointer"
                  >
                    关闭
                  </button>
                </div>
                {rules.length === 0 ? (
                  <p className="text-xs text-slate-500">该版本未提取出阈值或材料清单规则。</p>
                ) : (
                  <div className="space-y-2">
                    {rules.map((r) => (
                      <div
                        key={r.rule_id}
                        className="rounded-xl border border-slate-200 p-3 flex flex-wrap items-start justify-between gap-3 text-xs"
                      >
                        <div className="space-y-1 flex-1 min-w-0">
                          <div className="font-medium text-slate-900">
                            [{r.rule_type === "threshold" ? "阈值规则" : "材料清单"}]{" "}
                            {r.clause_code} · {r.subject}
                          </div>
                          {r.rule_type === "threshold" ? (
                            <div className="text-slate-700">
                              条件：{r.metric_name} {r.operator} {r.threshold_value} {r.unit} →{" "}
                              <strong>{r.true_outcome}</strong>；否则 → {r.false_outcome}
                            </div>
                          ) : (
                            <div className="text-slate-700">
                              清单共 {r.checklist_items.length} 项：{r.checklist_items.slice(0, 3).join(" / ")}
                            </div>
                          )}
                          <div className="text-[11px] text-slate-500 font-mono truncate">
                            原文：{r.source_excerpt}
                          </div>
                        </div>
                        {canManageActive && (
                          <button
                            type="button"
                            onClick={() => void toggleRuleConfirmed(r)}
                            className={`rounded-lg px-2.5 py-1 text-[11px] font-medium border cursor-pointer ${
                              r.confirmed
                                ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                                : "bg-slate-100 border-slate-300 text-slate-600"
                            }`}
                          >
                            {r.confirmed ? "已确认启用" : "已停用"}
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </section>
            )}

            {/* 按需治理审计记录 */}
            {showAudit && isAdmin && (
              <section className="rounded-2xl bg-white border border-slate-200 p-4 space-y-2">
                <h3 className="text-sm font-semibold text-slate-900">
                  最近治理审计记录（不含受限文档正文）
                </h3>
                <div className="max-h-60 overflow-y-auto divide-y divide-slate-100 text-xs">
                  {audits.map((a) => (
                    <div key={a.id} className="py-1.5 flex items-center justify-between gap-2">
                      <div>
                        <span className="font-mono text-teal-800">{a.action}</span>
                        <span className="text-slate-600 ml-2">
                          {a.actor_name || a.actor_user_id} · {a.resource_type}:{a.resource_id}
                        </span>
                      </div>
                      <span className="text-[11px] text-slate-500">{a.outcome}</span>
                    </div>
                  ))}
                </div>
              </section>
            )}
          </>
        ) : (
          <p className="text-sm text-slate-500">当前无已授权知识库。</p>
        )}
      </main>
    </div>
  );
}
