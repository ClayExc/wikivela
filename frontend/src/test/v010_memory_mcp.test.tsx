import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryAndMcpPanel } from "../features/agents/MemoryAndMcpPanel";
import type { SpaceSummary } from "../types";

const SPACES: SpaceSummary[] = [
  {
    kb_id: "kb_m1",
    name: "研发规范",
    description: "test",
    visibility: "restricted",
    user_role: "reader",
    ready_versions: 1,
    failed_versions: 0,
    member_count: 1,
    created_at: "2026-01-01T00:00:00Z",
  },
];

describe("v0.10 MemoryAndMcpPanel (C3/C4)", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("creates and forgets cross-session memories and issues/revokes MCP Server tokens", async () => {
    let mems: Array<Record<string, unknown>> = [];
    let toks: Array<Record<string, unknown>> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (url.endsWith("/api/v1/memories") && method === "GET") {
        return new Response(JSON.stringify({ memories: mems }), { status: 200 });
      }
      if (url.endsWith("/api/v1/memories") && method === "POST") {
        mems = [
          {
            memory_id: "mem_1",
            kb_id: "kb_m1",
            memory_type: "preference",
            content: "回答附带条款编号",
            source_note: "个人约定",
            enabled: true,
            access_valid: true,
            revoked_reason: null,
            updated_at: "2026-01-01T00:00:00Z",
          },
        ];
        return new Response(JSON.stringify(mems[0]), { status: 201 });
      }
      if (url.includes("/api/v1/memories/mem_1") && method === "DELETE") {
        mems = [];
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      }
      if (url.endsWith("/api/v1/mcp/tokens") && method === "GET") {
        return new Response(JSON.stringify({ tokens: toks }), { status: 200 });
      }
      if (url.endsWith("/api/v1/mcp/tokens") && method === "POST") {
        toks = [
          {
            token_id: "mcpt_1",
            name: "CursorLocal",
            token_prefix: "wvmcp_abc123",
            kb_ids: ["kb_m1"],
            allowed_tools: ["search_knowledge", "read_source"],
            expires_at: null,
            revoked_at: null,
            created_at: "2026-01-01T00:00:00Z",
          },
        ];
        return new Response(JSON.stringify({ ...toks[0], raw_token: "wvmcp_abc123_fullsecret" }), { status: 201 });
      }
      if (url.includes("/api/v1/mcp/tokens/mcpt_1/revoke")) {
        toks = [{ ...toks[0], revoked_at: "2026-01-02T00:00:00Z" }];
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const onNotice = vi.fn();
    render(<MemoryAndMcpPanel spaces={SPACES} onNotice={onNotice} />);

    fireEvent.change(screen.getByLabelText("长期记忆内容"), {
      target: { value: "回答附带条款编号" },
    });
    fireEvent.click(screen.getByRole("button", { name: "确认保存记忆" }));
    await waitFor(() => expect(screen.getByText("回答附带条款编号")).toBeTruthy());

    fireEvent.click(screen.getByRole("button", { name: "遗忘" }));
    await waitFor(() => expect(screen.getByText("暂无跨会话长期记忆。")).toBeTruthy());

    fireEvent.change(screen.getByLabelText("MCP 令牌名称"), {
      target: { value: "CursorLocal" },
    });
    fireEvent.click(screen.getByRole("button", { name: "签发 MCP 令牌" }));
    await waitFor(() => expect(screen.getByText("wvmcp_abc123_fullsecret")).toBeTruthy());

    fireEvent.click(screen.getByRole("button", { name: "吊销令牌" }));
    await waitFor(() => expect(screen.getByText(/已吊销/)).toBeTruthy());
  });
});
