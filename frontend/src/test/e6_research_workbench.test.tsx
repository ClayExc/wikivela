import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ResearchWorkbenchPanel } from "../features/research/ResearchWorkbenchPanel";

describe("E6 ResearchWorkbenchPanel", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders report diff, precision review tasks, skipped rating/historical list, paused FAQ resume, and brief note preservation", async () => {
    const overviewPayload = {
      kb_id: "kb_res",
      documents: [
        {
          doc_id: "doc_new",
          version_id: "v2",
          kb_id: "kb_res",
          title: "天恒科技三季报点评",
          policy_code: "R-2",
          doc_type: "research_commentary",
          company: "天恒科技",
          research_team: "电子研究组",
          reporting_period: "2025E",
          published_at: "2025-10-30",
          correction_status: "normal",
        },
        {
          doc_id: "doc_old",
          version_id: "v1",
          kb_id: "kb_res",
          title: "天恒科技深度研报",
          policy_code: "R-1",
          doc_type: "research_commentary",
          company: "天恒科技",
          research_team: "电子研究组",
          reporting_period: "2025E",
          published_at: "2025-09-01",
          correction_status: "normal",
        },
      ],
      review_tasks: [
        {
          task_id: "rev_1",
          change_event_id: "chg_1",
          kb_id: "kb_res",
          company: "天恒科技",
          research_team: "电子研究组",
          target_type: "client_reply",
          target_id: "rep_1",
          target_title: "天恒科技客户答复（引盈利预测）",
          target_section_id: "reply_body",
          reason_code: "forecast_down_rating_unchanged",
          confidence: "exact_lineage",
          is_archived_target: true,
          status: "pending",
        },
      ],
      paused_faqs: [
        {
          faq_id: "faq_1",
          source_doc_id: "doc_new",
          reason: "三季报会计差错更正",
          paused_at: "2025-10-30T10:00:00Z",
          standard_question: "恒通光电2025Q3归母净利润是多少？",
          answer: "12.50亿元",
        },
      ],
      briefs: [
        {
          brief_id: "brf_1",
          kb_id: "kb_res",
          title: "恒通光电秋季路演简报",
          company: "恒通光电",
          status: "draft",
          revision: 1,
          sections: [
            {
              section_id: "sec_1",
              section_order: 1,
              heading: "核心盈利数据",
              body: "2025Q3 归母净利润 10.80 亿元",
              researcher_notes: "【研究员批注】重点解释车载镜头毛利。",
              source_doc_id: "doc_new",
              source_version_id: "v2",
              source_chunk_id: "chk_1",
              cited_claim_kind: "forecast",
              has_conflict: true,
              conflict_suggestion: "源文已刷新，请复核批注",
            },
          ],
        },
      ],
      dual_index_snapshots: [
        {
          snapshot_id: "snap_1",
          doc_id: "doc_new",
          active_version_id: "v2",
          chunk_count: 4,
          chunk_fingerprint: "abcdef123456",
          diff_stats_json: "{}",
          switched_at: "2025-10-30T10:00:00Z",
        },
      ],
      presets: {
        chat_presets: {
          "deepseek-v4-flash": {
            provider: "deepseek",
            model: "deepseek-v4-flash",
            note: "推荐",
          },
        },
        reranker_presets: {
          "qwen3-reranker": {
            provider: "qwen",
            model: "Qwen3-Reranker-8B",
            note: "精排",
          },
        },
      },
    };

    const comparePayload = {
      change_event_id: "chg_2",
      company: "天恒科技",
      research_team: "电子研究组",
      same_team: true,
      forecast_down_rating_unchanged: true,
      changed_claim_kinds: ["forecast"],
      diffs: [
        {
          company: "天恒科技",
          research_team: "电子研究组",
          forecast_period: "2025E",
          claim_kind: "forecast",
          metric_name: "归母净利润",
          old_value: 12.0,
          new_value: 9.6,
          unit: "亿元",
          delta: -2.4,
          pct_change: -20,
          direction: "down",
          old_quote: "12.0亿元",
          new_quote: "9.6亿元",
        },
      ],
      review_tasks: overviewPayload.review_tasks,
      skipped_materials: [
        {
          target_type: "roadshow_brief",
          target_id: "brf_rt",
          target_title: "天恒科技评级卡片（仅引评级）",
          cited_claim_kinds: ["rating"],
          skipped_reason: "仅引用投资评级，且本次修订评级未变，已精准跳过",
        },
      ],
    };

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/overview")) {
        return new Response(JSON.stringify(overviewPayload), { status: 200 });
      }
      if (url.includes("/changes/compare")) {
        return new Response(JSON.stringify(comparePayload), { status: 200 });
      }
      if (url.includes("/faqs/faq_1/resume")) {
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      }
      if (url.includes("/apply-correction")) {
        return new Response(
          JSON.stringify({
            ok: true,
            updated_section_ids: ["sec_1"],
            untouched_section_ids: ["sec_2"],
            preserved_notes_count: 1,
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    });

    render(<ResearchWorkbenchPanel kbId="kb_res" canManage={true} />);

    await waitFor(() => {
      expect(screen.getByText("投研变更追踪与精准复核")).toBeInTheDocument();
    });
    expect(screen.getByText("deepseek-v4-flash")).toBeInTheDocument();
    expect(screen.getByText("Qwen3-Reranker-8B")).toBeInTheDocument();
    expect(screen.getByText("天恒科技客户答复（引盈利预测）")).toBeInTheDocument();
    expect(screen.getByText("留档原件保护")).toBeInTheDocument();
    expect(screen.getByText("恒通光电2025Q3归母净利润是多少？")).toBeInTheDocument();

    // 触发比对并验证跳过的评级材料展示
    fireEvent.click(screen.getByRole("button", { name: "执行比对" }));
    await waitFor(() => {
      expect(screen.getByText(/天恒科技评级卡片（仅引评级）/)).toBeInTheDocument();
    });
    expect(screen.getByText(/下调 \(-20%\)/)).toBeInTheDocument();

    // 触发同步更正保留批注
    fireEvent.click(screen.getByRole("button", { name: "同步源文档更正（保留批注）" }));
    await waitFor(() => {
      expect(screen.getByText(/保留 1 个未关联段落与 1 条研究员批注/)).toBeInTheDocument();
    });

    // 触发恢复暂停 FAQ
    fireEvent.click(screen.getByRole("button", { name: "复核后恢复直答" }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/api/v1/research/faqs/faq_1/resume"),
        expect.anything(),
      );
    });
  });
});
