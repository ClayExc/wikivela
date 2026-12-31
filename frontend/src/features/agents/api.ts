/**
 * v0.5 业务助手、运行与审批、个人偏好与 MCP 服务前端客户端与类型定义。
 * 独立存放于 `frontend/src/features/agents/`，仅复用 `requestJson`。
 */
import { ApiError, getStoredToken, requestJson } from "../../lib/api";
import type { CitationItem } from "../../types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

export interface AgentToolSpec {
  name: string;
  label: string;
  description: string;
  access: "read" | "write";
  mcp_server_id?: string;
}

export interface AgentToolCatalog {
  builtin: AgentToolSpec[];
  mcp: AgentToolSpec[];
  llm_configured: boolean;
}

export interface AgentItem {
  agent_id: string;
  revision: number;
  name: string;
  description: string;
  instructions: string;
  starter_prompts: string[];
  scope_type: "personal" | "kb_shared";
  owner_user_id: string;
  kb_ids: string[];
  document_ids: string[];
  allowed_tools: string[];
  mcp_server_ids: string[];
  max_steps: number;
  timeout_seconds: number;
  status: "active" | "disabled";
  can_edit: boolean;
  created_at: string;
  updated_at: string;
}

export interface AgentStepRecord {
  step: number;
  call_id: string;
  tool: string;
  access: string;
  status: "ok" | "error" | "awaiting_approval";
  summary: string;
  output_preview: string;
  output_full?: string;
  elapsed_ms: number;
  sources?: string[];
}

export interface AgentApprovalRecord {
  approval_id: string;
  run_id: string;
  tool_name: string;
  target_kb_id: string | null;
  target_summary: string;
  payload: Record<string, unknown>;
  status: "pending" | "approved" | "rejected" | "executed";
  result: Record<string, unknown> | null;
  created_at: string;
  decided_at: string | null;
}

export interface AgentRunRecord {
  run_id: string;
  idempotency_key: string | null;
  agent_id: string;
  agent_revision: number;
  user_id: string;
  session_id: string | null;
  channel_type: string;
  channel_id: string | null;
  query: string;
  authorized_kb_ids: string[];
  status:
    | "running"
    | "awaiting_approval"
    | "completed"
    | "failed"
    | "cancelled"
    | "stopped_limit";
  stop_reason: string | null;
  answer: string;
  citations: CitationItem[];
  steps: AgentStepRecord[];
  usage: {
    prompt_tokens?: number;
    completion_tokens?: number;
    total_tokens?: number;
    tool_calls?: number;
    model_calls?: number;
    estimated_cost?: number | null;
    mode?: string;
  };
  error_message: string | null;
  elapsed_ms: number;
  approvals: AgentApprovalRecord[];
  permissions_revoked: boolean;
  created_at: string;
  updated_at: string;
}

export interface UserPreferenceItem {
  pref_id: string;
  key: string;
  value: string;
  enabled: boolean;
  updated_at: string;
}

export interface McpToolInfo {
  name: string;
  description: string;
  read_only: boolean;
}

