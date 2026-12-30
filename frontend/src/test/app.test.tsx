import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AnswerRenderer } from "../components/AnswerRenderer";
import { AppSidebar } from "../components/AppSidebar";
import { ChatWorkspace } from "../components/ChatWorkspace";
import { LibrariesHome } from "../components/LibrariesHome";
import { LibraryCard } from "../components/LibraryCard";
import { LoginPage } from "../components/LoginPage";
import { ProvenanceDrawer } from "../components/ProvenanceDrawer";
import { RecentDocumentsList } from "../components/RecentDocumentsList";
import { SaveAnswerModal } from "../components/SaveAnswerModal";
import { DEFAULT_HOME_VIEW } from "../lib/workspaceVisuals";
import type {
  CitationItem,
  SessionSummary,
  SpaceSummary,
  UserProfile,
  WorkspaceDocument,
} from "../types";

const MOCK_USER: UserProfile = {
  user_id: "usr_member",
  username: "member",
  display_name: "李敏",
  department: "产品部",
  system_role: "member",
};

const MOCK_ADMIN: UserProfile = {
  user_id: "usr_admin",
  username: "admin",
  display_name: "张明",
  department: "技术部",
  system_role: "admin",
};

const MOCK_SPACES: SpaceSummary[] = [
  {
    kb_id: "kb-ops",
    name: "设备运维手册",
    description: "日常巡检与故障排查",
    visibility: "restricted",
    user_role: "reader",
    ready_versions: 3,
    document_count: 2,
    last_document_at: "2026-12-30T10:00:00Z",
    failed_versions: 0,
    member_count: 2,
    created_at: "2026-01-01T00:00:00Z",
  },
];

const MULTI_SPACES: SpaceSummary[] = [
  {
    kb_id: "kb-alpha",
    name: "阿尔法研发规范与上线检查清单超长名称测试用于验证卡片折行与截断表现",
    description: "",
    visibility: "restricted",
    user_role: "manager",
    ready_versions: 5,
    document_count: 3,
    last_document_at: "2026-12-30T08:00:00Z",
    failed_versions: 1,
    member_count: 4,
    created_at: "2026-01-01T00:00:00Z",
  },
  {
    kb_id: "kb-beta",
    name: "客户支持常见问题库",
    description: "售后排障与工单规范",
    visibility: "public_org",
    user_role: "reader",
    ready_versions: 4,
    failed_versions: 0,
    member_count: 9,
    created_at: "2026-06-15T00:00:00Z",
  },
  {
    kb_id: "kb-gamma",
    name: "硬件标定手册",
    description: "传感器出厂标定流程",
    visibility: "restricted",
    user_role: "manager",
    ready_versions: 2,
    document_count: 2,
    last_document_at: "2026-12-31T01:00:00Z",
    failed_versions: 0,
    member_count: 3,
    created_at: "2026-02-01T00:00:00Z",
  },
];

const EMPTY_ADMIN_SPACES: SpaceSummary[] = [
  {
    kb_id: "kb-empty",
    name: "空白项目库",
    description: "等待添加第一份文档",
    visibility: "restricted",
    user_role: "manager",
    ready_versions: 0,
    failed_versions: 0,
    member_count: 1,
    created_at: "2026-01-01T00:00:00Z",
  },
];

const MOCK_SESSIONS: SessionSummary[] = [
  {
    session_id: "sess_1",
    user_id: "usr_member",
    title: "定影组件排查记录",
    kb_ids: ["kb-ops"],
    message_count: 2,
    created_at: "2026-01-02T00:00:00Z",
    updated_at: "2026-01-02T00:00:00Z",
  },
  {
    session_id: "sess_2",
    user_id: "usr_member",
    title: "热备通道切换步骤",
    kb_ids: ["kb-ops"],
    message_count: 4,
    created_at: "2026-01-03T00:00:00Z",
    updated_at: "2026-01-03T00:00:00Z",
  },
];

