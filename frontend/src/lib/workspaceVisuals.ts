import {
  Archive,
  Bookmark,
  BookOpen,
  Compass,
  FileText,
  FolderKanban,
  Layers,
  Library,
  type LucideIcon,
} from "lucide-react";
import type { SpaceSummary } from "../types";

export type HomeSortBy = "updated_desc" | "name_asc" | "docs_desc";

export interface HomeViewState {
  filterQuery: string;
  sortBy: HomeSortBy;
  scrollTop: number;
}

export const DEFAULT_HOME_VIEW: HomeViewState = {
  filterQuery: "",
  sortBy: "updated_desc",
  scrollTop: 0,
};

export interface LibraryVisual {
  Icon: LucideIcon;
  iconBg: string;
  iconColor: string;
  badgeBg: string;
  badgeText: string;
}

const LIBRARY_VISUALS: LibraryVisual[] = [
  {
    Icon: BookOpen,
    iconBg: "bg-[#e8eefb]",
    iconColor: "text-[#233d70]",
    badgeBg: "bg-[#eff3fd]",
    badgeText: "text-[#233d70]",
  },
  {
    Icon: Layers,
    iconBg: "bg-[#eaf3fa]",
    iconColor: "text-[#0369a1]",
    badgeBg: "bg-[#f0f7fc]",
    badgeText: "text-[#0369a1]",
  },
  {
    Icon: FolderKanban,
    iconBg: "bg-[#f1ecf8]",
    iconColor: "text-[#65518b]",
    badgeBg: "bg-[#f5f1fb]",
    badgeText: "text-[#65518b]",
  },
  {
    Icon: Library,
    iconBg: "bg-[#faf3e7]",
    iconColor: "text-[#b45309]",
    badgeBg: "bg-[#fcf7ee]",
    badgeText: "text-[#b45309]",
  },
  {
    Icon: FileText,
    iconBg: "bg-[#eff1fb]",
    iconColor: "text-[#4338ca]",
    badgeBg: "bg-[#f4f5fc]",
    badgeText: "text-[#4338ca]",
  },
  {
    Icon: Compass,
    iconBg: "bg-[#eef1f9]",
    iconColor: "text-[#425788]",
    badgeBg: "bg-[#f3f5fc]",
    badgeText: "text-[#425788]",
  },
  {
    Icon: Bookmark,
    iconBg: "bg-[#f6eef7]",
    iconColor: "text-[#7e22ce]",
    badgeBg: "bg-[#faf4fb]",
    badgeText: "text-[#7e22ce]",
  },
  {
    Icon: Archive,
    iconBg: "bg-[#eef2f5]",
    iconColor: "text-[#334155]",
    badgeBg: "bg-[#f4f6f8]",
    badgeText: "text-[#334155]",
  },
];

function hashString(input: string): number {
  let h = 2166136261;
  for (let i = 0; i < input.length; i += 1) {
    h ^= input.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  h ^= h >>> 16;
  h = Math.imul(h, 0x85ebca6b);
  h ^= h >>> 13;
  h = Math.imul(h, 0xc2b2ae35);
  h ^= h >>> 16;
  return h >>> 0;
}

/**
 * 基于稳定 kb_id 生成固定的浅色图标配色，排序、筛选或增删知识库时不会漂移。
 */
export function getLibraryVisual(kbId: string): LibraryVisual {
  const idx = hashString(kbId || "default") % LIBRARY_VISUALS.length;
  return LIBRARY_VISUALS[idx];
}

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return "";
  const diffMs = Date.now() - ts;
  if (diffMs < 0) {
    return new Date(ts).toLocaleDateString("zh-CN");
  }
  const mins = Math.floor(diffMs / 60_000);
  if (mins < 1) return "刚刚";
  if (mins < 60) return `${mins} 分钟前`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  if (days === 1) return "昨天";
  if (days < 7) return `${days} 天前`;
  const d = new Date(ts);
  const now = new Date();
  if (d.getFullYear() === now.getFullYear()) {
    return `${d.getMonth() + 1}月${d.getDate()}日`;
  }
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export function formatFullTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return "";
  return new Date(ts).toLocaleString("zh-CN");
}

/**
 * 严格区分后端去重文档数 document_count 与历史版本计数 ready_versions。
 */
export function getSpaceCountLabel(space: SpaceSummary): string {
  if (typeof space.document_count === "number") {
    return `${space.document_count} 篇文档`;
  }
  return `${space.ready_versions} 个可用版本`;
}

export function sortSpaces(
  spaces: SpaceSummary[],
  sortBy: HomeSortBy,
): SpaceSummary[] {
  const list = [...spaces];
  if (sortBy === "name_asc") {
    return list.sort((a, b) => a.name.localeCompare(b.name, "zh-CN"));
  }
  if (sortBy === "docs_desc") {
    return list.sort((a, b) => {
      const ca =
        typeof a.document_count === "number"
          ? a.document_count
          : a.ready_versions;
      const cb =
        typeof b.document_count === "number"
          ? b.document_count
          : b.ready_versions;
      if (cb !== ca) return cb - ca;
      return a.name.localeCompare(b.name, "zh-CN");
    });
  }
  return list.sort((a, b) => {
    const ta = Date.parse(a.last_document_at ?? a.created_at) || 0;
    const tb = Date.parse(b.last_document_at ?? b.created_at) || 0;
    if (tb !== ta) return tb - ta;
    return a.name.localeCompare(b.name, "zh-CN");
  });
}

export function isMacPlatform(): boolean {
  if (typeof navigator === "undefined") return false;
  return /Mac|iPhone|iPad|iPod/i.test(navigator.platform || navigator.userAgent);
}
