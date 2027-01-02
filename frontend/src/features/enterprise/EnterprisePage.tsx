import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  CheckCircle2,
  Database,
  FileSpreadsheet,
  KeyRound,
  Lock,
  RefreshCw,
  ShieldCheck,
  Trash2,
  UploadCloud,
  Users,
  XCircle,
} from "lucide-react";
import { ApiError } from "../../lib/api";
import type { SpaceSummary, UserProfile } from "../../types";
import {
  enterpriseApi,
  type AsyncBatch,
  type AuditVerifyResult,
  type DepartmentBinding,
  type EnterpriseAuditEntry,
  type EnterpriseFormatsResponse,
  type MigrationRecord,
  type OrgSyncStats,
  type ProtocolSelfTestResult,
  type SsoProviderItem,
} from "./api";

type EnterpriseSubTab = "identity" | "ingestion" | "protocols" | "audit";

interface EnterprisePageProps {
  user: UserProfile;
  spaces: SpaceSummary[];
  onSpacesChanged?: () => Promise<void> | void;
}

export function EnterprisePage({
  user,
  spaces,
  onSpacesChanged,
}: EnterprisePageProps) {
  const isAdmin = user.system_role === "admin";
  const [subTab, setSubTab] = useState<EnterpriseSubTab>("identity");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Pillar 3: SSO & 部门动态 RBAC
  const [providers, setProviders] = useState<SsoProviderItem[]>([]);
  const [bindings, setBindings] = useState<DepartmentBinding[]>([]);
  const [ssoName, setSsoName] = useState("");
  const [ssoProtocol, setSsoProtocol] = useState<"oidc" | "oauth2">("oidc");
  const [ssoAuthUrl, setSsoAuthUrl] = useState("");
  const [ssoTokenUrl, setSsoTokenUrl] = useState("");
  const [ssoUserinfoUrl, setSsoUserinfoUrl] = useState("");
  const [ssoClientId, setSsoClientId] = useState("");
  const [ssoSecretAlias, setSsoSecretAlias] = useState("");
  const [deptName, setDeptName] = useState("");
  const [deptKbId, setDeptKbId] = useState(spaces[0]?.kb_id ?? "");
  const [deptRole, setDeptRole] = useState<"reader" | "manager">("reader");
  const [orgJson, setOrgJson] = useState(
    '[{"username":"emp_demo","display_name":"陈明","department":"研发中心","is_active":true}]',
  );
  const [orgResult, setOrgResult] = useState<OrgSyncStats | null>(null);

  // Pillar 1: 多格式异步导入
  const [formatsInfo, setFormatsInfo] = useState<EnterpriseFormatsResponse | null>(
    null,
  );
  const [batches, setBatches] = useState<AsyncBatch[]>([]);
  const [selectedBatch, setSelectedBatch] = useState<AsyncBatch | null>(null);
  const [uploadKbId, setUploadKbId] = useState(spaces[0]?.kb_id ?? "");
  const [uploadTags, setUploadTags] = useState("");
  const [uploadFiles, setUploadFiles] = useState<File[]>([]);
  const [uploading, setUploading] = useState(false);

  // Pillar 2: 真企微/飞书协议自检
  const [wecomResult, setWecomResult] = useState<ProtocolSelfTestResult | null>(
    null,
  );
  const [feishuResult, setFeishuResult] =
    useState<ProtocolSelfTestResult | null>(null);
  const [testingProto, setTestingProto] = useState<string | null>(null);

  // Pillar 4: 版本化迁移与防篡改审计哈希链
  const [migrations, setMigrations] = useState<MigrationRecord[]>([]);
  const [auditEntries, setAuditEntries] = useState<EnterpriseAuditEntry[]>([]);
  const [verifyResult, setVerifyResult] = useState<AuditVerifyResult | null>(
    null,
  );
  const [verifying, setVerifying] = useState(false);

  useEffect(() => {
    if (!deptKbId && spaces[0]?.kb_id) setDeptKbId(spaces[0].kb_id);
    if (!uploadKbId && spaces[0]?.kb_id) setUploadKbId(spaces[0].kb_id);
  }, [spaces, deptKbId, uploadKbId]);

  const loadIdentity = useCallback(async () => {
    const [p, b] = await Promise.all([
      enterpriseApi.listSsoProviders(),
      enterpriseApi.listDepartmentBindings(),
    ]);
    setProviders(p.providers);
    setBindings(b.bindings);
  }, []);

  const loadIngestion = useCallback(async () => {
    const [f, b] = await Promise.all([
      enterpriseApi.getFormats(),
      enterpriseApi.listBatches(),
    ]);
    setFormatsInfo(f);
    setBatches(b.batches);
  }, []);

  const loadAuditAndMigrations = useCallback(async () => {
    const [m, a] = await Promise.all([
      enterpriseApi.listMigrations(),
      enterpriseApi.listAudit(40),
    ]);
    setMigrations(m.migrations);
    setAuditEntries(a.entries);
  }, []);

  useEffect(() => {
    if (!isAdmin) return;
    setError(null);
    if (subTab === "identity") {
      void loadIdentity().catch((e) =>
        setError(e instanceof ApiError ? e.message : "加载身份与权限配置失败"),
      );
    } else if (subTab === "ingestion") {
      void loadIngestion().catch((e) =>
        setError(e instanceof ApiError ? e.message : "加载异步导入队列失败"),
      );
    } else if (subTab === "audit") {
      void loadAuditAndMigrations().catch((e) =>
        setError(e instanceof ApiError ? e.message : "加载审计与迁移记录失败"),
      );
    }
  }, [isAdmin, subTab, loadIdentity, loadIngestion, loadAuditAndMigrations]);

  if (!isAdmin) {
    return (
      <main className="flex-1 overflow-y-auto p-6">
        <div className="max-w-2xl mx-auto rounded-2xl border border-[var(--wv-border)] bg-white p-6 space-y-2">
          <div className="flex items-center gap-2 text-[var(--wv-ink)] font-semibold">
            <Lock className="w-5 h-5 text-[var(--wv-accent)]" />
            仅系统管理员可访问企业治理控制台
          </div>
          <p className="wv-meta">
            当前账号（{user.display_name} / {user.department}）为普通成员，无法配置企业
            SSO、部门动态 RBAC、外部协议密钥或审计链校验。
          </p>
        </div>
      </main>
    );
  }

  async function handleCreateSso(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);
    try {
      await enterpriseApi.createSsoProvider({
        name: ssoName.trim(),
        protocol: ssoProtocol,
        authorization_endpoint: ssoAuthUrl.trim(),
        token_endpoint: ssoTokenUrl.trim(),
        userinfo_endpoint: ssoUserinfoUrl.trim(),
        client_id: ssoClientId.trim(),
        client_secret_alias: ssoSecretAlias.trim(),
      });
      setSsoName("");
      setSsoAuthUrl("");
      setSsoTokenUrl("");
      setSsoUserinfoUrl("");
      setSsoClientId("");
      setSsoSecretAlias("");
      setNotice("已保存企业 SSO 提供商（启用后登录页将自动展示对应登录入口）");
      await loadIdentity();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "创建 SSO 提供商失败");
    }
  }

  async function handleAddBinding(e: FormEvent) {
    e.preventDefault();
    if (!deptName.trim() || !deptKbId) return;
    setError(null);
    setNotice(null);
    try {
      await enterpriseApi.upsertDepartmentBinding({
        department: deptName.trim(),
        kb_id: deptKbId,
        role: deptRole,
      });
      setDeptName("");
      setNotice("部门知识库映射已生效，现有同部门成员已自动授予对应权限");
      await loadIdentity();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "保存部门映射失败");
    }
  }

  async function handleSyncOrg(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);
    try {
      const parsed = JSON.parse(orgJson);
      if (!Array.isArray(parsed)) throw new Error("请提供 JSON 数组");
      const stats = await enterpriseApi.syncOrgUsers(parsed);
      setOrgResult(stats);
      setNotice(
        `组织同步完成：新建 ${stats.created}，转岗切换权限 ${stats.transferred}，离职踢出会话 ${stats.deactivated}`,
      );
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : "组织同步失败",
      );
    }
  }

  async function handleAsyncUpload(e: FormEvent) {
    e.preventDefault();
    if (!uploadKbId || uploadFiles.length === 0) return;
    setUploading(true);
    setError(null);
    setNotice(null);
    try {
      const batch = await enterpriseApi.asyncUpload(
        uploadKbId,
        uploadFiles,
        uploadTags,
      );
      setSelectedBatch(batch);
      setUploadFiles([]);
      setNotice(
        `批次 ${batch.batch_id} 已入队（202 Accepted），后台解析中，可点击刷新查看逐文件结果`,
      );
      await loadIngestion();
      if (onSpacesChanged) await onSpacesChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "异步提交失败");
    } finally {
      setUploading(false);
    }
  }

  async function handleOpenBatch(batchId: string) {
    try {
      const detail = await enterpriseApi.getBatch(batchId);
      setSelectedBatch(detail);
      await loadIngestion();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "查询批次详情失败");
    }
  }

  async function runSelfTest(kind: "wecom" | "feishu") {
    setTestingProto(kind);
    setError(null);
    try {
      if (kind === "wecom") {
        setWecomResult(await enterpriseApi.wecomSelfTest());
      } else {
        setFeishuResult(await enterpriseApi.feishuSelfTest());
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "协议自检失败");
    } finally {
      setTestingProto(null);
    }
  }

  async function handleVerifyAudit() {
    setVerifying(true);
    setError(null);
    try {
      const res = await enterpriseApi.verifyAudit();
      setVerifyResult(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "审计链校验失败");
    } finally {
      setVerifying(false);
    }
  }

  const tabs: Array<{ id: EnterpriseSubTab; label: string }> = [
    { id: "identity", label: "SSO 与组织权限" },
    { id: "ingestion", label: "异步多格式导入" },
    { id: "protocols", label: "企微/飞书真协议自检" },
    { id: "audit", label: "防篡改审计与迁移" },
  ];

  return (
    <main className="flex-1 min-w-0 overflow-y-auto overflow-x-hidden bg-[var(--wv-bg)]">
      <div className="max-w-5xl mx-auto px-4 sm:px-6 py-6 space-y-5">
        {/* 页头 */}
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <ShieldCheck className="w-5 h-5 text-[var(--wv-accent)]" />
              <h1 className="text-[20px] leading-7 font-semibold text-[#101f38]">
                企业治理与生产加固
              </h1>
            </div>
            <p className="wv-meta mt-1">
              统一管理 OIDC/OAuth2 PKCE 单点登录、部门动态 RBAC、多格式异步导入、真企微/飞书协议与防篡改审计链。
            </p>
          </div>
        </header>

        {/* 分页导航 */}
        <div
          role="tablist"
          aria-label="企业治理子功能"
          className="flex flex-wrap gap-2 border-b border-[var(--wv-border)] pb-3"
        >
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={subTab === t.id}
              onClick={() => {
                setSubTab(t.id);
                setNotice(null);
                setError(null);
              }}
              className={`px-3.5 py-2 rounded-xl text-[length:var(--wv-ui)] transition-colors cursor-pointer ${
                subTab === t.id
                  ? "bg-[var(--wv-accent)] text-white font-medium"
                  : "bg-white border border-[var(--wv-border)] text-[var(--wv-ink-secondary)] hover:bg-[var(--wv-surface-hover)]"
              }`}
            >
              {t.label}
            </button>
          ))}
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

        {/* Tab 1: SSO 与组织权限 */}
        {subTab === "identity" && (
          <div className="space-y-5">
            {/* OIDC / OAuth2 SSO 提供商 */}
            <section className="rounded-2xl border border-[var(--wv-border)] bg-white p-5 space-y-4">
              <div className="flex items-center gap-2 font-semibold text-[#101f38]">
                <KeyRound className="w-4 h-4 text-[var(--wv-accent)]" />
                OIDC / OAuth2 PKCE S256 单点登录源
              </div>
              <p className="wv-meta">
                仅在环境变量 <code>WIKIVELA_SSO_&lt;ALIAS&gt;_SECRET</code> 中读取客户端密钥，数据库绝不落盘明文密钥；使用一次性 <code>sso_states</code> 防重放。
              </p>

              <form
                onSubmit={(e) => void handleCreateSso(e)}
                className="grid grid-cols-1 sm:grid-cols-2 gap-3"
              >
                <input
                  value={ssoName}
                  onChange={(e) => setSsoName(e.target.value)}
                  placeholder="名称（如：企业 Okta / Azure AD）"
                  required
                  className="rounded-lg border border-[var(--wv-border-strong)] px-3 py-2 text-sm"
                />
                <select
                  aria-label="SSO 协议类型"
                  value={ssoProtocol}
                  onChange={(e) =>
                    setSsoProtocol(e.target.value as "oidc" | "oauth2")
                  }
                  className="rounded-lg border border-[var(--wv-border-strong)] px-3 py-2 text-sm bg-white"
                >
                  <option value="oidc">OIDC (OpenID Connect)</option>
                  <option value="oauth2">OAuth 2.0</option>
                </select>
                <input
                  value={ssoAuthUrl}
                  onChange={(e) => setSsoAuthUrl(e.target.value)}
                  placeholder="Authorization Endpoint (https://...)"
                  required
                  className="rounded-lg border border-[var(--wv-border-strong)] px-3 py-2 text-sm"
                />
                <input
                  value={ssoTokenUrl}
                  onChange={(e) => setSsoTokenUrl(e.target.value)}
                  placeholder="Token Endpoint (https://...)"
                  required
                  className="rounded-lg border border-[var(--wv-border-strong)] px-3 py-2 text-sm"
                />
                <input
                  value={ssoUserinfoUrl}
                  onChange={(e) => setSsoUserinfoUrl(e.target.value)}
                  placeholder="UserInfo Endpoint (可选 https://...)"
                  className="rounded-lg border border-[var(--wv-border-strong)] px-3 py-2 text-sm"
                />
                <input
                  value={ssoClientId}
                  onChange={(e) => setSsoClientId(e.target.value)}
                  placeholder="Client ID"
                  required
                  className="rounded-lg border border-[var(--wv-border-strong)] px-3 py-2 text-sm"
                />
                <input
                  value={ssoSecretAlias}
                  onChange={(e) => setSsoSecretAlias(e.target.value)}
                  placeholder="密钥环境变量别名（如 CORP，可选）"
                  className="rounded-lg border border-[var(--wv-border-strong)] px-3 py-2 text-sm"
                />
                <button type="submit" className="wv-btn-primary">
                  添加 SSO 登录源
                </button>
              </form>

              {providers.length > 0 && (
                <div className="space-y-2 pt-2 border-t border-[var(--wv-border)]">
                  {providers.map((p) => (
                    <div
                      key={p.provider_id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--wv-border)] px-3.5 py-2.5 text-sm"
                    >
                      <div className="min-w-0">
                        <div className="font-medium text-[#101f38]">
                          {p.name}{" "}
                          <span className="wv-meta uppercase">({p.protocol})</span>
                        </div>
                        <div className="wv-meta break-all">
                          Client: {p.client_id} · 密钥状态：
                          {p.has_secret ? "已挂载环境变量" : "仅 PKCE 公共客户端"}
                        </div>
                      </div>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={async () => {
                            await enterpriseApi.toggleSsoProvider(
                              p.provider_id,
                              !p.enabled,
                            );
                            await loadIdentity();
                          }}
                          className="wv-btn-ghost text-xs px-2.5 py-1"
                        >
                          {p.enabled ? "停用" : "启用"}
                        </button>
                        <button
                          type="button"
                          aria-label={`删除 ${p.name}`}
                          onClick={async () => {
                            await enterpriseApi.deleteSsoProvider(p.provider_id);
                            await loadIdentity();
                          }}
                          className="p-1.5 text-[var(--wv-ink-muted)] hover:text-[var(--wv-danger)] cursor-pointer"
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* 部门 -> 知识库动态权限映射 */}
            <section className="rounded-2xl border border-[var(--wv-border)] bg-white p-5 space-y-4">
              <div className="flex items-center gap-2 font-semibold text-[#101f38]">
                <Users className="w-4 h-4 text-[var(--wv-accent)]" />
                部门动态 RBAC 映射（入职自动授权 · 转岗自动撤旧权）
              </div>

              <form
                onSubmit={(e) => void handleAddBinding(e)}
                className="grid grid-cols-1 sm:grid-cols-4 gap-3"
              >
                <input
                  value={deptName}
                  onChange={(e) => setDeptName(e.target.value)}
                  placeholder="部门名称（如 研发中心）"
                  required
                  className="rounded-lg border border-[var(--wv-border-strong)] px-3 py-2 text-sm"
                />
                <select
                  aria-label="绑定知识库"
                  value={deptKbId}
                  onChange={(e) => setDeptKbId(e.target.value)}
                  className="rounded-lg border border-[var(--wv-border-strong)] px-3 py-2 text-sm bg-white"
                >
                  {spaces.map((s) => (
                    <option key={s.kb_id} value={s.kb_id}>
                      {s.name}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="授予角色"
                  value={deptRole}
                  onChange={(e) =>
                    setDeptRole(e.target.value as "reader" | "manager")
                  }
                  className="rounded-lg border border-[var(--wv-border-strong)] px-3 py-2 text-sm bg-white"
                >
                  <option value="reader">只读成员 (reader)</option>
                  <option value="manager">管理员 (manager)</option>
                </select>
                <button type="submit" className="wv-btn-primary">
                  保存部门映射
                </button>
              </form>

              {bindings.length === 0 ? (
                <p className="wv-meta">尚未配置部门与知识库的自动映射。</p>
              ) : (
                <div className="space-y-2">
                  {bindings.map((b) => (
                    <div
                      key={b.binding_id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--wv-border)] px-3.5 py-2 text-sm"
                    >
                      <div>
                        <span className="font-medium text-[#101f38]">
                          {b.department}
                        </span>{" "}
                        → {b.kb_name ?? b.kb_id}{" "}
                        <span className="wv-meta">({b.role})</span>
                      </div>
                      <button
                        type="button"
                        aria-label={`移除映射 ${b.department}`}
                        onClick={async () => {
                          await enterpriseApi.deleteDepartmentBinding(
                            b.binding_id,
                          );
                          await loadIdentity();
                        }}
                        className="p-1.5 text-[var(--wv-ink-muted)] hover:text-[var(--wv-danger)] cursor-pointer"
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </div>
                  ))}
                </div>
              )}

              {/* 批量组织同步 */}
              <form
                onSubmit={(e) => void handleSyncOrg(e)}
                className="pt-3 border-t border-[var(--wv-border)] space-y-2"
              >
                <label
                  htmlFor="wv-org-sync"
                  className="block text-sm font-medium text-[#101f38]"
                >
                  组织架构批量同步（支持转岗切换部门权限、离职 <code>is_active: false</code> 立即踢出会话）
                </label>
                <textarea
                  id="wv-org-sync"
                  rows={3}
                  value={orgJson}
                  onChange={(e) => setOrgJson(e.target.value)}
                  className="w-full rounded-lg border border-[var(--wv-border-strong)] p-2.5 font-mono text-xs"
                />
                <div className="flex flex-wrap items-center gap-3">
                  <button type="submit" className="wv-btn-primary">
                    执行组织同步
                  </button>
                  {orgResult && (
                    <span className="wv-meta">
                      最近结果：新建 {orgResult.created} / 转岗 {orgResult.transferred} / 离职吊销{" "}
                      {orgResult.deactivated}
                    </span>
                  )}
                </div>
              </form>
            </section>
          </div>
        )}

        {/* Tab 2: 异步多格式导入 */}
        {subTab === "ingestion" && (
          <div className="space-y-5">
            <section className="rounded-2xl border border-[var(--wv-border)] bg-white p-5 space-y-4">
              <div className="flex items-center gap-2 font-semibold text-[#101f38]">
                <FileSpreadsheet className="w-4 h-4 text-[var(--wv-accent)]" />
                企业级多格式解析与 OCR 状态
              </div>
              {formatsInfo && (
                <>
                  <div className="rounded-xl bg-[#f4f6fc] px-3.5 py-2.5 text-xs text-[#101f38] space-y-1">
                    <div>OCR 服务状态：{formatsInfo.ocr_note}</div>
                    {formatsInfo.sync_vs_async_note && (
                      <div className="text-[var(--wv-ink-secondary)]">
                        入口说明：{formatsInfo.sync_vs_async_note}
                      </div>
                    )}
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                    {formatsInfo.formats.map((f) => (
                      <div
                        key={f.extension}
                        className="rounded-xl border border-[var(--wv-border)] p-3 space-y-1"
                      >
                        <div className="text-sm font-medium text-[#101f38]">
                          {f.label}
                        </div>
                        <div className="wv-meta">{f.note}</div>
                      </div>
                    ))}
                  </div>
                </>
              )}

              <form
                onSubmit={(e) => void handleAsyncUpload(e)}
                className="pt-3 border-t border-[var(--wv-border)] space-y-3"
              >
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <select
                    aria-label="异步导入目标知识库"
                    value={uploadKbId}
                    onChange={(e) => setUploadKbId(e.target.value)}
                    className="rounded-lg border border-[var(--wv-border-strong)] px-3 py-2 text-sm bg-white"
                  >
                    {spaces.map((s) => (
                      <option key={s.kb_id} value={s.kb_id}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                  <input
                    value={uploadTags}
                    onChange={(e) => setUploadTags(e.target.value)}
                    placeholder="批量标签（逗号分隔，可选）"
                    className="rounded-lg border border-[var(--wv-border-strong)] px-3 py-2 text-sm"
                  />
                </div>
                <div className="flex flex-wrap items-center gap-3">
                  <input
                    type="file"
                    multiple
                    accept=".md,.txt,.pdf,.docx,.xlsx,.pptx,.csv,.html,.htm,.png,.jpg,.jpeg,.webp"
                    aria-label="选择多格式文档"
                    onChange={(e) =>
                      setUploadFiles(Array.from(e.target.files ?? []))
                    }
                    className="text-sm"
                  />
                  <button
                    type="submit"
                    disabled={uploading || uploadFiles.length === 0}
                    className="wv-btn-primary disabled:opacity-50"
                  >
                    <UploadCloud className="w-4 h-4" />
                    {uploading ? "提交中…" : "异步批量导入 (202)"}
                  </button>
                </div>
              </form>
            </section>

            <section className="rounded-2xl border border-[var(--wv-border)] bg-white p-5 space-y-3">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-[#101f38]">最近异步导入批次</span>
                <button
                  type="button"
                  onClick={() => void loadIngestion()}
                  className="wv-btn-ghost text-xs px-2.5 py-1"
                >
                  <RefreshCw className="w-3.5 h-3.5" />
                  刷新
                </button>
              </div>
              {batches.length === 0 ? (
                <p className="wv-meta">暂无异步导入批次记录。</p>
              ) : (
                <div className="space-y-2">
                  {batches.map((b) => (
                    <button
                      key={b.batch_id}
                      type="button"
                      onClick={() => void handleOpenBatch(b.batch_id)}
                      className="w-full text-left rounded-xl border border-[var(--wv-border)] px-3.5 py-2.5 hover:bg-[var(--wv-surface-hover)] flex flex-wrap items-center justify-between gap-2 cursor-pointer"
                    >
                      <span className="text-sm font-medium text-[#101f38]">
                        {b.batch_id} · {b.status}
                      </span>
                      <span className="wv-meta">
                        成功 {b.succeeded_files}/{b.total_files} · 失败 {b.failed_files}
                      </span>
                    </button>
                  ))}
                </div>
              )}

              {selectedBatch?.items && (
                <div className="pt-3 border-t border-[var(--wv-border)] space-y-1.5">
                  <div className="text-sm font-medium text-[#101f38]">
                    批次明细：{selectedBatch.batch_id}
                  </div>
                  {selectedBatch.items.map((it) => (
                    <div
                      key={it.item_id}
                      className="rounded-lg bg-[#f8f9fc] px-3 py-2 text-xs flex flex-wrap justify-between gap-2"
                    >
                      <span>
                        {it.filename} (.{it.file_format}) · {it.status} · {it.chunk_count} 分块 · {it.elapsed_ms}ms
                      </span>
                      {it.error_message && (
                        <span className="text-rose-700">{it.error_message}</span>
                      )}
                      {it.status === "failed" && (
                        <button
                          type="button"
                          onClick={async () => {
                            try {
                              const updated = await enterpriseApi.retryBatchItem(
                                selectedBatch.batch_id,
                                it.item_id,
                              );
                              setSelectedBatch(updated);
                              await loadIngestion();
                              setNotice(`已重新处理 ${it.filename}`);
                            } catch (err) {
                              setError(err instanceof ApiError ? err.message : "单条重试失败");
                            }
                          }}
                          className="text-[var(--wv-accent)] underline cursor-pointer"
                        >
                          重试
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>
        )}

        {/* Tab 3: 企微 / 飞书真协议自检 */}
        {subTab === "protocols" && (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <section className="rounded-2xl border border-[var(--wv-border)] bg-white p-5 space-y-3">
              <h2 className="font-semibold text-[#101f38]">
                企业微信官方协议（WXBizMsgCrypt）
              </h2>
              <p className="wv-meta">
                支持真实 GET URL 回调验证（解密 <code>echostr</code>）与 POST AES-256-CBC PKCS#7(32B) XML 加密消息往返；不连外网即可在本机完成全链路自检。
              </p>
              <div className="rounded-xl bg-[#f4f6fc] p-3 text-xs space-y-1 break-all">
                <div>回调端点：<code>/api/v1/enterprise/protocols/wecom/&lt;channel_id&gt;</code></div>
                <div>环境变量：<code>WIKIVELA_WECOM_&lt;ALIAS&gt;_TOKEN / _AES_KEY / _CORP_ID</code></div>
              </div>
              <button
                type="button"
                disabled={testingProto === "wecom"}
                onClick={() => void runSelfTest("wecom")}
                className="wv-btn-primary"
              >
                {testingProto === "wecom" ? "正在执行自检…" : "运行企微 AES/XML 协议自检"}
              </button>
              {wecomResult && (
                <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 p-3 text-xs space-y-1">
                  <div className="flex items-center gap-1.5 font-medium text-emerald-900">
                    {wecomResult.ok ? (
                      <CheckCircle2 className="w-4 h-4 text-emerald-700" />
                    ) : (
                      <XCircle className="w-4 h-4 text-rose-700" />
                    )}
                    {wecomResult.ok ? "自检通过" : "自检失败"}（{wecomResult.elapsed_ms} ms）
                  </div>
                  {Object.entries(wecomResult.checks).map(([k, v]) => (
                    <div key={k} className="text-emerald-900">
                      • {k}: {v ? "PASS" : "FAIL"}
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section className="rounded-2xl border border-[var(--wv-border)] bg-white p-5 space-y-3">
              <h2 className="font-semibold text-[#101f38]">
                飞书事件订阅 2.0（AES-256-CBC + Challenge）
              </h2>
              <p className="wv-meta">
                支持官方 <code>url_verification</code> 握手返回 <code>challenge</code>、<code>SHA256(EncryptKey)</code> AES-256-CBC 解密及 <code>im.message.receive_v1</code> 持久化去重。
              </p>
              <div className="rounded-xl bg-[#f4f6fc] p-3 text-xs space-y-1 break-all">
                <div>回调端点：<code>/api/v1/enterprise/protocols/feishu/&lt;channel_id&gt;</code></div>
                <div>环境变量：<code>WIKIVELA_FEISHU_&lt;ALIAS&gt;_ENCRYPT_KEY / _VERIFY_TOKEN</code></div>
              </div>
              <button
                type="button"
                disabled={testingProto === "feishu"}
                onClick={() => void runSelfTest("feishu")}
                className="wv-btn-primary"
              >
                {testingProto === "feishu" ? "正在执行自检…" : "运行飞书事件 2.0 协议自检"}
              </button>
              {feishuResult && (
                <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 p-3 text-xs space-y-1">
                  <div className="flex items-center gap-1.5 font-medium text-emerald-900">
                    {feishuResult.ok ? (
                      <CheckCircle2 className="w-4 h-4 text-emerald-700" />
                    ) : (
                      <XCircle className="w-4 h-4 text-rose-700" />
                    )}
                    {feishuResult.ok ? "自检通过" : "自检失败"}（{feishuResult.elapsed_ms} ms）
                  </div>
                  {Object.entries(feishuResult.checks).map(([k, v]) => (
                    <div key={k} className="text-emerald-900">
                      • {k}: {v ? "PASS" : "FAIL"}
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>
        )}

        {/* Tab 4: 防篡改审计链与版本化迁移 */}
        {subTab === "audit" && (
          <div className="space-y-5">
            <section className="rounded-2xl border border-[var(--wv-border)] bg-white p-5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 font-semibold text-[#101f38]">
                  <ShieldCheck className="w-4 h-4 text-[var(--wv-accent)]" />
                  防篡改 SHA-256 审计哈希链
                </div>
                <button
                  type="button"
                  disabled={verifying}
                  onClick={() => void handleVerifyAudit()}
                  className="wv-btn-primary"
                >
                  {verifying ? "校验中…" : "校验审计哈希链"}
                </button>
              </div>
              {verifyResult && (
                <div
                  className={`rounded-xl border p-3.5 text-sm ${
                    verifyResult.ok
                      ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                      : "border-rose-200 bg-rose-50 text-rose-900"
                  }`}
                >
                  <div className="font-medium">
                    {verifyResult.ok ? "校验通过：" : "发现异常："}
                    {verifyResult.reason}
                  </div>
                  <div className="text-xs mt-1">
                    已校验 {verifyResult.checked_entries} 条记录
                    {verifyResult.head_hash
                      ? ` · 链头哈希 ${verifyResult.head_hash.slice(0, 16)}…`
                      : ""}
                  </div>
                </div>
              )}

              <div className="space-y-1.5 pt-2">
                {auditEntries.length === 0 ? (
                  <p className="wv-meta">暂无审计链记录。</p>
                ) : (
                  auditEntries.map((entry) => (
                    <div
                      key={entry.id}
                      className="rounded-lg border border-[var(--wv-border)] px-3 py-2 text-xs flex flex-wrap justify-between gap-2"
                    >
                      <span className="font-medium text-[#101f38]">
                        #{entry.id} {entry.action} · {entry.resource_type}/{entry.resource_id}
                      </span>
                      <span className="wv-meta font-mono">
                        hash:{entry.entry_hash} · {entry.created_at.slice(0, 19)}
                      </span>
                    </div>
                  ))
                )}
              </div>
            </section>

            <section className="rounded-2xl border border-[var(--wv-border)] bg-white p-5 space-y-3">
              <div className="flex items-center gap-2 font-semibold text-[#101f38]">
                <Database className="w-4 h-4 text-[var(--wv-accent)]" />
                版本化数据库迁移记录（schema_migrations）
              </div>
              <div className="space-y-1.5">
                {migrations.map((m) => (
                  <div
                    key={m.version}
                    className="rounded-lg bg-[#f8f9fc] px-3 py-2 text-xs flex flex-wrap justify-between gap-2"
                  >
                    <span className="font-medium text-[#101f38]">
                      v{m.version} · {m.name}
                    </span>
                    <span className="wv-meta font-mono">
                      sha256:{m.checksum} · {m.applied_at.slice(0, 19)}
                    </span>
                  </div>
                ))}
              </div>
            </section>
          </div>
        )}
      </div>
    </main>
  );
}