const MOCK_RECENT_DOCS: WorkspaceDocument[] = [
  {
    kb_id: "kb-alpha",
    kb_name: "研发规范库",
    doc_id: "doc_1",
    version_id: "ver_1",
    title: "发版核对清单",
    updated_at: "2026-12-31T01:30:00Z",
  },
  {
    kb_id: "kb-beta",
    kb_name: "客户支持库",
    doc_id: "doc_2",
    version_id: "ver_2",
    title: "发版核对清单",
    updated_at: "2026-12-31T01:20:00Z",
  },
  {
    kb_id: "kb-gamma",
    kb_name: "硬件标定手册",
    doc_id: "doc_3",
    version_id: "ver_3",
    title: "传感器零点校准表",
    updated_at: "2026-12-30T20:00:00Z",
  },
  {
    kb_id: "kb-alpha",
    kb_name: "研发规范库",
    doc_id: "doc_4",
    version_id: "ver_4",
    title: "灰度回滚操作步骤",
    updated_at: "2026-12-30T19:00:00Z",
  },
  {
    kb_id: "kb-beta",
    kb_name: "客户支持库",
    doc_id: "doc_5",
    version_id: "ver_5",
    title: "工单分级响应时限",
    updated_at: "2026-12-30T18:00:00Z",
  },
  {
    kb_id: "kb-gamma",
    kb_name: "硬件标定手册",
    doc_id: "doc_6",
    version_id: "ver_6",
    title: "超出五条限制不应显示的文档",
    updated_at: "2026-12-30T17:00:00Z",
  },
];

