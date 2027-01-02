/**
 * v0.7 企业级治理 API 客户端（异步多格式入库、OIDC SSO、动态部门 RBAC、真企微/飞书协议自检、防篡改审计链与迁移）。
 */
import { requestJson, setStoredToken } from "../../lib/api";
import type { UserProfile } from "../../types";

export interface EnterpriseFormatItem {
  extension: string;
  status: string;
  label: string;
  note: string;
}

export interface EnterpriseFormatsResponse {
  ocr_configured: boolean;
  ocr_format?: string;
  vlm_configured?: boolean;
  sync_vs_async_note?: string;
  ocr_note: string;
  formats: EnterpriseFormatItem[];
}

export interface AsyncBatchItem {
  item_id: string;
  filename: string;
  file_format: string;
  file_size: number;
  status: "queued" | "running" | "ready" | "failed";
  doc_id: string | null;
  version_id: string | null;
  chunk_count: number;
  error_message: string | null;
  elapsed_ms: number;
}

export interface AsyncBatch {
  batch_id: string;
  kb_id: string;
  actor_user_id: string;
  status: "queued" | "running" | "completed" | "partial_failed" | "failed";
  total_files: number;
  succeeded_files: number;
  failed_files: number;
  created_at: string;
  updated_at: string;
  items?: AsyncBatchItem[];
}

export interface PublicSsoProvider {
  provider_id: string;
  name: string;
  protocol: "oidc" | "oauth2";
}

