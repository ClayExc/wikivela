import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../lib/api";
import type { DocumentVersionSummary, SpaceSummary } from "../types";
import {
  WikiApiUnavailableError,
  type WikiClient,
  type WikiPageDetail,
  type WikiPageSummary,
} from "../components/wiki/wikiClient";
import { WikiWorkspace } from "../components/wiki/WikiWorkspace";

const MOCK_SPACE: SpaceSummary = {
  kb_id: "kb-ops",
  name: "设备运维中心",
  description: "硬件故障排查与维护手册",
  visibility: "restricted",
  user_role: "manager",
  document_count: 2,
  ready_versions: 2,
  failed_versions: 0,
  member_count: 2,
  created_at: "2026-12-30T10:00:00Z",
  last_document_at: "2026-12-31T10:00:00Z",
};

const MOCK_DOCS: DocumentVersionSummary[] = [
  {
    version_id: "ver_doc_a",
    doc_id: "doc_a",
    kb_id: "kb-ops",
    policy_code: "OPS-001",
    title: "激光打印运维手册",
    category: "通用资料",
    date_basis: "申请日",
    version_label: "v2.0",
    filename: "laser_ops.md",
    file_format: "md",
    file_size: 4096,
    effective_from: null,
    effective_to: null,
    index_status: "ready",
    error_message: null,
    chunk_count: 2,
    rule_count: 0,
    attempt_count: 1,
    is_active: true,
    location_unit: "line",
    source_origin: "upload",
    source_meta: {},
    superseded_by: null,
    tags: ["运维"],
    has_explicit_policy_code: false,
    summary: "",
    created_at: "2026-12-30T10:00:00Z",
    updated_at: "2026-12-31T08:00:00Z",
  },
];

function makeMockClient(overrides: Partial<WikiClient> = {}): WikiClient {
  return {
    listWikiPages: vi.fn().mockResolvedValue([]),
    getWikiPage: vi.fn().mockRejectedValue(new WikiApiUnavailableError("getWikiPage")),
    saveWikiDraft: vi.fn().mockRejectedValue(new WikiApiUnavailableError("saveWikiDraft")),
    publishWikiPage: vi.fn().mockRejectedValue(new WikiApiUnavailableError("publishWikiPage")),
    listWikiRevisions: vi.fn().mockResolvedValue([]),
    restoreWikiDraft: vi.fn().mockRejectedValue(new WikiApiUnavailableError("restoreWikiDraft")),
    getWikiImpact: vi.fn().mockResolvedValue({ kb_id: "kb-ops", affected_pages: [] }),
    generateWikiDraft: vi.fn().mockRejectedValue(new WikiApiUnavailableError("generateWikiDraft")),
    ...overrides,
  };
}

