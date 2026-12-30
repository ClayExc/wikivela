import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AnswerRenderer } from "../components/AnswerRenderer";
import { ChatWorkspace } from "../components/ChatWorkspace";
import { LoginPage } from "../components/LoginPage";
import { ProvenanceDrawer } from "../components/ProvenanceDrawer";
import { TopNav } from "../components/TopNav";
import type { CitationItem, SpaceSummary, UserProfile } from "../types";

const MOCK_USER: UserProfile = {
  user_id: "usr_employee",
  username: "employee",
  display_name: "陈浩（普通员工）",
  department: "研发部",
  system_role: "member",
};

const MOCK_SPACES: SpaceSummary[] = [
  {
    kb_id: "kb-public",
    name: "公共制度库",
    description: "公司公共制度",
    visibility: "public_org",
    user_role: "reader",
    ready_versions: 2,
    failed_versions: 0,
    member_count: 3,
    created_at: "2026-01-01T00:00:00Z",
  },
];

const MOCK_CITATION: CitationItem = {
  citation_index: 1,
  chunk_id: "chk_demo_1",
  version_id: "ver_demo_1",
  doc_id: "doc_demo_1",
  kb_id: "kb-public",
  doc_title: "企业差旅与费用报销管理制度",
  policy_code: "WV-FIN-REIMB",
  version_label: "v2.0",
  effective_from: "2026-07-01",
  effective_to: null,
  clause_code: "4.2",
  section_path: "第四章 审批权限 > 4.2 金额阈值与总监审批",
  line_start: 34,
  line_end: 40,
  excerpt: "单笔报销金额满 8000 元须由总监审批",
};

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("WikiVela 前端核心交互与精简验收", () => {
  it("AnswerRenderer 将 [1] 渲染为可点击原文溯源按钮并触发回调", async () => {
    const onOpen = vi.fn();
    render(
      <AnswerRenderer
        text="**结论**：需要总监审批 [1]。"
        citations={[MOCK_CITATION]}
        onOpenCitation={onOpen}
      />,
    );
    const btn = screen.getByRole("button", { name: "[1]" });
    await userEvent.click(btn);
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(onOpen).toHaveBeenCalledWith(MOCK_CITATION);
  });

  it("TopNav 在无大模型配置时明确标注检索预览与模型生成未验证", () => {
    render(
      <TopNav
        user={MOCK_USER}
        health={{
          status: "ok",
          app: "WikiVela",
          version: "0.1.0",
          embedding_backend: "ngram_cosine",
          is_neural_embedding: false,
          llm_configured: false,
          response_mode: "retrieval_preview",
        }}
        activeTab="chat"
        onTabChange={vi.fn()}
        onLogout={vi.fn()}
      />,
    );
    expect(screen.getByText(/检索预览模式（模型生成未验证）/)).toBeInTheDocument();
  });

  it("空闲聊天页在 60 秒内零后台运维轮询请求（验证删除旧项目 5 组页头轮询）", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => [],
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<ChatWorkspace user={MOCK_USER} spaces={MOCK_SPACES} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    const initialCalls = fetchMock.mock.calls.length;
    expect(initialCalls).toBe(1); // 仅初始化加载一次会话列表

    // 推进 65 秒模拟空闲等待，确认零额外轮询请求
    await act(async () => {
      await vi.advanceTimersByTimeAsync(65_000);
    });
    expect(fetchMock.mock.calls.length).toBe(initialCalls);
  });

  it("ProvenanceDrawer 在服务端返回 403 撤权错误时显示拒绝访问且不泄露内容", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 403,
      json: async () => ({
        error: { code: "FORBIDDEN", message: "无权查看该资料段落" },
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<ProvenanceDrawer chunkId="chk_revoked_1" onClose={vi.fn()} />);
    await waitFor(() => {
      expect(screen.getByText(/访问已被服务端拒绝 \(403\)/)).toBeInTheDocument();
    });
    expect(screen.getByText("无权查看该资料段落")).toBeInTheDocument();
  });

  it("LoginPage 通过真实 /api/v1/auth/login 完成凭据登录", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        access_token: "wv_test_token",
        expires_at: "2026-12-31T23:59:59Z",
        user: MOCK_USER,
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const onLoggedIn = vi.fn();
    render(<LoginPage onLoggedIn={onLoggedIn} />);
    await userEvent.type(screen.getByLabelText("账号"), "employee");
    await userEvent.type(screen.getByLabelText("密码"), "Employee@WikiVela2026");
    await userEvent.click(screen.getByRole("button", { name: /登录 WikiVela/ }));

    await waitFor(() => {
      expect(onLoggedIn).toHaveBeenCalledWith(MOCK_USER);
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/auth/login",
      expect.objectContaining({ method: "POST" }),
    );
  });
});
