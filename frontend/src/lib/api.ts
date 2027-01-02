import type {
  WikiOrganization,
  WikiDraftInput, WikiGenerateInput, WikiGeneratedDraft, WikiPageDetail, WikiPageSummary,
  WikiPublishInput, WikiRevisionItem, WikiImpactReport,
  ChunkPage, Inspection, ModelDraft, ModelProbe, ModelProvider, ModelSettings,
  AuditRecord,
  BatchUploadResponse,
  BootstrapStatus,
  ChatResponse,
  ChunkDetailResponse,
  DocumentVersionSummary,
  HealthInfo,
  InSpaceSearchHit,
  IngestionJobSummary,
  PolicyRuleView,
  SessionDetailResponse,
  SessionSummary,
  SpaceMember,
  SpaceSummary,
  SupportedFormatItem,
  TagCountItem,
  UserProfile,
  VersionSourceResponse,
  WorkspaceDocument,
} from "../types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");
const TOKEN_KEY = "wikivela_access_token";

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export function getStoredToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  try {
    if (token) {
      window.localStorage.setItem(TOKEN_KEY, token);
    } else {
      window.localStorage.removeItem(TOKEN_KEY);
    }
  } catch {
    // 忽略受限浏览器存储错误
  }
}

export async function requestJson<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const token = getStoredToken();
  const headers = new Headers(options.headers ?? {});
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (
    !(options.body instanceof FormData) &&
    options.body &&
    !headers.has("Content-Type")
  ) {
    headers.set("Content-Type", "application/json");
  }

  const resp = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });

  if (!resp.ok) {
    let code = `HTTP_${resp.status}`;
    let message = `请求失败 (${resp.status})`;
    try {
      const errBody = await resp.json();
      if (errBody?.error?.message) {
        message = errBody.error.message;
        code = errBody.error.code ?? code;
      } else if (errBody?.detail) {
        message =
          typeof errBody.detail === "string"
            ? errBody.detail
            : JSON.stringify(errBody.detail);
      }
    } catch {
      // 保留默认错误消息
    }
    throw new ApiError(resp.status, code, message);
  }

  return (await resp.json()) as T;
}

