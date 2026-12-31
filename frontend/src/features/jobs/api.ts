/**
 * v0.6 持久任务队列、定时调度与运行观测前端客户端（N62 & N65）。
 */
import { requestJson } from "../../lib/api";

export interface JobEventItem {
  event_id: string;
  stage: string;
  level: "info" | "warn" | "error";
  message: string;
  detail: Record<string, unknown>;
  elapsed_ms: number;
  created_at: string;
}

export interface JobItem {
  job_id: string;
  job_type: "source_sync" | "agent_scheduled";
  resource_key: string;
  kb_id: string | null;
  owner_user_id: string;
  payload: Record<string, unknown>;
  status:
    | "queued"
    | "running"
    | "succeeded"
    | "failed"
    | "cancelled"
    | "paused_revoked";
  trigger_mode: "immediate" | "once" | "recurring";
  schedule_interval_sec: number;
  next_run_at: string;
  attempt: number;
  max_attempts: number;
  error_message: string | null;
  elapsed_ms: number;
  result: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  events?: JobEventItem[];
}

export interface OpsOverviewResponse {
  has_active_jobs: boolean;
  summary: {
    total_jobs: number;
    active_jobs: number;
    failed_jobs: number;
    total_agent_runs: number;
    failed_agent_runs: number;
    total_tool_calls: number;
    total_tokens: number;
    estimated_cost: number | null;
    cost_note: string;
  };
  recent_runs: Array<{
    run_id: string;
    agent_id: string;
    status: string;
    elapsed_ms: number;
    error_message: string | null;
    created_at: string;
  }>;
  recent_audits: Array<{
    id: number;
    action: string;
    resource_type: string;
    resource_id: string;
    kb_id: string | null;
    outcome: string;
    created_at: string;
  }>;
}

export const jobsApi = {
  listJobs: (status?: string) =>
    requestJson<JobItem[]>(
      status && status !== "all"
        ? `/api/v1/jobs?status=${encodeURIComponent(status)}`
        : "/api/v1/jobs",
    ),
  getJob: (jobId: string) =>
    requestJson<JobItem>(`/api/v1/jobs/${encodeURIComponent(jobId)}`),
  cancelJob: (jobId: string) =>
    requestJson<JobItem>(`/api/v1/jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: "POST",
    }),
  retryJob: (jobId: string) =>
    requestJson<JobItem>(`/api/v1/jobs/${encodeURIComponent(jobId)}/retry`, {
      method: "POST",
    }),
  scheduleAgentJob: (payload: {
    agent_id: string;
    kb_id: string;
    query: string;
    trigger_mode: "once" | "recurring";
    schedule_interval_sec: number;
    execute_now?: boolean;
  }) =>
    requestJson<JobItem>("/api/v1/jobs/agent-scheduled", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  opsOverview: () => requestJson<OpsOverviewResponse>("/api/v1/ops/overview"),
};
