import { useState, type FormEvent } from "react";
import { Lock, ShieldCheck, UserCheck } from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { UserProfile } from "../types";
import { BrandMark } from "./BrandMark";

interface LoginPageProps {
  onLoggedIn: (user: UserProfile) => void;
}

const DEMO_IDENTITIES = [
  {
    username: "employee",
    password: "Employee@WikiVela2026",
    label: "普通员工（陈浩 · 研发部）",
    scope: "仅公共制度库",
    badge: "体验 V1 / V2 / P1 员工隔离 / Q1",
  },
  {
    username: "finance",
    password: "Finance@WikiVela2026",
    label: "财务专员（林敏 · 财务部）",
    scope: "公共制度库 + 财务专属库",
    badge: "体验 P1 财务附件 / P2 撤权验证",
  },
  {
    username: "admin",
    password: "Admin@WikiVela2026",
    label: "系统管理员（周明 · 知识治理）",
    scope: "建库、授权/撤权、上传、重试",
    badge: "体验 U1 故障重试与权限治理",
  },
];

export function LoginPage({ onLoggedIn }: LoginPageProps) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function submitCredentials(u: string, p: string) {
    setError(null);
    setSubmitting(true);
    try {
      const res = await api.login(u, p);
      onLoggedIn(res.user);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "登录失败，请检查后端服务是否已启动");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!username.trim() || !password.trim()) {
      setError("请输入用户名和密码");
      return;
    }
    await submitCredentials(username.trim(), password);
  }

  return (
    <div className="min-h-screen bg-slate-50 flex items-center justify-center p-6">
      <div className="w-full max-w-4xl grid grid-cols-1 md:grid-cols-5 bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="md:col-span-2 bg-slate-900 text-white p-8 flex flex-col justify-between">
          <div>
            <div className="flex items-center gap-3 mb-6">
              <BrandMark size={34} />
              <div>
                <h1 className="text-xl font-semibold tracking-tight">WikiVela · 维拉</h1>
                <p className="text-xs text-teal-300">企业级智能知识库与业务助手平台</p>
              </div>
            </div>
            <p className="text-sm text-slate-300 leading-relaxed mb-6">
              让员工拿到自己有权查看、在业务发生日有效、能直达原文核对的答案，并据此完成下一步工作。
            </p>
            <ul className="space-y-3 text-xs text-slate-300">
              <li className="flex items-start gap-2">
                <ShieldCheck className="w-4 h-4 text-teal-400 shrink-0 mt-0.5" />
                <span>服务端实时权限隔离，撤权后缓存、历史与引用即刻失效</span>
              </li>
              <li className="flex items-start gap-2">
                <UserCheck className="w-4 h-4 text-teal-400 shrink-0 mt-0.5" />
                <span>按申请日自动切换制度版本，金额阈值精确核验可溯源</span>
              </li>
            </ul>
          </div>
          <p className="text-[11px] text-slate-400 mt-8">
            本地演示环境 · 合成制度样本 · 端口隔离运行
          </p>
        </div>

        <div className="md:col-span-3 p-8">
          <h2 className="text-lg font-semibold text-slate-900 mb-1">身份登录</h2>
          <p className="text-xs text-slate-500 mb-6">
            所有检索、引用预览与历史重开均基于当前真实登录账号在服务端鉴权。
          </p>

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label htmlFor="wv-username" className="block text-xs font-medium text-slate-700 mb-1">
                账号
              </label>
              <input
                id="wv-username"
                type="text"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="例如 employee / finance / admin"
                autoComplete="username"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none focus:ring-2 focus:ring-teal-600/20"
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
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:outline-none focus:ring-2 focus:ring-teal-600/20"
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
              className="w-full inline-flex items-center justify-center gap-2 rounded-lg bg-teal-700 hover:bg-teal-800 disabled:opacity-60 text-white text-sm font-medium px-4 py-2.5 transition-colors cursor-pointer"
            >
              <Lock className="w-4 h-4" />
              {submitting ? "正在校验身份..." : "登录 WikiVela（维拉）"}
            </button>
          </form>

          <div className="mt-6 pt-5 border-t border-slate-200">
            <p className="text-xs font-medium text-slate-600 mb-2.5">
              演示环境一键填入并真实登录（调用 /api/v1/auth/login）
            </p>
            <div className="space-y-2">
              {DEMO_IDENTITIES.map((item) => (
                <button
                  key={item.username}
                  type="button"
                  disabled={submitting}
                  onClick={() => {
                    setUsername(item.username);
                    setPassword(item.password);
                    void submitCredentials(item.username, item.password);
                  }}
                  className="w-full text-left rounded-lg border border-slate-200 hover:border-teal-500 hover:bg-teal-50/40 px-3 py-2 transition-colors cursor-pointer"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-medium text-slate-900">{item.label}</span>
                    <span className="text-[11px] text-teal-700 bg-teal-50 border border-teal-200 rounded px-1.5 py-0.5">
                      {item.scope}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-500 mt-0.5">
                    账号 <code className="px-1 rounded bg-slate-100 font-mono">{item.username}</code> · {item.badge}
                  </div>
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