describe("WikiVela v0.4 团队 Wiki 前端组件与交互测试（Mock 适配层）", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("W01: 未接通后端接口时如实展示未验证提示；空库区分管理员与只读成员视图", async () => {
    // 1) 未接通状态（后端返回 404/501 时如实提示未验证）
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 404,
        json: async () => ({ error: { message: "Not Found" } }),
      }),
    );
    const { rerender } = render(
      <WikiWorkspace
        space={MOCK_SPACE}
        canManage={true}
        readyDocs={MOCK_DOCS}
        modelConfigured={false}
        onOpenChunk={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(
        screen.getByText(/团队 Wiki 后端接口尚未接通（未验证）/),
      ).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "重新检查接口" })).toBeInTheDocument();

    // 2) 空库管理员视角：有新建首篇入口
    const emptyClient = makeMockClient({
      listWikiPages: vi.fn().mockResolvedValue([]),
    });
    rerender(
      <WikiWorkspace
        space={MOCK_SPACE}
        canManage={true}
        readyDocs={MOCK_DOCS}
        modelConfigured={false}
        onOpenChunk={vi.fn()}
        client={emptyClient}
      />,
    );
    await waitFor(() => {
      expect(screen.getByText("这个知识库还没有主题页")).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "新建首篇主题页" })).toBeInTheDocument();

    // 3) 空库只读成员视角：无任何写操作按钮
    rerender(
      <WikiWorkspace
        space={{ ...MOCK_SPACE, user_role: "reader" }}
        canManage={false}
        readyDocs={MOCK_DOCS}
        modelConfigured={false}
        onOpenChunk={vi.fn()}
        client={emptyClient}
      />,
    );
    await waitFor(() => {
      expect(
        screen.getByText("当前知识库还没有已发布的主题页"),
      ).toBeInTheDocument();
    });
    expect(
      screen.queryByRole("button", { name: /新建/ }),
    ).not.toBeInTheDocument();
  });

  it("W02: 支持多份资料合并展示出处、Markdown 表格与内联引用跳转原文、相关页切换与无结果筛选", async () => {
    const pages: WikiPageSummary[] = [
      {
        page_id: "pg_fuser",
        kb_id: "kb-ops",
        title: "定影组件 E-42 告警排查与现场保修全流程操作规范（超长标题场景测试）",
        summary: "汇总运维手册与保修政策的 E-42 处理标准。",
        status: "published",
        revision: 2,
        published_revision: 2,
        has_draft: false,
        source_count: 3,
        updated_at: "2026-12-31T10:00:00Z",
        published_at: "2026-12-31T10:00:00Z",
      },
      {
        page_id: "pg_sla",
        kb_id: "kb-ops",
        title: "硬件备件签收与工单闭环",
        summary: "备件回寄时限与工单附件清单。",
        status: "published",
        revision: 1,
        published_revision: 1,
        has_draft: false,
        source_count: 1,
        updated_at: "2026-12-30T10:00:00Z",
        published_at: "2026-12-30T10:00:00Z",
      },
    ];

    const detailMap: Record<string, WikiPageDetail> = {
      pg_fuser: {
        ...pages[0],
        content:
          "## 排查步骤\n\n出现 E-42 告警先断电冷却 10 分钟 [1]，随后核对风扇转速 [2]。\n\n| 级别 | 响应 SLA |\n|---|---|\n| 一线城市 | 4 工作小时 [3] |\n",
        source_refs: [
          {
            ref_index: 1,
            doc_id: "doc_a",
            version_id: "ver_doc_a",
            chunk_id: "chk_a1",
            doc_title: "激光打印运维手册",
            version_label: "v2.0",
            location_label: "第 1 章",
            section_path: "激光打印运维手册 > 第 1 章",
            excerpt: "第一步立即断电冷却 10 分钟。",
            status: "ok",
          },
          {
            ref_index: 2,
            doc_id: "doc_a",
            version_id: "ver_doc_a",
            chunk_id: "chk_a2",
            doc_title: "激光打印运维手册",
            version_label: "v2.0",
            location_label: "第 2 章",
            section_path: "激光打印运维手册 > 第 2 章",
            excerpt: "核对主控板风扇转速是否低于 2400 RPM。",
            status: "ok",
          },
          {
            ref_index: 3,
            doc_id: "doc_b",
            version_id: "ver_doc_b",
            chunk_id: "chk_b1",
            doc_title: "硬件保修政策",
            version_label: "v1.0",
            location_label: "第 1 页",
            section_path: "硬件保修政策 > 第 1 页",
            excerpt: "一线城市现场更换 SLA 为 4 工作小时。",
            status: "ok",
          },
        ],
        related_pages: [{ page_id: "pg_sla", title: "硬件备件签收与工单闭环" }],
      },
      pg_sla: {
        ...pages[1],
        content: "备件需在 5 个工作日内寄回 [1]。",
        source_refs: [
          {
            ref_index: 1,
            doc_id: "doc_b",
            version_id: "ver_doc_b",
            chunk_id: "chk_b2",
            doc_title: "硬件保修政策",
            version_label: "v1.0",
            location_label: "第 2 页",
            section_path: "硬件保修政策 > 第 2 页",
            excerpt: "5 个工作日内寄回华东维修中心。",
            status: "ok",
          },
        ],
        related_pages: [],
      },
    };

    const client = makeMockClient({
      listWikiPages: vi.fn().mockResolvedValue(pages),
      getWikiPage: vi.fn().mockImplementation(async (id: string) => detailMap[id]),
    });
    const onOpenChunk = vi.fn();

    render(
      <WikiWorkspace
        space={MOCK_SPACE}
        canManage={false}
        readyDocs={MOCK_DOCS}
        modelConfigured={false}
        onOpenChunk={onOpenChunk}
        client={client}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("一线城市")).toBeInTheDocument();
    });

    // 同文档 2 个片段合并在同一个「激光打印运维手册」分组下，且保留独立定位按钮
    const sourcesSection = screen.getByLabelText("参考来源");
    expect(within(sourcesSection).getAllByText("激光打印运维手册")).toHaveLength(1);
    expect(within(sourcesSection).getByText("硬件保修政策")).toBeInTheDocument();

    // 点击正文内联引用 [1] 触发打开对应分块原文
    await userEvent.click(screen.getByRole("button", { name: "[1]" }));
    expect(onOpenChunk).toHaveBeenCalledWith("chk_a1");

    // 点击底部出处 [3] 触发打开第二份文档分块
    await userEvent.click(within(sourcesSection).getByRole("button", { name: /\[3\]/ }));
    expect(onOpenChunk).toHaveBeenCalledWith("chk_b1");

    // 点击相关页面切换阅读
    const relatedSection = screen.getByLabelText("相关页面");
    await userEvent.click(
      within(relatedSection).getByRole("button", { name: "硬件备件签收与工单闭环" }),
    );
    await waitFor(() => {
      expect(screen.getByText(/备件需在 5 个工作日内寄回/)).toBeInTheDocument();
    });

    // 搜索无结果可一键清空
    const searchInput = screen.getByLabelText("搜索主题页标题");
    await userEvent.type(searchInput, "不存在的关键词xyz");
    expect(screen.getByText("当前筛选条件下没有匹配的主题页")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "清空筛选" }));
    expect(
      within(screen.getByLabelText("主题页列表")).getByText("硬件备件签收与工单闭环"),
    ).toBeInTheDocument();
  });

  it("W03: 只读成员不可见草稿；来源失效阻断正文与摘要展示；待复核状态可查看受影响页面", async () => {
    const blockedPage: WikiPageDetail = {
      page_id: "pg_blocked",
      kb_id: "kb-ops",
      title: "机密操作流程",
      summary: "绝不能展示的机密摘要",
      content: "绝不能展示的机密正文内容",
      status: "blocked",
      revision: 3,
      published_revision: 3,
      has_draft: false,
      source_count: 1,
      updated_at: "2026-12-31T09:00:00Z",
      published_at: "2026-12-31T09:00:00Z",
      source_refs: [],
      related_pages: [],
      blocked_reason: "关联文档已被删除",
    };

    const draftSummary: WikiPageSummary = {
      page_id: "pg_draft_secret",
      kb_id: "kb-ops",
      title: "未发布内部草稿",
      summary: "仅管理员可见",
      status: "draft",
      revision: 1,
      published_revision: null,
      has_draft: true,
      source_count: 0,
      updated_at: "2026-12-31T09:00:00Z",
      published_at: null,
    };

    const readerClient = makeMockClient({
      listWikiPages: vi.fn().mockResolvedValue([draftSummary, blockedPage]),
      getWikiPage: vi.fn().mockResolvedValue(blockedPage),
    });

    const { rerender } = render(
      <WikiWorkspace
        space={{ ...MOCK_SPACE, user_role: "reader" }}
        canManage={false}
        readyDocs={MOCK_DOCS}
        modelConfigured={false}
        onOpenChunk={vi.fn()}
        client={readerClient}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText(/依赖来源已删除或当前账号已失去访问权限/)).toBeInTheDocument();
    });
    expect(screen.queryByText("未发布内部草稿")).not.toBeInTheDocument();
    expect(screen.queryByText("绝不能展示的机密摘要")).not.toBeInTheDocument();
    expect(screen.queryByText("绝不能展示的机密正文内容")).not.toBeInTheDocument();

    // 管理员待复核影响列表
    const reviewPage: WikiPageDetail = {
      ...blockedPage,
      page_id: "pg_review",
      title: "定影维护规范",
      summary: "待复核摘要",
      content: "旧版本正文 [1]",
      status: "needs_review",
      blocked_reason: null,
      outdated_docs: [
        {
          doc_id: "doc_a",
          doc_title: "激光打印运维手册",
          old_version_label: "v1.0",
          new_version_label: "v2.0",
        },
      ],
    };
    const managerClient = makeMockClient({
      listWikiPages: vi.fn().mockResolvedValue([reviewPage]),
      getWikiPage: vi.fn().mockResolvedValue(reviewPage),
      getWikiImpact: vi.fn().mockResolvedValue({
        kb_id: "kb-ops",
        affected_pages: [
          {
            page_id: "pg_review",
            title: "定影维护规范",
            status: "needs_review",
            changed_docs: [
              {
                doc_id: "doc_a",
                doc_title: "激光打印运维手册",
                new_version_label: "v2.0",
              },
            ],
          },
        ],
      }),
    });

    rerender(
      <WikiWorkspace
        space={MOCK_SPACE}
        canManage={true}
        readyDocs={MOCK_DOCS}
        modelConfigured={false}
        onOpenChunk={vi.fn()}
        client={managerClient}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText(/关联源资料已更新，本页内容待复核/)).toBeInTheDocument();
    });
    await userEvent.click(screen.getByRole("button", { name: "查看受影响页面" }));
    await waitFor(() => {
      expect(screen.getByText(/变化资料：激光打印运维手册（→ v2.0）/)).toBeInTheDocument();
    });
  });

  it("W04: 无模型手工选题与越界引用阻断、409 并发冲突保留本地草稿、历史版本对比与恢复", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({
          version_id: "ver_doc_a",
          index_status: "ready",
          total: 1,
          next_cursor: null,
          items: [
            {
              chunk_id: "chk_a1",
              chunk_index: 0,
              section_path: "激光打印运维手册 > 第 1 章",
              location_label: "第 1 章",
              excerpt: "先断电冷却 10 分钟再检查散热风扇。",
            },
          ],
        }),
      }),
    );

    const existingPage: WikiPageDetail = {
      page_id: "pg_ops",
      kb_id: "kb-ops",
      title: "运维值班指南",
      summary: "旧摘要",
      content: "第一版说明",
      published_title: "运维值班指南",
      published_summary: "旧摘要",
      published_content: "第一版说明",
      status: "published",
      revision: 2,
      published_revision: 2,
      has_draft: false,
      source_count: 0,
      updated_at: "2026-12-31T08:00:00Z",
      published_at: "2026-12-31T08:00:00Z",
      source_refs: [],
      related_pages: [],
    };

    const saveWikiDraft = vi
      .fn()
      .mockRejectedValueOnce(new ApiError(409, "REVISION_CONFLICT", "修订号 r2 已过期"))
      .mockResolvedValue({
        ...existingPage,
        title: "运维值班指南（修订）",
        content: "已核对说明 [1]",
        revision: 3,
      });
    const publishWikiPage = vi.fn().mockResolvedValue({
      ...existingPage,
      title: "运维值班指南（修订）",
      content: "已核对说明 [1]",
      revision: 4,
      published_revision: 4,
      status: "published",
    });
    const restoreWikiDraft = vi.fn().mockResolvedValue({
      ...existingPage,
      content: "历史 r1 内容",
      revision: 5,
      status: "draft",
      has_draft: true,
    });

    const client = makeMockClient({
      listWikiPages: vi.fn().mockResolvedValue([existingPage]),
      getWikiPage: vi.fn().mockResolvedValue(existingPage),
      saveWikiDraft,
      publishWikiPage,
      listWikiRevisions: vi.fn().mockResolvedValue([
        {
          revision: 2,
          status: "published",
          title: "运维值班指南",
          summary: "旧摘要",
          content: "第一版说明",
          source_count: 0,
          editor_name: "林总监",
          created_at: "2026-12-31T08:00:00Z",
        },
        {
          revision: 1,
          status: "published",
          title: "运维值班指南",
          summary: "初版摘要",
          content: "历史 r1 内容",
          source_count: 0,
          editor_name: "林总监",
          created_at: "2026-12-30T08:00:00Z",
        },
      ]),
      restoreWikiDraft,
    });

    render(
      <WikiWorkspace
        space={MOCK_SPACE}
        canManage={true}
        readyDocs={MOCK_DOCS}
        modelConfigured={false}
        onOpenChunk={vi.fn()}
        client={client}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("第一版说明")).toBeInTheDocument();
    });

    // 1) 历史版本对比与恢复
    await userEvent.click(screen.getByRole("button", { name: "历史" }));
    await waitFor(() => {
      expect(screen.getByText("r1")).toBeInTheDocument();
    });
    await userEvent.click(screen.getByRole("button", { name: "对比" }));
    expect(screen.getByText(/对比：历史修订 r1 → 当前版本 r2/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "恢复为新草稿" }));
    await waitFor(() => {
      expect(restoreWikiDraft).toHaveBeenCalledWith("pg_ops", 1, 2);
    });

    // 2) 编辑态：选取同库分块、故意写入越界引用 [9] 验证发布阻断、触发 409 冲突保留本地草稿
    const titleInput = screen.getByLabelText("主题页标题");
    await userEvent.clear(titleInput);
    await userEvent.type(titleInput, "运维值班指南（修订）");

    await userEvent.click(screen.getByRole("button", { name: /从本库选择片段/ }));
    await userEvent.selectOptions(screen.getByLabelText("选择本库文档"), "ver_doc_a");
    await waitFor(() => {
      expect(screen.getByText(/先断电冷却 10 分钟/)).toBeInTheDocument();
    });
    await userEvent.click(screen.getByRole("button", { name: "添加来源" }));

    const bodyInput = screen.getByLabelText("主题页 Markdown 正文");
    fireEvent.change(bodyInput, { target: { value: "测试越界引用 [9]" } });

    // 409 冲突时保留本地标题与正文
    await userEvent.click(screen.getByRole("button", { name: "保存草稿" }));
    await waitFor(() => {
      expect(screen.getByText(/保存冲突：服务器已有更新的修订版本/)).toBeInTheDocument();
    });
    expect(titleInput).toHaveValue("运维值班指南（修订）");
    expect(bodyInput).toHaveValue("测试越界引用 [9]");

    // 预览差异：越界编号 [9] 阻断发布
    await userEvent.click(screen.getByRole("button", { name: "预览差异并发布" }));
    expect(screen.getByText(/正文中存在未关联来源的越界引用编号 \[9\]/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "确认发布" })).toBeDisabled();

    // 修正为有效引用 [1] 后成功发布
    fireEvent.change(bodyInput, { target: { value: "已核对说明 [1]" } });
    const confirmPubBtn = screen.getByRole("button", { name: "确认发布" });
    expect(confirmPubBtn).toBeEnabled();
    await userEvent.click(confirmPubBtn);
    await waitFor(() => {
      expect(publishWikiPage).toHaveBeenCalledWith("pg_ops", {
        revision: 3,
        reviewed: true,
      });
    });
  });

  it("W05: 模型启用时需先确认发送范围与费用；失败保留手稿；生成结果需人工核对后方可发布", async () => {
    const initialPage: WikiPageDetail = {
      page_id: "pg_ai",
      kb_id: "kb-ops",
      title: "定影排查草稿",
      summary: "",
      content: "我手写的原始草稿",
      status: "draft",
      revision: 1,
      published_revision: null,
      has_draft: true,
      source_count: 1,
      updated_at: "2026-12-31T08:00:00Z",
      published_at: null,
      source_refs: [
        {
          ref_index: 1,
          doc_id: "doc_a",
          version_id: "ver_doc_a",
          chunk_id: "chk_a1",
          doc_title: "激光打印运维手册",
          version_label: "v2.0",
          location_label: "第 1 章",
          section_path: "激光打印运维手册 > 第 1 章",
          excerpt: "断电冷却 10 分钟。",
          status: "ok",
        },
      ],
      related_pages: [],
    };

    const generateWikiDraft = vi
      .fn()
      .mockRejectedValueOnce(new ApiError(502, "LLM_TIMEOUT", "模型超时"))
      .mockResolvedValueOnce({
        title: "定影排查指南（模型草稿）",
        summary: "自动整理的排查步骤",
        content: "1. 先断电冷却 10 分钟 [1]。",
        source_refs: initialPage.source_refs,
        model_used: "deepseek-chat",
        warnings: ["请人工核对温度阈值"],
      });

    const client = makeMockClient({
      listWikiPages: vi.fn().mockResolvedValue([initialPage]),
      getWikiPage: vi.fn().mockResolvedValue(initialPage),
      generateWikiDraft,
    });

    render(
      <WikiWorkspace
        space={MOCK_SPACE}
        canManage={true}
        readyDocs={MOCK_DOCS}
        modelConfigured={true}
        onOpenChunk={vi.fn()}
        client={client}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("我手写的原始草稿")).toBeInTheDocument();
    });
    await userEvent.click(screen.getByRole("button", { name: "继续编辑草稿" }));

    // 1) 点击按所选来源生成 -> 展示范围与费用确认
    await userEvent.click(screen.getByRole("button", { name: "按所选来源生成草稿" }));
    expect(screen.getByText("确认发送范围与费用提示")).toBeInTheDocument();
    expect(screen.getByText(/可能产生少量模型调用费用/)).toBeInTheDocument();

    // 2) 首次生成失败 -> 完整保留手稿
    await userEvent.click(screen.getByRole("button", { name: "确认生成草稿" }));
    await waitFor(() => {
      expect(screen.getByText(/模型生成失败，原有手稿完整保留：模型超时/)).toBeInTheDocument();
    });
    expect(screen.getByLabelText("主题页 Markdown 正文")).toHaveValue("我手写的原始草稿");

    // 3) 第二次生成成功 -> 必须人工勾选核对后才允许发布
    await userEvent.click(screen.getByRole("button", { name: "确认生成草稿" }));
    await waitFor(() => {
      expect(screen.getByText(/已生成模型辅助草稿（deepseek-chat）/)).toBeInTheDocument();
    });
    expect(screen.getByLabelText("主题页 Markdown 正文")).toHaveValue(
      "1. 先断电冷却 10 分钟 [1]。",
    );

    await userEvent.click(screen.getByRole("button", { name: "预览差异并发布" }));
    const confirmPubBtn = screen.getByRole("button", { name: "确认发布" });
    expect(confirmPubBtn).toBeDisabled();
    await userEvent.click(
      screen.getByLabelText(/我已人工核对正文结论与引用出处/),
    );
    expect(confirmPubBtn).toBeEnabled();
  });
});
