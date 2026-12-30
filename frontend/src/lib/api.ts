import type {
  AuditRecord,
  ChatResponse,
  ChunkDetailResponse,
  DocumentVersionSummary,
  HealthInfo,
  IngestionJobSummary,
  PolicyRuleView,
  SessionDetailResponse,
  SessionSummary,
  SpaceMember,
  SpaceSummary,
  SupportedFormatItem,
  UserProfile,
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

async function requestJson<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const token = getStoredToken();
  const headers = new Headers(options.headers ?? {});
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (!(options.body instanceof FormData) && options.body && !headers.has("Content-Type")) {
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
        message = typeof errBody.detail === "string" ? errBody.detail : JSON.stringify(errBody.detail);
      }
    } catch {
      // 保留默认错误消息
    }
    throw new ApiError(resp.status, code, message);
  }

  return (await resp.json()) as T;
}

export const api = {
  health: () => requestJson<HealthInfo>("/health"),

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

  listSpaces: () => requestJson<SpaceSummary[]>("/api/v1/spaces"),
  createSpace: (payload: { name: string; description: string; visibility: "public_org" | "restricted" }) =>
    requestJson<SpaceSummary>("/api/v1/spaces", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listMembers: (kbId: string) => requestJson<SpaceMember[]>(`/api/v1/spaces/${kbId}/members`),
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
  listDocuments: (kbId: string) =>
    requestJson<DocumentVersionSummary[]>(`/api/v1/spaces/${kbId}/documents`),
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
  retryVersion: (
    versionId: string,
    opts: { file?: File | null; effective_from?: string; effective_to?: string; version_label?: string },
  ) => {
    const fd = new FormData();
    if (opts.file) fd.append("file", opts.file);
    if (opts.effective_from?.trim()) fd.append("effective_from", opts.effective_from.trim());
    if (opts.effective_to?.trim()) fd.append("effective_to", opts.effective_to.trim());
    if (opts.version_label?.trim()) fd.append("version_label", opts.version_label.trim());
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
    requestJson<{ ok: boolean }>(`/api/v1/versions/${versionId}`, { method: "DELETE" }),
  getChunkDetail: (chunkId: string) =>
    requestJson<ChunkDetailResponse>(`/api/v1/chunks/${chunkId}`),
  getVersionSource: (versionId: string) =>
    requestJson<{
      version_id: string;
      doc_title: string;
      policy_code: string;
      version_label: string;
      effective_from: string | null;
      effective_to: string | null;
      filename: string;
      content: string;
    }>(`/api/v1/versions/${versionId}/source`),

  listSessions: () => requestJson<SessionSummary[]>("/api/v1/sessions"),
  getSession: (sessionId: string) =>
    requestJson<SessionDetailResponse>(`/api/v1/sessions/${sessionId}`),
  deleteSession: (sessionId: string) =>
    requestJson<{ ok: boolean }>(`/api/v1/sessions/${sessionId}`, { method: "DELETE" }),

  streamChat: async (
    payload: {
      query: string;
      kb_ids: string[];
      apply_date?: string | null;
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
