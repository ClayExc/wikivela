import { useMemo } from "react";

interface DiffLine {
  kind: "same" | "add" | "del";
  text: string;
}

/**
 * 轻量逐行 LCS 差异计算（无外部依赖），满足草稿发布前对比与历史版本对比。
 */
function computeLineDiff(beforeText: string, afterText: string): DiffLine[] {
  const a = beforeText ? beforeText.replace(/\r\n/g, "\n").split("\n") : [];
  const b = afterText ? afterText.replace(/\r\n/g, "\n").split("\n") : [];

  // 超大文档退化为分段摘要对比，避免 O(n*m) 阻塞主线程
  if (a.length * b.length > 160000) {
    return [
      ...a.map((text): DiffLine => ({ kind: "del", text })),
      ...b.map((text): DiffLine => ({ kind: "add", text })),
    ];
  }

  const m = a.length;
  const n = b.length;
  const dp: number[][] = Array.from({ length: m + 1 }, () =>
    new Array<number>(n + 1).fill(0),
  );
  for (let i = m - 1; i >= 0; i--) {
    for (let j = n - 1; j >= 0; j--) {
      dp[i][j] =
        a[i] === b[j]
          ? dp[i + 1][j + 1] + 1
          : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }

  const result: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    if (a[i] === b[j]) {
      result.push({ kind: "same", text: a[i] });
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      result.push({ kind: "del", text: a[i] });
      i++;
    } else {
      result.push({ kind: "add", text: b[j] });
      j++;
    }
  }
  while (i < m) result.push({ kind: "del", text: a[i++] });
  while (j < n) result.push({ kind: "add", text: b[j++] });
  return result;
}

interface WikiDiffPreviewProps {
  beforeLabel: string;
  afterLabel: string;
  beforeTitle?: string | null;
  afterTitle: string;
  beforeSummary?: string | null;
  afterSummary: string;
  beforeContent?: string | null;
  afterContent: string;
}

export function WikiDiffPreview({
  beforeLabel,
  afterLabel,
  beforeTitle,
  afterTitle,
  beforeSummary,
  afterSummary,
  beforeContent,
  afterContent,
}: WikiDiffPreviewProps) {
  const lines = useMemo(
    () => computeLineDiff(beforeContent ?? "", afterContent),
    [beforeContent, afterContent],
  );

  const addedCount = lines.filter((l) => l.kind === "add").length;
  const removedCount = lines.filter((l) => l.kind === "del").length;
  const titleChanged = (beforeTitle ?? "") !== afterTitle;
  const summaryChanged = (beforeSummary ?? "") !== afterSummary;

  return (
    <div
      aria-label="版本差异预览"
      className="rounded-xl border border-[var(--wv-border)] bg-white overflow-hidden"
    >
      <div className="px-4 py-2.5 bg-[var(--wv-surface-subtle)] border-b border-[var(--wv-border)] flex flex-wrap items-center justify-between gap-2 text-[length:var(--wv-meta)]">
        <div className="font-medium text-[var(--wv-ink)]">
          对比：{beforeLabel} → {afterLabel}
        </div>
        <div className="flex items-center gap-3 tabular-nums">
          <span className="text-emerald-700 font-medium">+{addedCount} 行</span>
          <span className="text-[var(--wv-danger)] font-medium">
            -{removedCount} 行
          </span>
        </div>
      </div>

      {(titleChanged || summaryChanged) && (
        <div className="px-4 py-3 border-b border-[var(--wv-border)] space-y-1.5 text-[length:var(--wv-meta)]">
          {titleChanged && (
            <div className="space-y-0.5">
              <div className="font-medium text-[var(--wv-ink)]">标题变更</div>
              {beforeTitle && (
                <div className="text-[var(--wv-danger)] line-through">
                  - {beforeTitle}
                </div>
              )}
              <div className="text-emerald-700">+ {afterTitle}</div>
            </div>
          )}
          {summaryChanged && (
            <div className="space-y-0.5">
              <div className="font-medium text-[var(--wv-ink)]">摘要变更</div>
              {beforeSummary && (
                <div className="text-[var(--wv-danger)]">- {beforeSummary}</div>
              )}
              <div className="text-emerald-700">+ {afterSummary || "（空）"}</div>
            </div>
          )}
        </div>
      )}

      {lines.length === 0 ? (
        <div className="px-4 py-5 text-center wv-meta">正文无变化。</div>
      ) : (
        <div className="max-h-72 overflow-y-auto font-mono text-[13px] leading-[21px] divide-y divide-[var(--wv-border)]/40">
          {lines.map((line, idx) => (
            <div
              key={idx}
              className={`px-3.5 py-0.5 whitespace-pre-wrap break-words flex gap-2 ${
                line.kind === "add"
                  ? "bg-emerald-50 text-emerald-900"
                  : line.kind === "del"
                    ? "bg-rose-50 text-rose-900"
                    : "text-[var(--wv-ink-secondary)]"
              }`}
            >
              <span
                aria-hidden="true"
                className="w-3 shrink-0 select-none opacity-75"
              >
                {line.kind === "add" ? "+" : line.kind === "del" ? "-" : " "}
              </span>
              <span className="flex-1">{line.text || " "}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
