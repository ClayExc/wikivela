import { Database, LogOut, MessageSquareText, Shield } from "lucide-react";
import type { HealthInfo, UserProfile } from "../types";
import { BrandMark } from "./BrandMark";

interface TopNavProps {
  user: UserProfile;
  health: HealthInfo | null;
  activeTab: "chat" | "governance";
  onTabChange: (tab: "chat" | "governance") => void;
  onLogout: () => void;
}

export function TopNav({
  user,
  health,
  activeTab,
  onTabChange,
  onLogout,
}: TopNavProps) {
  const isPreview = !health?.llm_configured;

  return (
    <header className="h-14 shrink-0 bg-white border-b border-slate-200 px-4 flex items-center justify-between gap-4">
      <div className="flex items-center gap-6">
        <div className="flex items-center gap-2.5">
          <BrandMark size={26} />
          <div className="leading-tight">
            <div className="text-sm font-semibold text-slate-900">WikiVela · 维拉</div>
            <div className="text-[11px] text-slate-500">企业智能知识库</div>
          </div>
        </div>

        <nav className="flex items-center gap-1" aria-label="主导航">
          <button
            type="button"
            onClick={() => onTabChange("chat")}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer ${
              activeTab === "chat"
                ? "bg-teal-50 text-teal-800 border border-teal-200"
                : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <MessageSquareText className="w-3.5 h-3.5" />
            智能问答
          </button>
          <button
            type="button"
            onClick={() => onTabChange("governance")}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer ${
              activeTab === "governance"
                ? "bg-teal-50 text-teal-800 border border-teal-200"
                : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <Database className="w-3.5 h-3.5" />
            {user.system_role === "admin" ? "知识库治理" : "已授权文档"}
          </button>
        </nav>
      </div>

      <div className="flex items-center gap-3">
        <span
          title={
            isPreview
              ? "未配置外部大模型 API，当前回答为基于授权条款与结构化规则的确定性检索预览，模型生成验收为未验证"
              : "已配置外部大模型，回答受条款引用校验约束"
          }
          className={`hidden sm:inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-medium border ${
            isPreview
              ? "bg-amber-50 text-amber-800 border-amber-200"
              : "bg-emerald-50 text-emerald-800 border-emerald-200"
          }`}
        >
          <span
            className={`w-1.5 h-1.5 rounded-full ${
              isPreview ? "bg-amber-500" : "bg-emerald-500"
            }`}
          />
          {isPreview ? "检索预览模式（模型生成未验证）" : "大模型增强模式"}
        </span>

        <div className="flex items-center gap-2 pl-2 border-l border-slate-200">
          <div className="text-right leading-tight">
            <div className="text-xs font-medium text-slate-900 flex items-center justify-end gap-1">
              {user.system_role === "admin" && (
                <Shield className="w-3 h-3 text-teal-700" />
              )}
              {user.display_name}
            </div>
            <div className="text-[11px] text-slate-500">
              {user.department} · @{user.username}
            </div>
          </div>
          <button
            type="button"
            onClick={onLogout}
            title="退出并切换身份"
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 hover:bg-slate-100 px-2.5 py-1.5 text-xs text-slate-700 transition-colors cursor-pointer"
          >
            <LogOut className="w-3.5 h-3.5" />
            切换身份
          </button>
        </div>
      </div>
    </header>
  );
}
