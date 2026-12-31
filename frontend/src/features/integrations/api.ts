/**
 * v0.6 数据源中心、同步条目、作用域 API Key 与企业渠道前端客户端。
 */
import { requestJson } from "../../lib/api";

export interface SyncSourceItem {
  source_id: string;
  kb_id: string;
  name: string;
  connector_kind: "feishu-wiki" | "feishu-drive" | "confluence" | "gitlab";
  host: string;
  root_id: string;
  branch_ref: string;
  folder_path: string;
  credential_alias: string;
  has_credential: boolean;
  delete_policy: "retain" | "quarantine";
  schedule_interval_sec: number;
  enabled: boolean;
  sync_generation: number;
  last_sync_at: string | null;
  last_success_at: string | null;
  last_status: string;
  last_summary: Record<string, number>;
  last_error: string | null;
}

export interface SyncTrackedEntry {
  item_id: string;
  source_id: string;
  kb_id: string;
  resource_ref: string;
  doc_id: string | null;
  title: string;
  state: "synced" | "local_modified" | "quarantined" | "source_deleted" | "failed";
  last_error: string | null;
  updated_at: string;
}

export interface SourcePreviewResult {
  source_id: string;
  kb_id: string;
  found: number;
  items: Array<{
    key: string;
    title: string;
    filename: string;
    size_bytes: number;
    sha256: string;
  }>;
}

export interface ApiKeyItem {
  key_id: string;
  name: string;
  key_prefix: string;
  owner_user_id: string;
  scopes: string[];
  kb_ids: string[];
  agent_id: string | null;
  rate_limit_rpm: number;
  expires_at: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
  created_at: string;
  raw_key?: string;
}

export interface ChannelItem {
  channel_id: string;
  channel_type: "web_embed" | "wecom_bot" | "feishu_bot";
  name: string;
  agent_id: string;
  kb_ids: string[];
  secret_alias: string;
  has_secret: boolean;
  rate_limit_rpm: number;
  allow_anonymous: boolean;
  enabled: boolean;
  created_at: string;
}

export const integrationsApi = {
  listSources: (kbId?: string) =>
    requestJson<SyncSourceItem[]>(
      kbId ? `/api/v1/sources?kb_id=${encodeURIComponent(kbId)}` : "/api/v1/sources",
    ),
  createSource: (payload: {
    kb_id: string;
    name: string;
    connector_kind: string;
    root_id: string;
    host?: string;
    branch_ref?: string;
    folder_path?: string;
    credential_alias?: string;
    delete_policy?: "retain" | "quarantine";
    schedule_interval_sec?: number;
  }) =>
    requestJson<SyncSourceItem>("/api/v1/sources", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateSource: (sourceId: string, payload: Record<string, unknown>) =>
    requestJson<SyncSourceItem>(`/api/v1/sources/${encodeURIComponent(sourceId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteSource: (sourceId: string) =>
    requestJson<{ ok: boolean }>(`/api/v1/sources/${encodeURIComponent(sourceId)}`, {
      method: "DELETE",
    }),
  testSource: (sourceId: string) =>
    requestJson<{ ok: boolean; message: string; found: number }>(
      `/api/v1/sources/${encodeURIComponent(sourceId)}/test`,
      { method: "POST" },
    ),
  previewSource: (sourceId: string) =>
    requestJson<SourcePreviewResult>(
      `/api/v1/sources/${encodeURIComponent(sourceId)}/preview`,
      { method: "POST" },
    ),
  triggerSync: (sourceId: string, executeNow = true) =>
    requestJson<{ job_id: string; status: string; error_message: string | null }>(
      `/api/v1/sources/${encodeURIComponent(sourceId)}/sync`,
      { method: "POST", body: JSON.stringify({ execute_now: executeNow }) },
    ),
  listSourceItems: (sourceId: string) =>
    requestJson<SyncTrackedEntry[]>(
      `/api/v1/sources/${encodeURIComponent(sourceId)}/items`,
    ),
  confirmQuarantinedDelete: (sourceId: string, itemId: string) =>
    requestJson<{ ok: boolean }>(
      `/api/v1/sources/${encodeURIComponent(sourceId)}/items/${encodeURIComponent(itemId)}/confirm-delete`,
      { method: "POST" },
    ),

  listApiKeys: () => requestJson<ApiKeyItem[]>("/api/v1/api-keys"),
  createApiKey: (payload: {
    name: string;
    kb_ids: string[];
    agent_id?: string | null;
    expires_days?: number;
    rate_limit_rpm?: number;
  }) =>
    requestJson<ApiKeyItem>("/api/v1/api-keys", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  revokeApiKey: (keyId: string) =>
    requestJson<ApiKeyItem>(`/api/v1/api-keys/${encodeURIComponent(keyId)}/revoke`, {
      method: "POST",
    }),

  listChannels: () => requestJson<ChannelItem[]>("/api/v1/channels"),
  createChannel: (payload: {
    channel_type: "web_embed" | "wecom_bot" | "feishu_bot";
    name: string;
    agent_id: string;
    kb_ids: string[];
    secret_alias?: string;
    rate_limit_rpm?: number;
    allow_anonymous?: boolean;
  }) =>
    requestJson<ChannelItem>("/api/v1/channels", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  toggleChannel: (channelId: string, enabled: boolean) =>
    requestJson<ChannelItem>(
      `/api/v1/channels/${encodeURIComponent(channelId)}/toggle`,
      { method: "POST", body: JSON.stringify({ enabled }) },
    ),
  deleteChannel: (channelId: string) =>
    requestJson<{ ok: boolean }>(`/api/v1/channels/${encodeURIComponent(channelId)}`, {
      method: "DELETE",
    }),
  sandboxOpenAsk: (rawKey: string, query: string) =>
    requestJson<{
      run_id: string;
      status: string;
      answer: string;
      citations: Array<{
        citation_index: number;
        doc_title: string;
        clause_code: string;
      }>;
      elapsed_ms: number;
    }>("/api/v1/open/ask", {
      method: "POST",
      headers: { "X-API-Key": rawKey },
      body: JSON.stringify({ query }),
    }),
  sandboxEmbedAsk: (channelId: string, query: string) =>
    requestJson<{
      run_id: string;
      status: string;
      answer: string;
      citations: Array<{
        citation_index: number;
        doc_title: string;
        clause_code: string;
        download_allowed: boolean;
      }>;
      deduplicated: boolean;
    }>(`/api/v1/channels/${encodeURIComponent(channelId)}/embed/ask`, {
      method: "POST",
      body: JSON.stringify({ query, session_id: "local_sandbox" }),
    }),
};