export interface McpServerItem {
  server_id: string;
  name: string;
  endpoint_url: string;
  credential_alias: string;
  has_credential: boolean;
  transport: string;
  enabled: boolean;
  allowed_tools: string[];
  discovered_tools: McpToolInfo[];
  last_tested_at: string | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export const agentsApi = {
  listTools: () => requestJson<AgentToolCatalog>("/api/v1/agent-tools"),
  listAgents: () => requestJson<AgentItem[]>("/api/v1/agents"),
  createAgent: (payload: {
    name: string;
    description?: string;
    instructions?: string;
    starter_prompts?: string[];
    scope_type: "personal" | "kb_shared";
    kb_ids: string[];
    document_ids?: string[];
    allowed_tools: string[];
    mcp_server_ids?: string[];
    max_steps?: number;
    timeout_seconds?: number;
  }) =>
    requestJson<AgentItem>("/api/v1/agents", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateAgent: (agentId: string, payload: Record<string, unknown>) =>
    requestJson<AgentItem>(`/api/v1/agents/${encodeURIComponent(agentId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  duplicateAgent: (agentId: string) =>
    requestJson<AgentItem>(
      `/api/v1/agents/${encodeURIComponent(agentId)}/duplicate`,
      { method: "POST" },
    ),
  toggleAgent: (agentId: string, status: "active" | "disabled") =>
    requestJson<AgentItem>(
      `/api/v1/agents/${encodeURIComponent(agentId)}/toggle`,
      { method: "POST", body: JSON.stringify({ status }) },
    ),

  startRun: (payload: {
    agent_id: string;
    query: string;
    session_id?: string;
    idempotency_key?: string;
    propose_draft_title?: string;
  }) =>
    requestJson<AgentRunRecord>("/api/v1/agent-runs", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  streamRun: async (
    payload: {
      agent_id: string;
      query: string;
      session_id?: string;
      idempotency_key?: string;
      propose_draft_title?: string;
    },
    handlers: {
      onStart?: (info: { run_id: string }) => void;
      onStep?: (step: AgentStepRecord) => void;
      onDone?: (run: AgentRunRecord) => void;
    },
    signal?: AbortSignal,
  ): Promise<AgentRunRecord> => {
    const token = getStoredToken();
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    };
    if (token) headers.Authorization = `Bearer ${token}`;
    const resp = await fetch(`${API_BASE}/api/v1/agent-runs/stream`, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      signal,
    });
    if (!resp.ok) {
      let msg = `助手执行失败 (${resp.status})`;
      let code = `HTTP_${resp.status}`;
      try {
        const body = await resp.json();
        if (body?.error?.message) {
          msg = body.error.message;
          code = body.error.code ?? code;
        }
      } catch {
        // ignore
      }
      throw new ApiError(resp.status, code, msg);
    }
    const reader = resp.body?.getReader();
    if (!reader) {
      return agentsApi.startRun(payload);
    }
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    let finalRun: AgentRunRecord | null = null;
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split("\n\n");
      buffer = frames.pop() ?? "";
      for (const frame of frames) {
        let ev = "message";
        const dataLines: string[] = [];
        for (const raw of frame.split("\n")) {
          const line = raw.trimEnd();
          if (line.startsWith("event:")) ev = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
        }
        if (!dataLines.length) continue;
        const parsed = JSON.parse(dataLines.join("\n"));
        if (ev === "start") handlers.onStart?.(parsed);
        else if (ev === "step") handlers.onStep?.(parsed as AgentStepRecord);
        else if (ev === "done") {
          finalRun = parsed as AgentRunRecord;
          handlers.onDone?.(finalRun);
        } else if (ev === "error") {
          throw new ApiError(500, "AGENT_STREAM_ERROR", parsed.message || "助手执行异常");
        }
      }
    }
    if (!finalRun) {
      throw new ApiError(500, "STREAM_INCOMPLETE", "助手流式连接意外中断");
    }
    return finalRun;
  },
  listRuns: (agentId?: string) =>
    requestJson<AgentRunRecord[]>(
      agentId
        ? `/api/v1/agent-runs?agent_id=${encodeURIComponent(agentId)}`
        : "/api/v1/agent-runs",
    ),
  cancelRun: (runId: string) =>
    requestJson<AgentRunRecord>(
      `/api/v1/agent-runs/${encodeURIComponent(runId)}/cancel`,
      { method: "POST" },
    ),
  retryRun: (runId: string) =>
    requestJson<AgentRunRecord>(
      `/api/v1/agent-runs/${encodeURIComponent(runId)}/retry`,
      { method: "POST" },
    ),
  decideApproval: (
    runId: string,
    approvalId: string,
    decision: "approve" | "reject",
  ) =>
    requestJson<AgentRunRecord>(
      `/api/v1/agent-runs/${encodeURIComponent(runId)}/approvals/${encodeURIComponent(approvalId)}`,
      { method: "POST", body: JSON.stringify({ decision }) },
    ),

  listPreferences: () =>
    requestJson<UserPreferenceItem[]>("/api/v1/agent-preferences"),
  upsertPreference: (payload: { key: string; value: string; enabled: boolean }) =>
    requestJson<UserPreferenceItem>("/api/v1/agent-preferences", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deletePreference: (prefId: string) =>
    requestJson<{ ok: boolean }>(
      `/api/v1/agent-preferences/${encodeURIComponent(prefId)}`,
      { method: "DELETE" },
    ),

  listMcpServers: () => requestJson<McpServerItem[]>("/api/v1/mcp-servers"),
  createMcpServer: (payload: {
    name: string;
    endpoint_url: string;
    credential_alias: string;
    allowed_tools?: string[];
  }) =>
    requestJson<McpServerItem>("/api/v1/mcp-servers", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateMcpServer: (serverId: string, payload: Record<string, unknown>) =>
    requestJson<McpServerItem>(
      `/api/v1/mcp-servers/${encodeURIComponent(serverId)}`,
      { method: "PATCH", body: JSON.stringify(payload) },
    ),
  discoverMcpServer: (serverId: string) =>
    requestJson<{ ok: boolean; error?: string; server: McpServerItem }>(
      `/api/v1/mcp-servers/${encodeURIComponent(serverId)}/discover`,
      { method: "POST" },
    ),
  toggleMcpServer: (serverId: string, enabled: boolean) =>
    requestJson<McpServerItem>(
      `/api/v1/mcp-servers/${encodeURIComponent(serverId)}/toggle`,
      { method: "POST", body: JSON.stringify({ enabled }) },
    ),
  deleteMcpServer: (serverId: string) =>
    requestJson<{ ok: boolean }>(
      `/api/v1/mcp-servers/${encodeURIComponent(serverId)}`,
      { method: "DELETE" },
    ),
};
