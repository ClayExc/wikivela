"use client";

import {
  Check,
  ChevronDown,
  File,
  FileText,
  Search,
  Sparkles,
} from "lucide-react";
import { useMemo, useState } from "react";
import type { DocumentMeta, FileType } from "@/lib/api";

const FILE_TYPE_LABELS: Record<FileType, string> = {
  pdf: "PDF",
  md: "Markdown",
  txt: "文本",
  docx: "Word",
  pptx: "PPT",
  xlsx: "Excel",
};

interface KnowledgePanelProps {
  documents: DocumentMeta[];
  loading: boolean;
  selectedDocIds: string[];
  fileTypes: FileType[];
  onSelectedDocIdsChange: (ids: string[]) => void;
  onFileTypesChange: (types: FileType[]) => void;
}

function FileTypeIcon({ type }: { type: FileType }) {
  return type === "pdf" ? <FileText size={16} /> : <File size={16} />;
}

export function KnowledgePanel({
  documents,
  loading,
  selectedDocIds,
  fileTypes,
  onSelectedDocIdsChange,
  onFileTypesChange,
}: KnowledgePanelProps) {
  const [search, setSearch] = useState("");
  const [showAll, setShowAll] = useState(false);
  const readyDocuments = useMemo(
    () => documents.filter((document) => document.status === "ready"),
    [documents],
  );
  const filteredDocuments = useMemo(() => {
    const keyword = search.trim().toLowerCase();
    if (!keyword) return readyDocuments;
    return readyDocuments.filter((document) =>
      document.filename.toLowerCase().includes(keyword),
    );
  }, [readyDocuments, search]);
  const visibleDocuments = showAll
    ? filteredDocuments
    : filteredDocuments.slice(0, 8);
  const isAllScope = !selectedDocIds.length && !fileTypes.length;

  function toggleType(type: FileType) {
    onFileTypesChange(
      fileTypes.includes(type)
        ? fileTypes.filter((item) => item !== type)
        : [...fileTypes, type],
    );
  }

  function toggleDocument(docId: string) {
    onSelectedDocIdsChange(
      selectedDocIds.includes(docId)
        ? selectedDocIds.filter((id) => id !== docId)
        : [...selectedDocIds, docId],
    );
  }

  return (
    <div className="panel-content knowledge-panel">
      <div className="panel-heading">
        <div>
          <p className="eyebrow">检索范围</p>
          <h2>选择知识来源</h2>
        </div>
        {!isAllScope ? (
          <button
            className="text-button"
            onClick={() => {
              onSelectedDocIdsChange([]);
              onFileTypesChange([]);
            }}
          >
            清空
          </button>
        ) : null}
      </div>

      <button
        className={isAllScope ? "scope-card is-active" : "scope-card"}
        onClick={() => {
          onSelectedDocIdsChange([]);
          onFileTypesChange([]);
        }}
      >
        <span className="scope-icon">
          <Sparkles size={17} />
        </span>
        <span>
          <strong>全部资料</strong>
          <small>{readyDocuments.length} 份可检索文档</small>
        </span>
        <span className="scope-check">{isAllScope ? <Check size={14} /> : null}</span>
      </button>

      <section className="panel-section">
        <div className="section-label">按类型筛选</div>
        <div className="filter-chips" aria-label="文件类型筛选">
          {(Object.keys(FILE_TYPE_LABELS) as FileType[]).map((type) => (
            <button
              key={type}
              className={
                fileTypes.includes(type) ? "filter-chip is-active" : "filter-chip"
              }
              onClick={() => toggleType(type)}
            >
              {FILE_TYPE_LABELS[type]}
            </button>
          ))}
        </div>
      </section>

      <section className="panel-section document-picker">
        <div className="section-label-row">
          <span className="section-label">指定文档</span>
          {selectedDocIds.length ? (
            <span className="selection-count">已选 {selectedDocIds.length}</span>
          ) : null}
        </div>
        <label className="search-box">
          <Search size={15} aria-hidden="true" />
          <input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="搜索文档"
            aria-label="搜索文档"
          />
        </label>

        <div className="document-options">
          {loading ? (
            Array.from({ length: 5 }).map((_, index) => (
              <div className="document-option skeleton-row" key={index} />
            ))
          ) : visibleDocuments.length ? (
            visibleDocuments.map((document) => {
              const selected = selectedDocIds.includes(document.doc_id);
              return (
                <label
                  className={
                    selected ? "document-option is-selected" : "document-option"
                  }
                  key={document.doc_id}
                >
                  <input
                    type="checkbox"
                    checked={selected}
                    onChange={() => toggleDocument(document.doc_id)}
                  />
                  <span className={`file-badge type-${document.file_type}`}>
                    <FileTypeIcon type={document.file_type} />
                  </span>
                  <span className="document-option-copy">
                    <strong title={document.filename}>{document.filename}</strong>
                    <small>
                      {FILE_TYPE_LABELS[document.file_type]} ·{" "}
                      {document.chunk_count} 分块
                    </small>
                  </span>
                  <span className="checkbox-visual">
                    {selected ? <Check size={13} /> : null}
                  </span>
                </label>
              );
            })
          ) : (
            <div className="small-empty">
              {search ? "没有匹配的文档" : "知识库中还没有可检索文档"}
            </div>
          )}
        </div>
        {filteredDocuments.length > 8 ? (
          <button
            className="show-more"
            onClick={() => setShowAll((value) => !value)}
          >
            {showAll ? "收起" : `查看其余 ${filteredDocuments.length - 8} 份`}
            <ChevronDown
              size={15}
              className={showAll ? "is-rotated" : undefined}
            />
          </button>
        ) : null}
      </section>

      <div className="scope-summary">
        <span className="health-dot" />
        {isAllScope
          ? "将在全部资料中检索"
          : `当前使用 ${selectedDocIds.length || "类型匹配的"} 份文档范围`}
      </div>
    </div>
  );
}
