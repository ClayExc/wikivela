/**
 * v0.4 团队 Wiki 前端适配层与辅助函数。
 *
 * 共享类型与 HTTP 调用以 Codex 写入的 `frontend/src/types.ts` 与
 * `frontend/src/lib/api.ts` 为唯一事实来源，保留可注入 `WikiClient` 接口便于组件单测。
 */
import { api, ApiError } from "../../lib/api";
import type {
  WikiDraftInput,
  WikiGeneratedDraft,
  WikiGenerateInput,
  WikiImpactItem,
  WikiImpactReport,
  WikiOutdatedDoc,
  WikiPageDetail,
  WikiPageStatus,
  WikiPageSummary,
  WikiPublishInput,
  WikiRelatedPage,
  WikiRevisionItem,
  WikiSourceRef,
} from "../../types";

export type {
  WikiDraftInput,
  WikiGeneratedDraft,
  WikiGenerateInput,
  WikiImpactItem,
  WikiImpactReport,
  WikiOutdatedDoc,
  WikiPageDetail,
  WikiPageStatus,
  WikiPageSummary,
  WikiPublishInput,
  WikiRelatedPage,
  WikiRevisionItem,
  WikiSourceRef,
};

export class WikiApiUnavailableError extends Error {
  readonly methodName: string;
  constructor(methodName: string) {
    super(`团队 Wiki 接口（${methodName}）尚未接通（未验证）`);
    this.name = "WikiApiUnavailableError";
    this.methodName = methodName;
  }
}

export interface WikiClient {
  listWikiPages: (
    kbId: string,
    opts?: { q?: string; status?: string },
  ) => Promise<WikiPageSummary[]>;
  getWikiPage: (pageId: string) => Promise<WikiPageDetail>;
  saveWikiDraft: (input: WikiDraftInput) => Promise<WikiPageDetail>;
  publishWikiPage: (
    pageId: string,
    input: WikiPublishInput,
  ) => Promise<WikiPageDetail>;
  listWikiRevisions: (pageId: string) => Promise<WikiRevisionItem[]>;
  restoreWikiDraft: (
    pageId: string,
    targetRevision: number,
    baseRevision: number,
  ) => Promise<WikiPageDetail>;
  getWikiImpact: (kbId: string) => Promise<WikiImpactReport>;
  generateWikiDraft: (
    input: WikiGenerateInput,
    signal?: AbortSignal,
  ) => Promise<WikiGeneratedDraft>;
}

export function isWikiUnavailableError(
  err: unknown,
  treat404AsUnavailable = false,
): boolean {
  if (err instanceof WikiApiUnavailableError) return true;
  if (err instanceof ApiError) {
    if (err.status === 501) return true;
    if (treat404AsUnavailable && err.status === 404) return true;
  }
  return false;
}

export const defaultWikiClient: WikiClient = {
  listWikiPages: (kbId, opts) => api.listWikiPages(kbId, opts),
  getWikiPage: (pageId) => api.getWikiPage(pageId),
  saveWikiDraft: (input) => api.saveWikiDraft(input),
  publishWikiPage: (pageId, input) => api.publishWikiPage(pageId, input),
  listWikiRevisions: (pageId) => api.listWikiRevisions(pageId),
  restoreWikiDraft: (pageId, targetRevision, baseRevision) =>
    api.restoreWikiDraft(pageId, targetRevision, baseRevision),
  getWikiImpact: (kbId) => api.getWikiImpact(kbId),
  generateWikiDraft: (input, signal) => api.generateWikiDraft(input, signal),
};

/**
 * 检查正文中的 `[n]` 引用编号是否全部存在于已选 `source_refs` 中。
 * 用于阻止越界引用或 AI 生成草稿无有效引用时直接发布。
 */
export function validateWikiCitations(
  content: string,
  sourceRefs: WikiSourceRef[],
): {
  referencedIndices: number[];
  outOfBoundsIndices: number[];
  unusedIndices: number[];
} {
  const validSet = new Set(sourceRefs.map((r) => r.ref_index));
  const referenced = new Set<number>();
  const prose = content.replace(/`{3}[\s\S]*?`{3}|~~~[\s\S]*?~~~|`[^`\n]*`/g, "");
  const matches = prose.matchAll(/\[(\d+)\]/g);
  for (const m of matches) {
    const n = Number(m[1]);
    if (Number.isInteger(n) && n > 0) {
      referenced.add(n);
    }
  }
  const referencedIndices = [...referenced].sort((a, b) => a - b);
  const outOfBoundsIndices = referencedIndices.filter((n) => !validSet.has(n));
  const unusedIndices = [...validSet]
    .filter((n) => !referenced.has(n))
    .sort((a, b) => a - b);
  return { referencedIndices, outOfBoundsIndices, unusedIndices };
}

/**
 * 合并来自同一文档版本的多个片段用于底部出处展示，同时保留每条独立定位。
 */
export interface GroupedWikiSource {
  key: string;
  doc_id: string;
  version_id: string;
  doc_title: string;
  version_label: string;
  hasOutdated: boolean;
  hasUnavailable: boolean;
  refs: WikiSourceRef[];
}

export function groupWikiSources(refs: WikiSourceRef[]): GroupedWikiSource[] {
  const map = new Map<string, GroupedWikiSource>();
  for (const ref of refs) {
    const key = `${ref.doc_id}::${ref.version_id}`;
    const existing = map.get(key);
    if (existing) {
      existing.refs.push(ref);
      if (ref.status === "outdated") existing.hasOutdated = true;
      if (ref.status === "unavailable") existing.hasUnavailable = true;
    } else {
      map.set(key, {
        key,
        doc_id: ref.doc_id,
        version_id: ref.version_id,
        doc_title: ref.doc_title,
        version_label: ref.version_label,
        hasOutdated: ref.status === "outdated",
        hasUnavailable: ref.status === "unavailable",
        refs: [ref],
      });
    }
  }
  return [...map.values()];
}