export interface SsoProviderItem extends PublicSsoProvider {
  issuer_url: string;
  authorization_endpoint: string;
  token_endpoint: string;
  userinfo_endpoint: string;
  client_id: string;
  client_secret_alias: string;
  has_secret: boolean;
  scopes: string;
  default_department: string;
  auto_provision: boolean;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface DepartmentBinding {
  binding_id: string;
  department: string;
  kb_id: string;
  kb_name?: string;
  role: "reader" | "manager";
  created_by: string;
  created_at: string;
}

export interface OrgSyncStats {
  created: number;
  transferred: number;
  deactivated: number;
  unchanged: number;
}

export interface ProtocolSelfTestResult {
  ok: boolean;
  protocol: string;
  checks: Record<string, boolean>;
  elapsed_ms: number;
}

export interface MigrationRecord {
  version: string;
  name: string;
  checksum: string;
  applied_at: string;
}

export interface EnterpriseAuditEntry {
  id: number;
  actor_user_id: string | null;
  action: string;
  resource_type: string;
  resource_id: string;
  kb_id: string | null;
  outcome: string;
  detail: Record<string, unknown>;
  prev_hash: string;
  entry_hash: string;
  created_at: string;
}

export interface AuditVerifyResult {
  ok: boolean;
  checked_entries: number;
  head_hash?: string;
  broken_at_id: number | null;
  reason: string;
}

export interface WebImportPreviewPage {
  url: string;
  title: string;
  byte_size: number;
  content_sha256: string;
  policy_code?: string;
  page_status?: "new" | "updated" | "unchanged";
}

export interface WebImportSyncItem {
  url: string;
  title: string;
  status: "imported" | "updated" | "skipped" | "failed";
  doc_id: string | null;
  version_id: string | null;
  version_label: string | null;
  content_sha256: string;
  error: string | null;
}

export interface WebImportSyncResponse {
  imported: number;
  updated?: number;
  skipped: number;
  failed?: number;
  items?: WebImportSyncItem[];
  errors: Array<{ url: string; reason: string }>;
  missing_urls?: Array<{ doc_id: string; title: string; url: string }>;
}

export const enterpriseApi = {
  getFormats(): Promise<EnterpriseFormatsResponse> {
    return requestJson<EnterpriseFormatsResponse>("/api/v1/enterprise/formats");
  },

  asyncUpload(kbId: string, files: File[], tags = ""): Promise<AsyncBatch> {
    const fd = new FormData();
    fd.append("kb_id", kbId);
    fd.append("tags", tags);
    for (const f of files) {
      fd.append("files", f);
    }
    return requestJson<AsyncBatch>("/api/v1/enterprise/ingestion/async-upload", {
      method: "POST",
      body: fd,
    });
  },

  listBatches(kbId?: string): Promise<{ batches: AsyncBatch[] }> {
    const q = kbId ? `?kb_id=${encodeURIComponent(kbId)}` : "";
    return requestJson<{ batches: AsyncBatch[] }>(
      `/api/v1/enterprise/ingestion/batches${q}`,
    );
  },

  getBatch(batchId: string): Promise<AsyncBatch> {
    return requestJson<AsyncBatch>(
      `/api/v1/enterprise/ingestion/batches/${encodeURIComponent(batchId)}`,
    );
  },

  retryBatchItem(batchId: string, itemId: string): Promise<AsyncBatch> {
    return requestJson<AsyncBatch>(
      `/api/v1/enterprise/ingestion/batches/${encodeURIComponent(batchId)}/items/${encodeURIComponent(itemId)}/retry`,
      { method: "POST" },
    );
  },

  previewWebImport(payload: {
    kb_id: string;
    root_url: string;
    allowed_prefix?: string;
    max_pages?: number;
    max_depth?: number;
  }): Promise<{ pages: WebImportPreviewPage[]; errors: Array<{ url: string; reason: string }> }> {
    return requestJson("/api/v1/enterprise/web-import/preview", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  syncWebImport(payload: {
    kb_id: string;
    root_url: string;
    allowed_prefix?: string;
    max_pages?: number;
    max_depth?: number;
    tags?: string[];
    selected_urls?: string[];
  }): Promise<WebImportSyncResponse> {
    return requestJson<WebImportSyncResponse>("/api/v1/enterprise/web-import/sync", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  listPublicSsoProviders(): Promise<{ providers: PublicSsoProvider[] }> {
    return requestJson<{ providers: PublicSsoProvider[] }>(
      "/api/v1/enterprise/sso/public-providers",
    );
  },

  listSsoProviders(): Promise<{ providers: SsoProviderItem[] }> {
    return requestJson<{ providers: SsoProviderItem[] }>(
      "/api/v1/enterprise/sso/providers",
    );
  },

  createSsoProvider(payload: {
    name: string;
    protocol: "oidc" | "oauth2";
    issuer_url?: string;
    authorization_endpoint: string;
    token_endpoint: string;
    userinfo_endpoint?: string;
    client_id: string;
    client_secret_alias?: string;
    scopes?: string;
    default_department?: string;
    auto_provision?: boolean;
  }): Promise<SsoProviderItem> {
    return requestJson<SsoProviderItem>("/api/v1/enterprise/sso/providers", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  toggleSsoProvider(providerId: string, enabled: boolean): Promise<SsoProviderItem> {
    return requestJson<SsoProviderItem>(
      `/api/v1/enterprise/sso/providers/${encodeURIComponent(providerId)}/toggle`,
      { method: "POST", body: JSON.stringify({ enabled }) },
    );
  },

  deleteSsoProvider(providerId: string): Promise<{ ok: boolean }> {
    return requestJson<{ ok: boolean }>(
      `/api/v1/enterprise/sso/providers/${encodeURIComponent(providerId)}`,
      { method: "DELETE" },
    );
  },

  startSsoAuthorize(
    providerId: string,
    redirectUri: string,
  ): Promise<{ provider_id: string; state: string; authorize_url: string }> {
    return requestJson(
      `/api/v1/enterprise/sso/${encodeURIComponent(providerId)}/authorize`,
      { method: "POST", body: JSON.stringify({ redirect_uri: redirectUri }) },
    );
  },

  async completeSsoCallback(
    providerId: string,
    code: string,
    state: string,
  ): Promise<{ access_token: string; expires_at: string; user: UserProfile }> {
    const res = await requestJson<{
      access_token: string;
      expires_at: string;
      user: UserProfile;
    }>(`/api/v1/enterprise/sso/${encodeURIComponent(providerId)}/callback`, {
      method: "POST",
      body: JSON.stringify({ code, state }),
    });
    setStoredToken(res.access_token);
    return res;
  },

  listDepartmentBindings(): Promise<{ bindings: DepartmentBinding[] }> {
    return requestJson<{ bindings: DepartmentBinding[] }>(
      "/api/v1/enterprise/rbac/department-bindings",
    );
  },

  upsertDepartmentBinding(payload: {
    department: string;
    kb_id: string;
    role: "reader" | "manager";
  }): Promise<DepartmentBinding> {
    return requestJson<DepartmentBinding>(
      "/api/v1/enterprise/rbac/department-bindings",
      { method: "POST", body: JSON.stringify(payload) },
    );
  },

  deleteDepartmentBinding(bindingId: string): Promise<{ ok: boolean }> {
    return requestJson<{ ok: boolean }>(
      `/api/v1/enterprise/rbac/department-bindings/${encodeURIComponent(bindingId)}`,
      { method: "DELETE" },
    );
  },

  syncOrgUsers(
    users: Array<{
      username: string;
      display_name: string;
      department: string;
      is_active: boolean;
    }>,
  ): Promise<OrgSyncStats> {
    return requestJson<OrgSyncStats>("/api/v1/enterprise/org/sync-users", {
      method: "POST",
      body: JSON.stringify({ users }),
    });
  },

  wecomSelfTest(): Promise<ProtocolSelfTestResult> {
    return requestJson<ProtocolSelfTestResult>(
      "/api/v1/enterprise/protocols/wecom/self-test",
      { method: "POST" },
    );
  },

  feishuSelfTest(): Promise<ProtocolSelfTestResult> {
    return requestJson<ProtocolSelfTestResult>(
      "/api/v1/enterprise/protocols/feishu/self-test",
      { method: "POST" },
    );
  },

  listMigrations(): Promise<{ migrations: MigrationRecord[] }> {
    return requestJson<{ migrations: MigrationRecord[] }>(
      "/api/v1/enterprise/migrations",
    );
  },

  listAudit(limit = 50): Promise<{ entries: EnterpriseAuditEntry[] }> {
    return requestJson<{ entries: EnterpriseAuditEntry[] }>(
      `/api/v1/enterprise/audit?limit=${limit}`,
    );
  },

  verifyAudit(): Promise<AuditVerifyResult> {
    return requestJson<AuditVerifyResult>("/api/v1/enterprise/audit/verify");
  },
};
