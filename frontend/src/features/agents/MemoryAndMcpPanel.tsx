import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Brain, KeyRound, Trash2 } from "lucide-react";
import { ApiError, requestJson } from "../../lib/api";
import type { SpaceSummary } from "../../types";

export interface LongTermMemoryItem {
  memory_id: string;
  kb_id: string | null;
  memory_type: "preference" | "fact";
  content: string;
  source_note: string;
  enabled: boolean;
  access_valid: boolean;
  revoked_reason: string | null;
  updated_at: string;
}

export interface McpServerTokenItem {
  token_id: string;
  name: string;
  token_prefix: string;
  kb_ids: string[];
  allowed_tools: string[];
  expires_at: string | null;
  revoked_at: string | null;
  created_at: string;
}

interface MemoryAndMcpPanelProps {
  spaces: SpaceSummary[];
  onNotice: (notice: { kind: "ok" | "err"; text: string }) => void;
}

export function MemoryAndMcpPanel({ spaces, onNotice }: MemoryAndMcpPanelProps) {
  const [memories, setMemories] = useState<LongTermMemoryItem[]>([]);
  const [memType, setMemType] = useState<"preference" | "fact">("preference");
  const [memKbId, setMemKbId] = useState("");
  const [memContent, setMemContent] = useState("");
  const [memNote, setMemNote] = useState("");

  const [tokens, setTokens] = useState<McpServerTokenItem[]>([]);
  const [tokName, setTokName] = useState("");
  const [tokKbId, setTokKbId] = useState(spaces[0]?.kb_id ?? "");
  const [tokDays, setTokDays] = useState(30);
  const [newRawToken, setNewRawToken] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    try {
      const [mRes, tRes] = await Promise.all([
        requestJson<{ memories: LongTermMemoryItem[] }>("/api/v1/memories"),
        requestJson<{ tokens: McpServerTokenItem[] }>("/api/v1/mcp/tokens"),
      ]);
      setMemories(mRes.memories);
      setTokens(tRes.tokens);
    } catch {
      // 忽略首次未初始化错误
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  async function handleAddMemory(e: FormEvent) {
    e.preventDefault();
    if (!memContent.trim()) return;
    try {
      await requestJson("/api/v1/memories", {
        method: "POST",
        body: JSON.stringify({
          memory_type: memType,
          kb_id: memKbId || null,
          content: memContent.trim(),
          source_note: memNote.trim(),
          confirmed: true,
          enabled: true,
        }),
      });
      setMemContent("");
      setMemNote("");
      onNotice({ kind: "ok", text: "已保存经您确认的跨会话长期记忆" });
      await loadAll();
    } catch (err) {
      onNotice({ kind: "err", text: err instanceof ApiError ? err.message : "保存长期记忆失败" });
    }
  }

  async function handleCreateMcpToken(e: FormEvent) {
    e.preventDefault();
    if (!tokName.trim() || !tokKbId) return;
    try {
      const created = await requestJson<{ raw_token: string }>("/api/v1/mcp/tokens", {
        method: "POST",
        body: JSON.stringify({
          name: tokName.trim(),
          kb_ids: [tokKbId],
          expires_days: tokDays,
        }),
      });
      setTokName("");
      setNewRawToken(created.raw_token);
      onNotice({ kind: "ok", text: "已签发只读 MCP Server 令牌（请立即妥善保存，仅展示一次）" });
      await loadAll();
    } catch (err) {
      onNotice({ kind: "err", text: err instanceof ApiError ? err.message : "签发 MCP 令牌失败" });
    }
  }

  return (
    <div className="space-y-8 pt-6 border-t border-[var(--wv-border)]">
      {/* C3: 跨会话长期记忆 */}
      <section aria-label="跨会话长期记忆" className="space-y-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <Brain className="w-4 h-4 text-[var(--wv-accent)]" />
            <h2 className="wv-heading">跨会话长期记忆</h2>
          </div>
          <p className="wv-meta">
            仅保存经您确认的长期偏好与业务事实；按用户与知识库严格隔离，引用失权或一键遗忘后立即从后续对话与摘要中清除。
          </p>
        </div>

        <form
          onSubmit={handleAddMemory}
          className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 space-y-3"
        >
          <div className="flex flex-wrap gap-2.5">
            <select
              aria-label="记忆类型"
              value={memType}
              onChange={(e) => setMemType(e.target.value as "preference" | "fact")}
              className="wv-input px-2.5 py-1.5"
            >
              <option value="preference">个人偏好</option>
              <option value="fact">业务事实</option>
            </select>
            <select
              aria-label="记忆绑定知识库"
              value={memKbId}
              onChange={(e) => setMemKbId(e.target.value)}
              className="wv-input px-2.5 py-1.5"
            >
              <option value="">全局（不绑定单库）</option>
              {spaces.map((s) => (
                <option key={s.kb_id} value={s.kb_id}>
                  {s.name}
                </option>
              ))}
            </select>
            <input
              type="text"
              aria-label="长期记忆内容"
              value={memContent}
              onChange={(e) => setMemContent(e.target.value)}
              placeholder="输入要跨会话记住的偏好或事实…"
              className="wv-input flex-1 min-w-[200px] px-3 py-1.5"
            />
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <input
              type="text"
              value={memNote}
              onChange={(e) => setMemNote(e.target.value)}
              placeholder="来源说明（可选，如：研发评审约定）"
              className="wv-input flex-1 min-w-[200px] px-3 py-1.5"
            />
            <button type="submit" className="wv-btn-primary">
              确认保存记忆
            </button>
          </div>
        </form>

        <div className="rounded-xl border border-[var(--wv-border)] bg-white divide-y divide-[var(--wv-border)]">
          {memories.length === 0 ? (
            <div className="p-4 text-center wv-meta">暂无跨会话长期记忆。</div>
          ) : (
            memories.map((m) => (
              <div
                key={m.memory_id}
                className="px-4 py-3 flex flex-wrap items-center justify-between gap-3"
              >
                <div className="space-y-0.5 min-w-0 flex-1">
                  <div className="flex items-center gap-2 text-[length:var(--wv-ui)] text-[var(--wv-ink)]">
                    <span className="px-1.5 py-0.5 rounded bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] text-[11px]">
                      {m.memory_type === "fact" ? "事实" : "偏好"}
                    </span>
                    <span className="break-words">{m.content}</span>
                  </div>
                  <div className="wv-meta">
                    {m.source_note ? `来源：${m.source_note} · ` : ""}
                    {m.access_valid ? (m.enabled ? "已启用" : "已停用") : `已失效（${m.revoked_reason}）`}
                  </div>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  {m.access_valid && (
                    <button
                      type="button"
                      onClick={async () => {
                        await requestJson(`/api/v1/memories/${encodeURIComponent(m.memory_id)}`, {
                          method: "PATCH",
                          body: JSON.stringify({ enabled: !m.enabled }),
                        });
                        await loadAll();
                      }}
                      className="wv-btn-secondary min-h-[30px] px-2.5 py-1 text-[length:var(--wv-meta)]"
                    >
                      {m.enabled ? "停用" : "启用"}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={async () => {
                      await requestJson(`/api/v1/memories/${encodeURIComponent(m.memory_id)}`, {
                        method: "DELETE",
                      });
                      onNotice({ kind: "ok", text: "已彻底遗忘该记忆并清理相关会话摘要缓存" });
                      await loadAll();
                    }}
                    className="wv-btn-ghost px-2 py-1 text-[length:var(--wv-meta)] text-[var(--wv-danger)]"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    遗忘
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      </section>

      {/* C4: 标准 MCP Server 令牌 */}
      <section aria-label="MCP Server 接入令牌" className="space-y-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <KeyRound className="w-4 h-4 text-[var(--wv-accent)]" />
            <h2 className="wv-heading">标准 MCP Server 只读接入令牌</h2>
          </div>
          <p className="wv-meta">
            对外提供 Streamable HTTP JSON-RPC 2.0 端点 <code>/api/v1/mcp</code>（只读工具：<code>search_knowledge</code> / <code>read_source</code> / <code>query_wiki</code> / <code>ask_faq</code>），有效权限取令牌范围与您当前实时权限交集。
          </p>
        </div>

        <form
          onSubmit={handleCreateMcpToken}
          className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 flex flex-wrap items-center gap-3"
        >
          <input
            type="text"
            aria-label="MCP 令牌名称"
            value={tokName}
            onChange={(e) => setTokName(e.target.value)}
            placeholder="令牌名称（如：本机研发客户端）"
            className="wv-input flex-1 min-w-[160px] px-3 py-1.5"
          />
          <select
            aria-label="MCP 令牌授权知识库"
            value={tokKbId}
            onChange={(e) => setTokKbId(e.target.value)}
            className="wv-input px-2.5 py-1.5"
          >
            {spaces.map((s) => (
              <option key={s.kb_id} value={s.kb_id}>
                {s.name}
              </option>
            ))}
          </select>
          <input
            type="number"
            min={1}
            max={365}
            value={tokDays}
            onChange={(e) => setTokDays(Number(e.target.value) || 30)}
            className="wv-input w-20 px-2 py-1.5 text-center"
            title="有效天数"
          />
          <button type="submit" className="wv-btn-primary">
            签发 MCP 令牌
          </button>
        </form>

        {newRawToken && (
          <div className="rounded-xl border border-[var(--wv-accent-border)] bg-[var(--wv-accent-soft)] p-3.5 space-y-1">
            <div className="wv-meta font-medium text-[var(--wv-ink)]">
              新签发 MCP 令牌（仅显示这一次，请复制到标准 MCP 客户端 Authorization: Bearer 头）：
            </div>
            <code className="block text-[12px] break-all text-[var(--wv-accent)]">
              {newRawToken}
            </code>
          </div>
        )}

        <div className="rounded-xl border border-[var(--wv-border)] bg-white divide-y divide-[var(--wv-border)]">
          {tokens.length === 0 ? (
            <div className="p-4 text-center wv-meta">尚未签发 MCP Server 令牌。</div>
          ) : (
            tokens.map((t) => (
              <div
                key={t.token_id}
                className="px-4 py-3 flex flex-wrap items-center justify-between gap-2"
              >
                <div className="space-y-0.5">
                  <div className="text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]">
                    {t.name} <span className="wv-meta">({t.token_prefix}…)</span>
                  </div>
                  <div className="wv-meta">
                    工具：{t.allowed_tools.join(" / ")} ·{" "}
                    {t.revoked_at ? "已吊销" : "有效"}
                  </div>
                </div>
                {!t.revoked_at && (
                  <button
                    type="button"
                    onClick={async () => {
                      await requestJson(`/api/v1/mcp/tokens/${encodeURIComponent(t.token_id)}/revoke`, {
                        method: "POST",
                      });
                      onNotice({ kind: "ok", text: `已吊销 MCP 令牌「${t.name}」` });
                      await loadAll();
                    }}
                    className="wv-btn-secondary min-h-[30px] px-2.5 py-1 text-[length:var(--wv-meta)] text-[var(--wv-danger)]"
                  >
                    吊销令牌
                  </button>
                )}
              </div>
            ))
          )}
        </div>
      </section>
    </div>
  );
}
