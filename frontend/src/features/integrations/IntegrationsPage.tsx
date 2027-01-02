import { useEffect, useMemo, useState, type FormEvent } from "react";
import {
  CheckCircle2,
  Database,
  Eye,
  KeyRound,
  Lock,
  MessageSquareShare,
  PauseCircle,
  Play,
  Trash2,
} from "lucide-react";
import { ApiError } from "../../lib/api";
import type { SpaceSummary, UserProfile } from "../../types";
import { agentsApi, type AgentItem } from "../agents/api";
import {
  integrationsApi,
  type ApiKeyItem,
  type ChannelItem,
  type SourcePreviewResult,
  type SyncSourceItem,
  type SyncTrackedEntry,
} from "./api";
import { WebImportPanel } from "./WebImportPanel";

interface IntegrationsPageProps {
  user: UserProfile;
  spaces: SpaceSummary[];
}

const CONNECTOR_LABELS: Record<SyncSourceItem["connector_kind"], string> = {
  "feishu-wiki": "飞书知识库",
  "feishu-drive": "飞书云盘",
  confluence: "Confluence Cloud",
  gitlab: "GitLab 仓库",
};

const CHANNEL_LABELS: Record<ChannelItem["channel_type"], string> = {
  web_embed: "网页嵌入浮窗",
  wecom_bot: "企业微信机器人",
  feishu_bot: "飞书机器人",
};

