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
      className={`group rounded-2xl border border-[var(--wv-border)] bg-white hover:border-[var(--wv-accent-border)] hover:bg-[#fbfcfe] transition-colors flex flex-col justify-between ${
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
            <button
              type="button"
              onClick={() => onOpenLibrary(space.kb_id)}
              title={space.name}
              className="wv-heading text-left hover:text-[var(--wv-accent)] transition-colors cursor-pointer line-clamp-2 break-words min-w-0"
            >
              {space.name}
            </button>

            {description && (
              <p
                title={description}
                className={`text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] text-[var(--wv-ink-muted)] break-words ${
                  isFeatured ? "line-clamp-3" : "line-clamp-2"
                }`}
              >
                {description}
              </p>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 wv-meta">
          <span className="tabular-nums text-[var(--wv-ink-secondary)]">
            {countLabel}
          </span>
          {updatedText && (
            <>
              <span aria-hidden="true">·</span>
              <span title={updatedFull} className="tabular-nums">
                更新于 {updatedText}
              </span>
            </>
          )}
          <span aria-hidden="true">·</span>
          <span
            className="inline-flex items-center gap-1"
            title={
              space.visibility === "restricted"
                ? "仅授权成员可见"
                : "组织内按授权共享"
            }
          >
            {space.visibility === "restricted" ? (
              <Lock className="w-3.5 h-3.5" />
            ) : (
              <Globe className="w-3.5 h-3.5" />
            )}
            {space.visibility === "restricted" ? "受限" : "共享"}
          </span>
          {canManage && (
            <>
              <span aria-hidden="true">·</span>
              <span className="tabular-nums">{space.member_count} 位成员</span>
            </>
          )}
          {canManage && space.failed_versions > 0 && (
            <>
              <span aria-hidden="true">·</span>
              <span className="text-[var(--wv-danger)] font-medium tabular-nums">
                {space.failed_versions} 份待处理
              </span>
            </>
          )}
        </div>
      </div>

      {/* 去重内部分隔线，突出主进入动作，弱化次要动作 */}
      <div className="flex items-center justify-between gap-2 pt-1">
        <button
          type="button"
          onClick={() => onOpenLibrary(space.kb_id)}
          className="inline-flex items-center gap-1.5 whitespace-nowrap text-[length:var(--wv-ui)] leading-[var(--wv-ui-line)] font-medium text-[var(--wv-ink)] hover:text-[var(--wv-accent)] transition-colors cursor-pointer"
        >
          进入知识库
          <ArrowRight className="w-4 h-4 text-[var(--wv-ink-muted)] group-hover:translate-x-0.5 group-hover:text-[var(--wv-accent)] transition-transform" />
        </button>

        <button
          type="button"
          onClick={() => onAskLibrary(space.kb_id)}
          className="wv-btn-ghost whitespace-nowrap px-2.5 py-1.5 text-[var(--wv-accent)] hover:bg-[var(--wv-accent-soft)] hover:text-[var(--wv-accent-hover)] font-medium shrink-0"
        >
          <MessageSquareText className="w-4 h-4" />
          在本库提问
        </button>
      </div>
    </article>
  );
}
