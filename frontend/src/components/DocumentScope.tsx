import { useEffect, useRef, useState } from "react";
import { FileText, X } from "lucide-react";
import { api } from "../lib/api";
import type { SpaceSummary } from "../types";

type Props = {
  spaces: SpaceSummary[];
  selected: string[];
  disabled: boolean;
  onChange: (ids: string[]) => void;
};

type Option = { id: string; title: string; origin: string };

export function DocumentScope({ spaces, selected, disabled, onChange }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [options, setOptions] = useState<Option[]>([]);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [draft, setDraft] = useState<string[]>([]);
  const [retry, setRetry] = useState(0);


  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setStatus("loading");
    Promise.all(spaces.map(async ({kb_id: id, name}) => {
      const docs = await api.listDocuments(id, { status: "ready" });
      return docs.filter(d => d.index_status === "ready" && !d.superseded_by).map(d => ({
        id: d.doc_id, title: d.title, origin: name + " · " + d.filename,
      }));
    })).then(groups => {
      if (cancelled) return;
      const unique = new Map(groups.flat().map(d => [d.id, d]));
      setOptions([...unique.values()]);
      setStatus("ready");
    }).catch(() => { if (!cancelled) setStatus("error"); });
    return () => { cancelled = true; };
  }, [open, spaces, retry]);

  const list = options.filter(d => (d.title + " " + d.origin).toLowerCase().includes(query.trim().toLowerCase()));
  const unavailable = draft.some(id => !options.some(d => d.id === id));
  const close = () => dialog.current?.close();

  return (
    <div className="mx-auto mb-2 flex max-w-3xl items-center gap-2 text-xs">
      <button type="button" disabled={disabled || !spaces.length}
        className="flex items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-1.5 text-teal-800 hover:bg-teal-50 disabled:opacity-50"
        onClick={() => {
          setDraft(selected);
          setStatus("loading");
          setQuery("");
          setOpen(true);
          dialog.current?.showModal();
        }}>
        <FileText size={14} />
        {selected.length ? "仅查 " + selected.length + " 份文档" : "指定文档"}
      </button>
      {!!selected.length && <button type="button" disabled={disabled} className="text-slate-500 hover:text-teal-800" onClick={() => onChange([])}>恢复全库</button>}
      <dialog ref={dialog} aria-label="指定文档" onClose={() => setOpen(false)}
        className="m-auto w-[min(92vw,480px)] rounded-2xl bg-white p-5 text-sm text-slate-800 shadow-xl backdrop:bg-slate-950/30">
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-base font-semibold">指定文档</h2>
          <button type="button" aria-label="关闭" onClick={close}><X size={18}/></button>
        </div>
        <input type="search" aria-label="搜索文档" placeholder="搜索标题、文件名或知识库"
          className="w-full rounded-lg border border-slate-200 px-3 py-2" value={query} onChange={e => setQuery(e.target.value)}/>
        <div className="my-3 max-h-[45dvh] min-h-20 overflow-y-auto">
          {status === "loading" ? "正在加载文档…" : status === "error" ?
            <button type="button" onClick={() => setRetry(n => n + 1)}>加载失败，点击重试</button> :
            !list.length ? (query ? "未找到匹配的文档" : "所选知识库暂无可用文档") :
            list.map(d => (
              <label key={d.id} className="flex cursor-pointer items-center gap-3 rounded-lg p-2 hover:bg-slate-50">
                <input type="checkbox" className="accent-teal-700" checked={draft.includes(d.id)}
                  disabled={draft.length >= 50 && !draft.includes(d.id)}
                  onChange={e => setDraft(e.target.checked ? [...draft, d.id] : draft.filter(id => id !== d.id))}/>
                <span className="min-w-0 break-all">{d.title}<span className="block text-xs text-slate-500">{d.origin}</span></span>
              </label>
            ))}
        </div>
        {status === "ready" && unavailable && <p className="mb-2 text-amber-800">原选择中有文档已不可用，请清空后重新选择。</p>}
        <div className="flex items-center justify-between border-t border-slate-100 pt-3">
          <button type="button" className="text-slate-500" onClick={() => setDraft([])}>清空选择 ({draft.length}/50)</button>
          <button type="button" className="rounded-lg bg-teal-700 px-4 py-2 text-white disabled:opacity-40"
            disabled={disabled || status !== "ready" || unavailable || !draft.length}
            onClick={() => { onChange(draft); close(); }}>仅查所选文档</button>
        </div>
      </dialog>
    </div>
  );
}
