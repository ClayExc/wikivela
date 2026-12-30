export interface UserProfile {
  user_id: string;
  username: string;
  display_name: string;
  department: string;
  system_role: "admin" | "member";
}

export interface BootstrapStatus {
  initialized: boolean;
}

export interface HealthInfo {
  status: string;
  app: string;
  version: string;
  embedding_backend: string;
  is_neural_embedding: boolean;
  llm_configured: boolean;
  response_mode: "retrieval_preview" | "llm_grounded";
}

export interface WorkspaceDocument {
  kb_id: string;
  kb_name: string;
  doc_id: string;
  version_id: string;
  title: string;
  updated_at: string;
  chunk_id?: string | null;
  excerpt?: string | null;
}

export interface SpaceSummary {
  document_count?: number;
  last_document_at?: string | null;
  kb_id: string;
  name: string;
  description: string;
  visibility: "public_org" | "restricted";
  user_role: "reader" | "manager";
  ready_versions: number;
  failed_versions: number;
  member_count: number;
  created_at: string;
}

export interface SpaceMember {
  kb_id: string;
  user_id: string;
  username: string;
  display_name: string;
  department: string;
  role: "reader" | "manager";
  granted_by: string;
  granted_at: string;
}

export interface DocumentVersionSummary {
  version_id: string;
  doc_id: string;
  kb_id: string;
  policy_code: string;
  title: string;
  category: string;
  date_basis: string;
  version_label: string;
  filename: string;
  file_format: string;
  file_size: number;
  effective_from: string | null;
  effective_to: string | null;
  index_status: "queued" | "parsing" | "indexing" | "ready" | "failed" | "deleted";
  error_message: string | null;
  chunk_count: number;
  rule_count: number;
  attempt_count: number;
  is_active: boolean;
  location_unit: "line" | "page" | "paragraph" | string;
  source_origin: "upload" | "saved_answer" | string;
  source_meta: Record<string, unknown>;
  superseded_by: string | null;
  tags: string[];
  has_explicit_policy_code: boolean;
  summary: string;
  revision_count?: number | null;
  active_ready_version_id?: string | null;
  active_ready_version_label?: string | null;
  created_at: string;
  updated_at: string;
}

export interface BatchUploadItemResult {
  filename: string;
  outcome: "ready" | "failed" | "duplicate" | "rejected";
  version_id: string | null;
  doc_id: string | null;
  chunk_count: number;
  error_message: string | null;
  existing_version_id: string | null;
  version: DocumentVersionSummary | null;
}

export interface BatchUploadResponse {
  total: number;
  ready_count: number;
  failed_count: number;
  duplicate_count: number;
  rejected_count: number;
  items: BatchUploadItemResult[];
}

export interface TagCountItem {
  tag: string;
  count: number;
}

export interface InSpaceSearchHit {
  chunk_id: string;
  version_id: string;
  doc_id: string;
  kb_id: string;
  doc_title: string;
  filename: string;
  file_format: string;
  version_label: string;
  tags: string[];
  section_path: string;
  clause_code: string;
  location_unit: string;
  location_label: string;
  line_start: number;
  line_end: number;
  page_number: number | null;
  snippet: string;
  score: number;
}

