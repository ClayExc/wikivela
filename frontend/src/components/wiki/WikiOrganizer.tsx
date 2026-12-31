import { useRef, useState } from "react";
import { Layers, X } from "lucide-react";
import { api, ApiError } from "../../lib/api";
import type { WikiOrganization } from "../../types";

const labels = { create: "新建草稿", update: "更新草稿", protected: "保留人工编辑", unchanged: "无变化" };

export function WikiOrganizer({ kbId, refresh }: {kbId: string; refresh: (page?: string) => void}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [result, setResult] = useState<WikiOrganization>();
  const [busy, setBusy] = useState(false);
  const [enabled, setEnabled] = useState(false);
  const [mode, setMode] = useState<WikiOrganization["mode"]>("tags");
  const [error, setError] = useState("");
  const changes = result?.items.filter(i => i.action === "create" || i.action === "update") ?? [];
  async function run(apply: boolean, disable = false, previewMode?: WikiOrganization["mode"]) {
    setBusy(true);
    setError("");
    try {
      if (!apply) setResult(undefined);
      const next = await api.organizeWiki(kbId, disable ? {enabled:false, mode:"tags"} :
        apply ? {apply:true,enabled,mode,preview_id:result?.preview_id} : {mode:previewMode});
      setMode(next.mode);
      setEnabled(next.enabled);
      setResult(next);
      if (apply || disable) {
        dialog.current?.close();
        refresh(next.items.find(i => i.action === "create" || i.action === "update")?.page_id ?? undefined);
      }
    } catch(e) {
      setError(e instanceof ApiError ? e.message : "无法整理资料，请稍后重试。");
    } finally {
      setBusy(false);
    }
  }
  return <>
    <button type="button" className="wv-btn-secondary" onClick={() => {
      setResult(undefined);
      dialog.current?.showModal();
      void run(false);
    }}><Layers size={15}/>自动整理</button>
    <dialog ref={dialog} onCancel={e => { if (busy) e.preventDefault(); }}
      aria-label="自动整理 Wiki" className="m-auto w-[min(94vw,600px)] rounded-2xl bg-white p-5 text-left text-sm text-slate-800 shadow-xl backdrop:bg-slate-900/30">
      <div className="flex items-center justify-between">
        <h2 className="wv-heading">自动整理 Wiki</h2>
        <button type="button" aria-label="关闭整理" disabled={busy} onClick={()=>dialog.current?.close()}><X size={18}/></button>
      </div>
      <div className="mt-4 flex gap-2">
        {(["tags","semantic"] as const).map(value => (
          <button type="button" key={value} aria-pressed={mode === value}
            className="wv-btn-secondary aria-pressed:bg-vela-100" disabled={busy}
            onClick={() => { setMode(value); void run(false,false,value); }}>
            {value === "tags" ? "按标签整理" : "按内容发现专题"}
          </button>
        ))}
      </div>
      <p className="my-3 wv-meta">{mode === "tags" ? "按首个标签归组，无标签时按文档整理。" :
        "从同库资料中找出内容相近的文档，选择代表段落。只展示至少两份资料共同支持的专题。"}
        使用已有索引，不调用外部模型。仅创建草稿，保留人工修订。</p>
      {busy && <p role="status">正在整理…</p>}
      {error && <p role="alert">{error} <button type="button" className="underline" onClick={()=>void run(false,false,mode)}>重新预览</button></p>}
      {result && <>
        {result.last_error && <p role="alert">{result.last_error}</p>}
        <ul className="max-h-[42dvh] overflow-y-auto divide-y divide-slate-100">
          {result.items.map((item,i) => <li key={i} className="flex items-center justify-between gap-3 py-3">
            <div className="min-w-0"><p className="truncate font-medium">{item.title}</p>
              <p className="wv-meta">{item.summary}{item.omitted ? "，另有 " + item.omitted + " 份未收录" : ""}</p>
              {item.method !== "tags" && <p className="wv-meta break-words">
                {item.method === "neural" ? "语义向量" : "字符相似度"} · {item.sources.join("、")}
              </p>}</div>
            <span className="shrink-0 text-vela-700">{labels[item.action]}</span>
          </li>)}
        </ul>
        {!result.items.length && <p>{mode === "semantic" ? "暂未发现相近主题，可添加更多资料或改用标签整理。" : "暂无可整理的文档。"}</p>}
        <label className="my-4 flex items-center gap-2">
          <input type="checkbox" checked={enabled} disabled={busy}
            onChange={e=>setEnabled(e.target.checked)} className="accent-vela-700"/>
          后续导入或更新资料时自动整理
        </label>
        <div className="flex justify-end gap-2">
          {result.enabled && <button className="wv-btn-secondary" disabled={busy} onClick={()=>void run(false,true)}>关闭自动整理</button>}
          <button className="wv-btn-primary" disabled={busy || (!changes.length && enabled===result.enabled && (!enabled || mode===result.configured_mode) && !result.last_error)}
            onClick={()=>void run(true)}>{changes.length ? "整理 "+changes.length+" 篇草稿" : "保存设置"}</button>
        </div>
      </>}
    </dialog>
  </>;
}