const MOCK_CITATION: CitationItem = {
  citation_index: 1,
  chunk_id: "chk_demo_1",
  version_id: "ver_demo_1",
  doc_id: "doc_demo_1",
  kb_id: "kb-ops",
  doc_title: "激光打印维护指南",
  policy_code: "DOC-12345678",
  version_label: "v1.0",
  effective_from: null,
  effective_to: null,
  clause_code: "第 2 页",
  section_path: "激光打印维护指南 > 第 2 页",
  line_start: 2,
  line_end: 2,
  excerpt: "当面板出现 E-42 告警时，先重启定影组件。",
};

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("WikiVela 工作台与首页导航单元测试（Mock Fetch / 夹具）", () => {
  it("AnswerRenderer 将 [1] 渲染为可点击原文引用并触发回调", async () => {
    const onOpen = vi.fn();
    render(
      <AnswerRenderer
        text="出现 E-42 告警时先重启定影组件 [1]。"
        citations={[MOCK_CITATION]}
        onOpenCitation={onOpen}
      />,
    );
    const btn = screen.getByRole("button", { name: "[1]" });
    await userEvent.click(btn);
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(onOpen).toHaveBeenCalledWith(MOCK_CITATION);
  });

  it("AppSidebar 支持搜索入口、会话标题筛选、收起/展开侧栏与准确选中状态", async () => {
    const onOpenSearch = vi.fn();
    const onToggleCollapsed = vi.fn();
    const onSelectSession = vi.fn();
    const { rerender } = render(
      <AppSidebar
        user={MOCK_USER}
        activeView="libraries"
        spacesCount={3}
        sessions={MOCK_SESSIONS}
        activeSessionId={null}
        collapsed={false}
        mobileOpen={false}
        onToggleCollapsed={onToggleCollapsed}
        onCloseMobile={vi.fn()}
        onOpenSearch={onOpenSearch}
        onNewChat={vi.fn()}
        onOpenLibraries={vi.fn()}
        onSelectSession={onSelectSession}
        onDeleteSession={vi.fn()}
        onLogout={vi.fn()}
      />,
    );

    expect(screen.getByRole("button", { name: /知识库/ })).toHaveAttribute(
      "aria-current",
      "page",
    );
    await userEvent.click(screen.getByRole("button", { name: /查找文档/ }));
    expect(onOpenSearch).toHaveBeenCalledTimes(1);

    // 会话标题筛选
    const filterInput = screen.getByLabelText("筛选会话标题");
    await userEvent.type(filterInput, "热备");
    expect(screen.getByRole("button", { name: "热备通道切换步骤" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "定影组件排查记录" })).not.toBeInTheDocument();

    await userEvent.clear(filterInput);
    await userEvent.type(filterInput, "不存在的标题");
    expect(screen.getByText("未找到匹配的会话")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "清空筛选" }));
    expect(screen.getByRole("button", { name: "定影组件排查记录" })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "定影组件排查记录" }));
    expect(onSelectSession).toHaveBeenCalledWith("sess_1");

    // 侧栏收起按钮
    await userEvent.click(screen.getByRole("button", { name: "收起侧栏" }));
    expect(onToggleCollapsed).toHaveBeenCalledTimes(1);

    // 渲染收起后的窄图标侧栏
    rerender(
      <AppSidebar
        user={MOCK_USER}
        activeView="chat"
        spacesCount={3}
        sessions={MOCK_SESSIONS}
        activeSessionId="sess_1"
        collapsed={true}
        mobileOpen={false}
        onToggleCollapsed={onToggleCollapsed}
        onCloseMobile={vi.fn()}
        onOpenSearch={onOpenSearch}
        onNewChat={vi.fn()}
        onOpenLibraries={vi.fn()}
        onSelectSession={onSelectSession}
        onDeleteSession={vi.fn()}
        onLogout={vi.fn()}
      />,
    );
    expect(screen.getByLabelText("主侧栏")).toHaveAttribute("data-collapsed", "true");
    expect(screen.getByRole("button", { name: "展开侧栏" })).toBeInTheDocument();
    expect(screen.queryByText("最近会话")).not.toBeInTheDocument();
  });

  it("LibraryCard 严格区分去重文档数与版本数，空简介不渲染占位语并支持长库名", async () => {
    const onOpen = vi.fn();
    const onAsk = vi.fn();
    const { rerender } = render(
      <LibraryCard
        space={MULTI_SPACES[0]}
        isAdmin={true}
        onOpenLibrary={onOpen}
        onAskLibrary={onAsk}
      />,
    );

    expect(screen.getByText("3 篇文档")).toBeInTheDocument();
    expect(screen.getByText(/1 份待处理/)).toBeInTheDocument();
    expect(screen.queryByText("团队共享资料空间")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /进入知识库/ }));
    expect(onOpen).toHaveBeenCalledWith("kb-alpha");
    await userEvent.click(screen.getByRole("button", { name: /在本库提问/ }));
    expect(onAsk).toHaveBeenCalledWith("kb-alpha");

    // 无 document_count 时不得将 ready_versions 标为“篇文档”
    rerender(
      <LibraryCard
        space={MULTI_SPACES[1]}
        isAdmin={false}
        onOpenLibrary={onOpen}
        onAskLibrary={onAsk}
      />,
    );
    expect(screen.getByText("4 个可用版本")).toBeInTheDocument();
    expect(screen.queryByText("4 篇文档")).not.toBeInTheDocument();
  });

  it("RecentDocumentsList 空数据时隐藏整块，有数据时最多展示 5 条并区分同名文档所属库", async () => {
    const { container, rerender } = render(
      <RecentDocumentsList
        documents={[]}
        onSelectDocument={vi.fn()}
      />,
    );
    expect(container.firstChild).toBeNull();

    const onSelect = vi.fn();
    rerender(
      <RecentDocumentsList
        documents={MOCK_RECENT_DOCS}
        onSelectDocument={onSelect}
      />,
    );
    expect(screen.getByText("最近更新")).toBeInTheDocument();
    expect(screen.getAllByText("发版核对清单")).toHaveLength(2);
    expect(screen.getAllByText("研发规范库").length).toBeGreaterThan(0);
    expect(screen.getAllByText("客户支持库").length).toBeGreaterThan(0);
    expect(screen.queryByText("超出五条限制不应显示的文档")).not.toBeInTheDocument();

    await userEvent.click(screen.getAllByRole("button", { name: /查看原文：发版核对清单/ })[0]);
    expect(onSelect).toHaveBeenCalledWith(MOCK_RECENT_DOCS[0], expect.anything());
  });

  it("LibrariesHome 适配空库、单库、多库布局，支持按名称筛选与排序且渲染多张卡片零额外请求", () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    // 1) 空库：管理员可见新建知识库，普通成员不可见
    const { rerender } = render(
      <LibrariesHome
        user={MOCK_ADMIN}
        spaces={[]}
        viewState={DEFAULT_HOME_VIEW}
        onViewStateChange={vi.fn()}
        onOpenSearch={vi.fn()}
        onSelectRecentDocument={vi.fn()}
        onOpenLibrary={vi.fn()}
        onAskLibrary={vi.fn()}
        onSpacesChanged={vi.fn()}
      />,
    );
    expect(screen.getAllByRole("button", { name: "新建知识库" }).length).toBeGreaterThan(0);

    rerender(
      <LibrariesHome
        user={MOCK_USER}
        spaces={[]}
        viewState={DEFAULT_HOME_VIEW}
        onViewStateChange={vi.fn()}
        onOpenSearch={vi.fn()}
        onSelectRecentDocument={vi.fn()}
        onOpenLibrary={vi.fn()}
        onAskLibrary={vi.fn()}
        onSpacesChanged={vi.fn()}
      />,
    );
    expect(screen.queryByRole("button", { name: "新建知识库" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重新加载" })).toBeInTheDocument();

    // 2) 单库：不渲染多余多库筛选条
    rerender(
      <LibrariesHome
        user={MOCK_USER}
        spaces={MOCK_SPACES}
        viewState={DEFAULT_HOME_VIEW}
        onViewStateChange={vi.fn()}
        onOpenSearch={vi.fn()}
        onSelectRecentDocument={vi.fn()}
        onOpenLibrary={vi.fn()}
        onAskLibrary={vi.fn()}
        onSpacesChanged={vi.fn()}
      />,
    );
    expect(screen.queryByLabelText("按名称查找知识库")).not.toBeInTheDocument();
    expect(screen.getByText("设备运维手册")).toBeInTheDocument();

    // 3) 多库：展示筛选、排序与最近更新列表，且零额外网络请求
    rerender(
      <LibrariesHome
        user={MOCK_ADMIN}
        spaces={MULTI_SPACES}
        recentDocuments={MOCK_RECENT_DOCS.slice(0, 3)}
        viewState={{ filterQuery: "硬件", sortBy: "updated_desc", scrollTop: 0 }}
        onViewStateChange={vi.fn()}
        onOpenSearch={vi.fn()}
        onSelectRecentDocument={vi.fn()}
        onOpenLibrary={vi.fn()}
        onAskLibrary={vi.fn()}
        onSpacesChanged={vi.fn()}
      />,
    );
    expect(screen.getByText("最近更新")).toBeInTheDocument();
    const allLibsSection = screen.getByRole("region", { name: "全部知识库" });
    expect(within(allLibsSection).getByRole("button", { name: "硬件标定手册" })).toBeInTheDocument();
    expect(within(allLibsSection).queryByRole("button", { name: "客户支持常见问题库" })).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("ChatWorkspace 展示检索预览说明、按当前库动态生成开场问题、无专项题目且空闲 65 秒零轮询", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => [
        {
          version_id: "v1",
          doc_id: "d1",
          kb_id: "kb-ops",
          policy_code: "DOC-001",
          title: "激光打印维护指南",
          filename: "printer.pdf",
          file_format: "pdf",
          file_size: 1024,
          version_label: "v1.0",
          index_status: "ready",
          is_active: true,
          location_unit: "page",
          source_origin: "upload",
          tags: [],
          has_explicit_policy_code: false,
          attempt_count: 1,
          chunk_count: 3,
          rule_count: 0,
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        },
      ],
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ChatWorkspace
        user={MOCK_USER}
        health={{
          status: "ok",
          app: "WikiVela",
          version: "0.2.0",
          embedding_backend: "ngram_cosine",
          is_neural_embedding: false,
          llm_configured: false,
          response_mode: "retrieval_preview",
        }}
        spaces={MOCK_SPACES}
      />,
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });

    expect(screen.getByText("检索预览")).toBeInTheDocument();
    expect(screen.getByText(/当前未接入对话模型，回答仅展示检索到的原文摘录/)).toBeInTheDocument();
    expect(screen.getByText(/激光打印维护指南/)).toBeInTheDocument();
    expect(screen.queryByText(/跨版本申请日切换/)).not.toBeInTheDocument();
    expect(screen.queryByText(/2026-06-30/)).not.toBeInTheDocument();
    expect(screen.queryByText(/V1/)).not.toBeInTheDocument();

    const initialCalls = fetchMock.mock.calls.length;
    expect(initialCalls).toBe(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(65_000);
    });
    expect(fetchMock.mock.calls.length).toBe(initialCalls);
  });

  it("ChatWorkspace 所选知识库无文档时引导添加文档而不显示专项题目", async () => {
    const onAddDocs = vi.fn();
    render(
      <ChatWorkspace
        user={MOCK_ADMIN}
        spaces={EMPTY_ADMIN_SPACES}
        onAddDocumentsToLibrary={onAddDocs}
      />,
    );
    expect(screen.getByText(/所选知识库里还没有可用文档/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "添加文档" }));
    expect(onAddDocs).toHaveBeenCalledWith("kb-empty");
  });

  it("LoginPage 空库时展示首次初始化管理员引导，已初始化时不含硬编码演示凭据按钮", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce({
      ok: true,
      json: async () => ({ initialized: false }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const { unmount } = render(<LoginPage onLoggedIn={vi.fn()} />);
    await waitFor(() => {
      expect(screen.getByText(/创建首个管理员账号/)).toBeInTheDocument();
    });
    unmount();

    const fetchInitialized = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ initialized: true }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          access_token: "wv_real_token",
          expires_at: "2026-12-31T23:59:59Z",
          user: MOCK_USER,
        }),
      });
    vi.stubGlobal("fetch", fetchInitialized);

    const onLoggedIn = vi.fn();
    render(<LoginPage onLoggedIn={onLoggedIn} />);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /登录 WikiVela/ })).toBeInTheDocument();
    });
    expect(screen.queryByText(/体验 V1/)).not.toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("账号"), "member");
    await userEvent.type(screen.getByLabelText("密码"), "StrongPass2026");
    await userEvent.click(screen.getByRole("button", { name: /登录 WikiVela/ }));

    await waitFor(() => {
      expect(onLoggedIn).toHaveBeenCalledWith(MOCK_USER);
    });
  });

  it("ProvenanceDrawer 无权限时展示可读中文错误提示与返回操作", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 403,
      json: async () => ({
        error: { code: "FORBIDDEN", message: "无权查看该资料段落" },
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const onClose = vi.fn();
    render(
      <ProvenanceDrawer
        chunkId="chk_revoked_1"
        backLabel="返回原问题"
        onClose={onClose}
      />,
    );
    await waitFor(() => {
      expect(screen.getByText(/无权查看这篇文档/)).toBeInTheDocument();
    });
    await userEvent.click(screen.getAllByRole("button", { name: /返回原问题/ })[0]);
    expect(onClose).toHaveBeenCalled();
  });

  it("SaveAnswerModal 预填正文时去除冗余 [1] 编号并展示目标库与参考出处", () => {
    render(
      <SaveAnswerModal
        sessionId="sess_1"
        messageId="msg_1"
        defaultTitle="告警处理说明"
        defaultContent="先切换备用通道 CH-B [1]，再记录基线日志 [2]。"
        citations={[MOCK_CITATION]}
        targetSpace={EMPTY_ADMIN_SPACES[0]}
        onClose={vi.fn()}
        onSaved={vi.fn()}
      />,
    );
    const textarea = screen.getByLabelText(/文档正文/) as HTMLTextAreaElement;
    expect(textarea.value).toBe("先切换备用通道 CH-B，再记录基线日志。");
    expect(screen.getByText(/空白项目库/)).toBeInTheDocument();
    expect(screen.getByText(/激光打印维护指南/)).toBeInTheDocument();
  });
});