export interface IngestionJobSummary {
  job_id: string;
  version_id: string;
  attempt: number;
  stage: string;
  status: string;
  error_message: string | null;
  triggered_by: string;
  triggered_by_name?: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface PolicyRuleView {
  rule_id: string;
  version_id: string;
  chunk_id: string;
  rule_type: "threshold" | "checklist";
  clause_code: string;
  section_path: string;
  subject: string;
  metric_name: string;
  unit: string;
  operator: string;
  threshold_value: number | null;
  true_outcome: string;
  false_outcome: string;
  checklist_items: string[];
  source_excerpt: string;
  confirmed: boolean;
}

export interface SupportedFormatItem {
  extension: string;
  status: "supported" | "planned";
  label: string;
  note: string;
}

export interface CitationItem {
  citation_index: number;
  chunk_id: string;
  version_id: string;
  doc_id: string;
  kb_id: string;
  doc_title: string;
  policy_code: string;
  version_label: string;
  effective_from: string | null;
  effective_to: string | null;
  clause_code: string;
  section_path: string;
  line_start: number;
  line_end: number;
  excerpt: string;
}

export interface RuleEvaluationView {
  rule_id: string;
  doc_title: string;
  policy_code: string;
  version_label: string;
  clause_code: string;
  metric_name: string;
  input_value: number;
  unit: string;
  operator: string;
  threshold_value: number;
  triggered: boolean;
  outcome_text: string;
  citation_index: number | null;
}

export interface ChecklistItemView {
  text: string;
  citation_index: number;
  doc_title: string;
  policy_code: string;
  version_label: string;
  clause_code: string;
  chunk_id: string;
}

export interface RetrievalCandidateTrace {
  chunk_id: string;
  doc_title: string;
  policy_code: string;
  version_label: string;
  clause_code: string;
  bm25_rank: number | null;
  bm25_score: number | null;
  dense_rank: number | null;
  dense_score: number | null;
  rrf_score: number;
  final_rank: number | null;
}

export interface RetrievalTraceView {
  followup_source?: string | null;
  retrieval_mode: string;
  embedding_backend: string;
  is_neural_embedding: boolean;
  scoped_kb_ids: string[];
  scoped_version_count: number;
  scoped_chunk_count: number;
  bm25_ms: number;
  dense_ms: number;
  total_ms: number;
  candidates: RetrievalCandidateTrace[];
}

export interface VersionBrief {
  version_id: string;
  kb_id: string;
  policy_code: string;
  doc_title: string;
  version_label: string;
  effective_from: string | null;
  effective_to: string | null;
  index_status: string;
  error_message?: string | null;
}

export interface ChatResponse {
  session_id: string;
  message_id: string;
  status: string;
  response_mode: string;
  llm_verification_status: string;
  answer: string;
  apply_date: string | null;
  date_source: string;
  applicable_versions: VersionBrief[];
  unavailable_versions: VersionBrief[];
  rule_evaluations: RuleEvaluationView[];
  checklist: ChecklistItemView[];
  citations: CitationItem[];
  clarification_prompt: string | null;
  missing_topics: string[];
  retrieval_trace: RetrievalTraceView | null;
}

export interface SessionSummary {
  session_id: string;
  user_id: string;
  title: string;
  kb_ids: string[];
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface SessionMessageView {
  llm_verification_status?: string | null;
  message_id: string;
  role: "user" | "assistant";
  content: string;
  apply_date: string | null;
  status: string;
  response_mode: string;
  redacted: boolean;
  redaction_reason: string | null;
  citations: CitationItem[];
  checklist: ChecklistItemView[];
  rule_evaluations: RuleEvaluationView[];
  applicable_versions: VersionBrief[];
  unavailable_versions: VersionBrief[];
  retrieval_trace?: RetrievalTraceView | null;
  clarification_prompt?: string | null;
  created_at: string;
}

export interface SessionDetailResponse {
  document_ids?: string[];
  session_id: string;
  title: string;
  kb_ids: string[];
  created_at: string;
  updated_at: string;
  messages: SessionMessageView[];
}

export interface ChunkDetailResponse {
  chunk_id: string;
  version_id: string;
  doc_id: string;
  kb_id: string;
  kb_name: string;
  doc_title: string;
  policy_code: string;
  version_label: string;
  effective_from: string | null;
  effective_to: string | null;
  date_basis: string;
  clause_code: string;
  section_path: string;
  heading: string;
  line_start: number;
  line_end: number;
  page_number?: number | null;
  paragraph_start?: number | null;
  paragraph_end?: number | null;
  location_unit?: string;
  location_label?: string;
  file_format?: string;
  is_active?: boolean;
  content: string;
  parent_content: string;
  filename: string;
}

export interface VersionSourceSection {
  chunk_id: string;
  clause_code: string;
  section_path: string;
  location_label: string;
  line_start: number;
  line_end: number;
  page_number: number | null;
  text: string;
}

export interface VersionSourceResponse {
  version_id: string;
  doc_id: string;
  kb_id: string;
  doc_title: string;
  policy_code: string;
  version_label: string;
  effective_from: string | null;
  effective_to: string | null;
  filename: string;
  file_format: string;
  location_unit: string;
  is_active: boolean;
  tags: string[];
  source_origin: string;
  download_available: boolean;
  content: string;
  sections: VersionSourceSection[];
}

export interface AuditRecord {
  id: number;
  actor_user_id: string;
  actor_username?: string | null;
  actor_name?: string | null;
  action: string;
  resource_type: string;
  resource_id: string;
  kb_id: string | null;
  outcome: string;
  detail: Record<string, unknown>;
  created_at: string;
}
