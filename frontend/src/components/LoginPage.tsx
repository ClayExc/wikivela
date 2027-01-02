import { useEffect, useState, type FormEvent } from "react";
import { BookOpen, Bot, FileSearch, ArrowRight, KeyRound, RefreshCw, UserPlus } from "lucide-react";
import { enterpriseApi, type PublicSsoProvider } from "../features/enterprise/api";
import { api, ApiError } from "../lib/api";
import type { UserProfile } from "../types";
import { Wordmark } from "./BrandMark";

interface LoginPageProps {
  onLoggedIn: (user: UserProfile) => void;
}

export function LoginPage({ onLoggedIn }: LoginPageProps) {
  const [checkingInit, setCheckingInit] = useState(true);
  const [initialized, setInitialized] = useState<boolean>(true);
  const [statusError, setStatusError] = useState<string | null>(null);

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [department, setDepartment] = useState("知识管理");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [ssoProviders, setSsoProviders] = useState<PublicSsoProvider[]>([]);
  const [ssoBusyId, setSsoBusyId] = useState<string | null>(null);

  async function checkBootstrap() {
    setCheckingInit(true);
    setStatusError(null);
    try {
      const status = (await api.bootstrapStatus()) as {
        initialized: boolean;
        sso_providers?: PublicSsoProvider[];
      };
      setInitialized(status.initialized);
      setSsoProviders(status.sso_providers ?? []);
    } catch {
      setStatusError("无法连接到后端服务，请确认 WikiVela 后端已启动。");
      setInitialized(true);
    } finally {
      setCheckingInit(false);
    }
  }

  useEffect(() => {
    void checkBootstrap();

    // 处理 OIDC/OAuth2 回调参数 ?sso_provider=...&code=...&state=...
    try {
      const qs = new URLSearchParams(window.location.search);
      const pid = qs.get("sso_provider");
      const code = qs.get("code");
      const state = qs.get("state");
      if (pid && code && state) {
        setSubmitting(true);
        enterpriseApi
          .completeSsoCallback(pid, code, state)
          .then((res) => {
            window.history.replaceState({}, document.title, window.location.pathname);
            onLoggedIn(res.user);
          })
          .catch((err) => {
            setError(err instanceof ApiError ? err.message : "SSO 登录回调失败");
          })
          .finally(() => setSubmitting(false));
      }
    } catch {
      // 忽略测试环境 URL 解析
    }
  }, []);

  async function handleStartSso(providerId: string) {
    setError(null);
    setSsoBusyId(providerId);
    try {
      const redirectUri = `${window.location.origin}${window.location.pathname}?sso_provider=${encodeURIComponent(providerId)}`;
      const res = await enterpriseApi.startSsoAuthorize(providerId, redirectUri);
      window.location.assign(res.authorize_url);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "发起 SSO 授权失败");
      setSsoBusyId(null);
    }
  }

  async function handleLogin(e: FormEvent) {
    e.preventDefault();
    if (!username.trim() || !password.trim()) {
      setError("请输入账号和密码");
      return;
    }
    setError(null);
    setSubmitting(true);
    try {
      const res = await api.login(username.trim(), password);
      onLoggedIn(res.user);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "登录失败，请确认后端服务运行正常",
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function handleBootstrap(e: FormEvent) {
    e.preventDefault();
    if (!username.trim() || !displayName.trim() || password.length < 8) {
      setError("请填写账号、显示名称，并设置不少于 8 位的密码");
      return;
    }
    setError(null);
    setSubmitting(true);
    try {
      const res = await api.bootstrapAdmin({
        username: username.trim(),
        password,
        display_name: displayName.trim(),
        department: department.trim() || "知识管理",
      });
      onLoggedIn(res.user);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "初始化管理员失败");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="flex min-h-dvh items-center justify-center bg-[#f6f7fa] px-4 py-8 text-slate-900">
      <div className="grid w-full max-w-[920px] overflow-hidden rounded-3xl border border-slate-200/80 bg-white shadow-[0_16px_65px_-35px_rgba(20,37,67,0.22)] md:grid-cols-[46%_54%]">
        <div className="flex flex-col justify-center bg-[#fcfbf8] p-7 md:px-11 md:py-16">
          <div className="flex items-center gap-4">
            <Wordmark width={162} />
            <span className="text-lg tracking-widest text-[#132743]">维拉</span>
          </div>
          <div className="hidden md:block">
            <h1 className="mt-12 text-[2.25rem] leading-[1.35] text-[#132743]" style={{fontFamily: '"Songti SC", SimSun, serif'}}>
              企业知识库<br /><span className="text-[#996a2c]">与智能助手</span>
            </h1>
            <ul className="mt-10 space-y-4 text-sm text-slate-700">
              <li className="flex items-center gap-3"><FileSearch size={18} className="text-[#996a2c]" />跨库查找资料，定位原文</li>
              <li className="flex items-center gap-3"><BookOpen size={18} className="text-[#996a2c]" />将多份文档整理成团队 Wiki</li>
              <li className="flex items-center gap-3"><Bot size={18} className="text-[#996a2c]" />用业务助手处理多步任务</li>
            </ul>
          </div>
        </div>
        <div className="my-auto px-7 py-9 sm:px-12 md:px-14">
          {checkingInit ? (
            <div className="py-12 text-center text-xs text-slate-500">
              正在连接维拉…
            </div>
          ) : !initialized ? (
            <>
              <div className="inline-flex items-center gap-1.5 rounded-full bg-vela-50 border border-vela-200 text-vela-800 px-2.5 py-0.5 text-[11px] font-medium mb-3">
                首次启动引导
              </div>
              <h2 className="text-2xl font-semibold text-slate-900 mb-2">
                创建首个管理员账号
              </h2>
              <p className="text-xs text-slate-500 mb-5">
                创建账号后，就可以建立知识库、添加资料并邀请同事。
              </p>

              <form onSubmit={handleBootstrap} className="space-y-3.5">
                <div>
                  <label htmlFor="wv-username" className="block text-xs font-medium text-slate-700 mb-1">
                    管理员账号
                  </label>
                  <input
                    id="wv-username"
                    type="text"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    placeholder="2-64 位字母或数字，例如 admin"
                    autoComplete="username"
                    className="w-full rounded-lg border border-slate-200 px-3 py-2.5 text-sm focus:border-vela-600 focus:outline-none focus:ring-2 focus:ring-vela-600/20"
                  />
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label htmlFor="wv-display" className="block text-xs font-medium text-slate-700 mb-1">
                      姓名 / 显示名称
                    </label>
                    <input
                      id="wv-display"
                      type="text"
                      value={displayName}
                      onChange={(e) => setDisplayName(e.target.value)}
                      placeholder="例如 张明"
                      className="w-full rounded-lg border border-slate-200 px-3 py-2.5 text-sm focus:border-vela-600 focus:outline-none focus:ring-2 focus:ring-vela-600/20"
                    />
                  </div>
                  <div>
                    <label htmlFor="wv-dept" className="block text-xs font-medium text-slate-700 mb-1">
                      部门
                    </label>
                    <input
                      id="wv-dept"
                      type="text"
                      value={department}
                      onChange={(e) => setDepartment(e.target.value)}
                      placeholder="例如 产品研发部"
                      className="w-full rounded-lg border border-slate-200 px-3 py-2.5 text-sm focus:border-vela-600 focus:outline-none focus:ring-2 focus:ring-vela-600/20"
                    />
                  </div>
                </div>
                <div>
                  <label htmlFor="wv-password" className="block text-xs font-medium text-slate-700 mb-1">
                    设置密码（至少 8 位）
                  </label>
                  <input
                    id="wv-password"
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="输入高强度密码"
                    autoComplete="new-password"
                    className="w-full rounded-lg border border-slate-200 px-3 py-2.5 text-sm focus:border-vela-600 focus:outline-none focus:ring-2 focus:ring-vela-600/20"
                  />
                </div>

                {error && (
                  <div
                    role="alert"
                    className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700"
                  >
                    {error}
                  </div>
                )}

                <button
                  type="submit"
                  disabled={submitting}
                  className="w-full inline-flex items-center justify-center gap-2 rounded-lg bg-vela-700 hover:bg-vela-800 disabled:opacity-60 text-white text-sm font-medium px-4 py-2.5 transition-colors cursor-pointer"
                >
                  <UserPlus className="w-4 h-4" />
                  {submitting ? "正在初始化..." : "创建账号并进入工作台"}
                </button>
              </form>
            </>
          ) : (
            <>
              <h2 className="text-2xl font-semibold text-slate-900 mb-2">账号登录</h2>
              <p className="text-xs text-slate-500 mb-6">
                登录后，查看团队知识库和最近的对话。
              </p>

              {statusError && (
                <div
                  role="alert"
                  className="mb-4 rounded-lg bg-amber-50 border border-amber-200 px-3 py-2.5 text-xs text-amber-900 flex items-center justify-between gap-2"
                >
                  <span>{statusError}</span>
                  <button
                    type="button"
                    onClick={() => void checkBootstrap()}
                    className="inline-flex items-center gap-1 underline shrink-0 cursor-pointer"
                  >
                    <RefreshCw className="w-3 h-3" />
                    重试
                  </button>
                </div>
              )}

              <form onSubmit={handleLogin} className="space-y-4">
                <div>
                  <label htmlFor="wv-username" className="block text-xs font-medium text-slate-700 mb-1">
                    账号
                  </label>
                  <input
                    id="wv-username"
                    type="text"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    placeholder="输入登录账号"
                    autoComplete="username"
                    className="w-full rounded-lg border border-slate-200 px-3 py-2.5 text-sm focus:border-vela-600 focus:outline-none focus:ring-2 focus:ring-vela-600/20"
                  />
                </div>
                <div>
                  <label htmlFor="wv-password" className="block text-xs font-medium text-slate-700 mb-1">
                    密码
                  </label>
                  <input
                    id="wv-password"
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="输入登录密码"
                    autoComplete="current-password"
                    className="w-full rounded-lg border border-slate-200 px-3 py-2.5 text-sm focus:border-vela-600 focus:outline-none focus:ring-2 focus:ring-vela-600/20"
                  />
                </div>

                {error && (
                  <div
                    role="alert"
                    className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700"
                  >
                    {error}
                  </div>
                )}

                <button
                  type="submit"
                  disabled={submitting}
                  className="w-full inline-flex items-center justify-center gap-2 rounded-lg bg-vela-700 hover:bg-vela-800 disabled:opacity-60 text-white text-sm font-medium px-4 py-2.5 transition-colors cursor-pointer"
                >
                  <ArrowRight className="order-last h-4 w-4" />
                  {submitting ? "正在登录…" : "登录 WikiVela"}
                </button>
              </form>

              {ssoProviders.length > 0 && (
                <div className="mt-5 pt-5 border-t border-slate-200 space-y-2.5">
                  <div className="text-xs text-slate-500 text-center">
                    或使用企业单点登录（OIDC / OAuth2 PKCE）
                  </div>
                  {ssoProviders.map((prov) => (
                    <button
                      key={prov.provider_id}
                      type="button"
                      disabled={ssoBusyId === prov.provider_id}
                      onClick={() => void handleStartSso(prov.provider_id)}
                      className="w-full inline-flex items-center justify-center gap-2 rounded-lg border border-slate-200 bg-slate-50 hover:bg-slate-100 text-slate-800 text-sm font-medium px-4 py-2.5 transition-colors cursor-pointer"
                    >
                      <KeyRound className="w-4 h-4 text-vela-700" />
                      {ssoBusyId === prov.provider_id
                        ? "正在跳转身份源…"
                        : `使用 ${prov.name} 登录`}
                    </button>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
