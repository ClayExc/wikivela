import { ArrowRight, Globe, Lock, MessageSquareText } from "lucide-react";
import {
  formatFullTime,
  formatRelativeTime,
  getLibraryVisual,
  getSpaceCountLabel,
} from "../lib/workspaceVisuals";
import type { SpaceSummary } from "../types";

interface LibraryCardProps {
  space: SpaceSummary;
  isAdmin: boolean;
  variant?: "default" | "featured";
  onOpenLibrary: (kbId: string) => void;
  onAskLibrary: (kbId: string) => void;
}

export function LibraryCard({
  space,
  isAdmin,
  variant = "default",
  onOpenLibrary,
  onAskLibrary,
}: LibraryCardProps) {
  const canManage = isAdmin || space.user_role === "manager";
  const visual = getLibraryVisual(space.kb_id);
  const Icon = visual.Icon;
  const description = space.description.trim();
  const updatedText = formatRelativeTime(space.last_document_at);
  const updatedFull = formatFullTime(space.last_document_at);
  const countLabel = getSpaceCountLabel(space);
  const isFeatured = variant === "featured";

  return (
    <article
      className={`group rounded-2xl border border-slate-200/85 bg-white hover:border-teal-500/65 hover:shadow-[0_8px_28px_-18px_rgba(15,65,65,0.28)] transition-all flex flex-col justify-between ${
        isFeatured ? "p-6 gap-5" : "p-5 gap-4"
      }`}
    >
      <div className="space-y-3 min-w-0">
        <div className="flex items-start gap-3.5 min-w-0">
          <div
            aria-hidden="true"
            className={`shrink-0 rounded-xl flex items-center justify-center ${visual.iconBg} ${visual.iconColor} ${
              isFeatured ? "w-11 h-11" : "w-10 h-10"
            }`}
          >
            <Icon className={isFeatured ? "w-5 h-5" : "w-[18px] h-[18px]"} />
          </div>

          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex items-start justify-between gap-2">
              <button
                type="button"
                onClick={() => onOpenLibrary(space.kb_id)}
                title={space.name}
                className={`text-left font-semibold text-slate-900 hover:text-teal-800 transition-colors cursor-pointer line-clamp-2 break-words min-w-0 ${
                  isFeatured ? "text-base leading-snug" : "text-[15px] leading-snug"
                }`}
              >
                {space.name}
              </button>
              <span
                className="shrink-0 inline-flex items-center gap-1 rounded-full bg-slate-100/90 px-2 py-0.5 text-[11px] text-slate-500"
                title={
                  space.visibility === "restricted"
                    ? "仅授权成员可见"
                    : "组织内按授权共享"
                }
              >
                {space.visibility === "restricted" ? (
                  <Lock className="w-3 h-3 text-slate-400" />
                ) : (
                  <Globe className="w-3 h-3 text-slate-400" />
                )}
                {space.visibility === "restricted" ? "受限" : "共享"}
              </span>
            </div>

            {description && (
              <p
                title={description}
                className={`text-[13px] text-slate-500 leading-relaxed break-words ${
                  isFeatured ? "line-clamp-3" : "line-clamp-2"
                }`}
              >
                {description}
              </p>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
          <span className="tabular-nums text-slate-600">{countLabel}</span>
          {updatedText && (
            <span title={updatedFull} className="tabular-nums text-slate-400">
              更新于 {updatedText}
            </span>
          )}
          {canManage && (
            <span className="tabular-nums text-slate-400">
              {space.member_count} 位成员
            </span>
          )}
          {canManage && space.failed_versions > 0 && (
            <span className="text-rose-700 font-medium tabular-nums">
              {space.failed_versions} 份待处理
            </span>
          )}
        </div>
      </div>

      <div className="pt-3 border-t border-slate-100 flex items-center justify-between gap-2">
        <button
          type="button"
          onClick={() => onOpenLibrary(space.kb_id)}
          className="inline-flex items-center gap-1 whitespace-nowrap text-[13px] font-medium text-slate-700 hover:text-teal-800 transition-colors cursor-pointer"
        >
          进入知识库
          <ArrowRight className="w-3.5 h-3.5 text-slate-400 group-hover:translate-x-0.5 group-hover:text-teal-700 transition-transform" />
        </button>

        <button
          type="button"
          onClick={() => onAskLibrary(space.kb_id)}
          className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg bg-[#edf7f5] hover:bg-[#dff1ec] text-teal-900 text-xs font-medium px-3 py-1.5 transition-colors cursor-pointer shrink-0"
        >
          <MessageSquareText className="w-3.5 h-3.5 text-teal-700" />
          在本库提问
        </button>
      </div>
    </article>
  );
}
