import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LoginPage } from "../components/LoginPage";
import { EnterprisePage } from "../features/enterprise/EnterprisePage";
import { enterpriseApi } from "../features/enterprise/api";
import { api } from "../lib/api";
import type { SpaceSummary, UserProfile } from "../types";

const ADMIN_USER: UserProfile = {
  user_id: "usr_admin",
  username: "admin",
  display_name: "林管理员",
  department: "安全合规部",
  system_role: "admin",
};

const MEMBER_USER: UserProfile = {
  user_id: "usr_mem",
  username: "member_zhou",
  display_name: "周明",
  department: "客户支持",
  system_role: "member",
};

const SPACES: SpaceSummary[] = [
  {
    kb_id: "kb_rd",
    name: "研发中心",
    description: "研发制度",
    visibility: "restricted",
    created_at: "2026-01-01T00:00:00Z",
    user_role: "manager",
    document_count: 3,
    ready_versions: 3,
    failed_versions: 0,
    member_count: 2,
  },
];

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("v0.7 EnterprisePage & LoginPage SSO", () => {
  it("blocks non-admin members from accessing enterprise governance controls", () => {
    render(<EnterprisePage user={MEMBER_USER} spaces={SPACES} />);
    expect(screen.getByText("仅系统管理员可访问企业治理控制台")).toBeInTheDocument();
  });

  it("renders all 4 enterprise tabs and runs protocol self-test & audit verify", async () => {
    vi.spyOn(enterpriseApi, "listSsoProviders").mockResolvedValue({ providers: [] });
    vi.spyOn(enterpriseApi, "listDepartmentBindings").mockResolvedValue({
      bindings: [
        {
          binding_id: "dep_1",
          department: "研发中心",
          kb_id: "kb_rd",
          kb_name: "研发中心",
          role: "reader",
          created_by: "usr_admin",
          created_at: "2026-01-01T00:00:00Z",
        },
      ],
    });
    vi.spyOn(enterpriseApi, "getFormats").mockResolvedValue({
      ocr_configured: false,
      ocr_note: "未配置 WIKIVELA_OCR_ENDPOINT",
      formats: [
        { extension: "xlsx", status: "supported", label: "Excel (.xlsx)", note: "多工作表" },
        { extension: "pptx", status: "supported", label: "PowerPoint (.pptx)", note: "幻灯片" },
      ],
    });
    vi.spyOn(enterpriseApi, "listBatches").mockResolvedValue({ batches: [] });
    vi.spyOn(enterpriseApi, "wecomSelfTest").mockResolvedValue({
      ok: true,
      protocol: "WeCom WXBizMsgCrypt",
      checks: { url_verification_roundtrip: true, encrypted_xml_roundtrip: true },
      elapsed_ms: 1.2,
    });
    vi.spyOn(enterpriseApi, "listMigrations").mockResolvedValue({
      migrations: [
        {
          version: "0001",
          name: "enterprise_sso_and_department_rbac",
          checksum: "abc123",
          applied_at: "2026-01-01T00:00:00Z",
        },
      ],
    });
    vi.spyOn(enterpriseApi, "listAudit").mockResolvedValue({ entries: [] });
    vi.spyOn(enterpriseApi, "verifyAudit").mockResolvedValue({
      ok: true,
      checked_entries: 5,
      head_hash: "1234567890abcdef1234567890abcdef",
      broken_at_id: null,
      reason: "审计哈希链完整无篡改",
    });

    render(<EnterprisePage user={ADMIN_USER} spaces={SPACES} />);
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "移除映射 研发中心" }),
      ).toBeInTheDocument();
    });

    // 切换到异步多格式导入
    fireEvent.click(screen.getByRole("tab", { name: "异步多格式导入" }));
    await waitFor(() => {
      expect(screen.getByText("Excel (.xlsx)")).toBeInTheDocument();
      expect(screen.getByText("PowerPoint (.pptx)")).toBeInTheDocument();
    });

    // 切换到协议自检并运行企微自检
    fireEvent.click(screen.getByRole("tab", { name: "企微/飞书真协议自检" }));
    fireEvent.click(screen.getByRole("button", { name: "运行企微 AES/XML 协议自检" }));
    await waitFor(() => {
      expect(screen.getByText(/自检通过/)).toBeInTheDocument();
    });

    // 切换到防篡改审计与迁移并执行校验
    fireEvent.click(screen.getByRole("tab", { name: "防篡改审计与迁移" }));
    await waitFor(() => {
      expect(screen.getByText(/v0001 · enterprise_sso_and_department_rbac/)).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "校验审计哈希链" }));
    await waitFor(() => {
      expect(screen.getByText(/审计哈希链完整无篡改/)).toBeInTheDocument();
    });
  });

  it("shows enterprise SSO buttons on LoginPage only when enabled providers exist", async () => {
    vi.spyOn(api, "bootstrapStatus").mockResolvedValue({
      initialized: true,
      sso_providers: [
        { provider_id: "sso_okta", name: "企业 Okta", protocol: "oidc" },
      ],
    } as never);

    render(<LoginPage onLoggedIn={vi.fn()} />);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /使用 企业 Okta 登录/ })).toBeInTheDocument();
    });
  });
});
