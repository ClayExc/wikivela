import { useEffect, useState } from "react";
import {
  ArrowLeft,
  Download,
  FileText,
  History,
  Lock,
  X,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { ChunkDetailResponse, VersionSourceResponse } from "../types";

interface ProvenanceDrawerProps {
  chunkId?: string | null;
  versionId?: string | null;
  backLabel?: string;
  onClose: () => void;
}

export function ProvenanceDrawer({
  chunkId = null,
  versionId = null,
  backLabel = "返回原问题",
  onClose,
}: ProvenanceDrawerProps) {
  const [chunkDetail, setChunkDetail] = useState<ChunkDetailResponse | null>(null);
  const [sourceDoc, setSourceDoc] = useState<VersionSourceResponse | null>(null);
  const [showFull, setShowFull] = useState(false);
  const [loading, setLoading] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState<{ status: number; message: string } | null>(null);

  const isOpen = Boolean(chunkId || versionId);

  useEffect(() => {
    if (!chunkId && !versionId) {
      setChunkDetail(null);
      setSourceDoc(null);
      setShowFull(false);
      setError(null);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setError(null);
    setChunkDetail(null);
    setSourceDoc(null);
    setShowFull(Boolean(!chunkId && versionId));

    async function load() {
      try {
        if (chunkId) {
          const detail = await api.getChunkDetail(chunkId);
          if (!cancelled) setChunkDetail(detail);
        } else if (versionId) {
          const doc = await api.getVersionSource(versionId);
          if (!cancelled) setSourceDoc(doc);
        }
      } catch (err) {
        if (!cancelled) {
          if (err instanceof ApiError) {
            setError({ status: err.status, message: err.message });
          } else {
            setError({ status: 500, message: "读取原文失败，请稍后重试" });
          }
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    void load();
    return () => {
      cancelled = true;
    };
  }, [chunkId, versionId]);

  if (!isOpen) return null;

  const activeVersionId = chunkDetail?.version_id ?? sourceDoc?.version_id ?? null;
  const activeFilename = chunkDetail?.filename ?? sourceDoc?.filename ?? "document";
  const activeFormat = (
    chunkDetail?.file_format ??
    sourceDoc?.file_format ??
    "md"
  ).toLowerCase();
  const isHistorical =
    (chunkDetail && chunkDetail.is_active === false) ||
    (sourceDoc && sourceDoc.is_active === false);

  async function toggleFullSource() {
    if (!activeVersionId) return;
    if (showFull && chunkDetail) {
      setShowFull(false);
      return;
    }
    if (sourceDoc) {
      setShowFull(true);
      return;
    }
    try {
      const res = await api.getVersionSource(activeVersionId);
      setSourceDoc(res);
      setShowFull(true);
    } catch (err) {
      setError({
        status: err instanceof ApiError ? err.status : 500,
        message: err instanceof ApiError ? err.message : "加载全文失败，请稍后重试",
      });
    }
  }

  async function handleDownload() {
    if (!activeVersionId) return;
    setDownloading(true);
    try {
      await api.downloadVersionFile(activeVersionId, activeFilename);
    } catch (err) {
      setError({
        status: err instanceof ApiError ? err.status : 500,
        message: err instanceof ApiError ? err.message : "下载原文件失败，请重试",
      });
    } finally {
      setDownloading(false);
    }
  }

  return (
    <aside
      aria-label="查看原文面板"
      className="fixed inset-0 z-40 lg:static lg:inset-auto lg:z-auto w-full lg:w-[440px] shrink-0 bg-white lg:border-l border-slate-200/80 flex flex-col h-full overflow-hidden"
    >
      <div className="h-12 px-4 border-b border-slate-200/80 flex items-center justify-between gap-2 bg-white shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <button
            type="button"
            onClick={onClose}
            className="lg:hidden inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 cursor-pointer shrink-0"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            {backLabel}
          </button>
          <h3 className="text-[13px] font-semibold text-slate-900 truncate">
            查看原文
          </h3>
        </div>
        <div className="flex items-center gap-1.5">
          {activeVersionId && !error && (
            <button
              type="button"
              disabled={downloading}
              onClick={() => void handleDownload()}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 hover:bg-slate-100 px-2.5 py-1 text-xs text-slate-700 cursor-pointer"
            >
              <Download className="w-3.5 h-3.5" />
              下载原文件
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭原文"
            className="p-1.5 rounded-lg text-slate-500 hover:bg-slate-100 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto px-5 py-4 space-y-4">
        {loading && <p className="text-xs text-slate-500">正在加载原文…</p>}

        {error && (
          <div className="rounded-xl border border-rose-200 bg-rose-50/80 p-4 space-y-2.5">
            <div className="flex items-center gap-2 text-rose-800 text-sm font-medium">
              <Lock className="w-4 h-4 shrink-0" />
              {error.status === 403 ? "无权查看这篇文档" : "无法打开文档"}
            </div>
            <p className="text-xs text-rose-700 leading-relaxed">
              {error.status === 403
                ? `${error.message}。请联系知识库管理员确认访问权限。`
                : error.message}
            </p>
            <button
              type="button"
              onClick={onClose}
              className="inline-flex items-center gap-1 rounded-lg bg-white border border-rose-200 px-3 py-1.5 text-xs text-rose-800 hover:bg-rose-100 cursor-pointer"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              {backLabel}
            </button>
          </div>
        )}

        {(chunkDetail || sourceDoc) && !error && (
          <>
            <div className="pb-3.5 border-b border-slate-200/80 space-y-1.5">
              <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
                <span className="uppercase font-medium text-slate-600">
                  {activeFormat}
                </span>
                <span>·</span>
                <span>{chunkDetail?.version_label ?? sourceDoc?.version_label}</span>
                {chunkDetail?.kb_name && (
                  <>
                    <span>·</span>
                    <span className="text-teal-800">{chunkDetail.kb_name}</span>
                  </>
                )}
                {isHistorical && (
                  <span className="inline-flex items-center gap-1 text-[11px] text-amber-800">
                    <History className="w-3 h-3" />
                    历史版本
                  </span>
                )}
              </div>

              <div className="text-[15px] font-semibold text-slate-900">
                {chunkDetail?.doc_title ?? sourceDoc?.doc_title}
              </div>
              <div className="text-xs text-slate-400 truncate">
                {activeFilename}
              </div>

              {chunkDetail && (
                <div className="text-xs text-teal-900 bg-[#f3faf8] border border-teal-200/80 rounded-lg px-2.5 py-1.5 mt-1">
                  定位：{chunkDetail.section_path}
                  {chunkDetail.location_label
                    ? ` · ${chunkDetail.location_label}`
                    : ""}
                </div>
              )}

              {(chunkDetail?.effective_from || sourceDoc?.effective_from) && (
                <div className="text-xs text-slate-500">
                  生效区间：
                  {chunkDetail?.effective_from ?? sourceDoc?.effective_from} ~{" "}
                  {chunkDetail?.effective_to ?? sourceDoc?.effective_to ?? "长期"}
                </div>
              )}
            </div>

            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-slate-600">
                  {showFull
                    ? activeFormat === "pdf"
                      ? "按页提取的正文"
                      : activeFormat === "docx"
                        ? "按段落提取的正文"
                        : "完整原文"
                    : "命中段落"}
                </span>
                {chunkDetail && (
                  <button
                    type="button"
                    onClick={() => void toggleFullSource()}
                    className="inline-flex items-center gap-1 text-xs text-teal-700 hover:underline cursor-pointer"
                  >
                    <FileText className="w-3.5 h-3.5" />
                    {showFull ? "只看命中段落" : "展开完整原文"}
                  </button>
                )}
              </div>

              {showFull && sourceDoc ? (
                activeFormat === "md" || activeFormat === "txt" ? (
                  <div className="rounded-xl border border-slate-200/90 bg-[#fafcfc] p-3 text-[12.5px] font-mono text-slate-800 overflow-x-auto leading-[1.7]">
                    {sourceDoc.content.split("\n").map((line, idx) => {
                      const lineNo = idx + 1;
                      const highlighted =
                        chunkDetail != null &&
                        lineNo >= chunkDetail.line_start &&
                        lineNo <= chunkDetail.line_end;
                      return (
                        <div
                          key={lineNo}
                          className={`flex gap-3 px-1.5 rounded ${
                            highlighted
                              ? "bg-teal-100/70 border-l-2 border-teal-700 text-slate-950"
                              : ""
                          }`}
                        >
                          <span className="w-7 shrink-0 text-right text-slate-400 select-none">
                            {lineNo}
                          </span>
                          <span className="whitespace-pre-wrap break-words">
                            {line || " "}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div className="space-y-3">
                    {sourceDoc.sections.map((sec) => {
                      const isHit = chunkDetail?.chunk_id === sec.chunk_id;
                      return (
                        <div
                          key={sec.chunk_id}
                          className={`rounded-xl border p-3.5 text-[13px] space-y-1.5 ${
                            isHit
                              ? "border-teal-400 bg-[#f3faf8]"
                              : "border-slate-200/80 bg-[#fafcfc]"
                          }`}
                        >
                          <div className="text-xs font-medium text-teal-800">
                            {sec.location_label}
                            {sec.section_path ? ` · ${sec.section_path}` : ""}
                          </div>
                          <div className="whitespace-pre-wrap text-slate-800 leading-[1.7]">
                            {sec.text}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )
              ) : chunkDetail ? (
                <div className="rounded-xl border border-teal-200/90 bg-[#f7fbfa] p-4 text-[13px] text-slate-800 whitespace-pre-wrap leading-[1.75]">
                  {chunkDetail.parent_content}
                </div>
              ) : null}
            </div>
          </>
        )}
      </div>
    </aside>
  );
}
