import { useEffect, useRef, useState } from "react";
import { BookOpen, FileText, Search, X } from "lucide-react";
import { api } from "../lib/api";
import type { SpaceSummary, WorkspaceDocument } from "../types";
import { ProvenanceDrawer } from "./ProvenanceDrawer";

function highlight(text: string, query: string) {
  if (!query) return text;
  const literal = query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return text.split(new RegExp("(" + literal + ")", "gi")).map((part, index) =>
    index % 2 ? <mark key={index} className="rounded bg-amber-100 text-inherit">{part}</mark> : part
  );
}

type Props = {
  open: boolean;
  onClose: () => void;
  onSelect: (doc: WorkspaceDocument) => void;
  spaces?: SpaceSummary[];
  onSelectLibrary?: (id: string) => void;
};

export function WorkspacePreview({ document: doc, onClose }: {
  document: WorkspaceDocument;
  onClose: () => void;
}) {
  useEffect(() => {
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape" && !event.defaultPrevented && !window.document.querySelector("dialog[open]")) onClose();
    }
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [onClose]);
  return <ProvenanceDrawer key={doc.chunk_id || doc.version_id} chunkId={doc.chunk_id}
    versionId={doc.chunk_id ? null : doc.version_id} backLabel="返回" onClose={onClose} />;
}

export function WorkspaceSearch({ open, onClose, onSelect, spaces = [], onSelectLibrary }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [text, setText] = useState("");
  const [active, setActive] = useState(0);
  const [retry, setRetry] = useState(0);
  const [hits, setHits] = useState<WorkspaceDocument[]>([]);
  const [state, setState] = useState<"busy" | "ok" | "error">("ok");
  const query = text.trim();

  useEffect(() => {
    if (!open) {
      dialog.current?.close?.();
      setHits([]);
      return;
    }
    if (dialog.current?.showModal) dialog.current.showModal();
    else dialog.current?.setAttribute("open", "");
    input.current?.focus();
    input.current?.select();
  }, [open]);

  useEffect(() => {
    setActive(0);
    setHits([]);
    if (!open) return;
    const controller = new AbortController();
    const signal = controller.signal;
    setState("busy");
    const timer = window.setTimeout(async () => {
      try {
        const docs = await (query ? api.searchDocuments(query, signal) : api.recentDocuments(5, signal));
        if (!signal.aborted) {
          setHits(docs);
          setState("ok");
        }
      } catch {
        if (!signal.aborted) setState("error");
      }
    }, query ? 180 : 0);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [open, query, retry]);

  const libraries = query || !onSelectLibrary ? [] : spaces.slice(0, 5);
  const count = hits.length + libraries.length;
  const choose = (i: number) => {
    if (hits[i]) onSelect(hits[i]);
    else if (libraries[i - hits.length]) onSelectLibrary?.(libraries[i - hits.length].kb_id);
    else return;
    onClose();
  };
  useEffect(() => {
    dialog.current?.querySelector('[aria-selected="true"]')?.scrollIntoView?.({block: "nearest"});
  }, [active, hits]);

  if (!open) return null;
  return <dialog ref={dialog} aria-label="快速查找" onCancel={onClose}
    onKeyDown={e => {
      if (e.key === "Escape" && !e.nativeEvent.isComposing) {
        e.preventDefault();
        onClose();
      }
    }}
    onClick={e => { if (e.target === dialog.current) onClose(); }}
    className="mx-auto mt-[10dvh] w-[min(94vw,620px)] rounded-2xl bg-white text-slate-900 shadow-xl backdrop:bg-slate-900/30">
    <div className="flex items-center gap-3 border-b border-slate-100 px-5 py-4">
      <Search size={18} className="text-vela-700" />
      <input ref={input} role="combobox" aria-label="查找关键词" aria-expanded={open}
        aria-controls="workspace-results" aria-activedescendant={count ? "hit-"+active : undefined}
        className="min-w-0 flex-1 text-sm outline-none" placeholder="搜索文档标题或正文" maxLength={200}
        value={text} onChange={e => setText(e.target.value)}
        onKeyDown={e => {
          if (e.nativeEvent.isComposing || !count) return;
          if (e.key === "Enter") { e.preventDefault(); choose(active); }
          if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault();
            setActive(i => (i + (e.key === "ArrowDown" ? 1 : count - 1)) % count);
          }
        }} />
      <button type="button" aria-label="关闭查找" onClick={onClose}><X size={17}/></button>
    </div>
    <div className="max-h-[60dvh] overflow-auto p-2">
      <div role="status" className="px-3 py-2 text-xs text-slate-500">
        {state === "busy" ? "查找中…" : state === "error" ?
          <button onClick={() => setRetry(n => n+1)}>加载失败，点击重试</button> :
          query ? (hits.length ? "匹配的文档" : "没有找到相关文档，试试其他关键词") :
          hits.length ? "最近更新" : "可访问的知识库"}
      </div>
      <div role="listbox" id="workspace-results" aria-label="查找结果">
        {[...hits, ...libraries].map((item, i) => {
          const doc = "doc_id" in item;
          return <button key={doc ? item.doc_id : item.kb_id} id={"hit-"+i} type="button"
            role="option" aria-selected={active === i} onMouseMove={() => setActive(i)}
            onClick={() => choose(i)}
            className="flex w-full items-start gap-3 rounded-lg px-3 py-3 text-left text-sm aria-selected:bg-vela-50">
            {doc ? <FileText size={17} className="mt-0.5 text-vela-700"/> : <BookOpen size={17}/>}
            <span className="min-w-0 flex-1">
              <span className="block truncate font-medium">{doc ? highlight(item.title, query) : item.name}</span>
              {doc && <span className="text-xs text-vela-800">{item.kb_name}</span>}
              {doc && item.excerpt && <span className="mt-1 line-clamp-2 break-words text-xs text-slate-600">
                {highlight(item.excerpt.replace(/^#{1,6}\s+[^\n]+\n/, "").trim() || item.excerpt, query)}
              </span>}
            </span>
          </button>;
        })}
      </div>
    </div>
    <div className="border-t border-slate-100 px-5 py-3 text-xs text-slate-500">↑ ↓ 选择　 Enter 打开　 Esc 关闭</div>
  </dialog>;
}
