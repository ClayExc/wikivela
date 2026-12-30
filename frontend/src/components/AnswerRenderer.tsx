import type { CitationItem } from "../types";

interface AnswerRendererProps {
  text: string;
  citations: CitationItem[];
  onOpenCitation: (citation: CitationItem) => void;
}

/**
 * 将回答正文中的 [1][2] 渲染为可点击原文引用按钮，同时处理加粗与行内代码。
 */
export function AnswerRenderer({
  text,
  citations,
  onOpenCitation,
}: AnswerRendererProps) {
  const citationMap = new Map(citations.map((c) => [c.citation_index, c]));

  function renderInline(line: string, lineKey: string) {
    const parts = line.split(/(\[\d+\]|\*\*[^*]+\*\*|`[^`]+`)/g);
    return parts.map((part, idx) => {
      const key = `${lineKey}-${idx}`;
      const citMatch = part.match(/^\[(\d+)\]$/);
      if (citMatch) {
        const num = Number(citMatch[1]);
        const target = citationMap.get(num);
        if (target) {
          return (
            <button
              key={key}
              type="button"
              onClick={() => onOpenCitation(target)}
              title={`查看原文 · ${target.doc_title} ${target.version_label} ${target.clause_code}`}
              className="inline-flex items-center mx-0.5 px-1.5 py-0.2 rounded bg-teal-50 hover:bg-teal-100 text-teal-800 border border-teal-200 text-[11px] font-semibold align-baseline transition-colors cursor-pointer"
            >
              [{num}]
            </button>
          );
        }
      }
      if (part.startsWith("**") && part.endsWith("**")) {
        return (
          <strong key={key} className="font-semibold text-slate-900">
            {part.slice(2, -2)}
          </strong>
        );
      }
      if (part.startsWith("`") && part.endsWith("`")) {
        return (
          <code
            key={key}
            className="px-1 py-0.5 rounded bg-slate-100 text-slate-800 text-[12px] font-mono"
          >
            {part.slice(1, -1)}
          </code>
        );
      }
      return <span key={key}>{part}</span>;
    });
  }

  const lines = text.split("\n");
  return (
    <div className="space-y-1.5 text-[14px] leading-[1.75] text-slate-800">
      {lines.map((line, i) => {
        if (!line.trim()) return <div key={i} className="h-1" />;
        const trimmed = line.trim();
        if (trimmed.startsWith("- [ ] ")) {
          return (
            <div key={i} className="flex items-start gap-2 pl-1">
              <span className="mt-1.5 w-3.5 h-3.5 rounded border border-slate-300 shrink-0" />
              <span>{renderInline(trimmed.slice(6), `l-${i}`)}</span>
            </div>
          );
        }
        if (trimmed.startsWith("- ")) {
          return (
            <div key={i} className="flex items-start gap-2 pl-1">
              <span className="mt-2.5 w-1.5 h-1.5 rounded-full bg-teal-600 shrink-0" />
              <span>{renderInline(trimmed.slice(2), `l-${i}`)}</span>
            </div>
          );
        }
        return <p key={i}>{renderInline(line, `l-${i}`)}</p>;
      })}
    </div>
  );
}
