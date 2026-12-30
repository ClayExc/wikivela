import { useEffect, useState } from "react";
import { BookOpen, Calendar, FileText, Lock, X } from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { ChunkDetailResponse } from "../types";

interface ProvenanceDrawerProps {
  chunkId: string | null;
  onClose: () => void;
}

export function ProvenanceDrawer({ chunkId, onClose }: ProvenanceDrawerProps) {
  const [detail, setDetail] = useState<ChunkDetailResponse | null>(null);
  const [fullSource, setFullSource] = useState<string | null>(null);
  const [showFull, setShowFull] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<{ status: number; message: string } | null>(null);

  useEffect(() => {
    if (!chunkId) {
      setDetail(null);
      setFullSource(null);
      setShowFull(false);
      setError(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    setShowFull(false);
    setFullSource(null);

    api
      .getChunkDetail(chunkId)
      .then((res) => {
        if (!cancelled) setDetail(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setDetail(null);
          if (err instanceof ApiError) {
            setError({ status: err.status, message: err.message });
          } else {
            setError({ status: 500, message: "读取原文段落失败" });
          }
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [chunkId]);

  if (!chunkId) return null;

  async function toggleFullSource() {
    if (!detail) return;
    if (showFull) {
      setShowFull(false);
      return;
    }
    if (fullSource !== null) {
      setShowFull(true);
      return;
    }
    try {
      const res = await api.getVersionSource(detail.version_id);
      setFullSource(res.content);
      setShowFull(true);
    } catch (err) {
      setError({
        status: err instanceof ApiError ? err.status : 500,
        message: err instanceof ApiError ? err.message : "加载全文失败",
      });
    }
  }

  return (
    <aside
      aria-label="原文条款核对抽屉"
      className="w-full lg:w-[400px] shrink-0 bg-white border-l border-slate-200 flex flex-col h-full overflow-hidden"
    >
      <div className="px-4 py-3 border-b border-slate-200 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <BookOpen className="w-4 h-4 text-teal-700 shrink-0" />
          <h3 className="text-sm font-semibold text-slate-900 truncate">原文条款核对</h3>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="关闭原文抽屉"
          className="p-1 rounded-lg text-slate-500 hover:bg-slate-100 cursor-pointer"
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-4 space-y-4">
        {loading && (
          <p className="text-xs text-slate-500">正在服务端实时核验权限并加载原文段落...</p>
        )}

        {error && (
          <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 space-y-2">
            <div className="flex items-center gap-2 text-rose-800 text-sm font-medium">
              <Lock className="w-4 h-4" />
              {error.status === 403 ? "访问已被服务端拒绝 (403)" : "无法打开该段落"}
            </div>
            <p className="text-xs text-rose-700">{error.message}</p>
          </div>
        )}

        {detail && (
          <>
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-medium text-teal-800 bg-teal-50 border border-teal-200 px-2 py-0.5 rounded">
                  {detail.kb_name}
                </span>
                <span className="text-[11px] font-mono text-slate-600">
                  {detail.policy_code} · {detail.version_label}
                </span>
              </div>
              <div className="text-sm font-semibold text-slate-900">{detail.doc_title}</div>
              <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-600">
                <span className="inline-flex items-center gap-1">
                  <Calendar className="w-3.5 h-3.5 text-slate-400" />
                  生效区间：
                  {detail.effective_from || "未限"} ~ {detail.effective_to || "长期有效"}
                </span>
                <span>按{detail.date_basis}判断</span>
              </div>
              <div className="text-[11px] text-slate-500">
                定位：{detail.section_path}（原文第 {detail.line_start} - {detail.line_end} 行）
              </div>
            </div>

            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-700">
                  {showFull ? "整篇制度原文（高亮命中行）" : "命中条款原文"}
                </span>
                <button
                  type="button"
                  onClick={toggleFullSource}
                  className="inline-flex items-center gap-1 text-xs text-teal-700 hover:underline cursor-pointer"
                >
                  <FileText className="w-3.5 h-3.5" />
                  {showFull ? "仅看命中条款" : "展开整篇原文"}
                </button>
              </div>

              {showFull && fullSource !== null ? (
                <div className="rounded-xl border border-slate-200 bg-slate-950 text-slate-100 p-3 text-xs font-mono overflow-x-auto leading-relaxed">
                  {fullSource.split("\n").map((line, idx) => {
                    const lineNo = idx + 1;
                    const highlighted =
                      lineNo >= detail.line_start && lineNo <= detail.line_end;
                    return (
                      <div
                        key={lineNo}
                        className={`flex gap-3 px-1.5 rounded ${
                          highlighted ? "bg-teal-500/25 text-teal-100" : ""
                        }`}
                      >
                        <span className="w-7 shrink-0 text-right text-slate-500 select-none">
                          {lineNo}
                        </span>
                        <span className="whitespace-pre-wrap break-words">{line || " "}</span>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <div className="rounded-xl border border-teal-200 bg-teal-50/30 p-3.5 text-xs text-slate-800 whitespace-pre-wrap leading-relaxed font-mono">
                  {detail.parent_content}
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </aside>
  );
}
