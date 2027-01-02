import { requestJson } from "../../lib/api";

export interface FolderItem {
  folder_id: string;
  kb_id: string;
  parent_id: string | null;
  name: string;
  doc_count: number;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface FolderListResponse {
  kb_id: string;
  folders: FolderItem[];
  doc_folder_map: Record<string, string>;
}

export interface ChunkRevisionItem {
  rev_id: string;
  revision: number;
  content: string;
  editor_user_id: string;
  change_note: string;
  created_at: string;
}

export interface ChunkRevisionsResponse {
  chunk_id: string;
  version_id: string;
  doc_id: string;
  kb_id: string;
  current_revision: number;
  current_content: string;
  original_content: string;
  diff_vs_original: string;
  revisions: ChunkRevisionItem[];
}

export interface GraphNode {
  entity_id: string;
  name: string;
  entity_type: string;
  disambiguator: string;
  aliases: string[];
  degree: number;
}

export interface GraphEdge {
  relation_id: string;
  source_entity_id: string;
  source_name: string;
  target_entity_id: string;
  target_name: string;
  relation_type: string;
  source_doc_id: string;
  doc_title: string;
  source_version_id: string;
  version_label: string;
  source_chunk_id: string;
  evidence_excerpt: string;
  confidence: number;
  created_by: string;
}

export interface SpaceGraphResponse {
  kb_id: string;
  node_count: number;
  edge_count: number;
  relation_types: string[];
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface PatrolIssueItem {
  issue_id: string;
  issue_type: string;
  severity: "high" | "medium";
  target_id: string;
  title: string;
  detail: string;
  resolved: boolean;
  resolution?: {
    resolution_note: string;
    resolved_at: string;
  } | null;
}

export interface SpacePatrolResponse {
  kb_id: string;
  total_issues: number;
  open_issues: number;
  resolved_issues: number;
  issues: PatrolIssueItem[];
}

export const knowledgeV09Api = {
  listFolders(kbId: string): Promise<FolderListResponse> {
    return requestJson<FolderListResponse>(
      `/api/v1/spaces/${encodeURIComponent(kbId)}/folders`,
    );
  },

  createFolder(kbId: string, name: string, parentId?: string | null): Promise<FolderItem> {
    return requestJson<FolderItem>(
      `/api/v1/spaces/${encodeURIComponent(kbId)}/folders`,
      {
        method: "POST",
        body: JSON.stringify({ name, parent_id: parentId ?? null }),
      },
    );
  },

  deleteFolder(folderId: string): Promise<{ ok: boolean }> {
    return requestJson<{ ok: boolean }>(
      `/api/v1/folders/${encodeURIComponent(folderId)}`,
      { method: "DELETE" },
    );
  },

  moveDocumentFolder(docId: string, folderId: string | null): Promise<{ doc_id: string; folder_id: string | null }> {
    return requestJson(
      `/api/v1/documents/${encodeURIComponent(docId)}/move-folder`,
      { method: "POST", body: JSON.stringify({ folder_id: folderId }) },
    );
  },

  getChunkRevisions(chunkId: string): Promise<ChunkRevisionsResponse> {
    return requestJson<ChunkRevisionsResponse>(
      `/api/v1/chunks/${encodeURIComponent(chunkId)}/revisions`,
    );
  },

  editChunk(
    chunkId: string,
    payload: { content: string; expected_revision?: number; change_note?: string },
  ): Promise<ChunkRevisionsResponse> {
    return requestJson<ChunkRevisionsResponse>(
      `/api/v1/chunks/${encodeURIComponent(chunkId)}`,
      { method: "PATCH", body: JSON.stringify(payload) },
    );
  },

  rollbackChunk(
    chunkId: string,
    payload: { target_revision?: number; expected_revision?: number },
  ): Promise<ChunkRevisionsResponse> {
    return requestJson<ChunkRevisionsResponse>(
      `/api/v1/chunks/${encodeURIComponent(chunkId)}/rollback`,
      { method: "POST", body: JSON.stringify(payload) },
    );
  },

  getGraph(
    kbId: string,
    params?: { doc_id?: string; q?: string; relation_type?: string },
  ): Promise<SpaceGraphResponse> {
    const sp = new URLSearchParams();
    if (params?.doc_id) sp.set("doc_id", params.doc_id);
    if (params?.q) sp.set("q", params.q);
    if (params?.relation_type) sp.set("relation_type", params.relation_type);
    const qs = sp.toString();
    return requestJson<SpaceGraphResponse>(
      `/api/v1/spaces/${encodeURIComponent(kbId)}/graph${qs ? `?${qs}` : ""}`,
    );
  },

  rebuildGraph(kbId: string): Promise<{ versions_processed: number; entities: number; relations: number }> {
    return requestJson(`/api/v1/spaces/${encodeURIComponent(kbId)}/graph/rebuild`, {
      method: "POST",
    });
  },

  revokeRelation(relationId: string): Promise<{ ok: boolean }> {
    return requestJson(
      `/api/v1/graph/relations/${encodeURIComponent(relationId)}/revoke`,
      { method: "POST" },
    );
  },

  getPatrol(kbId: string): Promise<SpacePatrolResponse> {
    return requestJson<SpacePatrolResponse>(
      `/api/v1/wiki/spaces/${encodeURIComponent(kbId)}/patrol`,
    );
  },

  resolvePatrol(
    kbId: string,
    payload: { issue_id: string; issue_type: string; target_id: string; resolution_note?: string },
  ): Promise<{ ok: boolean }> {
    return requestJson(
      `/api/v1/wiki/spaces/${encodeURIComponent(kbId)}/patrol/resolve`,
      { method: "POST", body: JSON.stringify(payload) },
    );
  },
};