export const api = {
  organizeWiki: (kbId: string, options: {apply?: boolean; enabled?: boolean; mode?: "tags" | "semantic"; preview_id?: string} = {}) =>
    requestJson<WikiOrganization>(`/api/v1/wiki/spaces/${encodeURIComponent(kbId)}/organize`,
      { method: "POST", body: JSON.stringify(options) }),
  listWikiPages: (kbId: string, opts?: { q?: string; status?: string }) =>
    requestJson<WikiPageSummary[]>(`/api/v1/wiki/spaces/${encodeURIComponent(kbId)}?${new URLSearchParams(opts)}`),
  getWikiPage: (id: string) => requestJson<WikiPageDetail>(`/api/v1/wiki/pages/${encodeURIComponent(id)}`),
  saveWikiDraft: (input: WikiDraftInput) =>
    requestJson<WikiPageDetail>("/api/v1/wiki/drafts", {method:"POST",body:JSON.stringify(input)}),
  publishWikiPage: (id: string, input: WikiPublishInput) =>
    requestJson<WikiPageDetail>(`/api/v1/wiki/pages/${encodeURIComponent(id)}/publish`, {method:"POST",body:JSON.stringify(input)}),
  listWikiRevisions: (id: string) =>
    requestJson<WikiRevisionItem[]>(`/api/v1/wiki/pages/${encodeURIComponent(id)}/revisions`),
  restoreWikiDraft: (id: string, targetRevision: number, baseRevision: number) =>
    requestJson<WikiPageDetail>(`/api/v1/wiki/pages/${encodeURIComponent(id)}/restore`, {
      method:"POST",body:JSON.stringify({target_revision:targetRevision,base_revision:baseRevision})}),
  getWikiImpact: (kbId: string) =>
    requestJson<WikiImpactReport>(`/api/v1/wiki/spaces/${encodeURIComponent(kbId)}/impact`),
  generateWikiDraft: (input: WikiGenerateInput, signal?: AbortSignal) =>
    requestJson<WikiGeneratedDraft>("/api/v1/wiki/generate", {method:"POST",body:JSON.stringify(input),signal}),
  getModelSettings: () => requestJson<ModelSettings>("/api/v1/models/settings"),
  listModelProviders: () => requestJson<ModelProvider[]>("/api/v1/models/providers"),
  testModel: (draft: ModelDraft) => requestJson<ModelProbe>("/api/v1/models/test",
    { method: "POST", body: JSON.stringify(draft) }),
  activateModel: (draft: ModelDraft & { test_id: string }) => requestJson<ModelSettings>(
    "/api/v1/models/activate", { method: "POST", body: JSON.stringify(draft) }),
  restoreModel: (revision: number) => requestJson<ModelSettings>("/api/v1/models/restore",
    { method: "POST", body: JSON.stringify({ revision }) }),
  listDocumentChunks: (versionId: string, cursor = 0) => requestJson<ChunkPage>(
    `/api/v1/versions/${encodeURIComponent(versionId)}/chunks?cursor=${cursor}`),
  inspectRetrieval: (query: string, kbIds: string[], documentIds?: string[], applyDate?: string | null) =>
    requestJson<Inspection>("/api/v1/retrieval/inspect", { method: "POST",
      body: JSON.stringify({query, kb_ids: kbIds, document_ids: documentIds, apply_date: applyDate}) }),
  health: () => requestJson<HealthInfo>("/health"),

  bootstrapStatus: () => requestJson<BootstrapStatus>("/api/v1/auth/bootstrap-status"),

  bootstrapAdmin: async (payload: {
    username: string;
    password: string;
    display_name: string;
    department: string;
  }) => {
    const res = await requestJson<{
      access_token: string;
      expires_at: string;
      user: UserProfile;
    }>("/api/v1/auth/bootstrap", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    setStoredToken(res.access_token);
    return res;
  },

  login: async (username: string, password: string) => {
    const res = await requestJson<{
      access_token: string;
      expires_at: string;
      user: UserProfile;
    }>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
    setStoredToken(res.access_token);
    return res;
  },

  logout: async () => {
    try {
      await requestJson<{ ok: boolean }>("/api/v1/auth/logout", { method: "POST" });
    } finally {
      setStoredToken(null);
    }
  },

  me: () => requestJson<UserProfile>("/api/v1/auth/me"),
  listUsers: () => requestJson<UserProfile[]>("/api/v1/auth/users"),
  createUser: (payload: {
    username: string;
    password: string;
    display_name: string;
    department: string;
    system_role: "admin" | "member";
  }) =>
    requestJson<UserProfile>("/api/v1/auth/users", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listSpaces: () => requestJson<SpaceSummary[]>("/api/v1/spaces"),
  recentDocuments: (limit = 5, signal?: AbortSignal) =>
    requestJson<WorkspaceDocument[]>(`/api/v1/workspace/recent?limit=${limit}`, { signal }),
  searchDocuments: (query: string, signal?: AbortSignal) =>
    requestJson<WorkspaceDocument[]>(`/api/v1/workspace/search?q=${encodeURIComponent(query.trim())}`, { signal }),
  createSpace: (payload: {
    name: string;
    description: string;
    visibility: "public_org" | "restricted";
  }) =>
    requestJson<SpaceSummary>("/api/v1/spaces", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listMembers: (kbId: string) =>
    requestJson<SpaceMember[]>(`/api/v1/spaces/${kbId}/members`),
  grantMember: (kbId: string, userId: string, role: "reader" | "manager") =>
    requestJson<SpaceMember[]>(`/api/v1/spaces/${kbId}/members`, {
      method: "POST",
      body: JSON.stringify({ user_id: userId, role }),
    }),
  revokeMember: (kbId: string, userId: string) =>
    requestJson<SpaceMember[]>(`/api/v1/spaces/${kbId}/members/${userId}`, {
      method: "DELETE",
    }),
  recentAudit: (limit = 30) =>
    requestJson<AuditRecord[]>(`/api/v1/spaces/audit/recent?limit=${limit}`),

  listFormats: () => requestJson<SupportedFormatItem[]>("/api/v1/formats"),

  listDocuments: (
    kbId: string,
    params?: {
      q?: string;
      status?: string;
      tag?: string;
      sort?: string;
      include_superseded?: boolean;
    },
  ) => {
    const sp = new URLSearchParams();
    if (params?.q?.trim()) sp.set("q", params.q.trim());
    if (params?.status && params.status !== "all") sp.set("status", params.status);
    if (params?.tag?.trim()) sp.set("tag", params.tag.trim());
    if (params?.sort) sp.set("sort", params.sort);
    if (params?.include_superseded) sp.set("include_superseded", "true");
    const qs = sp.toString();
    return requestJson<DocumentVersionSummary[]>(
      `/api/v1/spaces/${kbId}/documents${qs ? `?${qs}` : ""}`,
    );
  },

  listSpaceTags: (kbId: string) =>
    requestJson<TagCountItem[]>(`/api/v1/spaces/${kbId}/tags`),

  searchInSpace: (kbId: string, q: string, tag?: string) => {
    const sp = new URLSearchParams({ q: q.trim() });
    if (tag?.trim()) sp.set("tag", tag.trim());
    return requestJson<InSpaceSearchHit[]>(
      `/api/v1/spaces/${kbId}/search?${sp.toString()}`,
    );
  },

  uploadDocument: (
    kbId: string,
    file: File,
    overrides: Record<string, string> = {},
  ) => {
    const fd = new FormData();
    fd.append("file", file);
    Object.entries(overrides).forEach(([k, v]) => {
      if (v.trim() !== "") fd.append(k, v.trim());
    });
    return requestJson<DocumentVersionSummary>(
      `/api/v1/spaces/${kbId}/documents/upload`,
      { method: "POST", body: fd },
    );
  },

  batchUploadDocuments: (kbId: string, files: File[], tagsCsv = "") => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    if (tagsCsv.trim()) fd.append("tags", tagsCsv.trim());
    return requestJson<BatchUploadResponse>(
      `/api/v1/spaces/${kbId}/documents/batch-upload`,
      { method: "POST", body: fd },
    );
  },

  updateDocument: (
    docId: string,
    file: File,
    opts?: { title?: string; tags?: string; version_label?: string },
  ) => {
    const fd = new FormData();
    fd.append("file", file);
    if (opts?.title?.trim()) fd.append("title", opts.title.trim());
    if (opts?.tags !== undefined) fd.append("tags", opts.tags);
    if (opts?.version_label?.trim()) fd.append("version_label", opts.version_label.trim());
    return requestJson<DocumentVersionSummary>(`/api/v1/documents/${docId}/update`, {
      method: "POST",
      body: fd,
    });
  },

  listDocumentVersions: (docId: string) =>
    requestJson<DocumentVersionSummary[]>(`/api/v1/documents/${docId}/versions`),

  updateDocumentTags: (docId: string, tags: string[]) =>
    requestJson<{ doc_id: string; tags: string[] }>(`/api/v1/documents/${docId}/tags`, {
      method: "PATCH",
      body: JSON.stringify({ tags }),
    }),

  deleteDocument: (docId: string) =>
    requestJson<{ ok: boolean }>(`/api/v1/documents/${docId}`, {
      method: "DELETE",
    }),

  saveAnswerAsDocument: (payload: {
    target_kb_id: string;
    session_id: string;
    message_id: string;
    title: string;
    content: string;
    tags: string[];
  }) =>
    requestJson<DocumentVersionSummary>("/api/v1/documents/from-answer", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  retryVersion: (
    versionId: string,
    opts: {
      file?: File | null;
      effective_from?: string;
      effective_to?: string;
      version_label?: string;
    },
  ) => {
    const fd = new FormData();
    if (opts.file) fd.append("file", opts.file);
    if (opts.effective_from?.trim())
      fd.append("effective_from", opts.effective_from.trim());
    if (opts.effective_to?.trim()) fd.append("effective_to", opts.effective_to.trim());
    if (opts.version_label?.trim())
      fd.append("version_label", opts.version_label.trim());
    return requestJson<DocumentVersionSummary>(`/api/v1/versions/${versionId}/retry`, {
      method: "POST",
      body: fd,
    });
  },

  listJobs: (versionId: string) =>
    requestJson<IngestionJobSummary[]>(`/api/v1/versions/${versionId}/jobs`),
  listRules: (versionId: string) =>
    requestJson<PolicyRuleView[]>(`/api/v1/versions/${versionId}/rules`),
  confirmRule: (versionId: string, ruleId: string, confirmed: boolean) =>
    requestJson<{ rule_id: string; confirmed: boolean }>(
      `/api/v1/versions/${versionId}/rules/${ruleId}`,
      { method: "PATCH", body: JSON.stringify({ confirmed }) },
    ),
  deleteVersion: (versionId: string) =>
    requestJson<{ ok: boolean }>(`/api/v1/versions/${versionId}`, {
      method: "DELETE",
    }),

  getChunkDetail: (chunkId: string) =>
    requestJson<ChunkDetailResponse>(`/api/v1/chunks/${chunkId}`),
  getVersionSource: (versionId: string) =>
    requestJson<VersionSourceResponse>(`/api/v1/versions/${versionId}/source`),

  downloadVersionFile: async (versionId: string, fallbackName: string) => {
    const token = getStoredToken();
    const headers = new Headers();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const resp = await fetch(`${API_BASE}/api/v1/versions/${versionId}/download`, {
      headers,
    });
    if (!resp.ok) {
      let msg = `下载失败 (${resp.status})`;
      try {
        const body = await resp.json();
        if (body?.error?.message) msg = body.error.message;
      } catch {
        // ignore
      }
      throw new ApiError(resp.status, `HTTP_${resp.status}`, msg);
    }
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fallbackName;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },

  listSessions: () => requestJson<SessionSummary[]>("/api/v1/sessions"),
  getSession: (sessionId: string) =>
    requestJson<SessionDetailResponse>(`/api/v1/sessions/${sessionId}`),
  deleteSession: (sessionId: string) =>
    requestJson<{ ok: boolean }>(`/api/v1/sessions/${sessionId}`, {
      method: "DELETE",
    }),

  streamChat: async (
    payload: {
      query: string;
      kb_ids: string[];
      document_ids?: string[];
      apply_date?: string | null;
      as_of_time?: string | null;
      recipient_scope?: string | null;
      session_id?: string | null;
    },
    handlers: {
      onMeta?: (meta: Partial<ChatResponse>) => void;
      onDelta?: (text: string) => void;
      onDone?: (finalResp: ChatResponse) => void;
    },
    signal?: AbortSignal,
  ): Promise<ChatResponse> => {
    const token = getStoredToken();
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    };
    if (token) headers.Authorization = `Bearer ${token}`;

    const resp = await fetch(`${API_BASE}/api/v1/chat/stream`, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      signal,
    });
    if (!resp.ok) {
      let code = `HTTP_${resp.status}`;
      let message = `提问失败 (${resp.status})`;
      try {
        const body = await resp.json();
        if (body?.error?.message) {
          message = body.error.message;
          code = body.error.code ?? code;
        }
      } catch {
        // fallback
      }
      throw new ApiError(resp.status, code, message);
    }

    const reader = resp.body?.getReader();
    if (!reader) {
      throw new ApiError(500, "STREAM_UNAVAILABLE", "浏览器不支持流式响应读取");
    }

    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    let currentEvent = "message";
    let donePayload: ChatResponse | null = null;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const frames = buffer.split("\n\n");
      buffer = frames.pop() ?? "";
      for (const frame of frames) {
        currentEvent = "message";
        const dataLines: string[] = [];
        for (const rawLine of frame.split("\n")) {
          const line = rawLine.trimEnd();
          if (line.startsWith("event:")) {
            currentEvent = line.slice(6).trim();
          } else if (line.startsWith("data:")) {
            dataLines.push(line.slice(5).trim());
          }
        }
        if (!dataLines.length) continue;
        const parsed = JSON.parse(dataLines.join("\n"));
        if (currentEvent === "meta") {
          handlers.onMeta?.(parsed);
        } else if (currentEvent === "delta") {
          handlers.onDelta?.(parsed.text ?? "");
        } else if (currentEvent === "done") {
          donePayload = parsed as ChatResponse;
          handlers.onDone?.(donePayload);
        }
      }
    }

    if (!donePayload) {
      throw new ApiError(500, "STREAM_INCOMPLETE", "问答流意外中断，未保存残缺记录");
    }
    return donePayload;
  },
};
