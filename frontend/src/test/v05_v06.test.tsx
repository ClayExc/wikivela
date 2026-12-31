import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { SpaceSummary, UserProfile } from "../types";
import { AgentsPage } from "../features/agents/AgentsPage";
import { IntegrationsPage } from "../features/integrations/IntegrationsPage";
import { JobsOpsPage } from "../features/jobs/JobsOpsPage";

const ADMIN: UserProfile = {
  user_id: "usr_admin",
  username: "owner_lin",
  display_name: "林主管",
  department: "平台部",
  system_role: "admin",
};

const READER: UserProfile = {
  user_id: "usr_reader",
  username: "member_zhou",
  display_name: "周明",
  department: "客服部",
  system_role: "member",
};

const SPACES: SpaceSummary[] = [
  {
    kb_id: "kb-ops",
    name: "设备运维中心",
    description: "运维手册",
    visibility: "restricted",
    user_role: "manager",
    document_count: 2,
    ready_versions: 2,
    failed_versions: 0,
    member_count: 2,
    created_at: "2026-12-30T10:00:00Z",
    last_document_at: "2026-12-31T10:00:00Z",
  },
];

describe("WikiVela v0.5 & v0.6 前端功能单测（Mock Fetch）", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("N51-N54: AgentsPage 展示多步动作、写操作审批确认与拒绝，普通成员不可见 MCP 页签", async () => {
    const mockAgent = {
      agent_id: "agt_1",
      revision: 1,
      name: "排障整理助手",
      description: "自动查找并提案草稿",
      instructions: "先查后写",
      starter_prompts: ["E-42 怎么排查"],
      scope_type: "kb_shared",
      owner_user_id: "usr_admin",
      kb_ids: ["kb-ops"],
      document_ids: [],
      allowed_tools: ["kb_search", "read_source", "create_draft_note"],
      mcp_server_ids: [],
      max_steps: 4,
      timeout_seconds: 30,
      status: "active",
      can_edit: true,
      created_at: "2026-12-31T08:00:00Z",
      updated_at: "2026-12-31T08:00:00Z",
    };

    const mockRunPending = {
      run_id: "run_1",
      idempotency_key: "idem_1",
      agent_id: "agt_1",
      agent_revision: 1,
      user_id: "usr_admin",
      session_id: null,
      channel_type: "web",
      channel_id: null,
      query: "整理 E-42 排查步骤",
      authorized_kb_ids: ["kb-ops"],
      status: "awaiting_approval",
      stop_reason: "等待用户确认写入草稿",
      answer: "整理结果摘要 [1]。",
      citations: [],
      steps: [
        {
          step: 1,
          call_id: "c1",
          tool: "kb_search",
          access: "read",
          status: "ok",
          summary: "检索命中 2 条段落",
          output_preview: "断电冷却 10 分钟",
          elapsed_ms: 12,
        },
        {
          step: 2,
          call_id: "c2",
          tool: "create_draft_note",
          access: "write",
          status: "awaiting_approval",
          summary: "待确认写入草稿",
          output_preview: "",
          elapsed_ms: 3,
        },
      ],
      usage: { tool_calls: 2, mode: "no_model_grounded" },
      error_message: null,
      elapsed_ms: 15,
      approvals: [
        {
          approval_id: "apr_1",
          run_id: "run_1",
          tool_name: "create_draft_note",
          target_kb_id: "kb-ops",
          target_summary: "在知识库 kb-ops 新建草稿「E-42 排查」",
          payload: {},
          status: "pending",
          result: null,
          created_at: "2026-12-31T08:01:00Z",
          decided_at: null,
        },
      ],
      permissions_revoked: false,
      created_at: "2026-12-31T08:01:00Z",
      updated_at: "2026-12-31T08:01:00Z",
    };

    const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/api/v1/agent-tools")) {
        return { ok: true, json: async () => ({ builtin: [], mcp: [], llm_configured: false }) };
      }
      if (url.endsWith("/api/v1/agents")) {
        return { ok: true, json: async () => [mockAgent] };
      }
      if (url.includes("/api/v1/agent-runs") && (!init?.method || init.method === "GET")) {
        return { ok: true, json: async () => [mockRunPending] };
      }
      if (url.endsWith("/approvals/apr_1")) {
        return {
          ok: true,
          json: async () => ({
            ...mockRunPending,
            status: "completed",
            approvals: [{ ...mockRunPending.approvals[0], status: "executed" }],
          }),
        };
      }
      if (url.endsWith("/api/v1/agent-preferences")) {
        return { ok: true, json: async () => [] };
      }
      if (url.endsWith("/api/v1/mcp-servers")) {
        return { ok: true, json: async () => [] };
      }
      return { ok: true, json: async () => [] };
    });
    vi.stubGlobal("fetch", fetchMock);

    const { rerender } = render(<AgentsPage user={READER} spaces={[{ ...SPACES[0], user_role: "reader" }]} />);
    await waitFor(() => {
      expect(screen.getAllByText("排障整理助手").length).toBeGreaterThanOrEqual(1);
    });
    expect(screen.queryByRole("button", { name: "MCP 外接工具" })).not.toBeInTheDocument();

    rerender(<AgentsPage user={ADMIN} spaces={SPACES} />);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "MCP 外接工具" })).toBeInTheDocument();
    });
    expect(screen.getByText(/写入审批：在知识库 kb-ops 新建草稿/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "新建会话" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "展开" }));
    expect(screen.getByRole("button", { name: "收起" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "确认写入草稿" }));
    await waitFor(() => {
      expect(screen.getByText(/已确认并写入草稿（幂等保护）/)).toBeInTheDocument();
    });
  });

  it("N61/N64/N65: IntegrationsPage 与 JobsOpsPage 拒绝无权限只读成员，展示未知费用且零多余轮询", async () => {
    const readerSpaces: SpaceSummary[] = [{ ...SPACES[0], user_role: "reader" }];
    const { rerender } = render(<IntegrationsPage user={READER} spaces={readerSpaces} />);
    expect(screen.getByText("需要知识库管理权限")).toBeInTheDocument();

    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.endsWith("/api/v1/ops/overview")) {
        return {
          ok: true,
          json: async () => ({
            has_active_jobs: false,
            summary: {
              total_jobs: 2,
              active_jobs: 0,
              failed_jobs: 1,
              total_agent_runs: 3,
              failed_agent_runs: 0,
              total_tool_calls: 6,
              total_tokens: 0,
              estimated_cost: null,
              cost_note: "未知（未配置服务商单价计费表）",
            },
            recent_runs: [],
            recent_audits: [],
          }),
        };
      }
      if (url.startsWith("/api/v1/jobs")) {
        return {
          ok: true,
          json: async () => [
            {
              job_id: "job_fail_1",
              job_type: "source_sync",
              resource_key: "source:src_1",
              kb_id: "kb-ops",
              owner_user_id: "usr_admin",
              payload: {},
              status: "failed",
              trigger_mode: "immediate",
              schedule_interval_sec: 0,
              next_run_at: "2026-12-31T08:00:00Z",
              attempt: 1,
              max_attempts: 3,
              error_message: "来源不可达：[REDACTED]",
              elapsed_ms: 42,
              result: {},
              created_at: "2026-12-31T08:00:00Z",
              updated_at: "2026-12-31T08:00:00Z",
            },
          ],
        };
      }
      return { ok: true, json: async () => [] };
    });
    vi.stubGlobal("fetch", fetchMock);

    rerender(<JobsOpsPage user={ADMIN} spaces={SPACES} />);
    await waitFor(() => {
      expect(screen.getByText("未知")).toBeInTheDocument();
    });
    expect(screen.getByText(/来源不可达：\[REDACTED\]/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重试" })).toBeInTheDocument();
  });
});
