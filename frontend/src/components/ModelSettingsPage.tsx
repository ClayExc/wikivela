import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Cpu,
  Database,
  KeyRound,
  PlugZap,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { faqApi, type RerankSettings } from "../features/faq/api";
import type {
  ModelProbe,
  ModelProvider,
  ModelSettings,
  UserProfile,
} from "../types";

interface ModelSettingsPageProps {
  user: UserProfile;
  onBackLibraries: () => void;
  onSettingsChanged: () => Promise<void>;
}

const PROBE_TTL_MS = 5 * 60 * 1000;

function providerLabel(name: string): string {
  const map: Record<string, string> = {
    openai: "OpenAI",
    deepseek: "DeepSeek",
    qwen: "Qwen（通义千问）",
    zhipu: "智谱 GLM",
    hunyuan: "腾讯混元",
    gemini: "Google Gemini",
    minimax: "MiniMax",
    nvidia: "NVIDIA NIM",
    ollama: "Ollama（本地）",
    litellm: "LiteLLM 网关",
    custom: "自定义 OpenAI 兼容服务",
  };
  return map[name.toLowerCase()] ?? name;
}

export function ModelSettingsPage({
  user,
  onBackLibraries,
  onSettingsChanged,
}: ModelSettingsPageProps) {
  const isAdmin = user.system_role === "admin";

  const [settings, setSettings] = useState<ModelSettings | null>(null);
  const [providers, setProviders] = useState<ModelProvider[]>([]);
  const [loading, setLoading] = useState(isAdmin);
  const [loadError, setLoadError] = useState<{
    status: number;
    message: string;
  } | null>(null);

  const [draftProvider, setDraftProvider] = useState("");
  const [draftModel, setDraftModel] = useState("");

  // 试连状态：严格绑定 (provider, model, revision)，编辑表单后立即作废，5 分钟后过期
  const [testing, setTesting] = useState(false);
  const [probe, setProbe] = useState<ModelProbe | null>(null);
  const [testedSignature, setTestedSignature] = useState<string | null>(null);
  const [probeExpiresAt, setProbeExpiresAt] = useState<number | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());

  const [activating, setActivating] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const [rerankCfg, setRerankCfg] = useState<RerankSettings | null>(null);
  const [rrBaseUrl, setRrBaseUrl] = useState("");
  const [rrModel, setRrModel] = useState("");
  const [rrTopN, setRrTopN] = useState(12);
  const [rrEnabled, setRrEnabled] = useState(false);
  const [rrRewrite, setRrRewrite] = useState(false);
  const [rrStatus, setRrStatus] = useState<string | null>(null);
  const [rrBusy, setRrBusy] = useState(false);
  const [actionBanner, setActionBanner] = useState<{
    kind: "ok" | "err" | "warn";
    title: string;
    detail?: string;
    needRefresh?: boolean;
  } | null>(null);

  const loadAll = useCallback(async () => {
    if (!isAdmin) return;
    setLoading(true);
    setLoadError(null);
    try {
      const [cur, list] = await Promise.all([
        api.getModelSettings(),
        api.listModelProviders(),
      ]);
      setSettings(cur);
      setProviders(list);
      const initialProvider =
        cur.provider ||
        list.find((p) => p.available)?.provider ||
        list[0]?.provider ||
        "";
      setDraftProvider(initialProvider);
      setDraftModel(cur.model || "");
      setProbe(null);
      setTestedSignature(null);
      setProbeExpiresAt(null);
      // 可选加载 v0.8 Reranker 与查询改写配置（老测试环境返回 404 时静默忽略）
      faqApi
        .getRerankSettings()
        .then((rr) => {
          setRerankCfg(rr);
          setRrBaseUrl(rr.base_url);
          setRrModel(rr.model);
          setRrTopN(rr.top_n);
          setRrEnabled(rr.enabled);
          setRrRewrite(rr.enable_query_rewrite);
        })
        .catch(() => setRerankCfg(null));
    } catch (err) {
      if (err instanceof ApiError) {
        setLoadError({ status: err.status, message: err.message });
      } else {
        setLoadError({
          status: 500,
          message: "无法连接到模型配置接口，请确认后端服务状态后重试。",
        });
      }
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  // 仅在存在有效试连凭证时按秒检查 5 分钟有效期，过期后立即停止计时
  useEffect(() => {
    if (!probeExpiresAt) return;
    if (Date.now() >= probeExpiresAt) {
      setNowMs(Date.now());
      return;
    }
    const timer = window.setInterval(() => {
      const t = Date.now();
      setNowMs(t);
      if (t >= probeExpiresAt) {
        window.clearInterval(timer);
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [probeExpiresAt]);

  const selectedProvider = useMemo(
    () => providers.find((p) => p.provider === draftProvider) ?? null,
    [providers, draftProvider],
  );

  const currentSignature = settings
    ? `${draftProvider}::${draftModel.trim()}::${settings.revision}`
    : "";

  const probeRemainingSec = probeExpiresAt
    ? Math.max(0, Math.ceil((probeExpiresAt - nowMs) / 1000))
    : 0;
  const probeExpired = Boolean(
    probe?.ok &&
      probe.test_id &&
      testedSignature === currentSignature &&
      probeExpiresAt !== null &&
      nowMs >= probeExpiresAt,
  );
  const canActivate = Boolean(
    settings &&
      probe?.ok &&
      probe.test_id &&
      testedSignature === currentSignature &&
      !probeExpired &&
      !testing &&
      !activating &&
      !restoring,
  );

  function invalidateProbe() {
    setProbe(null);
    setTestedSignature(null);
    setProbeExpiresAt(null);
  }

  function handleProviderChange(nextProvider: string) {
    setDraftProvider(nextProvider);
    invalidateProbe();
    setActionBanner(null);
  }

  function handleModelChange(nextModel: string) {
    setDraftModel(nextModel);
    invalidateProbe();
    setActionBanner(null);
  }

  async function handleTestConnection(e: FormEvent) {
    e.preventDefault();
    if (!settings || !draftProvider || !draftModel.trim()) return;
    setTesting(true);
    setActionBanner(null);
    invalidateProbe();

    const sig = `${draftProvider}::${draftModel.trim()}::${settings.revision}`;
    try {
      const res = await api.testModel({
        provider: draftProvider,
        model: draftModel.trim(),
        revision: settings.revision,
      });
      setProbe(res);
      if (res.ok && res.test_id) {
        const now = Date.now();
        setNowMs(now);
        setTestedSignature(sig);
        setProbeExpiresAt(now + PROBE_TTL_MS);
      } else {
        setActionBanner({
          kind: "err",
          title: "试连未通过，当前生效配置未受影响",
          detail:
            res.message ||
            "请核对模型名称、目标地址及服务端密钥配置后重新试连。",
        });
      }
    } catch (err) {
      const status = err instanceof ApiError ? err.status : 500;
      const msg =
        err instanceof ApiError
          ? err.message
          : "试连请求失败，请检查网络连接或后端日志后重试。";
      setActionBanner({
        kind: "err",
        title:
          status === 409
            ? "配置版本已变化，请先刷新最新配置再试连"
            : "试连失败，当前生效配置未受影响",
        detail: msg,
        needRefresh: status === 409,
      });
    } finally {
      setTesting(false);
    }
  }

  async function handleActivate() {
    if (!settings || !canActivate || !probe?.test_id) return;
    setActivating(true);
    setActionBanner(null);
    try {
      const updated = await api.activateModel({
        provider: draftProvider,
        model: draftModel.trim(),
        revision: settings.revision,
        test_id: probe.test_id,
      });
      setSettings(updated);
      setDraftProvider(updated.provider || draftProvider);
      setDraftModel(updated.model || draftModel.trim());
      invalidateProbe();
      setActionBanner({
        kind: "ok",
        title: "已启用新的对话模型配置",
        detail: `当前服务：${providerLabel(updated.provider)} / ${updated.model}。新对话将按该配置生成带引用回答。`,
      });
      await onSettingsChanged();
    } catch (err) {
      const status = err instanceof ApiError ? err.status : 500;
      const msg =
        err instanceof ApiError
          ? err.message
          : "启用配置失败，原有配置仍继续服务。";
      invalidateProbe();
      setActionBanner({
        kind: "err",
        title:
          status === 409
            ? "配置已被其他操作更新，原配置保持不变"
            : "启用失败，原配置继续服务",
        detail: msg,
        needRefresh: status === 409,
      });
    } finally {
      setActivating(false);
    }
  }

  async function handleRestore() {
    if (!settings || !settings.can_restore) return;
    setRestoring(true);
    setActionBanner(null);
    try {
      const restored = await api.restoreModel(settings.revision);
      setSettings(restored);
      setDraftProvider(restored.provider || "");
      setDraftModel(restored.model || "");
      invalidateProbe();
      setActionBanner({
        kind: "ok",
        title: "已恢复上一次有效配置",
        detail: restored.configured
          ? `已切回 ${providerLabel(restored.provider)} / ${restored.model}。`
          : "已切回未配置对话模型的本地检索预览模式。",
      });
      await onSettingsChanged();
    } catch (err) {
      const status = err instanceof ApiError ? err.status : 500;
      setActionBanner({
        kind: "err",
        title:
          status === 409
            ? "配置版本已变化，请刷新后再尝试恢复"
            : "恢复上次配置失败",
        detail:
          err instanceof ApiError ? err.message : "请刷新页面确认当前配置状态。",
        needRefresh: status === 409,
      });
    } finally {
      setRestoring(false);
    }
  }

  // 非系统管理员严格阻断，不暴露供应商、目标地址或运维细节
  if (!isAdmin) {
    return (
      <main className="flex-1 overflow-y-auto bg-[var(--wv-bg)]">
        <div className="max-w-3xl mx-auto px-5 sm:px-8 py-12">
          <div className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-8 text-center space-y-4">
            <div className="w-11 h-11 rounded-2xl bg-[var(--wv-danger-soft)] text-[var(--wv-danger)] flex items-center justify-center mx-auto">
              <ShieldAlert className="w-5 h-5" />
            </div>
            <h1 className="wv-heading">仅系统管理员可管理模型设置</h1>
            <p className="wv-ui text-[var(--wv-ink-muted)] max-w-md mx-auto">
              您当前账号为普通成员，无需配置模型参数。可以直接前往知识库查阅文档或在对话页提问。
            </p>
            <button
              type="button"
              onClick={onBackLibraries}
              className="wv-btn-primary"
            >
              <ArrowLeft className="w-4 h-4" />
              返回知识库
            </button>
          </div>
        </div>
      </main>
    );
  }

  const remainingMin = Math.floor(probeRemainingSec / 60);
  const remainingSecPart = probeRemainingSec % 60;

  return (
    <main className="flex-1 overflow-y-auto bg-[var(--wv-bg)]">
      <div className="max-w-4xl mx-auto px-5 sm:px-8 py-7 sm:py-9 space-y-8">
        {/* 顶栏 */}
        <header className="flex flex-wrap items-center justify-between gap-4 pb-5 border-b border-[var(--wv-border)]">
          <div className="space-y-1">
            <h1 className="wv-title">模型设置</h1>
            <p className="wv-meta">
              部署级单一对话模型配置；密钥仅在服务端预配，网页端不收集、不回显明文密钥。
            </p>
          </div>
          <button
            type="button"
            onClick={() => void loadAll()}
            disabled={loading}
            className="wv-btn-secondary"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
            刷新状态
          </button>
        </header>

        {/* 加载状态 */}
        {loading && !settings && (
          <div aria-busy="true" className="space-y-4">
            <div className="h-32 rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] animate-pulse" />
            <div className="h-56 rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] animate-pulse" />
          </div>
        )}

        {/* 接口未接通或加载失败（保留未验证状态，不伪造配置） */}
        {loadError && !loading && (
          <section
            role="alert"
            className="rounded-2xl border border-[var(--wv-danger-border)] bg-[var(--wv-danger-soft)] p-6 space-y-3"
          >
            <div className="flex items-center gap-2 text-[var(--wv-danger)] font-semibold text-[length:var(--wv-heading)]">
              <AlertTriangle className="w-5 h-5 shrink-0" />
              {loadError.status === 404 || loadError.status === 501
                ? "模型配置接口尚未接通（未验证）"
                : loadError.status === 403
                  ? "无权读取模型配置"
                  : "读取模型设置失败"}
            </div>
            <p className="wv-ui text-[var(--wv-ink-secondary)]">
              {loadError.status === 404 || loadError.status === 501
                ? "当前后端尚未提供 /api/v1/models/settings 接口，原有本地检索预览与知识库功能仍可正常使用。"
                : loadError.message}
            </p>
            <div className="flex flex-wrap items-center gap-2.5 pt-1">
              <button
                type="button"
                onClick={() => void loadAll()}
                className="wv-btn-secondary"
              >
                <RefreshCw className="w-4 h-4" />
                重新检查
              </button>
              <button
                type="button"
                onClick={onBackLibraries}
                className="wv-btn-ghost"
              >
                返回知识库
              </button>
            </div>
          </section>
        )}

        {settings && !loadError && (
          <>
            {/* 全局操作反馈条 */}
            {actionBanner && (
              <div
                role={actionBanner.kind === "err" ? "alert" : "status"}
                className={`rounded-2xl border px-4 py-3.5 flex flex-wrap items-start justify-between gap-3 ${
                  actionBanner.kind === "ok"
                    ? "bg-[var(--wv-accent-soft)] border-[var(--wv-accent-border)] text-[var(--wv-ink)]"
                    : actionBanner.kind === "warn"
                      ? "bg-[var(--wv-warn-soft)] border-[var(--wv-warn-border)] text-[var(--wv-warn)]"
                      : "bg-[var(--wv-danger-soft)] border-[var(--wv-danger-border)] text-[var(--wv-danger)]"
                }`}
              >
                <div className="space-y-0.5 min-w-0 flex-1">
                  <div className="font-medium text-[length:var(--wv-ui)]">
                    {actionBanner.title}
                  </div>
                  {actionBanner.detail && (
                    <div className="wv-meta text-current/90">
                      {actionBanner.detail}
                    </div>
                  )}
                </div>
                {actionBanner.needRefresh && (
                  <button
                    type="button"
                    onClick={() => void loadAll()}
                    className="wv-btn-secondary min-h-[34px] px-3 py-1 text-[length:var(--wv-meta)] shrink-0"
                  >
                    刷新最新配置
                  </button>
                )}
              </div>
            )}

            {/* 区块一：当前运行模式与生效配置 */}
            <section
              aria-label="当前生效配置"
              className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-5 sm:p-6 space-y-4"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="flex items-start gap-3">
                  <span className="w-10 h-10 rounded-xl bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] flex items-center justify-center shrink-0">
                    <Cpu className="w-5 h-5" />
                  </span>
                  <div className="space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="wv-heading">当前对话服务</h2>
                      <span
                        className={`text-[length:var(--wv-meta)] font-medium ${
                          settings.configured
                            ? "text-[var(--wv-accent)]"
                            : "text-[var(--wv-warn)]"
                        }`}
                      >
                        {settings.configured
                          ? "模型回答模式"
                          : "检索预览模式（未启用对话模型）"}
                      </span>
                    </div>
                    <p className="wv-meta">
                      {settings.configured
                        ? "问答将调用以下对话模型，并附带可核对的原文出处。"
                        : "当前仅展示检索到的原文摘录；下方试连通过并启用后即可切换为模型回答。"}
                    </p>
                  </div>
                </div>

                {settings.can_restore && (
                  <button
                    type="button"
                    disabled={restoring || testing || activating}
                    onClick={() => void handleRestore()}
                    className="wv-btn-secondary shrink-0"
                  >
                    <RotateCcw className="w-4 h-4" />
                    {restoring ? "正在恢复…" : "恢复上次配置"}
                  </button>
                )}
              </div>

              <dl className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 pt-3 border-t border-[var(--wv-border)]">
                <div className="space-y-0.5 min-w-0">
                  <dt className="wv-meta">服务商</dt>
                  <dd className="wv-ui font-medium truncate">
                    {settings.provider ? providerLabel(settings.provider) : "未配置"}
                  </dd>
                </div>
                <div className="space-y-0.5 min-w-0">
                  <dt className="wv-meta">模型 ID</dt>
                  <dd
                    title={settings.model || undefined}
                    className="wv-ui font-medium truncate font-mono"
                  >
                    {settings.model || "未设置"}
                  </dd>
                </div>
                <div className="space-y-0.5 min-w-0">
                  <dt className="wv-meta">配置来源</dt>
                  <dd className="wv-ui font-medium">
                    {settings.source === "workspace" ? "工作台配置" : "服务端环境变量"}
                    <span className="wv-meta ml-1.5 tabular-nums">
                      (r{settings.revision})
                    </span>
                  </dd>
                </div>
                <div className="space-y-0.5 min-w-0">
                  <dt className="wv-meta">服务端密钥</dt>
                  <dd
                    className={`wv-ui font-medium inline-flex items-center gap-1.5 ${
                      settings.has_key
                        ? "text-[var(--wv-accent)]"
                        : "text-[var(--wv-warn)]"
                    }`}
                  >
                    <KeyRound className="w-3.5 h-3.5 shrink-0" />
                    {settings.has_key ? "已预配（脱敏隐藏）" : "未检测到密钥"}
                  </dd>
                </div>
              </dl>

              {settings.base_url && (
                <div className="wv-meta break-all">
                  当前目标地址：<code className="text-[var(--wv-ink-secondary)]">{settings.base_url}</code>
                </div>
              )}
            </section>

            {/* 区块二：切换配置与试连启用 */}
            <section
              aria-label="配置与试连对话模型"
              className="space-y-5 pt-1"
            >
              <div className="space-y-1">
                <h2 className="wv-heading">切换对话模型并试连</h2>
                <p className="wv-meta">
                  点击「试连」会向所选服务目标发送一条固定短问题，可能产生少量调用费用。试连通过后 5 分钟内可启用；修改服务商或模型将自动作废本次试连结果。
                </p>
              </div>

              <form onSubmit={handleTestConnection} className="space-y-5">
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="space-y-1.5">
                    <label
                      htmlFor="wv-model-provider"
                      className="block wv-ui font-medium"
                    >
                      选择服务端允许的服务商
                    </label>
                    <select
                      id="wv-model-provider"
                      value={draftProvider}
                      onChange={(e) => handleProviderChange(e.target.value)}
                      disabled={providers.length === 0 || testing || activating}
                      className="wv-input w-full px-3.5 py-2"
                    >
                      {providers.length === 0 ? (
                        <option value="">暂无可用服务商预设</option>
                      ) : (
                        providers.map((p) => (
                          <option key={p.provider} value={p.provider}>
                            {providerLabel(p.provider)}
                            {p.has_key ? "（密钥就绪）" : "（未配密钥）"}
                          </option>
                        ))
                      )}
                    </select>
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="wv-model-id"
                      className="block wv-ui font-medium"
                    >
                      对话模型 ID
                    </label>
                    <input
                      id="wv-model-id"
                      type="text"
                      value={draftModel}
                      onChange={(e) => handleModelChange(e.target.value)}
                      disabled={testing || activating}
                      placeholder="例如：deepseek-chat、qwen-plus、gpt-4o-mini"
                      className="wv-input w-full px-3.5 py-2 font-mono"
                    />
                  </div>
                </div>

                {/* 所选目标详情与服务端凭据提示 */}
                {selectedProvider && (
                  <div className="rounded-xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] px-4 py-3 space-y-1.5">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-[length:var(--wv-meta)]">
                      <span className="text-[var(--wv-ink-secondary)] break-all">
                        目标地址：
                        <code className="text-[var(--wv-ink)]">
                          {selectedProvider.base_url || "由服务端环境变量指定"}
                        </code>
                      </span>
                      <span
                        className={`font-medium shrink-0 ${
                          selectedProvider.has_key && selectedProvider.available
                            ? "text-[var(--wv-accent)]"
                            : "text-[var(--wv-warn)]"
                        }`}
                      >
                        {selectedProvider.has_key && selectedProvider.available
                          ? "服务端凭据已就绪"
                          : "服务端未配置该服务商凭据"}
                      </span>
                    </div>
                    {(!selectedProvider.has_key || !selectedProvider.available) && (
                      <p className="wv-meta text-[var(--wv-warn)]">
                        请先在部署环境的 .env 或环境变量中为该服务商配置密钥并确认允许访问，网页端不支持明文输入密钥。
                      </p>
                    )}
                  </div>
                )}

                {/* 试连通过结果与 5 分钟倒计时 */}
                {probe?.ok && testedSignature === currentSignature && (
                  <div
                    role="status"
                    className={`rounded-xl border px-4 py-3 flex flex-wrap items-center justify-between gap-3 ${
                      probeExpired
                        ? "bg-[var(--wv-warn-soft)] border-[var(--wv-warn-border)] text-[var(--wv-warn)]"
                        : "bg-[var(--wv-accent-soft)] border-[var(--wv-accent-border)] text-[var(--wv-ink)]"
                    }`}
                  >
                    <div className="flex items-start gap-2.5 min-w-0">
                      <CheckCircle2
                        className={`w-4 h-4 mt-0.5 shrink-0 ${
                          probeExpired
                            ? "text-[var(--wv-warn)]"
                            : "text-[var(--wv-accent)]"
                        }`}
                      />
                      <div className="space-y-0.5">
                        <div className="wv-ui font-medium">
                          {probeExpired
                            ? "试连凭证已超过 5 分钟有效期，请重新试连"
                            : `试连通过 · 耗时 ${probe.latency_ms} ms`}
                        </div>
                        {probe.message && (
                          <div className="wv-meta text-current/85">
                            {probe.message}
                          </div>
                        )}
                      </div>
                    </div>
                    {!probeExpired && (
                      <span className="wv-meta tabular-nums shrink-0 font-medium text-[var(--wv-accent)]">
                        有效剩余 {remainingMin}:{String(remainingSecPart).padStart(2, "0")}
                      </span>
                    )}
                  </div>
                )}

                {/* 操作按钮：先试连，通过后再启用 */}
                <div className="flex flex-wrap items-center gap-3">
                  <button
                    type="submit"
                    disabled={
                      !draftProvider ||
                      !draftModel.trim() ||
                      testing ||
                      activating ||
                      restoring
                    }
                    className="wv-btn-secondary"
                  >
                    <PlugZap className="w-4 h-4" />
                    {testing ? "正在试连…" : "试连"}
                  </button>

                  <button
                    type="button"
                    disabled={!canActivate}
                    onClick={() => void handleActivate()}
                    className="wv-btn-primary"
                  >
                    {activating ? "正在启用…" : "启用配置"}
                  </button>

                  {!canActivate && !testing && (
                    <span className="wv-meta">
                      {probeExpired
                        ? "试连已过期，请重新点击「试连」"
                        : "修改配置后需先通过「试连」方可启用"}
                    </span>
                  )}
                </div>
              </form>
            </section>

            {/* 区块三：向量模型（本轮只读展示 + 不兼容告警） */}
            <section
              aria-label="向量模型状态"
              className="pt-6 border-t border-[var(--wv-border)] space-y-4"
            >
              <div className="flex items-start gap-3">
                <span className="w-9 h-9 rounded-xl bg-[var(--wv-surface-hover)] text-[var(--wv-ink-secondary)] flex items-center justify-center shrink-0">
                  <Database className="w-4 h-4" />
                </span>
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="wv-heading">向量模型（只读）</h2>
                    <span className="wv-meta">
                      {settings.embedding_remote ? "远程向量服务" : "本地向量计算"}
                    </span>
                  </div>
                  <p className="wv-meta">
                    本轮不提供在线切换向量模型与无损重建。如需更换向量编码器，请在环境变量中调整后新建知识库验证，避免混算不同编码器生成的向量。
                  </p>
                </div>
              </div>

              <dl className="grid grid-cols-1 sm:grid-cols-3 gap-4 rounded-xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4">
                <div className="space-y-0.5 min-w-0">
                  <dt className="wv-meta">向量后端</dt>
                  <dd className="wv-ui font-medium font-mono truncate">
                    {settings.embedding_backend}
                  </dd>
                </div>
                <div className="space-y-0.5 min-w-0">
                  <dt className="wv-meta">模型标识</dt>
                  <dd className="wv-ui font-medium font-mono truncate">
                    {settings.embedding_model || "本地字符向量"}
                  </dd>
                </div>
                <div className="space-y-0.5 min-w-0">
                  <dt className="wv-meta">不兼容分块数</dt>
                  <dd
                    className={`wv-ui font-medium tabular-nums ${
                      settings.incompatible_chunks > 0
                        ? "text-[var(--wv-warn)]"
                        : "text-[var(--wv-ink)]"
                    }`}
                  >
                    {settings.incompatible_chunks} 段
                  </dd>
                </div>
              </dl>

              {settings.incompatible_chunks > 0 && (
                <div
                  role="alert"
                  className="rounded-xl border border-[var(--wv-warn-border)] bg-[var(--wv-warn-soft)] px-4 py-3.5 space-y-1 text-[var(--wv-warn)]"
                >
                  <div className="flex items-center gap-2 font-medium text-[length:var(--wv-ui)]">
                    <AlertTriangle className="w-4 h-4 shrink-0" />
                    检测到 {settings.incompatible_chunks} 个已索引分块与当前向量编码器不兼容
                  </div>
                  <p className="wv-meta text-[var(--wv-warn)]">
                    不兼容分块不会与当前向量混算，相关查询可能降级为仅关键词召回。建议切回原向量配置，或在新知识库中重新导入资料验证。
                  </p>
                </div>
              )}
            </section>

            {/* 区块四：v0.8 可选 Reranker 精排与查询改写（默认关闭，不新增付费调用） */}
            {rerankCfg && (
              <section
                aria-label="精排与查询改写配置"
                className="pt-6 border-t border-[var(--wv-border)] space-y-4"
              >
                <div className="space-y-1">
                  <h2 className="wv-heading">Reranker 精排与查询改写（可选）</h2>
                  <p className="wv-meta">
                    默认关闭。密钥仅从服务端环境变量 <code>WIKIVELA_RERANK_API_KEY</code> 读取；精排超时或异常时自动回退 RRF 排序，不阻断问答。
                  </p>
                </div>
                <div className="rounded-xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 space-y-3">
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                    <input
                      value={rrBaseUrl}
                      onChange={(e) => setRrBaseUrl(e.target.value)}
                      placeholder="Rerank 服务地址（如 https://api.jina.ai/v1）"
                      className="wv-input px-3 py-2 text-sm bg-white"
                    />
                    <input
                      value={rrModel}
                      onChange={(e) => setRrModel(e.target.value)}
                      placeholder="模型名（如 BAAI/bge-reranker-v2-m3）"
                      className="wv-input px-3 py-2 text-sm bg-white"
                    />
                    <input
                      type="number"
                      min={2}
                      max={30}
                      value={rrTopN}
                      onChange={(e) => setRrTopN(Number(e.target.value) || 12)}
                      placeholder="候选上限 top_n"
                      className="wv-input px-3 py-2 text-sm bg-white"
                    />
                  </div>
                  <div className="flex flex-wrap items-center gap-5 text-sm text-[var(--wv-ink)]">
                    <label className="inline-flex items-center gap-2 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={rrEnabled}
                        onChange={(e) => setRrEnabled(e.target.checked)}
                      />
                      启用 Reranker 精排
                    </label>
                    <label className="inline-flex items-center gap-2 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={rrRewrite}
                        onChange={(e) => setRrRewrite(e.target.checked)}
                      />
                      启用歧义短追问查询改写（仅模型开启时生效，保留数字/日期/否定护栏）
                    </label>
                  </div>
                  <div className="flex flex-wrap items-center gap-2.5">
                    <button
                      type="button"
                      disabled={rrBusy || !rrBaseUrl.trim() || !rrModel.trim()}
                      onClick={async () => {
                        setRrBusy(true);
                        setRrStatus(null);
                        try {
                          const res = await faqApi.testRerank(rrBaseUrl.trim(), rrModel.trim());
                          setRrStatus(res.message);
                        } catch (err) {
                          setRrStatus(err instanceof ApiError ? err.message : "试连失败");
                        } finally {
                          setRrBusy(false);
                        }
                      }}
                      className="wv-btn-secondary"
                    >
                      试连 Reranker
                    </button>
                    <button
                      type="button"
                      disabled={rrBusy}
                      onClick={async () => {
                        setRrBusy(true);
                        setRrStatus(null);
                        try {
                          const saved = await faqApi.saveRerankSettings({
                            revision: rerankCfg.revision,
                            enabled: rrEnabled,
                            provider: rerankCfg.provider,
                            base_url: rrBaseUrl.trim(),
                            model: rrModel.trim(),
                            top_n: rrTopN,
                            enable_query_rewrite: rrRewrite,
                          });
                          setRerankCfg(saved);
                          setRrStatus(`已保存精排与改写配置（修订 v${saved.revision}）`);
                        } catch (err) {
                          setRrStatus(err instanceof ApiError ? err.message : "保存失败");
                        } finally {
                          setRrBusy(false);
                        }
                      }}
                      className="wv-btn-primary"
                    >
                      保存精排设置
                    </button>
                    {rrStatus && <span className="wv-meta">{rrStatus}</span>}
                  </div>
                </div>
              </section>
            )}
          </>
        )}
      </div>
    </main>
  );
}
