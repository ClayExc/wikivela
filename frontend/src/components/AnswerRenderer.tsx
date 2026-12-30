import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Root, Element, ElementContent } from "hast";
import type { CitationItem } from "../types";
import "./reading.css";

interface AnswerRendererProps {
  text: string;
  citations: CitationItem[];
  onOpenCitation: (citation: CitationItem) => void;
}

// 只对正文文本节点添加引用，绝不把文档里的 HTML 当成 React 组件。
function citationPlugin() {
  return (tree: Root) => {
    function annotate(node: Element) {
      if (["pre", "code", "a", "kbd"].includes(node.tagName)) return;
      node.children = node.children.flatMap((child): ElementContent[] => {
        if (child.type === "element") annotate(child);
        if (child.type !== "text" || !child.value.includes("[")) return [child];
        return child.value.split(/(\[\d+\])/g).map((value, index): ElementContent =>
          index % 2
            ? { type: "element", tagName: "button", properties: { value: value.slice(1,-1) },
                children: [{ type: "text", value }] }
            : { type: "text", value });
      });
    }
    for (const child of tree.children) if (child.type === "element") annotate(child);
  };
}

export function AnswerRenderer({ text, citations, onOpenCitation }: AnswerRendererProps) {
  const sources = new Map(citations.map(c => [c.citation_index, c]));
  return (
    <div className="wv-answer">
      <Markdown remarkPlugins={[remarkGfm]} rehypePlugins={[citationPlugin]} skipHtml
        components={{
          img: ({ alt }) => <span>{alt}</span>,
          a: ({ href, children }) => href && /^https?:\/\//i.test(href)
            ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
            : <>{children}</>,
          table: ({ children }) => <div className="wv-table" tabIndex={0}><table>{children}</table></div>,
          button: ({ value, children }) => {
            const source = sources.get(Number(value));
            return source ? (
              <button type="button" title={source.doc_title + " · " + source.section_path}
                onClick={() => onOpenCitation(source)}>{children}</button>
            ) : null;
          },
        }}>{text}</Markdown>
    </div>
  );
}
