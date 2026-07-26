import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { RetrievalDetails } from "../components/retrieval-details";

describe("RetrievalDetails", () => {
  it("展示过滤降级说明但不泄露分块全文", () => {
    render(
      <RetrievalDetails
        debugEnabled
        onDebugEnabledChange={vi.fn()}
        details={{
          sources: [],
          notice: {
            degraded: true,
            ignored_doc_ids: ["string"],
            effective_doc_ids: [],
            effective_file_types: ["pdf"],
            matched_document_count: 2,
            message: "部分文档筛选不存在，已按有效 PDF 文档继续检索。",
          },
          debug: {
            query: "如何构建 RAG？",
            mode: "hybrid",
            filters: { doc_ids: [], file_types: ["pdf"] },
            timings_ms: {
              dense_ms: 10,
              sparse_ms: 2,
              fusion_ms: 1,
              rerank_ms: 0,
              total_ms: 13,
            },
            candidates: [
              {
                chunk_id: "chunk-1",
                filename: "rag.pdf",
                final_rank: 1,
                rrf_score: 0.032,
              },
            ],
          },
        }}
      />,
    );

    expect(screen.getByText("检索范围已调整")).toBeInTheDocument();
    expect(screen.getByText(/已忽略：string/)).toBeInTheDocument();
    expect(screen.getByText("rag.pdf")).toBeInTheDocument();
    expect(screen.queryByText(/完整分块正文/)).not.toBeInTheDocument();
  });
});
