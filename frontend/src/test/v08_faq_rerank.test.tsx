import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RetrievalInspector } from "../components/RetrievalInspector";
import { FaqManager } from "../features/faq/FaqManager";
import { faqApi } from "../features/faq/api";
import { api } from "../lib/api";
import type { SpaceSummary } from "../types";

const SPACE: SpaceSummary = {
  kb_id: "kb_it",
  name: "IT 支持库",
  description: "IT 常见问题",
  visibility: "restricted",
  user_role: "manager",
  ready_versions: 2,
  failed_versions: 0,
  member_count: 3,
  created_at: "2026-01-01T00:00:00Z",
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("v0.8 FaqManager & RetrievalInspector Rerank", () => {
  it("supports FAQ listing, creating, disabling, and hides write buttons for read-only members", async () => {
    const baseItem = {
      faq_id: "faq_1",
      kb_id: "kb_it",
      kb_name: "IT 支持库",
      standard_question: "如何申请 VPN？",
      similar_questions: ["VPN怎么开"],
      negative_examples: ["VPN报错怎么排查"],
      answer: "提交 IT 工单即可。",
      source_doc_id: null,
      source_note: "IT 手册第 3 章",
      tags: [],
      review_status: "approved" as const,
      enabled: true,
      revision: 1,
      created_by: "u1",
      updated_by: "u1",
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    };

    vi.spyOn(faqApi, "list").mockResolvedValue({ items: [baseItem] });
    const updateSpy = vi
      .spyOn(faqApi, "update")
      .mockResolvedValue({ ...baseItem, enabled: false, revision: 2 });

    // 只读成员视图：可看 FAQ 与出处，但不显示「新建 FAQ」或「禁用」按钮
    const { unmount } = render(<FaqManager kbId="kb_it" canManage={false} />);
    await waitFor(() => {
      expect(screen.getByText("如何申请 VPN？")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /新建 FAQ/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "禁用" })).not.toBeInTheDocument();
    unmount();

    // 管理员视图：可禁用 FAQ
    render(<FaqManager kbId="kb_it" canManage={true} />);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "禁用" })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "禁用" }));
    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith(
        "faq_1",
        expect.objectContaining({ enabled: false, expected_revision: 1 }),
      );
    });
  });

  it("displays rerank initial->final comparison and FAQ diagnostic in RetrievalInspector", async () => {
    vi.spyOn(api, "inspectRetrieval").mockResolvedValue({
      status: "answered",
      query: "差旅住宿",
      effective_query: "一线城市差旅住宿标准",
      elapsed_ms: 42.5,
      missing_topics: [],
      citations: [],
      retrieval_trace: {
        retrieval_mode: "hybrid_bm25_ngram",
        embedding_backend: "ngram_cosine",
        is_neural_embedding: false,
        scoped_kb_ids: ["kb_it"],
        scoped_version_count: 2,
        scoped_chunk_count: 10,
        bm25_ms: 3.1,
        dense_ms: 4.2,
        rerank_ms: 18.4,
        total_ms: 25.7,
        rerank_applied: true,
        rerank_model: "bge-reranker-v2",
        rewritten_query: "一线城市差旅住宿标准",
        faq_match: { match_type: "exact_similar", standard_question: "差旅住宿上限" },
        candidates: [
          {
            chunk_id: "chk_2",
            doc_title: "差旅细则",
            policy_code: "TRV-01",
            version_label: "v1.0",
            clause_code: "2.1",
            bm25_rank: 2,
            bm25_score: 4.5,
            dense_rank: 3,
            dense_score: 0.42,
            rrf_score: 0.031,
            initial_rank: 3,
            rerank_score: 0.965,
            final_rank: 1,
            excerpt: "一线城市住宿上限 900 元。",
          },
        ],
      },
    });

    render(
      <RetrievalInspector
        space={SPACE}
        manageableSpaces={[SPACE]}
        readyDocs={[]}
        embeddingRemote={false}
        state={{ query: "差旅住宿", kbIds: ["kb_it"], documentIds: [], applyDate: "" }}
        onStateChange={vi.fn()}
        onOpenChunk={vi.fn()}
        onGoToDocs={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "运行检查" }));
    await waitFor(() => {
      expect(screen.getByText(/精排已生效（bge-reranker-v2/)).toBeInTheDocument();
      expect(screen.getByText(/#3 → #1/)).toBeInTheDocument();
      expect(screen.getByText(/FAQ 命中诊断/)).toBeInTheDocument();
    });
  });
});