export function IntegrationsPage({ user, spaces }: IntegrationsPageProps) {
  const isAdmin = user.system_role === "admin";
  const manageableSpaces = useMemo(
    () => spaces.filter((s) => isAdmin || s.user_role === "manager"),
    [spaces, isAdmin],
  );
  const canAccess = manageableSpaces.length > 0 || isAdmin;

  const [subTab, setSubTab] = useState<"sources" | "keys" | "channels">("sources");
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(
    null,
  );

  // 数据源状态
  const [sources, setSources] = useState<SyncSourceItem[]>([]);
  const [loadingSources, setLoadingSources] = useState(true);
  const [srcKb, setSrcKb] = useState(manageableSpaces[0]?.kb_id ?? "");
  const [srcName, setSrcName] = useState("");
  const [srcKind, setSrcKind] = useState<SyncSourceItem["connector_kind"]>("gitlab");
  const [srcHost, setSrcHost] = useState("");
  const [srcRoot, setSrcRoot] = useState("");
  const [srcRef, setSrcRef] = useState("main");
  const [srcFolder, setSrcFolder] = useState("");
  const [srcAlias, setSrcAlias] = useState("DEFAULT");
  const [srcPolicy, setSrcPolicy] = useState<"retain" | "quarantine">("retain");
  const [srcScheduleSec, setSrcScheduleSec] = useState(0);
  const [previewData, setPreviewData] = useState<SourcePreviewResult | null>(null);
  const [trackedItems, setTrackedItems] = useState<{
    sourceId: string;
    items: SyncTrackedEntry[];
  } | null>(null);
  const [busySourceId, setBusySourceId] = useState<string | null>(null);

  // API Key 状态
  const [apiKeys, setApiKeys] = useState<ApiKeyItem[]>([]);
  const [agents, setAgents] = useState<AgentItem[]>([]);
  const [keyName, setKeyName] = useState("");
  const [keyKbId, setKeyKbId] = useState(manageableSpaces[0]?.kb_id ?? "");
  const [keyAgentId, setKeyAgentId] = useState("");
  const [keyExpDays, setKeyExpDays] = useState(30);
  const [newlyCreatedKey, setNewlyCreatedKey] = useState<string | null>(null);
  const [keyTestQuery, setKeyTestQuery] = useState("");
  const [keyTestResult, setKeyTestResult] = useState<{
    answer: string;
    citations: number;
    elapsed_ms: number;
  } | null>(null);
  const [testingKey, setTestingKey] = useState(false);

  // 企业渠道状态
  const [channels, setChannels] = useState<ChannelItem[]>([]);
  const [chnType, setChnType] = useState<ChannelItem["channel_type"]>("web_embed");
  const [chnName, setChnName] = useState("");
  const [chnAgentId, setChnAgentId] = useState("");
  const [chnKbId, setChnKbId] = useState(manageableSpaces[0]?.kb_id ?? "");
  const [chnAlias, setChnAlias] = useState("");
  const [chnAnon, setChnAnon] = useState(true);
  const [sandboxChannelId, setSandboxChannelId] = useState<string | null>(null);
  const [sandboxQuery, setSandboxQuery] = useState("");
  const [sandboxResult, setSandboxResult] = useState<{
    answer: string;
    citations: Array<{ doc_title: string; clause_code: string; download_allowed: boolean }>;
  } | null>(null);
  const [runningSandbox, setRunningSandbox] = useState(false);

  async function loadAll() {
    if (!canAccess) {
      setLoadingSources(false);
      return;
    }
    setLoadingSources(true);
    try {
      const [srcList, keyList, agtList] = await Promise.all([
        integrationsApi.listSources(),
        integrationsApi.listApiKeys(),
        agentsApi.listAgents().catch(() => []),
      ]);
      setSources(srcList);
      setApiKeys(keyList);
      setAgents(agtList);
      if (isAdmin) {
        setChannels(await integrationsApi.listChannels());
      }
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "加载数据源与渠道配置失败",
      });
    } finally {
      setLoadingSources(false);
    }
  }

  useEffect(() => {
    void loadAll();
  }, [user.user_id]);

  if (!canAccess) {
    return (
      <main className="flex-1 flex items-center justify-center p-8 bg-[var(--wv-bg)]">
        <div className="max-w-md rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-6 text-center space-y-2">
          <Lock className="w-6 h-6 text-[var(--wv-ink-muted)] mx-auto" />
          <h1 className="wv-heading">需要知识库管理权限</h1>
          <p className="wv-meta">仅管理员可查看和配置外部数据源、API Key 与企业渠道。</p>
        </div>
      </main>
    );
  }

  async function handleCreateSource(e: FormEvent) {
    e.preventDefault();
    if (!srcKb || !srcName.trim() || !srcRoot.trim()) {
      setNotice({ kind: "err", text: "请填写目标库、来源名称与读取范围标识" });
      return;
    }
    try {
      await integrationsApi.createSource({
        kb_id: srcKb,
        name: srcName.trim(),
        connector_kind: srcKind,
        host: srcHost.trim(),
        root_id: srcRoot.trim(),
        branch_ref: srcRef.trim() || "main",
        folder_path: srcFolder.trim(),
        credential_alias: srcAlias.trim() || "DEFAULT",
        delete_policy: srcPolicy,
        schedule_interval_sec: srcScheduleSec,
      });
      setSrcName("");
      setSrcRoot("");
      setNotice({ kind: "ok", text: "已保存数据源配置，可先点击「测试」或「预读」确认范围。" });
      await loadAll();
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "创建数据源失败",
      });
    }
  }

  async function handleCreateKey(e: FormEvent) {
    e.preventDefault();
    if (!keyName.trim() || !keyKbId) return;
    try {
      const created = await integrationsApi.createApiKey({
        name: keyName.trim(),
        kb_ids: [keyKbId],
        agent_id: keyAgentId || null,
        expires_days: keyExpDays,
      });
      setKeyName("");
      setNewlyCreatedKey(created.raw_key ?? null);
      setApiKeys(await integrationsApi.listApiKeys());
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "创建 API Key 失败",
      });
    }
  }

  async function handleCreateChannel(e: FormEvent) {
    e.preventDefault();
    if (!chnName.trim() || !chnAgentId || !chnKbId) {
      setNotice({ kind: "err", text: "请填写渠道名称并绑定业务助手与知识库" });
      return;
    }
    try {
      await integrationsApi.createChannel({
        channel_type: chnType,
        name: chnName.trim(),
        agent_id: chnAgentId,
        kb_ids: [chnKbId],
        secret_alias: chnAlias.trim(),
        allow_anonymous: chnType === "web_embed" ? chnAnon : false,
      });
      setChnName("");
      setChannels(await integrationsApi.listChannels());
      setNotice({ kind: "ok", text: "已创建企业渠道绑定（未向任何外部群主动发消息）。" });
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "创建渠道失败",
      });
    }
  }

  return (
    <main className="flex-1 overflow-y-auto bg-[var(--wv-bg)]">
      <div className="max-w-5xl mx-auto px-5 sm:px-8 py-6 space-y-6">
        <header className="border-b border-[var(--wv-border)] pb-0 space-y-1">
          <h1 className="wv-title">数据源与企业渠道</h1>
          <p className="wv-meta">
            统一管理飞书/Confluence/GitLab 同步源、作用域 API Key 与企业机器人渠道；所有密钥均通过服务端别名读取，不落库明文。
          </p>

          <nav aria-label="数据源与渠道栏目" className="flex items-center gap-6 pt-4 overflow-x-auto">
            <button
              type="button"
              onClick={() => setSubTab("sources")}
              className={`pb-3 shrink-0 text-[length:var(--wv-ui)] border-b-2 cursor-pointer ${
                subTab === "sources"
                  ? "border-[var(--wv-accent)] text-[var(--wv-accent)] font-medium"
                  : "border-transparent text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
              }`}
            >
              数据源中心
            </button>
            <button
              type="button"
              onClick={() => setSubTab("keys")}
              className={`pb-3 shrink-0 text-[length:var(--wv-ui)] border-b-2 cursor-pointer ${
                subTab === "keys"
                  ? "border-[var(--wv-accent)] text-[var(--wv-accent)] font-medium"
                  : "border-transparent text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
              }`}
            >
              开放 API Key
            </button>
            {isAdmin && (
              <button
                type="button"
                onClick={() => setSubTab("channels")}
                className={`pb-3 shrink-0 text-[length:var(--wv-ui)] border-b-2 cursor-pointer ${
                  subTab === "channels"
                    ? "border-[var(--wv-accent)] text-[var(--wv-accent)] font-medium"
                    : "border-transparent text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
                }`}
              >
                企业渠道与嵌入
              </button>
            )}
          </nav>
        </header>

        {notice && (
          <div
            role="status"
            className={`rounded-xl border px-4 py-3 text-[length:var(--wv-ui)] flex items-center justify-between gap-3 ${
              notice.kind === "ok"
                ? "bg-[var(--wv-accent-soft)] border-[var(--wv-accent-border)] text-[var(--wv-ink)]"
                : "bg-[var(--wv-danger-soft)] border-[var(--wv-danger-border)] text-[var(--wv-danger)]"
            }`}
          >
            <span>{notice.text}</span>
            <button
              type="button"
              onClick={() => setNotice(null)}
              className="wv-meta underline cursor-pointer"
            >
              知道了
            </button>
          </div>
        )}

        {/* Tab 1: 数据源中心（N61 & N63） */}
        {subTab === "sources" && (
          <div className="space-y-6">
            <form
              onSubmit={handleCreateSource}
              className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-5 space-y-4"
            >
              <div className="flex items-center gap-2">
                <Database className="w-4 h-4 text-[var(--wv-accent)]" />
                <h2 className="wv-heading">添加外部数据源</h2>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <select
                  aria-label="目标知识库"
                  value={srcKb}
                  onChange={(e) => setSrcKb(e.target.value)}
                  className="wv-input px-3 py-1.5"
                >
                  {manageableSpaces.map((s) => (
                    <option key={s.kb_id} value={s.kb_id}>
                      {s.name}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="连接器类型"
                  value={srcKind}
                  onChange={(e) =>
                    setSrcKind(e.target.value as SyncSourceItem["connector_kind"])
                  }
                  className="wv-input px-3 py-1.5"
                >
                  <option value="gitlab">GitLab 仓库</option>
                  <option value="confluence">Confluence Cloud</option>
                  <option value="feishu-wiki">飞书知识库</option>
                  <option value="feishu-drive">飞书云盘</option>
                </select>
                <input
                  type="text"
                  value={srcName}
                  onChange={(e) => setSrcName(e.target.value)}
                  placeholder="数据源名称（如：研发文档仓）"
                  className="wv-input px-3 py-1.5"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <input
                  type="text"
                  value={srcRoot}
                  onChange={(e) => setSrcRoot(e.target.value)}
                  placeholder="空间 ID / 目录 token / GitLab 项目"
                  className="wv-input px-3 py-1.5"
                />
                <input
                  type="text"
                  value={srcHost}
                  onChange={(e) => setSrcHost(e.target.value)}
                  placeholder="站点根地址（飞书可留空）"
                  className="wv-input px-3 py-1.5"
                />
                <input
                  type="text"
                  value={srcAlias}
                  onChange={(e) => setSrcAlias(e.target.value)}
                  placeholder="服务端凭据别名（默认 DEFAULT）"
                  className="wv-input px-3 py-1.5"
                />
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-3">
                  {srcKind === "gitlab" && (
                    <>
                      <input
                        type="text"
                        value={srcRef}
                        onChange={(e) => setSrcRef(e.target.value)}
                        placeholder="分支（main）"
                        className="wv-input w-28 px-3 py-1.5"
                      />
                      <input
                        type="text"
                        value={srcFolder}
                        onChange={(e) => setSrcFolder(e.target.value)}
                        placeholder="子目录（可选）"
                        className="wv-input w-40 px-3 py-1.5"
                      />
                    </>
                  )}
                  <select
                    aria-label="源端删除策略"
                    value={srcPolicy}
                    onChange={(e) =>
                      setSrcPolicy(e.target.value as "retain" | "quarantine")
                    }
                    className="wv-input px-3 py-1.5"
                  >
                    <option value="retain">源删默认保留本地副本并提示</option>
                    <option value="quarantine">源删先隔离、管理员确认后删除</option>
                  </select>
                  <select
                    aria-label="周期同步频率"
                    value={srcScheduleSec}
                    onChange={(e) => setSrcScheduleSec(Number(e.target.value))}
                    className="wv-input px-3 py-1.5"
                  >
                    <option value={0}>不自动周期调度</option>
                    <option value={3600}>每小时自动同步</option>
                    <option value={21600}>每 6 小时自动同步</option>
                    <option value={86400}>每 24 小时自动同步</option>
                  </select>
                </div>
                <button type="submit" className="wv-btn-primary">
                  保存数据源
                </button>
              </div>
            </form>

            {previewData && (
              <section
                aria-label="数据源预读结果"
                className="rounded-2xl border border-[var(--wv-accent-border)] bg-[var(--wv-surface-subtle)] p-4 space-y-2.5"
              >
                <div className="flex items-center justify-between">
                  <div className="text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]">
                    预读清单（仅统计不入库）：共 {previewData.found} 份文件
                  </div>
                  <button
                    type="button"
                    onClick={() => setPreviewData(null)}
                    className="wv-meta underline cursor-pointer"
                  >
                    关闭
                  </button>
                </div>
                <div className="rounded-xl border border-[var(--wv-border)] bg-white divide-y divide-[var(--wv-border)] max-h-52 overflow-y-auto">
                  {previewData.items.map((it) => (
                    <div
                      key={it.key}
                      className="px-3.5 py-2 flex items-center justify-between gap-2 wv-meta"
                    >
                      <span className="text-[var(--wv-ink)] truncate">{it.title}</span>
                      <span className="tabular-nums shrink-0">
                        {it.filename} · {it.size_bytes} B
                      </span>
                    </div>
                  ))}
                </div>
              </section>
            )}

            <WebImportPanel
              manageableSpaces={manageableSpaces}
              onNotice={setNotice}
            />

            <div className="space-y-3">
              {loadingSources ? (
                <div className="h-20 rounded-xl bg-[var(--wv-surface-subtle)] animate-pulse" />
              ) : sources.length === 0 ? (
                <div className="rounded-2xl border border-dashed border-[var(--wv-border-strong)] p-8 text-center wv-meta">
                  暂无外部数据源配置，可通过上方表单添加飞书、Confluence 或 GitLab 来源。
                </div>
              ) : (
                sources.map((src) => (
                  <div
                    key={src.source_id}
                    className="rounded-2xl border border-[var(--wv-border)] bg-white p-4 space-y-3"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="space-y-1 min-w-0">
                        <div className="flex flex-wrap items-center gap-2 text-[length:var(--wv-ui)]">
                          <span className="font-semibold text-[var(--wv-ink)]">
                            {src.name}
                          </span>
                          <span className="wv-meta text-[var(--wv-accent)]">
                            {CONNECTOR_LABELS[src.connector_kind]}
                          </span>
                          <span className="wv-meta">
                            {src.enabled ? "已启用" : "已暂停"}
                          </span>
                        </div>
                        <div className="wv-meta flex flex-wrap gap-x-2">
                          <span>范围：{src.root_id}</span>
                          <span>·</span>
                          <span>
                            凭据别名：{src.credential_alias}（
                            {src.has_credential ? "已检测到密钥" : "未配置密钥"}）
                          </span>
                          <span>·</span>
                          <span>最近状态：{src.last_status}</span>
                          {src.schedule_interval_sec >= 60 && (
                            <>
                              <span>·</span>
                              <span className="text-[var(--wv-accent)]">
                                周期：每 {Math.round(src.schedule_interval_sec / 60)} 分钟
                              </span>
                            </>
                          )}
                        </div>
                        {Object.keys(src.last_summary).length > 0 && (
                          <div className="wv-meta tabular-nums">
                            最近统计：发现 {src.last_summary.found ?? 0} · 新增{" "}
                            {src.last_summary.created ?? 0} · 更新{" "}
                            {src.last_summary.updated ?? 0} · 未变{" "}
                            {src.last_summary.unchanged ?? 0} · 保护人工编辑{" "}
                            {src.last_summary.skipped_local_edit ?? 0} · 失败{" "}
                            {src.last_summary.failed ?? 0}
                          </div>
                        )}
                        {src.last_error && (
                          <div className="wv-meta text-[var(--wv-danger)]">
                            错误：{src.last_error}
                          </div>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                        <button
                          type="button"
                          disabled={busySourceId === src.source_id}
                          onClick={async () => {
                            setBusySourceId(src.source_id);
                            try {
                              const res = await integrationsApi.testSource(src.source_id);
                              setNotice({
                                kind: res.ok ? "ok" : "err",
                                text: res.message,
                              });
                            } finally {
                              setBusySourceId(null);
                            }
                          }}
                          className="wv-btn-secondary min-h-[32px] px-2.5 py-1 text-[length:var(--wv-meta)]"
                        >
                          连接测试
                        </button>
                        <button
                          type="button"
                          disabled={busySourceId === src.source_id}
                          onClick={async () => {
                            setBusySourceId(src.source_id);
                            try {
                              const pv = await integrationsApi.previewSource(src.source_id);
                              setPreviewData(pv);
                            } catch (err) {
                              setNotice({
                                kind: "err",
                                text: err instanceof ApiError ? err.message : "预读失败",
                              });
                            } finally {
                              setBusySourceId(null);
                            }
                          }}
                          className="wv-btn-ghost px-2.5 py-1 text-[length:var(--wv-meta)]"
                        >
                          <Eye className="w-3.5 h-3.5" />
                          预读
                        </button>
                        <button
                          type="button"
                          disabled={busySourceId === src.source_id || !src.enabled}
                          onClick={async () => {
                            setBusySourceId(src.source_id);
                            try {
                              const job = await integrationsApi.triggerSync(src.source_id, true);
                              setNotice({
                                kind: job.status === "succeeded" ? "ok" : "err",
                                text:
                                  job.status === "succeeded"
                                    ? `同步任务 ${job.job_id} 执行成功`
                                    : `同步失败：${job.error_message || job.status}`,
                              });
                              await loadAll();
                            } finally {
                              setBusySourceId(null);
                            }
                          }}
                          className="wv-btn-primary min-h-[32px] px-3 py-1 text-[length:var(--wv-meta)]"
                        >
                          <Play className="w-3.5 h-3.5" />
                          立即同步
                        </button>
                        <button
                          type="button"
                          onClick={async () => {
                            const items = await integrationsApi.listSourceItems(src.source_id);
                            setTrackedItems({ sourceId: src.source_id, items });
                          }}
                          className="wv-btn-ghost px-2.5 py-1 text-[length:var(--wv-meta)]"
                        >
                          条目状态
                        </button>
                        <button
                          type="button"
                          onClick={async () => {
                            await integrationsApi.updateSource(src.source_id, {
                              enabled: !src.enabled,
                            });
                            await loadAll();
                          }}
                          className="wv-btn-ghost px-2 py-1 text-[length:var(--wv-meta)]"
                        >
                          <PauseCircle className="w-3.5 h-3.5" />
                          {src.enabled ? "暂停" : "启用"}
                        </button>
                      </div>
                    </div>

                    {trackedItems && trackedItems.sourceId === src.source_id && (
                      <div className="rounded-xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-3 space-y-2">
                        <div className="flex items-center justify-between wv-meta">
                          <span className="font-medium text-[var(--wv-ink)]">
                            同步条目明细（{trackedItems.items.length}）
                          </span>
                          <button
                            type="button"
                            onClick={() => setTrackedItems(null)}
                            className="underline cursor-pointer"
                          >
                            收起
                          </button>
                        </div>
                        {trackedItems.items.length === 0 ? (
                          <div className="wv-meta">暂无同步记录。</div>
                        ) : (
                          <div className="divide-y divide-[var(--wv-border)]">
                            {trackedItems.items.map((it) => (
                              <div
                                key={it.item_id}
                                className="py-2 flex flex-wrap items-center justify-between gap-2 wv-meta"
                              >
                                <div>
                                  <span className="font-medium text-[var(--wv-ink)]">
                                    {it.title}
                                  </span>{" "}
                                  <span>({it.state})</span>
                                  {it.last_error && (
                                    <div className="text-[var(--wv-warn)]">
                                      {it.last_error}
                                    </div>
                                  )}
                                </div>
                                {it.state === "quarantined" && (
                                  <button
                                    type="button"
                                    onClick={async () => {
                                      await integrationsApi.confirmQuarantinedDelete(
                                        src.source_id,
                                        it.item_id,
                                      );
                                      const next = await integrationsApi.listSourceItems(
                                        src.source_id,
                                      );
                                      setTrackedItems({ sourceId: src.source_id, items: next });
                                    }}
                                    className="wv-btn-secondary min-h-[28px] px-2.5 py-0.5 text-[var(--wv-danger)]"
                                  >
                                    确认删除隔离文档
                                  </button>
                                )}
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        )}

        {/* Tab 2: 作用域 API Key（N64） */}
        {subTab === "keys" && (
          <div className="space-y-5">
            {newlyCreatedKey && (
              <div
                role="status"
                className="rounded-xl border border-[var(--wv-accent-border)] bg-[var(--wv-accent-soft)] p-4 space-y-2.5"
              >
                <div className="flex items-center gap-2 text-[length:var(--wv-ui)] font-medium text-[var(--wv-accent)]">
                  <CheckCircle2 className="w-4 h-4" />
                  API Key 已创建（原值仅此一次显示，请立即妥善保存）
                </div>
                <code className="block rounded-lg bg-white border border-[var(--wv-border)] px-3 py-2 text-[13px] break-all">
                  {newlyCreatedKey}
                </code>
                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <input
                    type="text"
                    aria-label="本机 API Key 试跑问题"
                    value={keyTestQuery}
                    onChange={(e) => setKeyTestQuery(e.target.value)}
                    placeholder="输入一条问题，本机试跑 /api/v1/open/ask 验证作用域…"
                    className="wv-input flex-1 min-w-[200px] px-3 py-1.5"
                  />
                  <button
                    type="button"
                    disabled={testingKey || !keyTestQuery.trim()}
                    onClick={async () => {
                      setTestingKey(true);
                      setKeyTestResult(null);
                      try {
                        const res = await integrationsApi.sandboxOpenAsk(
                          newlyCreatedKey,
                          keyTestQuery.trim(),
                        );
                        setKeyTestResult({
                          answer: res.answer,
                          citations: res.citations.length,
                          elapsed_ms: res.elapsed_ms,
                        });
                      } catch (err) {
                        setNotice({
                          kind: "err",
                          text: err instanceof ApiError ? err.message : "本机试跑失败",
                        });
                      } finally {
                        setTestingKey(false);
                      }
                    }}
                    className="wv-btn-secondary min-h-[34px] px-3 py-1 text-[length:var(--wv-meta)]"
                  >
                    {testingKey ? "试跑中…" : "本机沙箱试跑"}
                  </button>
                </div>
                {keyTestResult && (
                  <div className="rounded-lg bg-white border border-[var(--wv-border)] p-3 space-y-1 wv-meta">
                    <div className="font-medium text-[var(--wv-ink)]">
                      试跑成功 · 命中 {keyTestResult.citations} 处引用 · {keyTestResult.elapsed_ms} ms
                    </div>
                    <p className="text-[var(--wv-ink-secondary)] line-clamp-3 whitespace-pre-wrap">
                      {keyTestResult.answer}
                    </p>
                  </div>
                )}
              </div>
            )}

            <form
              onSubmit={handleCreateKey}
              className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-5 grid grid-cols-1 sm:grid-cols-4 gap-3"
            >
              <input
                type="text"
                value={keyName}
                onChange={(e) => setKeyName(e.target.value)}
                placeholder="密钥用途名称"
                className="wv-input px-3 py-1.5"
              />
              <select
                aria-label="绑定知识库"
                value={keyKbId}
                onChange={(e) => setKeyKbId(e.target.value)}
                className="wv-input px-3 py-1.5"
              >
                {manageableSpaces.map((s) => (
                  <option key={s.kb_id} value={s.kb_id}>
                    {s.name}
                  </option>
                ))}
              </select>
              <select
                aria-label="绑定业务助手"
                value={keyAgentId}
                onChange={(e) => setKeyAgentId(e.target.value)}
                className="wv-input px-3 py-1.5"
              >
                <option value="">选择绑定助手…</option>
                {agents.map((a) => (
                  <option key={a.agent_id} value={a.agent_id}>
                    {a.name}
                  </option>
                ))}
              </select>
              <div className="flex gap-2">
                <input
                  type="number"
                  min={1}
                  max={365}
                  value={keyExpDays}
                  onChange={(e) => setKeyExpDays(Number(e.target.value))}
                  aria-label="有效天数"
                  className="wv-input w-20 px-2.5 py-1.5"
                />
                <button type="submit" className="wv-btn-primary flex-1">
                  生成 Key
                </button>
              </div>
            </form>

            <div className="rounded-xl border border-[var(--wv-border)] bg-white divide-y divide-[var(--wv-border)]">
              {apiKeys.length === 0 ? (
                <div className="p-6 text-center wv-meta">暂未创建开放 API Key。</div>
              ) : (
                apiKeys.map((k) => (
                  <div
                    key={k.key_id}
                    className="px-4 py-3 flex flex-wrap items-center justify-between gap-3"
                  >
                    <div className="space-y-0.5">
                      <div className="flex items-center gap-2 text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]">
                        <KeyRound className="w-4 h-4 text-[var(--wv-accent)]" />
                        <span>{k.name}</span>
                        <code className="wv-meta">{k.key_prefix}***</code>
                        {k.revoked_at && (
                          <span className="wv-meta text-[var(--wv-danger)]">已撤销</span>
                        )}
                      </div>
                      <div className="wv-meta">
                        限流 {k.rate_limit_rpm} 次/分 · 过期：{k.expires_at ? k.expires_at.slice(0, 10) : "不过期"}
                      </div>
                    </div>
                    {!k.revoked_at && (
                      <button
                        type="button"
                        onClick={async () => {
                          await integrationsApi.revokeApiKey(k.key_id);
                          setApiKeys(await integrationsApi.listApiKeys());
                        }}
                        className="wv-btn-ghost px-2.5 py-1 text-[var(--wv-danger)]"
                      >
                        撤销
                      </button>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        )}

        {/* Tab 3: 企业渠道与网页嵌入（N64，仅管理员） */}
        {subTab === "channels" && isAdmin && (
          <div className="space-y-5">
            <form
              onSubmit={handleCreateChannel}
              className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-5 space-y-3"
            >
              <div className="flex items-center gap-2">
                <MessageSquareShare className="w-4 h-4 text-[var(--wv-accent)]" />
                <h2 className="wv-heading">绑定企业机器人或网页嵌入</h2>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
                <select
                  aria-label="渠道类型"
                  value={chnType}
                  onChange={(e) =>
                    setChnType(e.target.value as ChannelItem["channel_type"])
                  }
                  className="wv-input px-3 py-1.5"
                >
                  <option value="web_embed">网页嵌入浮窗</option>
                  <option value="wecom_bot">企业微信机器人</option>
                  <option value="feishu_bot">飞书机器人</option>
                </select>
                <input
                  type="text"
                  value={chnName}
                  onChange={(e) => setChnName(e.target.value)}
                  placeholder="渠道名称"
                  className="wv-input px-3 py-1.5"
                />
                <select
                  aria-label="渠道绑定助手"
                  value={chnAgentId}
                  onChange={(e) => setChnAgentId(e.target.value)}
                  className="wv-input px-3 py-1.5"
                >
                  <option value="">选择助手…</option>
                  {agents.map((a) => (
                    <option key={a.agent_id} value={a.agent_id}>
                      {a.name}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="渠道限定知识库"
                  value={chnKbId}
                  onChange={(e) => setChnKbId(e.target.value)}
                  className="wv-input px-3 py-1.5"
                >
                  {manageableSpaces.map((s) => (
                    <option key={s.kb_id} value={s.kb_id}>
                      {s.name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-3">
                  <input
                    type="text"
                    value={chnAlias}
                    onChange={(e) => setChnAlias(e.target.value)}
                    placeholder="回调验签密钥别名（如 WECOM_BOT）"
                    className="wv-input w-64 px-3 py-1.5"
                  />
                  {chnType === "web_embed" && (
                    <label className="inline-flex items-center gap-1.5 wv-meta cursor-pointer">
                      <input
                        type="checkbox"
                        checked={chnAnon}
                        onChange={(e) => setChnAnon(e.target.checked)}
                        className="accent-[var(--wv-accent)]"
                      />
                      允许匿名只读咨询（禁止下载原文件）
                    </label>
                  )}
                </div>
                <button type="submit" className="wv-btn-primary">
                  创建渠道绑定
                </button>
              </div>
            </form>

            <div className="rounded-xl border border-[var(--wv-border)] bg-white divide-y divide-[var(--wv-border)]">
              {channels.length === 0 ? (
                <div className="p-6 text-center wv-meta">暂未配置企业渠道。</div>
              ) : (
                channels.map((ch) => (
                  <div
                    key={ch.channel_id}
                    className="px-4 py-3.5 flex flex-wrap items-center justify-between gap-3"
                  >
                    <div className="space-y-0.5">
                      <div className="flex flex-wrap items-center gap-2 text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]">
                        <span>{ch.name}</span>
                        <span className="wv-meta text-[var(--wv-accent)]">
                          {CHANNEL_LABELS[ch.channel_type]}
                        </span>
                        <span className="wv-meta">{ch.enabled ? "已启用" : "已停用"}</span>
                      </div>
                      <div className="wv-meta">
                        回调入口：
                        {ch.channel_type === "web_embed"
                          ? `/api/v1/channels/${ch.channel_id}/embed/ask`
                          : ch.channel_type === "wecom_bot"
                            ? `/api/v1/channels/${ch.channel_id}/webhook/wecom`
                            : `/api/v1/channels/${ch.channel_id}/webhook/feishu`}
                        {ch.secret_alias
                          ? ` · 验签别名：${ch.secret_alias}（${ch.has_secret ? "已配" : "未配"}）`
                          : ""}
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      {ch.channel_type === "web_embed" && ch.allow_anonymous && ch.enabled && (
                        <button
                          type="button"
                          onClick={() => {
                            setSandboxChannelId((prev) =>
                              prev === ch.channel_id ? null : ch.channel_id,
                            );
                            setSandboxResult(null);
                          }}
                          className="wv-btn-secondary min-h-[30px] px-2.5 py-0.5 text-[length:var(--wv-meta)]"
                        >
                          本地沙箱试测
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={async () => {
                          await integrationsApi.toggleChannel(ch.channel_id, !ch.enabled);
                          setChannels(await integrationsApi.listChannels());
                        }}
                        className="wv-btn-ghost px-2.5 py-1 text-[length:var(--wv-meta)] text-[var(--wv-accent)]"
                      >
                        {ch.enabled ? "停用" : "启用"}
                      </button>
                      <button
                        type="button"
                        onClick={async () => {
                          await integrationsApi.deleteChannel(ch.channel_id);
                          setChannels(await integrationsApi.listChannels());
                        }}
                        className="wv-btn-ghost px-2 py-1 text-[var(--wv-danger)]"
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>

            {sandboxChannelId && (
              <section
                aria-label="网页嵌入本地沙箱试测"
                className="rounded-2xl border border-[var(--wv-accent-border)] bg-[var(--wv-surface-subtle)] p-4 space-y-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]">
                    本地沙箱试测（仅请求本机 /embed/ask，绝不外发消息）
                  </div>
                  <button
                    type="button"
                    onClick={() => setSandboxChannelId(null)}
                    className="wv-meta underline cursor-pointer"
                  >
                    关闭
                  </button>
                </div>
                <div className="flex flex-wrap gap-2">
                  <input
                    type="text"
                    aria-label="渠道沙箱试测问题"
                    value={sandboxQuery}
                    onChange={(e) => setSandboxQuery(e.target.value)}
                    placeholder="输入匿名访客提问，验证范围锁定与禁止原文件下载…"
                    className="wv-input flex-1 min-w-[200px] px-3 py-1.5"
                  />
                  <button
                    type="button"
                    disabled={runningSandbox || !sandboxQuery.trim()}
                    onClick={async () => {
                      setRunningSandbox(true);
                      setSandboxResult(null);
                      try {
                        const res = await integrationsApi.sandboxEmbedAsk(
                          sandboxChannelId,
                          sandboxQuery.trim(),
                        );
                        setSandboxResult({
                          answer: res.answer,
                          citations: res.citations,
                        });
                      } catch (err) {
                        setNotice({
                          kind: "err",
                          text: err instanceof ApiError ? err.message : "渠道试测失败",
                        });
                      } finally {
                        setRunningSandbox(false);
                      }
                    }}
                    className="wv-btn-primary"
                  >
                    {runningSandbox ? "试测中…" : "发送本机试测"}
                  </button>
                </div>
                {sandboxResult && (
                  <div className="rounded-xl bg-white border border-[var(--wv-border)] p-3.5 space-y-2 wv-meta">
                    <p className="text-[var(--wv-ink)] whitespace-pre-wrap">
                      {sandboxResult.answer}
                    </p>
                    {sandboxResult.citations.length > 0 && (
                      <div className="flex flex-wrap gap-2 pt-1 border-t border-[var(--wv-border)]">
                        {sandboxResult.citations.map((c, idx) => (
                          <span
                            key={idx}
                            className="px-2 py-0.5 rounded bg-[var(--wv-surface-subtle)] text-[var(--wv-ink-secondary)]"
                          >
                            {c.doc_title}（{c.clause_code} ·{" "}
                            {c.download_allowed ? "可下载" : "匿名禁下载"}）
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </section>
            )}
          </div>
        )}
      </div>
    </main>
  );
}
