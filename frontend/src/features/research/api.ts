import { getStoredToken } from "../../lib/api";

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getStoredToken();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(`${API_BASE}${path}`, { ...init, headers });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data?.error?.message || data?.detail || `请求失败 (${resp.status})`);
  }
  return data as T;
}

export interface ResearchDocMeta {
  doc_id: string;
  version_id: string;
  kb_id: string;
  title: string;
  policy_code: string;
  doc_type: string;
  company: string;
  research_team: string;
  reporting_period: string;
  published_at: string;
  correction_status: string;
}

export interface ResearchDiffItem {
  company: string;
  research_team: string;
  forecast_period: string;
  claim_kind: string;
  metric_name: string;
  old_value: string | number;
  new_value: string | number;
  unit: string;
  delta: number | null;
  pct_change: number | null;
  direction: string;
  old_quote: string;
  new_quote: string;
}

export interface ReviewTaskItem {
  task_id: string;
  change_event_id: string;
  kb_id: string;
  company: string;
  research_team: string;
  target_type: string;
  target_id: string;
  target_title: string;
  target_section_id: string;
  reason_code: string;
  confidence: string;
  is_archived_target: boolean;
  status: string;
  resolution_note?: string;
}

export interface SkippedMaterialItem {
  target_type: string;
  target_id: string;
  target_title: string;
  cited_claim_kinds: string[];
  skipped_reason: string;
}

export interface CompareReportsResponse {
  change_event_id: string;
  company: string;
  research_team?: string;
  same_team: boolean;
  team_divergence_note?: string;
  forecast_down_rating_unchanged?: boolean;
  changed_claim_kinds: string[];
  diffs: ResearchDiffItem[];
  review_tasks: ReviewTaskItem[];
  skipped_materials: SkippedMaterialItem[];
}

export interface PausedFaqItem {
  faq_id: string;
  source_doc_id: string;
  reason: string;
  paused_at: string;
  standard_question: string;
  answer: string;
}

export interface BriefSectionItem {
  section_id: string;
  section_order: number;
  heading: string;
  body: string;
  researcher_notes: string;
  source_doc_id: string | null;
  source_version_id: string | null;
  source_chunk_id: string | null;
  cited_claim_kind: string;
  has_conflict: boolean;
  conflict_suggestion: string;
}

export interface RoadshowBriefItem {
  brief_id: string;
  kb_id: string;
  title: string;
  company: string;
  status: string;
  revision: number;
  sections: BriefSectionItem[];
}

export interface DualIndexSnapshotItem {
  snapshot_id: string;
  doc_id: string;
  active_version_id: string;
  chunk_count: number;
  chunk_fingerprint: string;
  diff_stats_json: string;
  switched_at: string;
}

export interface ResearchOverviewResponse {
  kb_id: string;
  documents: ResearchDocMeta[];
  review_tasks: ReviewTaskItem[];
  paused_faqs: PausedFaqItem[];
  briefs: RoadshowBriefItem[];
  dual_index_snapshots: DualIndexSnapshotItem[];
  presets: {
    chat_presets: Record<string, { provider: string; model: string; note: string }>;
    reranker_presets: Record<string, { provider: string; model: string; note: string }>;
  };
}

export const researchApi = {
  getOverview: (kbId: string) =>
    req<ResearchOverviewResponse>(`/api/v1/research/spaces/${kbId}/overview`),
  compareReports: (oldDocId: string, newDocId: string) =>
    req<CompareReportsResponse>("/api/v1/research/changes/compare", {
      method: "POST",
      body: JSON.stringify({ old_doc_id: oldDocId, new_doc_id: newDocId }),
    }),
  resolveReviewTask: (taskId: string, status: "reviewed" | "updated" | "dismissed", resolutionNote = "") =>
    req<{ task_id: string; status: string }>(`/api/v1/research/review-tasks/${taskId}/resolve`, {
      method: "POST",
      body: JSON.stringify({ status, resolution_note: resolutionNote }),
    }),
  updateBriefNotes: (briefId: string, sectionId: string, researcherNotes: string) =>
    req<{ ok: boolean }>(`/api/v1/research/briefs/${briefId}/sections/${sectionId}/notes`, {
      method: "PUT",
      body: JSON.stringify({ researcher_notes: researcherNotes }),
    }),
  applyCorrectionToBrief: (briefId: string, sourceDocId: string) =>
    req<{ ok: boolean; updated_section_ids: string[]; untouched_section_ids: string[]; preserved_notes_count: number }>(
      `/api/v1/research/briefs/${briefId}/apply-correction`,
      {
        method: "POST",
        body: JSON.stringify({ source_doc_id: sourceDocId }),
      },
    ),
  resumePausedFaq: (faqId: string) =>
    req<{ ok: boolean }>(`/api/v1/research/faqs/${faqId}/resume`, { method: "POST" }),
};
