/**
 * v0.8 FAQ 标准问答库与 Reranker / 查询改写前端 API 客户端。
 */
import { requestJson } from "../../lib/api";

export interface FaqEntry {
  faq_id: string;
  kb_id: string;
  kb_name: string;
  standard_question: string;
  similar_questions: string[];
  negative_examples: string[];
  answer: string;
  source_doc_id: string | null;
  source_note: string;
  tags: string[];
  review_status: "draft" | "approved" | "rejected";
  enabled: boolean;
  revision: number;
  created_by: string;
  updated_by: string;
  created_at: string;
  updated_at: string;
}

export interface FaqRevisionItem {
  rev_id: string;
  faq_id: string;
  revision: number;
  snapshot: FaqEntry;
  actor_user_id: string;
  change_note: string;
  created_at: string;
}

export interface FaqImportResult {
  total_rows: number;
  imported_count: number;
  failed_count: number;
  imported_ids: string[];
  failed_rows: Array<{ row: number; reason: string }>;
}

export interface RerankSettings {
  revision: number;
  enabled: boolean;
  configured: boolean;
  provider: string;
  base_url: string;
  model: string;
  top_n: number;
  has_key: boolean;
  enable_query_rewrite: boolean;
  timeout_seconds: number;
}

export const faqApi = {
  list(
    kbId: string,
    params?: { q?: string; review_status?: string; enabled?: boolean },
  ): Promise<{ items: FaqEntry[] }> {
    const sp = new URLSearchParams();
    if (params?.q) sp.set("q", params.q);
    if (params?.review_status) sp.set("review_status", params.review_status);
    if (params?.enabled !== undefined) sp.set("enabled", String(params.enabled));
    const qs = sp.toString() ? `?${sp.toString()}` : "";
    return requestJson<{ items: FaqEntry[] }>(
      `/api/v1/spaces/${encodeURIComponent(kbId)}/faqs${qs}`,
    );
  },

  create(
    kbId: string,
    payload: {
      standard_question: string;
      answer: string;
      similar_questions?: string[];
      negative_examples?: string[];
      source_doc_id?: string | null;
      source_note?: string;
      review_status?: "draft" | "approved" | "rejected";
      enabled?: boolean;
    },
  ): Promise<FaqEntry> {
    return requestJson<FaqEntry>(
      `/api/v1/spaces/${encodeURIComponent(kbId)}/faqs`,
      { method: "POST", body: JSON.stringify(payload) },
    );
  },

  update(
    faqId: string,
    payload: {
      expected_revision?: number;
      standard_question?: string;
      answer?: string;
      similar_questions?: string[];
      negative_examples?: string[];
      source_note?: string;
      review_status?: "draft" | "approved" | "rejected";
      enabled?: boolean;
      change_note?: string;
    },
  ): Promise<FaqEntry> {
    return requestJson<FaqEntry>(`/api/v1/faqs/${encodeURIComponent(faqId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  remove(faqId: string): Promise<{ ok: boolean }> {
    return requestJson<{ ok: boolean }>(
      `/api/v1/faqs/${encodeURIComponent(faqId)}`,
      { method: "DELETE" },
    );
  },

  revisions(faqId: string): Promise<{ revisions: FaqRevisionItem[] }> {
    return requestJson<{ revisions: FaqRevisionItem[] }>(
      `/api/v1/faqs/${encodeURIComponent(faqId)}/revisions`,
    );
  },

  importFile(kbId: string, file: File): Promise<FaqImportResult> {
    const fd = new FormData();
    fd.append("file", file);
    return requestJson<FaqImportResult>(
      `/api/v1/spaces/${encodeURIComponent(kbId)}/faqs/import`,
      { method: "POST", body: fd },
    );
  },

  getRerankSettings(): Promise<RerankSettings> {
    return requestJson<RerankSettings>("/api/v1/models/rerank");
  },

  testRerank(
    baseUrl: string,
    model: string,
  ): Promise<{ ok: boolean; elapsed_ms: number; message: string }> {
    return requestJson("/api/v1/models/rerank/test", {
      method: "POST",
      body: JSON.stringify({ base_url: baseUrl, model }),
    });
  },

  saveRerankSettings(payload: {
    revision: number;
    enabled: boolean;
    provider: string;
    base_url: string;
    model: string;
    top_n: number;
    enable_query_rewrite: boolean;
  }): Promise<RerankSettings> {
    return requestJson<RerankSettings>("/api/v1/models/rerank", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },
};
