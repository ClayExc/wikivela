import { lazy, Suspense, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  MessageSquarePlus,
  PauseCircle,
  Play,
  Plug,
  Plus,
  RefreshCw,
  ShieldAlert,
  Sliders,
  Square,
  Trash2,
  Wrench,
  X,
} from "lucide-react";
import { api, ApiError } from "../../lib/api";
import type { DocumentVersionSummary, SpaceSummary, UserProfile } from "../../types";
import { ProvenanceDrawer } from "../../components/ProvenanceDrawer";
import {
  agentsApi,
  type AgentItem,
  type AgentRunRecord,
  type AgentStepRecord,
  type AgentToolCatalog,
  type McpServerItem,
  type UserPreferenceItem,
} from "./api";
import { MemoryAndMcpPanel } from "./MemoryAndMcpPanel";

const AnswerRenderer = lazy(() =>
  import("../../components/AnswerRenderer").then((m) => ({
    default: m.AnswerRenderer,
  })),
);

interface AgentsPageProps {
  user: UserProfile;
  spaces: SpaceSummary[];
}

function runStatusLabel(status: AgentRunRecord["status"]): {
  text: string;
  cls: string;
} {
  switch (status) {
    case "completed":
      return { text: "已完成", cls: "text-[var(--wv-accent)]" };
    case "awaiting_approval":
      return { text: "待审批确认", cls: "text-[var(--wv-warn)] font-medium" };
    case "stopped_limit":
      return { text: "触达上限停止", cls: "text-[var(--wv-warn)] font-medium" };
    case "cancelled":
      return { text: "已取消", cls: "text-[var(--wv-ink-muted)]" };
    case "failed":
      return { text: "执行失败", cls: "text-[var(--wv-danger)] font-medium" };
    default:
      return { text: "执行中", cls: "text-[var(--wv-accent)]" };
  }
}

