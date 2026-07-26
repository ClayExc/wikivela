"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  ArrowLeft,
  Check,
  CheckCircle2,
  File,
  FileText,
  LoaderCircle,
  MessageSquareText,
  RefreshCw,
  Search,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ChangeEvent,
  DragEvent,
  useMemo,
  useRef,
  useState,
} from "react";
import { AppHeader } from "./app-header";
import {
  ApiError,
  DocumentMeta,
  deleteDocument,
  getKnowledgeBaseStats,
  listDocuments,
  uploadDocument,
} from "@/lib/api";
import { PENDING_DOC_IDS_KEY } from "@/lib/session-store";

interface UploadItem {
  id: string;
  filename: string;
  progress: number;
  status: "uploading" | "success" | "error";
  error?: string;
}

function formatBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function formatDate(value: string) {
  return new Intl.DateTimeFormat("zh-CN", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(value));
}

function DocumentIcon({ document }: { document: DocumentMeta }) {
  return document.file_type === "pdf" ? (
    <FileText size={20} />
  ) : (
    <File size={20} />
  );
}

export function DocumentManager() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [search, setSearch] = useState("");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [uploads, setUploads] = useState<UploadItem[]>([]);
  const [dragActive, setDragActive] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const documentsQuery = useQuery({
    queryKey: ["documents"],
    queryFn: listDocuments,
  });
  const statsQuery = useQuery({
    queryKey: ["kb-stats"],
    queryFn: getKnowledgeBaseStats,
  });

  const documents = useMemo(
    () => documentsQuery.data?.list ?? [],
    [documentsQuery.data?.list],
  );
  const visibleDocuments = useMemo(() => {
    const keyword = search.trim().toLowerCase();
    if (!keyword) return documents;
    return documents.filter(
      (document) =>
        document.filename.toLowerCase().includes(keyword) ||
        document.file_type.includes(keyword),
    );
  }, [documents, search]);
  const readySelectedIds = selectedIds.filter((docId) =>
    documents.some(
      (document) => document.doc_id === docId && document.status === "ready",
    ),
  );

  function updateUpload(id: string, patch: Partial<UploadItem>) {
    setUploads((current) =>
      current.map((item) => (item.id === id ? { ...item, ...patch } : item)),
    );
  }

  async function processFiles(fileList: FileList | File[]) {
    const allowed = new Set(["pdf", "md", "txt", "docx", "pptx", "xlsx"]);
    const files = Array.from(fileList).filter((file) => {
      const extension = file.name.split(".").pop()?.toLowerCase();
      return extension && allowed.has(extension);
    });
    if (!files.length) {
      setError(
        new ApiError("请选择 PDF、TXT、Markdown、Word、PPT 或 Excel 文件"),
      );
      return;
    }

    setError(null);
    // 文档处理包含 CPU Embedding，顺序上传可避免本地机器瞬时加载过高。
    for (const file of files) {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
      setUploads((current) => [
        {
          id,
          filename: file.name,
          progress: 0,
          status: "uploading",
        },
        ...current,
      ]);
      try {
        await uploadDocument(file, (progress) =>
          updateUpload(id, { progress }),
        );
        updateUpload(id, { progress: 100, status: "success" });
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ["documents"] }),
          queryClient.invalidateQueries({ queryKey: ["kb-stats"] }),
          queryClient.invalidateQueries({ queryKey: ["kb-integrity"] }),
          queryClient.invalidateQueries({ queryKey: ["runtime-metrics"] }),
        ]);
      } catch (reason) {
        const apiError =
          reason instanceof ApiError
            ? reason
            : new ApiError(`上传 ${file.name} 失败`);
        updateUpload(id, {
          status: "error",
          error: apiError.message,
        });
        setError(apiError);
      }
    }
  }

  function onFileChange(event: ChangeEvent<HTMLInputElement>) {
    if (event.target.files?.length) void processFiles(event.target.files);
    event.target.value = "";
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragActive(false);
    if (event.dataTransfer.files.length) {
      void processFiles(event.dataTransfer.files);
    }
  }

  function toggleDocument(docId: string) {
    setSelectedIds((current) =>
      current.includes(docId)
        ? current.filter((id) => id !== docId)
        : [...current, docId],
    );
  }

  async function removeDocuments(docIds: string[]) {
    if (!docIds.length || deleting) return;
    const message =
      docIds.length === 1
        ? "确定删除这份文档吗？向量和分块也会一并移除。"
        : `确定删除选中的 ${docIds.length} 份文档吗？向量和分块也会一并移除。`;
    if (!window.confirm(message)) return;

    setDeleting(true);
    setError(null);
    const failed: string[] = [];
    for (const docId of docIds) {
      try {
        await deleteDocument(docId);
      } catch {
        failed.push(docId);
      }
    }
    setSelectedIds((current) =>
      current.filter((docId) => failed.includes(docId)),
    );
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["documents"] }),
      queryClient.invalidateQueries({ queryKey: ["kb-stats"] }),
      queryClient.invalidateQueries({ queryKey: ["kb-integrity"] }),
      queryClient.invalidateQueries({ queryKey: ["runtime-metrics"] }),
    ]);
    if (failed.length) {
      setError(
        new ApiError(
          `${docIds.length - failed.length} 份删除成功，${failed.length} 份删除失败`,
        ),
      );
    }
    setDeleting(false);
  }

  function useSelectedInChat() {
    if (!readySelectedIds.length) return;
    window.localStorage.setItem(
      PENDING_DOC_IDS_KEY,
      JSON.stringify(readySelectedIds),
    );
    router.push("/");
  }

  return (
    <main className="documents-page">
      <AppHeader active="documents" stats={statsQuery.data} />
      <div className="documents-shell">
        <section className="documents-hero">
          <div>
            <Link href="/" className="back-link">
              <ArrowLeft size={15} />
              返回对话
            </Link>
            <p className="eyebrow">知识库</p>
            <h1>管理你的资料</h1>
            <p>
              上传后系统会自动解析、分块并建立检索索引。选中多份资料，
              可以直接带入一段新对话。
            </p>
          </div>
          <div className="hero-metrics">
            <div>
              <small>可检索文档</small>
              <strong>{statsQuery.data?.document_count ?? "—"}</strong>
            </div>
            <div>
              <small>文本分块</small>
              <strong>{statsQuery.data?.chunk_count ?? "—"}</strong>
            </div>
            <div>
              <small>向量记录</small>
              <strong>{statsQuery.data?.vector_count ?? "—"}</strong>
            </div>
          </div>
        </section>

        {error ? (
          <div className="error-banner document-error" role="alert">
            <AlertCircle size={17} />
            <div>
              <strong>{error.message}</strong>
              {error.traceId ? <small>Trace ID：{error.traceId}</small> : null}
            </div>
            <button
              className="icon-button"
              onClick={() => setError(null)}
              aria-label="关闭错误"
            >
              <X size={16} />
            </button>
          </div>
        ) : null}

        <div className="documents-layout">
          <section className="upload-column">
            <div
              className={dragActive ? "drop-zone is-active" : "drop-zone"}
              onDragEnter={(event) => {
                event.preventDefault();
                setDragActive(true);
              }}
              onDragOver={(event) => event.preventDefault()}
              onDragLeave={() => setDragActive(false)}
              onDrop={onDrop}
              onClick={() => fileInputRef.current?.click()}
              role="button"
              tabIndex={0}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  fileInputRef.current?.click();
                }
              }}
            >
              <input
                ref={fileInputRef}
                type="file"
                accept=".pdf,.txt,.md,.docx,.pptx,.xlsx"
                multiple
                onChange={onFileChange}
                hidden
              />
              <span className="upload-icon">
                <UploadCloud size={23} />
              </span>
              <h2>拖放文件到这里</h2>
              <p>或点击选择文件，支持 PDF、TXT、Markdown、Word、PPT、Excel</p>
              <small>单个文件最大 50 MB</small>
            </div>

            {uploads.length ? (
              <div className="upload-queue">
                <div className="section-title">本次上传</div>
                {uploads.map((item) => (
                  <article className="upload-row" key={item.id}>
                    <span
                      className={`upload-state upload-${item.status}`}
                      aria-hidden="true"
                    >
                      {item.status === "uploading" ? (
                        <LoaderCircle className="spin" size={16} />
                      ) : item.status === "success" ? (
                        <CheckCircle2 size={16} />
                      ) : (
                        <AlertCircle size={16} />
                      )}
                    </span>
                    <div>
                      <strong>{item.filename}</strong>
                      <small>
                        {item.status === "uploading"
                          ? `上传并处理中 · ${item.progress}%`
                          : item.status === "success"
                            ? "已建立索引"
                            : item.error}
                      </small>
                      <span className="progress-track">
                        <span style={{ width: `${item.progress}%` }} />
                      </span>
                    </div>
                    <button
                      className="icon-button"
                      onClick={() =>
                        setUploads((current) =>
                          current.filter((upload) => upload.id !== item.id),
                        )
                      }
                      aria-label={`移除 ${item.filename} 上传记录`}
                    >
                      <X size={14} />
                    </button>
                  </article>
                ))}
              </div>
            ) : null}
          </section>

          <section className="library-column">
            <div className="library-toolbar">
              <div>
                <h2>文档库</h2>
                <span>{documents.length} 份文档</span>
              </div>
              <div className="library-actions">
                <label className="search-box library-search">
                  <Search size={15} />
                  <input
                    value={search}
                    onChange={(event) => setSearch(event.target.value)}
                    placeholder="搜索名称或类型"
                    aria-label="搜索文档"
                  />
                </label>
                <button
                  className="icon-button"
                  onClick={() => {
                    void documentsQuery.refetch();
                    void statsQuery.refetch();
                  }}
                  aria-label="刷新文档列表"
                >
                  <RefreshCw size={16} />
                </button>
              </div>
            </div>

            {selectedIds.length ? (
              <div className="selection-toolbar">
                <span>已选择 {selectedIds.length} 份</span>
                <div>
                  <button
                    className="button button-secondary"
                    disabled={!readySelectedIds.length}
                    onClick={useSelectedInChat}
                  >
                    <MessageSquareText size={15} />
                    用于新对话
                  </button>
                  <button
                    className="button button-danger"
                    disabled={deleting}
                    onClick={() => void removeDocuments(selectedIds)}
                  >
                    {deleting ? (
                      <LoaderCircle className="spin" size={15} />
                    ) : (
                      <Trash2 size={15} />
                    )}
                    删除
                  </button>
                </div>
              </div>
            ) : null}

            <div className="document-table">
              <div className="document-table-head">
                <span />
                <span>文件</span>
                <span>状态</span>
                <span>大小</span>
                <span>分块</span>
                <span>上传时间</span>
                <span />
              </div>
              {documentsQuery.isLoading ? (
                Array.from({ length: 5 }).map((_, index) => (
                  <div className="document-table-row skeleton-row" key={index} />
                ))
              ) : visibleDocuments.length ? (
                visibleDocuments.map((document) => {
                  const selected = selectedIds.includes(document.doc_id);
                  return (
                    <article
                      className={
                        selected
                          ? "document-table-row is-selected"
                          : "document-table-row"
                      }
                      key={document.doc_id}
                    >
                      <label className="row-checkbox">
                        <input
                          type="checkbox"
                          checked={selected}
                          onChange={() => toggleDocument(document.doc_id)}
                          aria-label={`选择 ${document.filename}`}
                        />
                        <span>{selected ? <Check size={13} /> : null}</span>
                      </label>
                      <div className="table-file">
                        <span className={`file-badge type-${document.file_type}`}>
                          <DocumentIcon document={document} />
                        </span>
                        <div>
                          <strong>{document.filename}</strong>
                          <small>{document.file_type.toUpperCase()}</small>
                        </div>
                      </div>
                      <span className={`status-pill status-${document.status}`}>
                        {document.status === "ready"
                          ? "可检索"
                          : document.status === "processing"
                            ? "处理中"
                            : "失败"}
                      </span>
                      <span>{formatBytes(document.file_size)}</span>
                      <span>{document.chunk_count}</span>
                      <span>{formatDate(document.upload_time)}</span>
                      <button
                        className="icon-button row-delete"
                        onClick={() => void removeDocuments([document.doc_id])}
                        aria-label={`删除 ${document.filename}`}
                      >
                        <Trash2 size={15} />
                      </button>
                    </article>
                  );
                })
              ) : (
                <div className="library-empty">
                  <FilePlus2Icon />
                  <h3>{search ? "没有匹配的文档" : "知识库还是空的"}</h3>
                  <p>
                    {search
                      ? "换一个关键词试试。"
                      : "从左侧上传第一份资料，完成后即可开始问答。"}
                  </p>
                </div>
              )}
            </div>
          </section>
        </div>
      </div>
    </main>
  );
}

function FilePlus2Icon() {
  return (
    <span className="empty-file-icon">
      <UploadCloud size={24} />
    </span>
  );
}
