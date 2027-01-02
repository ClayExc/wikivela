import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { WebImportPanel } from "../features/integrations/WebImportPanel";
import type { SpaceSummary } from "../types";

const SPACES: SpaceSummary[] = [
  {
    kb_id: "kb_web_1",
    name: "研发文档库",
    description: "授权网页导入",
    visibility: "restricted",
    created_at: "2026-01-01T00:00:00Z",
    user_role: "manager",
    document_count: 2,
    ready_versions: 2,
    failed_versions: 0,
    member_count: 1,
  },
];

describe("v0.8.1 WebImportPanel (A4)", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("previews pages, allows selective sync, retries failed URLs and warns without deleting missing URLs", async () => {
    let syncCalls = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/v1/enterprise/web-import/preview")) {
        return new Response(
          JSON.stringify({
            pages: [
              {
                url: "https://docs.example.local/guide/a.html",
                title: "部署指南",
                byte_size: 1200,
                content_sha256: "aaaa1111bbbb2222",
                page_status: "new",
              },
              {
                url: "https://docs.example.local/guide/b.html",
                title: "运维手册",
                byte_size: 980,
                content_sha256: "cccc3333dddd4444",
                page_status: "updated",
              },
            ],
            errors: [{ url: "http://169.254.169.254/latest", reason: "SSRF 拦截" }],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/enterprise/web-import/sync")) {
        syncCalls += 1;
        return new Response(
          JSON.stringify({
            imported: syncCalls === 1 ? 1 : 0,
            updated: syncCalls === 1 ? 0 : 1,
            skipped: 0,
            failed: syncCalls === 1 ? 1 : 0,
            items:
              syncCalls === 1
                ? [
                    {
                      url: "https://docs.example.local/guide/a.html",
                      title: "部署指南",
                      status: "imported",
                      doc_id: "doc_1",
                      version_id: "ver_1",
                      version_label: "v1.0",
                      content_sha256: "aaaa1111",
                      error: null,
                    },
                    {
                      url: "https://docs.example.local/guide/b.html",
                      title: "运维手册",
                      status: "failed",
                      doc_id: null,
                      version_id: null,
                      version_label: null,
                      content_sha256: "cccc3333",
                      error: "解析超时",
                    },
                  ]
                : [
                    {
                      url: "https://docs.example.local/guide/b.html",
                      title: "运维手册",
                      status: "updated",
                      doc_id: "doc_2",
                      version_id: "ver_2",
                      version_label: "v2.0",
                      content_sha256: "cccc3333",
                      error: null,
                    },
                  ],
            errors: [],
            missing_urls: [
              {
                doc_id: "doc_old",
                title: "旧页面",
                url: "https://docs.example.local/guide/old.html",
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const onNotice = vi.fn();
    render(<WebImportPanel manageableSpaces={SPACES} onNotice={onNotice} />);

    fireEvent.change(screen.getByLabelText("授权网页起始 URL"), {
      target: { value: "https://docs.example.local/guide/a.html" },
    });
    fireEvent.click(screen.getByRole("button", { name: "预读预览" }));

    await waitFor(() => {
      expect(screen.getByText("部署指南")).toBeTruthy();
      expect(screen.getByText(/SSRF 拦截/)).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: "导入选中页面" }));
    await waitFor(() => {
      expect(screen.getByText(/重试失败项（1）/)).toBeTruthy();
      expect(screen.getByText(/未静默删除/)).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: /重试失败项/ }));
    await waitFor(() => {
      expect(screen.getByText(/已产生新版本 · v2.0/)).toBeTruthy();
    });
    expect(syncCalls).toBe(2);
  });
});