export function AgentsPage({ user, spaces }: AgentsPageProps) {
  const isAdmin = user.system_role === "admin";
  const [subTab, setSubTab] = useState<"workspace" | "prefs" | "mcp">("workspace");

  const [catalog, setCatalog] = useState<AgentToolCatalog | null>(null);
  const [agents, setAgents] = useState<AgentItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [runs, setRuns] = useState<AgentRunRecord[]>([]);
  const [activeRun, setActiveRun] = useState<AgentRunRecord | null>(null);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(
    null,
  );

  // 助手编辑表单
  const [editingAgent, setEditingAgent] = useState<AgentItem | "new" | null>(null);
  const [formName, setFormName] = useState("");
  const [formDesc, setFormDesc] = useState("");
  const [formInstructions, setFormInstructions] = useState("");
  const [formStarters, setFormStarters] = useState("");
  const [formScope, setFormScope] = useState<"personal" | "kb_shared">("personal");
  const [formKbIds, setFormKbIds] = useState<string[]>([]);
  const [formDocIds, setFormDocIds] = useState<string[]>([]);
  const [availableDocs, setAvailableDocs] = useState<DocumentVersionSummary[]>([]);
  const [formTools, setFormTools] = useState<string[]>(["kb_search", "read_source"]);
  const [formMaxSteps, setFormMaxSteps] = useState(4);
  const [formTimeout, setFormTimeout] = useState(30);
  const [savingAgent, setSavingAgent] = useState(false);

  // 执行表单 + 连续会话 + 流式步骤与取消
  const [query, setQuery] = useState("");
  const [draftTitle, setDraftTitle] = useState("");
  const [sessionId, setSessionId] = useState<string>(() => `ags_${Date.now()}`);
  const [running, setRunning] = useState(false);
  const [liveRunId, setLiveRunId] = useState<string | null>(null);
  const [liveSteps, setLiveSteps] = useState<AgentStepRecord[]>([]);
  const [expandedSteps, setExpandedSteps] = useState<Record<string, boolean>>({});
  const runAbortRef = useRef<AbortController | null>(null);
  const [decidingId, setDecidingId] = useState<string | null>(null);
  const [previewChunkId, setPreviewChunkId] = useState<string | null>(null);

  // 个人偏好
  const [prefs, setPrefs] = useState<UserPreferenceItem[]>([]);
  const [prefKey, setPrefKey] = useState("");
  const [prefValue, setPrefValue] = useState("");

  // MCP 管理（仅管理员）
  const [mcpServers, setMcpServers] = useState<McpServerItem[]>([]);
  const [mcpName, setMcpName] = useState("");
  const [mcpUrl, setMcpUrl] = useState("");
  const [mcpAlias, setMcpAlias] = useState("");
  const [mcpBusyId, setMcpBusyId] = useState<string | null>(null);

  const selectedAgent = useMemo(
    () => agents.find((a) => a.agent_id === selectedId) ?? null,
    [agents, selectedId],
  );

  const manageableKbIds = useMemo(
    () =>
      new Set(
        spaces
          .filter((s) => isAdmin || s.user_role === "manager")
          .map((s) => s.kb_id),
      ),
    [spaces, isAdmin],
  );

  async function loadAll(keepAgentId?: string | null) {
    setLoading(true);
    try {
      const [toolsRes, agentList, prefList] = await Promise.all([
        agentsApi.listTools(),
        agentsApi.listAgents(),
        agentsApi.listPreferences(),
      ]);
      setCatalog(toolsRes);
      setAgents(agentList);
      setPrefs(prefList);
      const nextId =
        keepAgentId && agentList.some((a) => a.agent_id === keepAgentId)
          ? keepAgentId
          : selectedId && agentList.some((a) => a.agent_id === selectedId)
            ? selectedId
            : agentList[0]?.agent_id ?? null;
      setSelectedId(nextId);
      if (nextId) {
        const runList = await agentsApi.listRuns(nextId);
        setRuns(runList);
        setActiveRun((prev) =>
          prev && runList.some((r) => r.run_id === prev.run_id)
            ? runList.find((r) => r.run_id === prev.run_id) ?? runList[0] ?? null
            : runList[0] ?? null,
        );
      } else {
        setRuns([]);
        setActiveRun(null);
      }
      if (isAdmin) {
        const servers = await agentsApi.listMcpServers();
        setMcpServers(servers);
      }
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "加载业务助手数据失败",
      });
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadAll(null);
  }, [user.user_id]);

  // 编辑态按勾选知识库加载可选限定文档列表
  useEffect(() => {
    if (!editingAgent || formKbIds.length === 0) {
      setAvailableDocs([]);
      return;
    }
    let cancelled = false;
    void Promise.all(
      formKbIds.slice(0, 5).map((kbId) =>
        api.listDocuments(kbId, { status: "ready" }).catch(() => []),
      ),
    ).then((lists) => {
      if (!cancelled) {
        setAvailableDocs(lists.flat());
      }
    });
    return () => {
      cancelled = true;
    };
  }, [editingAgent, formKbIds.join(",")]);

  async function selectAgent(agentId: string) {
    setSelectedId(agentId);
    setEditingAgent(null);
    setSessionId(`ags_${agentId}_${Date.now()}`);
    setExpandedSteps({});
    try {
      const list = await agentsApi.listRuns(agentId);
      setRuns(list);
      setActiveRun(list[0] ?? null);
    } catch {
      setRuns([]);
      setActiveRun(null);
    }
  }

  function openNewAgent() {
    setEditingAgent("new");
    setFormName("");
    setFormDesc("");
    setFormInstructions("先检索授权资料，再读取原文核对关键细节，回答需附带 [1] 出处编号。");
    setFormStarters("");
    setFormScope(manageableKbIds.size > 0 ? "kb_shared" : "personal");
    setFormKbIds(spaces[0] ? [spaces[0].kb_id] : []);
    setFormDocIds([]);
    setFormTools(["kb_search", "read_source", "search_wiki"]);
    setFormMaxSteps(4);
    setFormTimeout(30);
  }

  function openEditAgent(a: AgentItem) {
    setEditingAgent(a);
    setFormName(a.name);
    setFormDesc(a.description);
    setFormInstructions(a.instructions);
    setFormStarters(a.starter_prompts.join("\n"));
    setFormScope(a.scope_type);
    setFormKbIds(a.kb_ids);
    setFormDocIds(a.document_ids ?? []);
    setFormTools(a.allowed_tools);
    setFormMaxSteps(a.max_steps);
    setFormTimeout(a.timeout_seconds);
  }

  async function handleSaveAgent(e: FormEvent) {
    e.preventDefault();
    if (!formName.trim() || formKbIds.length === 0) {
      setNotice({ kind: "err", text: "请填写助手名称并至少选择一个知识库" });
      return;
    }
    setSavingAgent(true);
    setNotice(null);
    try {
      const mcpIds = Array.from(
        new Set(
          formTools
            .filter((t) => t.startsWith("mcp:"))
            .map((t) => t.split(":")[1])
            .filter(Boolean),
        ),
      );
      const starters = formStarters
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean);
      const payload = {
        name: formName.trim(),
        description: formDesc.trim(),
        instructions: formInstructions.trim(),
        starter_prompts: starters,
        scope_type: formScope,
        kb_ids: formKbIds,
        document_ids: formDocIds,
        allowed_tools: formTools,
        mcp_server_ids: mcpIds,
        max_steps: formMaxSteps,
        timeout_seconds: formTimeout,
      };
      const saved =
        editingAgent === "new"
          ? await agentsApi.createAgent(payload)
          : await agentsApi.updateAgent(
              (editingAgent as AgentItem).agent_id,
              payload,
            );
      setEditingAgent(null);
      setNotice({ kind: "ok", text: `已保存助手「${saved.name}」（r${saved.revision}）` });
      await loadAll(saved.agent_id);
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "保存助手失败",
      });
    } finally {
      setSavingAgent(false);
    }
  }

  async function handleRunSubmit(e: FormEvent) {
    e.preventDefault();
    if (!selectedAgent || !query.trim() || running) return;
    const controller = new AbortController();
    runAbortRef.current = controller;
    setRunning(true);
    setLiveRunId(null);
    setLiveSteps([]);
    setNotice(null);
    const submittedQuery = query.trim();
    const submittedDraft = draftTitle.trim() || undefined;
    try {
      const idemKey = `ui_${selectedAgent.agent_id}_${Date.now()}`;
      const res = await agentsApi.streamRun(
        {
          agent_id: selectedAgent.agent_id,
          query: submittedQuery,
          session_id: sessionId,
          idempotency_key: idemKey,
          propose_draft_title: submittedDraft,
        },
        {
          onStart: (info) => setLiveRunId(info.run_id),
          onStep: (st) => setLiveSteps((prev) => [...prev, st]),
          onDone: (doneRun) => setActiveRun(doneRun),
        },
        controller.signal,
      );
      setActiveRun(res);
      setQuery("");
      setDraftTitle("");
      const updatedRuns = await agentsApi.listRuns(selectedAgent.agent_id);
      setRuns(updatedRuns);
    } catch (err) {
      if (controller.signal.aborted) {
        setNotice({ kind: "ok", text: "已取消本次助手运行。" });
      } else {
        setNotice({
          kind: "err",
          text: err instanceof ApiError ? err.message : "助手执行失败，请重试",
        });
      }
    } finally {
      setRunning(false);
      setLiveRunId(null);
      setLiveSteps([]);
      runAbortRef.current = null;
    }
  }

  async function handleCancelLiveRun() {
    runAbortRef.current?.abort();
    if (liveRunId) {
      try {
        const cancelled = await agentsApi.cancelRun(liveRunId);
        setActiveRun(cancelled);
        if (selectedAgent) {
          setRuns(await agentsApi.listRuns(selectedAgent.agent_id));
        }
      } catch {
        // ignore
      }
    }
  }

  async function handleApprovalDecision(
    runId: string,
    approvalId: string,
    decision: "approve" | "reject",
  ) {
    if (decidingId) return;
    setDecidingId(approvalId);
    setNotice(null);
    try {
      const updated = await agentsApi.decideApproval(runId, approvalId, decision);
      setActiveRun(updated);
      if (selectedAgent) {
        setRuns(await agentsApi.listRuns(selectedAgent.agent_id));
      }
      setNotice({
        kind: "ok",
        text: decision === "approve" ? "已确认并写入草稿（幂等保护）" : "已拒绝写入，未修改任何知识库数据",
      });
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "审批操作失败",
      });
    } finally {
      setDecidingId(null);
    }
  }

  async function handleSavePref(e: FormEvent) {
    e.preventDefault();
    if (!prefKey.trim() || !prefValue.trim()) return;
    try {
      await agentsApi.upsertPreference({
        key: prefKey.trim(),
        value: prefValue.trim(),
        enabled: true,
      });
      setPrefKey("");
      setPrefValue("");
      setPrefs(await agentsApi.listPreferences());
      setNotice({ kind: "ok", text: "已保存个人偏好" });
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "保存偏好失败",
      });
    }
  }

  async function handleCreateMcp(e: FormEvent) {
    e.preventDefault();
    if (!mcpName.trim() || !mcpUrl.trim()) return;
    try {
      const created = await agentsApi.createMcpServer({
        name: mcpName.trim(),
        endpoint_url: mcpUrl.trim(),
        credential_alias: mcpAlias.trim(),
      });
      setMcpName("");
      setMcpUrl("");
      setMcpAlias("");
      setMcpServers(await agentsApi.listMcpServers());
      setNotice({
        kind: "ok",
        text: `已登记 MCP 服务「${created.name}」（默认关闭，请先发现工具并勾选白名单后启用）`,
      });
    } catch (err) {
      setNotice({
        kind: "err",
        text: err instanceof ApiError ? err.message : "添加 MCP 服务失败",
      });
    }
  }

  const allAvailableTools = useMemo(
    () => [...(catalog?.builtin ?? []), ...(catalog?.mcp ?? [])],
    [catalog],
  );

  return (
    <div className="flex-1 flex min-h-0 overflow-hidden bg-[var(--wv-bg)]">
      <div className="flex-1 flex flex-col min-w-0 min-h-0">
        <header className="border-b border-[var(--wv-border)] px-5 sm:px-8 pt-5 pb-0 bg-[var(--wv-bg)]">
          <div className="max-w-6xl mx-auto">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1">
                <h1 className="wv-title">业务助手</h1>
                <p className="wv-meta">
                  将知识库范围、任务说明与工具白名单封装为可复用助手；只读工具按权限自动核验，写操作需显式审批确认。
                </p>
              </div>
              {subTab === "workspace" && (
                <button
                  type="button"
                  onClick={openNewAgent}
                  disabled={spaces.length === 0}
                  className="wv-btn-primary"
                >
                  <Plus className="w-4 h-4" />
                  新建业务助手
                </button>
              )}
            </div>

            <nav aria-label="业务助手栏目" className="flex items-center gap-6 mt-5 overflow-x-auto">
              <button
                type="button"
                onClick={() => setSubTab("workspace")}
                className={`pb-3 shrink-0 text-[length:var(--wv-ui)] border-b-2 cursor-pointer ${
                  subTab === "workspace"
                    ? "border-[var(--wv-accent)] text-[var(--wv-accent)] font-medium"
                    : "border-transparent text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
                }`}
              >
                助手与执行
              </button>
              <button
                type="button"
                onClick={() => setSubTab("prefs")}
                className={`pb-3 shrink-0 text-[length:var(--wv-ui)] border-b-2 cursor-pointer ${
                  subTab === "prefs"
                    ? "border-[var(--wv-accent)] text-[var(--wv-accent)] font-medium"
                    : "border-transparent text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
                }`}
              >
                个人偏好
              </button>
              {isAdmin && (
                <button
                  type="button"
                  onClick={() => setSubTab("mcp")}
                  className={`pb-3 shrink-0 text-[length:var(--wv-ui)] border-b-2 cursor-pointer ${
                    subTab === "mcp"
                      ? "border-[var(--wv-accent)] text-[var(--wv-accent)] font-medium"
                      : "border-transparent text-[var(--wv-ink-muted)] hover:text-[var(--wv-ink)]"
                  }`}
                >
                  MCP 外接工具
                </button>
              )}
            </nav>
          </div>
        </header>

        <div className="flex-1 overflow-y-auto px-5 sm:px-8 py-6">
          <div className="max-w-6xl mx-auto space-y-5">
            {notice && (
              <div
                role="status"
                className={`rounded-xl border px-4 py-3 text-[length:var(--wv-ui)] flex items-center justify-between gap-3 ${
                  notice.kind === "ok"
                    ? "bg-[var(--wv-accent-soft)] border-[var(--wv-accent-border)] text-[var(--wv-ink)]"
                    : "bg-[var(--wv-danger-soft)] border-[var(--wv-danger-border)] text-[var(--wv-danger)]"
                }`}
              >
                <span>{notice.text}</span>
                <button
                  type="button"
                  onClick={() => setNotice(null)}
                  className="wv-meta underline shrink-0 cursor-pointer"
                >
                  知道了
                </button>
              </div>
            )}

            {/* Tab 1: 助手目录 + 编辑 + 多步执行与审批 */}
            {subTab === "workspace" && (
              <div className="flex flex-col lg:flex-row gap-6 items-start">
                {/* 左侧助手目录 */}
                <aside
                  aria-label="业务助手目录"
                  className="w-full lg:w-[272px] shrink-0 space-y-3"
                >
                  <div className="text-[length:var(--wv-ui)] font-semibold text-[var(--wv-ink)]">
                    可用助手（{agents.length}）
                  </div>
                  {loading ? (
                    <div className="h-20 rounded-xl bg-[var(--wv-surface-subtle)] animate-pulse" />
                  ) : agents.length === 0 ? (
                    <div className="rounded-xl border border-dashed border-[var(--wv-border-strong)] bg-[var(--wv-surface-subtle)] p-5 text-center space-y-2">
                      <p className="wv-meta">尚未创建业务助手</p>
                      <button
                        type="button"
                        onClick={openNewAgent}
                        className="wv-btn-primary text-[length:var(--wv-meta)]"
                      >
                        新建首个助手
                      </button>
                    </div>
                  ) : (
                    <div className="border-t border-[var(--wv-border)] divide-y divide-[var(--wv-border)]">
                      {agents.map((a) => {
                        const active = selectedId === a.agent_id && !editingAgent;
                        return (
                          <button
                            key={a.agent_id}
                            type="button"
                            onClick={() => void selectAgent(a.agent_id)}
                            className={`w-full text-left px-3 py-3 transition-colors cursor-pointer space-y-1 ${
                              active
                                ? "bg-[var(--wv-accent-soft)] rounded-xl my-1"
                                : "hover:bg-[var(--wv-surface-subtle)]"
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span
                                className={`text-[14px] font-medium truncate ${
                                  active ? "text-[var(--wv-accent)]" : "text-[var(--wv-ink)]"
                                }`}
                              >
                                {a.name}
                              </span>
                              {a.status === "disabled" && (
                                <span className="wv-meta text-[var(--wv-danger)] shrink-0">
                                  已停用
                                </span>
                              )}
                            </div>
                            <div className="wv-meta flex flex-wrap gap-x-2">
                              <span>
                                {a.scope_type === "kb_shared" ? "库内共享" : "个人"}
                              </span>
                              <span>·</span>
                              <span>{a.allowed_tools.length} 个工具</span>
                              <span>·</span>
                              <span>r{a.revision}</span>
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </aside>

                {/* 右侧工作区：新建/编辑表单 或 执行与运行记录 */}
                <div className="flex-1 min-w-0 w-full space-y-5">
                  {editingAgent ? (
                    <form
                      onSubmit={handleSaveAgent}
                      className="rounded-2xl border border-[var(--wv-accent-border)] bg-[var(--wv-surface-subtle)] p-5 space-y-4"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <h2 className="wv-heading">
                          {editingAgent === "new" ? "新建业务助手" : `编辑助手：${editingAgent.name}`}
                        </h2>
                        <button
                          type="button"
                          onClick={() => setEditingAgent(null)}
                          className="wv-btn-ghost px-2 py-1"
                        >
                          <X className="w-4 h-4" />
                        </button>
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                        <div>
                          <label htmlFor="wv-agt-name" className="block wv-meta font-medium text-[var(--wv-ink)] mb-1">
                            助手名称
                          </label>
                          <input
                            id="wv-agt-name"
                            type="text"
                            value={formName}
                            onChange={(e) => setFormName(e.target.value)}
                            placeholder="例如：设备运维排障助手"
                            className="wv-input w-full px-3 py-1.5"
                          />
                        </div>
                        <div>
                          <label htmlFor="wv-agt-scope" className="block wv-meta font-medium text-[var(--wv-ink)] mb-1">
                            共享范围
                          </label>
                          <select
                            id="wv-agt-scope"
                            value={formScope}
                            onChange={(e) =>
                              setFormScope(e.target.value as "personal" | "kb_shared")
                            }
                            className="wv-input w-full px-3 py-1.5"
                          >
                            <option value="personal">个人助手（仅自己可见）</option>
                            {manageableKbIds.size > 0 && (
                              <option value="kb_shared">库内共享（只读成员可用不可改）</option>
                            )}
                          </select>
                        </div>
                      </div>

                      <div>
                        <label htmlFor="wv-agt-desc" className="block wv-meta font-medium text-[var(--wv-ink)] mb-1">
                          简介说明
                        </label>
                        <input
                          id="wv-agt-desc"
                          type="text"
                          value={formDesc}
                          onChange={(e) => setFormDesc(e.target.value)}
                          placeholder="适用场景与职责简介"
                          className="wv-input w-full px-3 py-1.5"
                        />
                      </div>

                      <div>
                        <label htmlFor="wv-agt-inst" className="block wv-meta font-medium text-[var(--wv-ink)] mb-1">
                          任务指令
                        </label>
                        <textarea
                          id="wv-agt-inst"
                          rows={3}
                          value={formInstructions}
                          onChange={(e) => setFormInstructions(e.target.value)}
                          className="wv-input w-full px-3 py-2"
                        />
                      </div>

                      <div className="space-y-1.5">
                        <div className="wv-meta font-medium text-[var(--wv-ink)]">
                          绑定知识库范围（运行时与调用者实时权限取交集）
                        </div>
                        <div className="flex flex-wrap gap-2">
                          {spaces.map((sp) => {
                            const disabled =
                              formScope === "kb_shared" && !manageableKbIds.has(sp.kb_id);
                            const checked = formKbIds.includes(sp.kb_id);
                            return (
                              <label
                                key={sp.kb_id}
                                className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-[length:var(--wv-meta)] ${
                                  disabled
                                    ? "opacity-50 cursor-not-allowed bg-white border-[var(--wv-border)]"
                                    : checked
                                      ? "border-[var(--wv-accent-border)] bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] font-medium cursor-pointer"
                                      : "border-[var(--wv-border)] bg-white text-[var(--wv-ink-secondary)] cursor-pointer"
                                }`}
                              >
                                <input
                                  type="checkbox"
                                  disabled={disabled}
                                  checked={checked}
                                  onChange={() =>
                                    setFormKbIds((prev) =>
                                      prev.includes(sp.kb_id)
                                        ? prev.filter((id) => id !== sp.kb_id)
                                        : [...prev, sp.kb_id],
                                    )
                                  }
                                  className="accent-[var(--wv-accent)]"
                                />
                                {sp.name}
                              </label>
                            );
                          })}
                        </div>
                      </div>

                      {availableDocs.length > 0 && (
                        <div className="space-y-1.5">
                          <div className="wv-meta font-medium text-[var(--wv-ink)]">
                            限定具体文档（可选，不勾选则检索所选知识库全部文档）
                          </div>
                          <div className="flex flex-wrap gap-1.5 max-h-32 overflow-y-auto">
                            {availableDocs.map((doc) => {
                              const checked = formDocIds.includes(doc.doc_id);
                              return (
                                <label
                                  key={doc.doc_id}
                                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-[length:var(--wv-meta)] cursor-pointer ${
                                    checked
                                      ? "border-[var(--wv-accent-border)] bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] font-medium"
                                      : "border-[var(--wv-border)] bg-white text-[var(--wv-ink-secondary)]"
                                  }`}
                                >
                                  <input
                                    type="checkbox"
                                    checked={checked}
                                    onChange={() =>
                                      setFormDocIds((prev) =>
                                        prev.includes(doc.doc_id)
                                          ? prev.filter((id) => id !== doc.doc_id)
                                          : [...prev, doc.doc_id],
                                      )
                                    }
                                    className="accent-[var(--wv-accent)]"
                                  />
                                  <span className="truncate max-w-[200px]">{doc.title}</span>
                                </label>
                              );
                            })}
                          </div>
                        </div>
                      )}

                      <div className="space-y-1.5">
                        <div className="wv-meta font-medium text-[var(--wv-ink)]">
                          工具白名单（只读默认核验执行，写操作必须审批）
                        </div>
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                          {allAvailableTools.map((tool) => {
                            const checked = formTools.includes(tool.name);
                            return (
                              <label
                                key={tool.name}
                                className={`flex items-start gap-2 p-2.5 rounded-lg border cursor-pointer ${
                                  checked
                                    ? "border-[var(--wv-accent-border)] bg-white"
                                    : "border-[var(--wv-border)] bg-white/60"
                                }`}
                              >
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  onChange={() =>
                                    setFormTools((prev) =>
                                      prev.includes(tool.name)
                                        ? prev.filter((t) => t !== tool.name)
                                        : [...prev, tool.name],
                                    )
                                  }
                                  className="mt-1 accent-[var(--wv-accent)]"
                                />
                                <div className="min-w-0">
                                  <div className="text-[length:var(--wv-meta)] font-medium text-[var(--wv-ink)]">
                                    {tool.label}{" "}
                                    <span className="text-[var(--wv-ink-muted)] font-normal">
                                      ({tool.access === "write" ? "写·需审批" : "只读"})
                                    </span>
                                  </div>
                                  <div className="wv-meta line-clamp-2">{tool.description}</div>
                                </div>
                              </label>
                            );
                          })}
                        </div>
                      </div>

                      <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
                        <div>
                          <label htmlFor="wv-agt-steps" className="block wv-meta mb-1">
                            最大步数 (1-8)
                          </label>
                          <input
                            id="wv-agt-steps"
                            type="number"
                            min={1}
                            max={8}
                            value={formMaxSteps}
                            onChange={(e) => setFormMaxSteps(Number(e.target.value))}
                            className="wv-input w-full px-3 py-1.5"
                          />
                        </div>
                        <div>
                          <label htmlFor="wv-agt-timeout" className="block wv-meta mb-1">
                            超时秒数 (5-60)
                          </label>
                          <input
                            id="wv-agt-timeout"
                            type="number"
                            min={5}
                            max={60}
                            value={formTimeout}
                            onChange={(e) => setFormTimeout(Number(e.target.value))}
                            className="wv-input w-full px-3 py-1.5"
                          />
                        </div>
                      </div>

                      <div className="flex justify-end gap-2">
                        <button
                          type="button"
                          onClick={() => setEditingAgent(null)}
                          className="wv-btn-ghost px-3 py-1.5"
                        >
                          取消
                        </button>
                        <button
                          type="submit"
                          disabled={savingAgent}
                          className="wv-btn-primary"
                        >
                          {savingAgent ? "保存中…" : "保存助手配置"}
                        </button>
                      </div>
                    </form>
                  ) : selectedAgent ? (
                    <>
                      {/* 助手头部信息卡 */}
                      <section className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-5 space-y-3">
                        <div className="flex flex-wrap items-start justify-between gap-3">
                          <div className="flex items-start gap-3 min-w-0">
                            <span className="w-10 h-10 rounded-xl bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] flex items-center justify-center shrink-0">
                              <Bot className="w-5 h-5" />
                            </span>
                            <div className="min-w-0 space-y-0.5">
                              <div className="flex flex-wrap items-center gap-2">
                                <h2 className="wv-heading">{selectedAgent.name}</h2>
                                <span className="wv-meta">
                                  {selectedAgent.scope_type === "kb_shared" ? "库内共享" : "个人"}
                                </span>
                                <span className="wv-meta">
                                  {selectedAgent.status === "active" ? "运行中" : "已停用"}
                                </span>
                              </div>
                              {selectedAgent.description && (
                                <p className="wv-meta">{selectedAgent.description}</p>
                              )}
                            </div>
                          </div>

                          <div className="flex flex-wrap items-center gap-1.5">
                            <button
                              type="button"
                              onClick={async () => {
                                const dup = await agentsApi.duplicateAgent(
                                  selectedAgent.agent_id,
                                );
                                setNotice({ kind: "ok", text: `已复制为「${dup.name}」` });
                                await loadAll(dup.agent_id);
                              }}
                              className="wv-btn-ghost px-2.5 py-1.5"
                            >
                              <Copy className="w-4 h-4" />
                              复制
                            </button>
                            {selectedAgent.can_edit && (
                              <>
                                <button
                                  type="button"
                                  onClick={() => openEditAgent(selectedAgent)}
                                  className="wv-btn-secondary min-h-[34px] px-3 py-1"
                                >
                                  <Sliders className="w-3.5 h-3.5" />
                                  编辑
                                </button>
                                <button
                                  type="button"
                                  onClick={async () => {
                                    const nextStatus =
                                      selectedAgent.status === "active"
                                        ? "disabled"
                                        : "active";
                                    await agentsApi.toggleAgent(
                                      selectedAgent.agent_id,
                                      nextStatus,
                                    );
                                    await loadAll(selectedAgent.agent_id);
                                  }}
                                  className="wv-btn-ghost px-2.5 py-1.5 text-[var(--wv-warn)]"
                                >
                                  <PauseCircle className="w-4 h-4" />
                                  {selectedAgent.status === "active" ? "停用" : "启用"}
                                </button>
                              </>
                            )}
                          </div>
                        </div>

                        <div className="wv-meta flex flex-wrap items-center gap-x-3 gap-y-1">
                          <span>工具：{selectedAgent.allowed_tools.join("、")}</span>
                          <span>·</span>
                          <span>上限：{selectedAgent.max_steps} 步 / {selectedAgent.timeout_seconds}s</span>
                          <span>·</span>
                          <span>
                            模型模式：
                            {catalog?.llm_configured
                              ? "原生工具调用（已启用模型）"
                              : "检索核对模式（未启用模型）"}
                          </span>
                        </div>
                      </section>

                      {/* 任务执行表单 */}
                      <form
                        onSubmit={handleRunSubmit}
                        className="rounded-2xl border border-[var(--wv-border)] bg-white p-5 space-y-3"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <label
                              htmlFor="wv-agent-query"
                              className="text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]"
                            >
                              发起助手任务
                            </label>
                            <span className="wv-meta">
                              连续会话中（撤权自动清理上下文）
                            </span>
                            <button
                              type="button"
                              onClick={() => {
                                setSessionId(`ags_${selectedAgent.agent_id}_${Date.now()}`);
                                setNotice({ kind: "ok", text: "已切换至新的助手会话上下文" });
                              }}
                              className="wv-btn-ghost px-2 py-0.5 text-[length:var(--wv-meta)] text-[var(--wv-accent)]"
                            >
                              <MessageSquarePlus className="w-3.5 h-3.5" />
                              新建会话
                            </button>
                          </div>
                          {selectedAgent.starter_prompts.length > 0 && (
                            <div className="flex flex-wrap gap-1.5">
                              {selectedAgent.starter_prompts.map((sp, i) => (
                                <button
                                  key={i}
                                  type="button"
                                  onClick={() => setQuery(sp)}
                                  className="px-2.5 py-1 rounded-lg bg-[var(--wv-surface-subtle)] hover:bg-[var(--wv-accent-soft)] text-[length:var(--wv-meta)] text-[var(--wv-accent)] cursor-pointer"
                                >
                                  {sp}
                                </button>
                              ))}
                            </div>
                          )}
                        </div>

                        <textarea
                          id="wv-agent-query"
                          rows={2}
                          value={query}
                          onChange={(e) => setQuery(e.target.value)}
                          disabled={selectedAgent.status !== "active" || running}
                          placeholder={
                            selectedAgent.status === "active"
                              ? "输入多步查找、核对或整理任务…"
                              : "该助手已停用，无法发起新任务"
                          }
                          className="wv-input w-full px-3.5 py-2"
                        />

                        <div className="flex flex-wrap items-center justify-between gap-2.5">
                          {selectedAgent.allowed_tools.includes("create_draft_note") && (
                            <input
                              type="text"
                              aria-label="可选：同时提案生成待确认草稿标题"
                              value={draftTitle}
                              onChange={(e) => setDraftTitle(e.target.value)}
                              placeholder="可选：填写标题以触发待审批草稿写入提案…"
                              className="wv-input flex-1 min-w-[220px] px-3 py-1.5"
                            />
                          )}
                          <div className="flex items-center gap-2 ml-auto">
                            {running && (
                              <button
                                type="button"
                                onClick={() => void handleCancelLiveRun()}
                                className="wv-btn-secondary text-[var(--wv-danger)] border-[var(--wv-danger-border)]"
                              >
                                <Square className="w-3.5 h-3.5" />
                                取消运行
                              </button>
                            )}
                            <button
                              type="submit"
                              disabled={
                                selectedAgent.status !== "active" ||
                                !query.trim() ||
                                running
                              }
                              className="wv-btn-primary"
                            >
                              <Play className="w-4 h-4" />
                              {running ? "实时执行中…" : "运行助手"}
                            </button>
                          </div>
                        </div>

                        {running && liveSteps.length > 0 && (
                          <div
                            aria-label="实时执行进度"
                            className="rounded-xl border border-[var(--wv-accent-border)] bg-[var(--wv-surface-subtle)] p-3 space-y-1.5"
                          >
                            <div className="wv-meta font-medium text-[var(--wv-accent)]">
                              实时步骤（已完成 {liveSteps.length} 步）
                            </div>
                            {liveSteps.map((st) => (
                              <div
                                key={`live-${st.step}-${st.call_id}`}
                                className="wv-meta flex items-center justify-between gap-2"
                              >
                                <span className="truncate text-[var(--wv-ink)]">
                                  #{st.step} · {st.tool} — {st.summary}
                                </span>
                                <span className="tabular-nums shrink-0">{st.elapsed_ms} ms</span>
                              </div>
                            ))}
                          </div>
                        )}
                      </form>

                      {/* 当前运行详情：步骤时间线 + 审批卡片 + 回答与出处 */}
                      {activeRun && (
                        <section
                          aria-label="助手执行结果"
                          className="rounded-2xl border border-[var(--wv-border)] bg-white p-5 space-y-4"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-[var(--wv-border)]">
                            <div className="space-y-0.5">
                              <div className="flex flex-wrap items-center gap-2 text-[length:var(--wv-ui)]">
                                <span className="font-semibold text-[var(--wv-ink)]">
                                  {activeRun.query}
                                </span>
                                <span className={`wv-meta ${runStatusLabel(activeRun.status).cls}`}>
                                  {runStatusLabel(activeRun.status).text}
                                </span>
                              </div>
                              <div className="wv-meta tabular-nums">
                                运行 ID：{activeRun.run_id} · 耗时 {activeRun.elapsed_ms} ms ·
                                工具调用 {activeRun.usage.tool_calls ?? activeRun.steps.length} 次
                                {activeRun.stop_reason ? ` · ${activeRun.stop_reason}` : ""}
                              </div>
                            </div>
                            <div className="flex items-center gap-1.5">
                              {(activeRun.status === "failed" ||
                                activeRun.status === "cancelled" ||
                                activeRun.status === "stopped_limit") && (
                                <button
                                  type="button"
                                  onClick={async () => {
                                    const retried = await agentsApi.retryRun(activeRun.run_id);
                                    setActiveRun(retried);
                                    setRuns(await agentsApi.listRuns(selectedAgent.agent_id));
                                  }}
                                  className="wv-btn-secondary min-h-[32px] px-3 py-1 text-[length:var(--wv-meta)]"
                                >
                                  <RefreshCw className="w-3.5 h-3.5" />
                                  重试
                                </button>
                              )}
                            </div>
                          </div>

                          {activeRun.error_message && (
                            <div
                              role="alert"
                              className="rounded-xl border border-[var(--wv-danger-border)] bg-[var(--wv-danger-soft)] px-4 py-3 text-[length:var(--wv-ui)] text-[var(--wv-danger)] flex items-start gap-2"
                            >
                              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                              <span>{activeRun.error_message}</span>
                            </div>
                          )}

                          {/* 执行动作与工具结果（只展示动作、来源、结果与耗时，无隐式推理） */}
                          {activeRun.steps.length > 0 && (
                            <div className="space-y-2">
                              <div className="wv-meta font-medium text-[var(--wv-ink)] flex items-center gap-1.5">
                                <Wrench className="w-3.5 h-3.5 text-[var(--wv-accent)]" />
                                执行步骤（{activeRun.steps.length}）
                              </div>
                              <div className="rounded-xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] divide-y divide-[var(--wv-border)]">
                                {activeRun.steps.map((st) => {
                                  const stepKey = `${activeRun.run_id}:${st.step}:${st.call_id}`;
                                  const expanded = Boolean(expandedSteps[stepKey]);
                                  const fullText = st.output_full || st.output_preview;
                                  return (
                                    <div key={stepKey} className="px-3.5 py-2.5 space-y-1">
                                      <div className="flex flex-wrap items-center justify-between gap-2 text-[length:var(--wv-meta)]">
                                        <span className="font-medium text-[var(--wv-ink)]">
                                          #{st.step} · {st.tool} — {st.summary}
                                        </span>
                                        <div className="flex items-center gap-2">
                                          <span className="tabular-nums text-[var(--wv-ink-muted)]">
                                            {st.elapsed_ms} ms
                                          </span>
                                          {fullText && (
                                            <button
                                              type="button"
                                              onClick={() =>
                                                setExpandedSteps((prev) => ({
                                                  ...prev,
                                                  [stepKey]: !prev[stepKey],
                                                }))
                                              }
                                              className="inline-flex items-center gap-0.5 text-[var(--wv-accent)] hover:underline cursor-pointer"
                                            >
                                              {expanded ? (
                                                <>
                                                  <ChevronDown className="w-3.5 h-3.5" />
                                                  收起
                                                </>
                                              ) : (
                                                <>
                                                  <ChevronRight className="w-3.5 h-3.5" />
                                                  展开
                                                </>
                                              )}
                                            </button>
                                          )}
                                        </div>
                                      </div>
                                      {fullText && (
                                        <p
                                          className={`wv-meta text-[var(--wv-ink-secondary)] whitespace-pre-wrap break-words ${
                                            expanded ? "" : "line-clamp-2"
                                          }`}
                                        >
                                          {expanded ? fullText : st.output_preview}
                                        </p>
                                      )}
                                    </div>
                                  );
                                })}
                              </div>
                            </div>
                          )}

                          {/* 待确认写操作审批卡片 */}
                          {activeRun.approvals.map((apr) => (
                            <div
                              key={apr.approval_id}
                              aria-label="写操作审批"
                              className="rounded-xl border border-[var(--wv-warn-border)] bg-[var(--wv-warn-soft)] p-4 space-y-2.5"
                            >
                              <div className="flex items-start gap-2 text-[length:var(--wv-ui)] font-medium text-[var(--wv-warn)]">
                                <ShieldAlert className="w-4 h-4 shrink-0 mt-0.5" />
                                <span>写入审批：{apr.target_summary}</span>
                              </div>
                              <div className="wv-meta">
                                当前状态：
                                {apr.status === "pending"
                                  ? "等待确认（未写入任何数据）"
                                  : apr.status === "executed"
                                    ? "已确认并写入"
                                    : "已拒绝（未写入数据）"}
                              </div>
                              {apr.status === "pending" && (
                                <div className="flex flex-wrap items-center gap-2">
                                  <button
                                    type="button"
                                    disabled={decidingId === apr.approval_id}
                                    onClick={() =>
                                      void handleApprovalDecision(
                                        activeRun.run_id,
                                        apr.approval_id,
                                        "approve",
                                      )
                                    }
                                    className="wv-btn-primary min-h-[34px] px-3.5 py-1"
                                  >
                                    <CheckCircle2 className="w-4 h-4" />
                                    确认写入草稿
                                  </button>
                                  <button
                                    type="button"
                                    disabled={decidingId === apr.approval_id}
                                    onClick={() =>
                                      void handleApprovalDecision(
                                        activeRun.run_id,
                                        apr.approval_id,
                                        "reject",
                                      )
                                    }
                                    className="wv-btn-secondary min-h-[34px] px-3.5 py-1"
                                  >
                                    拒绝写入
                                  </button>
                                </div>
                              )}
                            </div>
                          ))}

                          {/* 最终带出处回答 */}
                          {activeRun.answer && (
                            <div className="pt-2">
                              <Suspense
                                fallback={<div className="wv-meta">渲染回答中…</div>}
                              >
                                <AnswerRenderer
                                  text={activeRun.answer}
                                  citations={activeRun.citations}
                                  onOpenCitation={(c) => setPreviewChunkId(c.chunk_id)}
                                />
                              </Suspense>
                            </div>
                          )}
                        </section>
                      )}

                      {/* 历史运行列表 */}
                      {runs.length > 1 && (
                        <section className="space-y-2">
                          <div className="wv-meta font-medium text-[var(--wv-ink)]">
                            最近运行记录（{runs.length}）
                          </div>
                          <div className="rounded-xl border border-[var(--wv-border)] bg-white divide-y divide-[var(--wv-border)]">
                            {runs.slice(0, 8).map((r) => (
                              <button
                                key={r.run_id}
                                type="button"
                                onClick={() => setActiveRun(r)}
                                className={`w-full text-left px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 cursor-pointer ${
                                  activeRun?.run_id === r.run_id
                                    ? "bg-[var(--wv-accent-soft)]"
                                    : "hover:bg-[var(--wv-surface-subtle)]"
                                }`}
                              >
                                <span className="text-[length:var(--wv-ui)] text-[var(--wv-ink)] truncate">
                                  {r.query}
                                </span>
                                <span className={`wv-meta ${runStatusLabel(r.status).cls}`}>
                                  {runStatusLabel(r.status).text} · {r.elapsed_ms} ms
                                </span>
                              </button>
                            ))}
                          </div>
                        </section>
                      )}
                    </>
                  ) : (
                    <div className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] py-12 px-6 text-center wv-meta">
                      请从左侧选择或新建一个业务助手。
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* Tab 2: 显式长期个人偏好 */}
            {subTab === "prefs" && (
              <section className="max-w-3xl space-y-5">
                <div className="space-y-1">
                  <h2 className="wv-heading">显式个人偏好</h2>
                  <p className="wv-meta">
                    仅保存您主动填写的回答格式或语言偏好；系统绝不自动记忆敏感文档正文或工具返回内容，可随时停用或删除。
                  </p>
                </div>

                <form
                  onSubmit={handleSavePref}
                  className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 flex flex-wrap items-center gap-3"
                >
                  <input
                    type="text"
                    value={prefKey}
                    onChange={(e) => setPrefKey(e.target.value)}
                    placeholder="偏好项（如：输出格式）"
                    className="wv-input flex-1 min-w-[160px] px-3 py-1.5"
                  />
                  <input
                    type="text"
                    value={prefValue}
                    onChange={(e) => setPrefValue(e.target.value)}
                    placeholder="偏好说明（如：优先使用分步骤清单）"
                    className="wv-input flex-[2] min-w-[220px] px-3 py-1.5"
                  />
                  <button type="submit" className="wv-btn-primary">
                    保存偏好
                  </button>
                </form>

                <div className="rounded-xl border border-[var(--wv-border)] bg-white divide-y divide-[var(--wv-border)]">
                  {prefs.length === 0 ? (
                    <div className="p-6 text-center wv-meta">暂未保存任何个人偏好。</div>
                  ) : (
                    prefs.map((p) => (
                      <div
                        key={p.pref_id}
                        className="px-4 py-3 flex flex-wrap items-center justify-between gap-3"
                      >
                        <div>
                          <div className="text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]">
                            {p.key}
                          </div>
                          <div className="wv-meta">{p.value}</div>
                        </div>
                        <button
                          type="button"
                          onClick={async () => {
                            await agentsApi.deletePreference(p.pref_id);
                            setPrefs(await agentsApi.listPreferences());
                          }}
                          className="wv-btn-ghost px-2 py-1 text-[var(--wv-danger)]"
                        >
                          <Trash2 className="w-4 h-4" />
                          删除
                        </button>
                      </div>
                    ))
                  )}
                </div>

                <MemoryAndMcpPanel spaces={spaces} onNotice={setNotice} />
              </section>
            )}

            {/* Tab 3: 管理员 MCP 服务配置 */}
            {subTab === "mcp" && isAdmin && (
              <section className="max-w-4xl space-y-5">
                <div className="space-y-1">
                  <h2 className="wv-heading">受信任 MCP 客户端管理（Streamable HTTP）</h2>
                  <p className="wv-meta">
                    仅系统管理员可登记受信任 MCP 服务端；凭据仅通过服务端环境变量别名（WIKIVELA_MCP_&lt;别名&gt;_TOKEN）读取，默认关闭且仅暴露显式勾选的只读工具。
                  </p>
                </div>

                <form
                  onSubmit={handleCreateMcp}
                  className="rounded-2xl border border-[var(--wv-border)] bg-[var(--wv-surface-subtle)] p-4 grid grid-cols-1 sm:grid-cols-4 gap-3"
                >
                  <input
                    type="text"
                    value={mcpName}
                    onChange={(e) => setMcpName(e.target.value)}
                    placeholder="服务名称"
                    className="wv-input px-3 py-1.5"
                  />
                  <input
                    type="text"
                    value={mcpUrl}
                    onChange={(e) => setMcpUrl(e.target.value)}
                    placeholder="https://... 或本地回环地址"
                    className="wv-input sm:col-span-2 px-3 py-1.5"
                  />
                  <div className="flex gap-2">
                    <input
                      type="text"
                      value={mcpAlias}
                      onChange={(e) => setMcpAlias(e.target.value)}
                      placeholder="凭据别名（可选）"
                      className="wv-input flex-1 min-w-0 px-3 py-1.5"
                    />
                    <button type="submit" className="wv-btn-primary shrink-0">
                      添加
                    </button>
                  </div>
                </form>

                <div className="space-y-3">
                  {mcpServers.length === 0 ? (
                    <div className="rounded-xl border border-[var(--wv-border)] bg-white p-6 text-center wv-meta">
                      尚未登记任何受信任 MCP 服务（默认关闭外接工具）。
                    </div>
                  ) : (
                    mcpServers.map((srv) => (
                      <div
                        key={srv.server_id}
                        className="rounded-xl border border-[var(--wv-border)] bg-white p-4 space-y-3"
                      >
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div className="space-y-0.5">
                            <div className="flex items-center gap-2 text-[length:var(--wv-ui)] font-medium text-[var(--wv-ink)]">
                              <Plug className="w-4 h-4 text-[var(--wv-accent)]" />
                              <span>{srv.name}</span>
                              <span className="wv-meta">
                                {srv.enabled ? "已启用" : "已停用"}
                              </span>
                            </div>
                            <div className="wv-meta break-all">
                              {srv.endpoint_url}
                              {srv.credential_alias
                                ? ` · 凭据别名：${srv.credential_alias}（${srv.has_credential ? "已配置" : "未配置"}）`
                                : ""}
                            </div>
                            {srv.last_error && (
                              <div className="wv-meta text-[var(--wv-danger)]">
                                最近错误：{srv.last_error}
                              </div>
                            )}
                          </div>

                          <div className="flex flex-wrap items-center gap-1.5">
                            <button
                              type="button"
                              disabled={mcpBusyId === srv.server_id}
                              onClick={async () => {
                                setMcpBusyId(srv.server_id);
                                try {
                                  const res = await agentsApi.discoverMcpServer(srv.server_id);
                                  setMcpServers(await agentsApi.listMcpServers());
                                  setNotice({
                                    kind: res.ok ? "ok" : "err",
                                    text: res.ok
                                      ? `已发现 ${res.server.discovered_tools.length} 个 MCP 工具`
                                      : `发现失败：${res.error}`,
                                  });
                                } finally {
                                  setMcpBusyId(null);
                                }
                              }}
                              className="wv-btn-secondary min-h-[32px] px-3 py-1 text-[length:var(--wv-meta)]"
                            >
                              测试并发现工具
                            </button>
                            <button
                              type="button"
                              onClick={async () => {
                                await agentsApi.toggleMcpServer(srv.server_id, !srv.enabled);
                                await loadAll(selectedId);
                              }}
                              className="wv-btn-ghost px-2.5 py-1 text-[length:var(--wv-meta)] text-[var(--wv-accent)]"
                            >
                              {srv.enabled ? "停用" : "启用"}
                            </button>
                            <button
                              type="button"
                              onClick={async () => {
                                await agentsApi.deleteMcpServer(srv.server_id);
                                await loadAll(selectedId);
                              }}
                              className="wv-btn-ghost px-2 py-1 text-[var(--wv-danger)]"
                            >
                              <Trash2 className="w-4 h-4" />
                            </button>
                          </div>
                        </div>

                        {srv.discovered_tools.length > 0 && (
                          <div className="flex flex-wrap gap-2 pt-1 border-t border-[var(--wv-border)]">
                            {srv.discovered_tools.map((tool) => {
                              const allowed = srv.allowed_tools.includes(tool.name);
                              return (
                                <label
                                  key={tool.name}
                                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-[length:var(--wv-meta)] ${
                                    !tool.read_only
                                      ? "opacity-50 cursor-not-allowed border-[var(--wv-border)]"
                                      : allowed
                                        ? "border-[var(--wv-accent-border)] bg-[var(--wv-accent-soft)] text-[var(--wv-accent)] cursor-pointer"
                                        : "border-[var(--wv-border)] cursor-pointer"
                                  }`}
                                >
                                  <input
                                    type="checkbox"
                                    disabled={!tool.read_only}
                                    checked={allowed}
                                    onChange={async () => {
                                      const next = allowed
                                        ? srv.allowed_tools.filter((n) => n !== tool.name)
                                        : [...srv.allowed_tools, tool.name];
                                      await agentsApi.updateMcpServer(srv.server_id, {
                                        allowed_tools: next,
                                      });
                                      await loadAll(selectedId);
                                    }}
                                    className="accent-[var(--wv-accent)]"
                                  />
                                  <span>{tool.name}</span>
                                  {!tool.read_only && <span>(非只读已禁)</span>}
                                </label>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    ))
                  )}
                </div>

                <MemoryAndMcpPanel spaces={spaces} onNotice={setNotice} />
              </section>
            )}
          </div>
        </div>
      </div>

      <ProvenanceDrawer
        chunkId={previewChunkId}
        versionId={null}
        backLabel="返回助手"
        onClose={() => setPreviewChunkId(null)}
      />
    </div>
  );
}
