import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { KnowledgeGraphPanel } from "../features/graph/KnowledgeGraphPanel";

describe("v0.9 KnowledgeGraphPanel (B2/B3)", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders nodes/edges, opens chunk provenance, revokes edge and resolves patrol for managers, hides writes for readers", async () => {
    let revoked = false;
    let resolved = false;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/graph/relations/") && url.endsWith("/revoke")) {
        revoked = true;
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      }
      if (url.includes("/patrol/resolve")) {
        resolved = true;
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      }
      if (url.includes("/graph")) {
        return new Response(
          JSON.stringify({
            kb_id: "kb_1",
            node_count: revoked ? 0 : 2,
            edge_count: revoked ? 0 : 1,
            relation_types: ["依赖"],
            nodes: revoked
              ? []
              : [
                  { entity_id: "e1", name: "NebulaGateway", entity_type: "system", disambiguator: "", aliases: [], degree: 1 },
                  { entity_id: "e2", name: "AuroraOnCall", entity_type: "system", disambiguator: "", aliases: [], degree: 1 },
                ],
            edges: revoked
              ? []
              : [
                  {
                    relation_id: "rel_1",
                    source_entity_id: "e1",
                    source_name: "NebulaGateway",
                    target_entity_id: "e2",
                    target_name: "AuroraOnCall",
                    relation_type: "依赖",
                    source_doc_id: "doc_1",
                    doc_title: "网关规范",
                    source_version_id: "ver_1",
                    version_label: "v1.0",
                    source_chunk_id: "chk_99",
                    evidence_excerpt: "NebulaGateway 依赖 AuroraOnCall 告警路由",
                    confidence: 0.85,
                    created_by: "system",
                  },
                ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/patrol")) {
        return new Response(
          JSON.stringify({
            kb_id: "kb_1",
            total_issues: 1,
            open_issues: resolved ? 0 : 1,
            resolved_issues: resolved ? 1 : 0,
            issues: [
              {
                issue_id: "iss_1",
                issue_type: "outdated_wiki",
                severity: "medium",
                target_id: "wp_1",
                title: "Wiki 主题「发布治理」来源已更新",
                detail: "保留人工修订并合并最新来源引用",
                resolved,
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: init?.method === "POST" ? 200 : 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const onOpenChunk = vi.fn();
    const { rerender } = render(
      <KnowledgeGraphPanel kbId="kb_1" canManage={true} onOpenChunk={onOpenChunk} />,
    );

    await waitFor(() => {
      expect(screen.getAllByText("NebulaGateway").length).toBeGreaterThan(0);
    });
    fireEvent.click(screen.getByRole("button", { name: "回源原文" }));
    expect(onOpenChunk).toHaveBeenCalledWith("chk_99");

    fireEvent.click(screen.getByRole("button", { name: "标记已复核" }));
    await waitFor(() => {
      expect(screen.getByText("已复核处理")).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: "撤销" }));
    await waitFor(() => {
      expect(screen.getByText(/已撤销错误关系/)).toBeTruthy();
    });

    // 只读成员不应见到管理写按钮
    rerender(<KnowledgeGraphPanel kbId="kb_1" canManage={false} onOpenChunk={onOpenChunk} />);
    expect(screen.queryByRole("button", { name: "刷新图谱" })).toBeNull();
  });
});
