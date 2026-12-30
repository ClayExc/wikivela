import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  AlertTriangle,
  Calendar,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ClipboardList,
  Database,
  HelpCircle,
  Lock,
  MessageSquarePlus,
  Send,
  Square,
  Trash2,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import type {
  ChatResponse,
  CitationItem,
  SessionMessageView,
  SessionSummary,
  SpaceSummary,
  UserProfile,
} from "../types";
import { AnswerRenderer } from "./AnswerRenderer";
import { ProvenanceDrawer } from "./ProvenanceDrawer";

interface ChatWorkspaceProps {
  user: UserProfile;
  spaces: SpaceSummary[];
}

const STARTER_PROMPTS = [
  {
    title: "跨版本申请日切换（V1）",
    query: "我提交一笔 6000 元差旅报销，需要总监审批吗？",
    applyDate: "2026-06-30",
    hint: "先按 2026-06-30 查旧版，再切 2026-07-01 对比新版",
  },
  {
    title: "新版金额边界核验（V2）",
    query: "新版制度下，单笔报销 7999 元要不要总监审批？",
    applyDate: "2026-07-15",
    hint: "可继续追问「改成 8000 元呢？」验证含本数边界",
  },
  {
    title: "报销材料与抽检核对（P1/P2）",
    query: "大额报销复核和提交需要准备哪些材料与抽检核对要点？",
    applyDate: "2026-07-15",
    hint: "生成附出处材料清单；对比普通员工与财务专员可见范围",
  },
  {
    title: "缺申请日追问 / 无依据边界（Q1）",
    query: "我准备报销 6000 元差旅费，需要总监审批吗？",
    applyDate: "",
    hint: "不填申请日，观察系统拒绝猜版本并主动追问申请日",
  },
];

function statusBadge(status: string, redacted?: boolean) {
  if (redacted || status === "redacted") {
    return {
      label: "权限已变更 · 内容已隐藏",
      cls: "bg-slate-100 text-slate-700 border-slate-300",
    };
  }
  switch (status) {
    case "answered":
      return { label: "已核验条款", cls: "bg-teal-50 text-teal-800 border-teal-200" };
    case "needs_clarification":
      return { label: "请补充条件", cls: "bg-amber-50 text-amber-800 border-amber-200" };
    case "insufficient_evidence":
      return { label: "制度依据不足", cls: "bg-slate-100 text-slate-700 border-slate-300" };
    case "version_unavailable":
      return { label: "新版暂不可用", cls: "bg-rose-50 text-rose-800 border-rose-200" };
    case "conflict":
      return { label: "条款存在分歧", cls: "bg-orange-50 text-orange-800 border-orange-200" };
    default:
      return { label: "边界提示", cls: "bg-slate-100 text-slate-700 border-slate-200" };
  }
}

export function ChatWorkspace({ user, spaces }: ChatWorkspaceProps) {
  const [selectedKbIds, setSelectedKbIds] = useState<string[]>([]);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<SessionMessageView[]>([]);
  const [applyDate, setApplyDate] = useState<string>("");
  const [queryInput, setQueryInput] = useState("");
  const [sending, setSending] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [activeChunkId, setActiveChunkId] = useState<string | null>(null);
  const [checkedItems, setCheckedItems] = useState<Record<string, boolean>>({});
  const [expandedTrace, setExpandedTrace] = useState<Record<string, boolean>>({});

  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setSelectedKbIds(spaces.map((s) => s.kb_id));
  }, [spaces]);

  useEffect(() => {
    void refreshSessions();
  }, [user.user_id]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, sending]);

  async function refreshSessions() {
    try {
      const list = await api.listSessions();
      setSessions(list);
    } catch {
      // 会话列表加载失败时不阻塞提问
    }
  }

  async function openSession(sessionId: string) {
    setErrorBanner(null);
    setActiveChunkId(null);
    try {
      const detail = await api.getSession(sessionId);
      setActiveSessionId(detail.session_id);
      setMessages(detail.messages);
      const lastDate = [...detail.messages]
        .reverse()
        .find((m) => m.apply_date && !m.redacted)?.apply_date;
      if (lastDate) setApplyDate(lastDate);
    } catch (err) {
      setErrorBanner(err instanceof ApiError ? err.message : "加载历史会话失败");
    }
  }

  function startNewChat() {
    abortRef.current?.abort();
    setActiveSessionId(null);
    setMessages([]);
    setActiveChunkId(null);
    setErrorBanner(null);
  }

  async function handleDeleteSession(sessionId: string) {
    try {
      await api.deleteSession(sessionId);
      if (activeSessionId === sessionId) {
        startNewChat();
      }
      await refreshSessions();
    } catch (err) {
      setErrorBanner(err instanceof ApiError ? err.message : "删除会话失败");
    }
  }

  function toggleKb(kbId: string) {
    setSelectedKbIds((prev) =>
      prev.includes(kbId) ? prev.filter((id) => id !== kbId) : [...prev, kbId],
    );
  }

  async function sendQuestion(customQuery?: string, customDate?: string | null) {
    const q = (customQuery ?? queryInput).trim();
    if (!q || sending) return;
    const effectiveDate = customDate !== undefined ? customDate : applyDate.trim() || null;

    setErrorBanner(null);
    setSending(true);
    setQueryInput("");

    const tempUserId = `tmp-user-${Date.now()}`;
    const tempAsstId = `tmp-asst-${Date.now()}`;
    const nowIso = new Date().toISOString();

    setMessages((prev) => [
      ...prev,
      {
        message_id: tempUserId,
        role: "user",
        content: q,
        apply_date: effectiveDate,
        status: "submitted",
        response_mode: "user",
        redacted: false,
        redaction_reason: null,
        citations: [],
        checklist: [],
        rule_evaluations: [],
        applicable_versions: [],
        unavailable_versions: [],
        created_at: nowIso,
      },
      {
        message_id: tempAsstId,
        role: "assistant",
        content: "",
        apply_date: effectiveDate,
        status: "answered",
        response_mode: "retrieval_preview",
        redacted: false,
        redaction_reason: null,
        citations: [],
        checklist: [],
        rule_evaluations: [],
        applicable_versions: [],
        unavailable_versions: [],
        created_at: nowIso,
      },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const done: ChatResponse = await api.streamChat(
        {
          query: q,
          kb_ids: selectedKbIds,
          apply_date: effectiveDate,
          session_id: activeSessionId,
        },
        {
          onMeta: (meta) => {
            if (meta.session_id) setActiveSessionId(meta.session_id);
            setMessages((prev) =>
              prev.map((m) =>
                m.message_id === tempAsstId
                  ? {
                      ...m,
                      status: meta.status ?? m.status,
                      response_mode: meta.response_mode ?? m.response_mode,
                      apply_date: meta.apply_date ?? m.apply_date,
                      citations: meta.citations ?? [],
                      checklist: meta.checklist ?? [],
                      rule_evaluations: meta.rule_evaluations ?? [],
                      applicable_versions: meta.applicable_versions ?? [],
                      unavailable_versions: meta.unavailable_versions ?? [],
                      retrieval_trace: meta.retrieval_trace ?? null,
                      clarification_prompt: meta.clarification_prompt ?? null,
                    }
                  : m,
              ),
            );
          },
          onDelta: (chunk) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.message_id === tempAsstId
                  ? { ...m, content: m.content + chunk }
                  : m,
              ),
            );
          },
        },
        controller.signal,
      );

      setActiveSessionId(done.session_id);
      setMessages((prev) =>
        prev.map((m) =>
          m.message_id === tempAsstId
            ? {
                ...m,
                message_id: done.message_id,
                content: done.answer,
                status: done.status,
                response_mode: done.response_mode,
                apply_date: done.apply_date,
                citations: done.citations,
                checklist: done.checklist,
                rule_evaluations: done.rule_evaluations,
                applicable_versions: done.applicable_versions,
                unavailable_versions: done.unavailable_versions,
                retrieval_trace: done.retrieval_trace,
                clarification_prompt: done.clarification_prompt,
              }
            : m,
        ),
      );
      setSending(false);
      void refreshSessions();
    } catch (err) {
      // 中止或失败时不保留空白残缺助手气泡
      setMessages((prev) =>
        prev.filter((m) => m.message_id !== tempAsstId && m.message_id !== tempUserId),
      );
      if (err instanceof DOMException && err.name === "AbortError") {
        setErrorBanner("已主动停止当前回答（未写入残缺记录）");
      } else if (err instanceof ApiError) {
        setErrorBanner(err.message);
      } else {
        setErrorBanner("提问请求失败，请确认后端服务运行正常");
      }
    } finally {
      abortRef.current = null;
      setSending(false);
    }
  }

  function handleFormSubmit(e: FormEvent) {
    e.preventDefault();
    void sendQuestion();
  }

  function handleOpenCitation(cit: CitationItem) {
    setActiveChunkId(cit.chunk_id);
  }

  return (
    <div className="flex-1 flex min-h-0 overflow-hidden bg-slate-50">
      {/* 左侧边栏：新建对话、授权空间范围、历史会话 */}
      <aside className="w-68 shrink-0 bg-white border-r border-slate-200 flex flex-col min-h-0">
        <div className="p-3 border-b border-slate-200">
          <button
            type="button"
            onClick={startNewChat}
            className="w-full inline-flex items-center justify-center gap-2 rounded-lg bg-teal-700 hover:bg-teal-800 text-white text-xs font-medium px-3 py-2 transition-colors cursor-pointer"
          >
            <MessageSquarePlus className="w-4 h-4" />
            新建业务问答
          </button>
        </div>

        <div className="p-3 border-b border-slate-200 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold text-slate-600 uppercase tracking-wide flex items-center gap-1">
              <Database className="w-3.5 h-3.5 text-teal-700" />
              有权访问的知识库 ({spaces.length})
            </span>
          </div>
          {spaces.length === 0 ? (
            <p className="text-xs text-slate-500">当前账号暂未分配任何知识库权限。</p>
          ) : (
            <div className="space-y-1.5">
              {spaces.map((sp) => (
                <label
                  key={sp.kb_id}
                  className="flex items-start gap-2 rounded-lg border border-slate-200 px-2.5 py-2 hover:bg-slate-50 cursor-pointer"
                >
                  <input
                    type="checkbox"
                    checked={selectedKbIds.includes(sp.kb_id)}
                    onChange={() => toggleKb(sp.kb_id)}
                    className="mt-0.5 rounded border-slate-300 text-teal-700 focus:ring-teal-600"
                  />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-1">
                      <span className="text-xs font-medium text-slate-900 truncate">
                        {sp.name}
                      </span>
                      <span
                        className={`text-[10px] px-1.5 py-0.2 rounded border shrink-0 ${
                          sp.visibility === "restricted"
                            ? "bg-amber-50 text-amber-800 border-amber-200"
                            : "bg-slate-100 text-slate-600 border-slate-200"
                        }`}
                      >
                        {sp.visibility === "restricted" ? "受限" : "公共"}
                      </span>
                    </div>
                    <div className="text-[11px] text-slate-500">
                      {sp.ready_versions} 份就绪版本
                    </div>
                  </div>
                </label>
              ))}
            </div>
          )}
        </div>

        <div className="flex-1 overflow-y-auto p-3 space-y-1.5">
          <div className="text-[11px] font-semibold text-slate-600 mb-1.5">
            我的会话记录（重开实时复查权限）
          </div>
          {sessions.length === 0 ? (
            <p className="text-xs text-slate-400">暂无历史会话</p>
          ) : (
            sessions.map((s) => (
              <div
                key={s.session_id}
                className={`group flex items-center justify-between gap-1 rounded-lg px-2.5 py-2 text-xs transition-colors ${
                  activeSessionId === s.session_id
                    ? "bg-teal-50 text-teal-900 border border-teal-200"
                    : "hover:bg-slate-100 text-slate-700"
                }`}
              >
                <button
                  type="button"
                  onClick={() => void openSession(s.session_id)}
                  className="flex-1 text-left truncate cursor-pointer"
                >
                  {s.title}
                </button>
                <button
                  type="button"
                  onClick={() => void handleDeleteSession(s.session_id)}
                  aria-label="删除会话"
                  className="opacity-0 group-hover:opacity-100 p-1 text-slate-400 hover:text-rose-600 cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            ))
          )}
        </div>
      </aside>

      {/* 中间对话主区 */}
      <main className="flex-1 flex flex-col min-w-0 min-h-0">
        {/* 申请日条件栏 */}
        <div className="bg-white border-b border-slate-200 px-5 py-2.5 flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="inline-flex items-center gap-1 font-medium text-slate-700">
              <Calendar className="w-3.5 h-3.5 text-teal-700" />
              业务申请日：
            </span>
            <input
              type="date"
              aria-label="业务申请日"
              value={applyDate}
              onChange={(e) => setApplyDate(e.target.value)}
              className="rounded-md border border-slate-300 px-2 py-1 text-xs text-slate-800 focus:border-teal-600 focus:outline-none"
            />
            <button
              type="button"
              onClick={() => setApplyDate("2026-06-30")}
              className={`px-2 py-1 rounded text-[11px] border cursor-pointer ${
                applyDate === "2026-06-30"
                  ? "bg-teal-50 border-teal-300 text-teal-800 font-medium"
                  : "border-slate-200 text-slate-600 hover:bg-slate-100"
              }`}
            >
              2026-06-30（旧版）
            </button>
            <button
              type="button"
              onClick={() => setApplyDate("2026-07-01")}
              className={`px-2 py-1 rounded text-[11px] border cursor-pointer ${
                applyDate === "2026-07-01"
                  ? "bg-teal-50 border-teal-300 text-teal-800 font-medium"
                  : "border-slate-200 text-slate-600 hover:bg-slate-100"
              }`}
            >
              2026-07-01（新版）
            </button>
            {applyDate && (
              <button
                type="button"
                onClick={() => setApplyDate("")}
                className="px-2 py-1 rounded text-[11px] text-slate-500 hover:text-slate-800 cursor-pointer"
              >
                清除日期
              </button>
            )}
          </div>
          <span className="text-[11px] text-slate-500">
            所有结论附带原文行号，点击 [1] 可直接核对
          </span>
        </div>

        {/* 消息流滚动区域 */}
        <div className="flex-1 overflow-y-auto px-5 py-5 space-y-4">
          {errorBanner && (
            <div
              role="alert"
              className="max-w-3xl mx-auto rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800 flex items-center gap-2"
            >
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span>{errorBanner}</span>
            </div>
          )}

          {messages.length === 0 ? (
            <div className="max-w-3xl mx-auto pt-6 space-y-6">
              <div className="space-y-1.5">
                <h2 className="text-lg font-semibold text-slate-900">
                  您好，{user.display_name}
                </h2>
                <p className="text-xs text-slate-600">
                  选择一个下方示例一分钟体验版本切换、原文核对与权限边界，或直接输入您的业务问题。
                </p>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {STARTER_PROMPTS.map((item) => (
                  <button
                    key={item.title}
                    type="button"
                    onClick={() => {
                      setApplyDate(item.applyDate);
                      void sendQuestion(item.query, item.applyDate || null);
                    }}
                    className="text-left rounded-xl bg-white border border-slate-200 hover:border-teal-500 hover:shadow-xs p-4 transition-all cursor-pointer"
                  >
                    <div className="text-xs font-semibold text-teal-800 mb-1">
                      {item.title}
                    </div>
                    <div className="text-sm text-slate-900 font-medium mb-1.5">
                      {item.query}
                    </div>
                    <div className="text-[11px] text-slate-500">{item.hint}</div>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="max-w-3xl mx-auto space-y-4">
              {messages.map((msg) => {
                if (msg.role === "user") {
                  return (
                    <div key={msg.message_id} className="flex justify-end">
                      <div className="max-w-[85%] rounded-2xl rounded-tr-sm bg-slate-900 text-white px-4 py-3 text-sm space-y-1">
                        <div>{msg.content}</div>
                        {msg.apply_date && (
                          <div className="text-[11px] text-teal-300">
                            申请日：{msg.apply_date}
                          </div>
                        )}
                      </div>
                    </div>
                  );
                }

                const badge = statusBadge(msg.status, msg.redacted);
                const traceOpen = !!expandedTrace[msg.message_id];

                return (
                  <article
                    key={msg.message_id}
                    className={`rounded-2xl border p-4 space-y-3 shadow-2xs ${
                      msg.redacted
                        ? "bg-slate-100/90 border-slate-300"
                        : "bg-white border-slate-200"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium ${badge.cls}`}
                        >
                          {msg.redacted ? (
                            <Lock className="w-3 h-3" />
                          ) : msg.status === "answered" ? (
                            <CheckCircle2 className="w-3 h-3" />
                          ) : (
                            <HelpCircle className="w-3 h-3" />
                          )}
                          {badge.label}
                        </span>
                        {msg.apply_date && !msg.redacted && (
                          <span className="text-[11px] text-slate-500">
                            适用申请日：{msg.apply_date}
                          </span>
                        )}
                      </div>
                      {!msg.redacted && (
                        <span className="text-[11px] text-slate-400">
                          {msg.response_mode === "llm_grounded"
                            ? "大模型生成（已引用校验）"
                            : "检索预览 · 确定性条款核验"}
                        </span>
                      )}
                    </div>

                    {/* 规则核验摘要卡片 */}
                    {!msg.redacted && msg.rule_evaluations.length > 0 && (
                      <div className="grid grid-cols-1 gap-2">
                        {msg.rule_evaluations.map((ev) => (
                          <div
                            key={`${msg.message_id}-${ev.rule_id}`}
                            className={`rounded-xl border px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2 ${
                              ev.triggered
                                ? "bg-amber-50/70 border-amber-200"
                                : "bg-emerald-50/70 border-emerald-200"
                            }`}
                          >
                            <div className="space-y-0.5">
                              <div className="text-xs font-semibold text-slate-900">
                                {ev.outcome_text}
                              </div>
                              <div className="text-[11px] text-slate-600">
                                {ev.doc_title}（{ev.policy_code} {ev.version_label} ·{" "}
                                {ev.clause_code}）：{ev.metric_name} {ev.input_value}{" "}
                                {ev.unit} 对照阈值 {ev.operator} {ev.threshold_value}{" "}
                                {ev.unit}
                              </div>
                            </div>
                            {ev.citation_index && (
                              <button
                                type="button"
                                onClick={() => {
                                  const target = msg.citations.find(
                                    (c) => c.citation_index === ev.citation_index,
                                  );
                                  if (target) handleOpenCitation(target);
                                }}
                                className="text-xs font-medium text-teal-800 bg-white border border-teal-300 hover:bg-teal-50 rounded-lg px-2.5 py-1 cursor-pointer"
                              >
                                查看条款 [{ev.citation_index}]
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    )}

                    {/* 正文与可点击引用 */}
                    {msg.redacted ? (
                      <p className="text-sm text-slate-600 flex items-center gap-2">
                        <Lock className="w-4 h-4 text-slate-500 shrink-0" />
                        {msg.content}
                      </p>
                    ) : (
                      <AnswerRenderer
                        text={msg.content || "正在检索授权条款..."}
                        citations={msg.citations}
                        onOpenCitation={handleOpenCitation}
                      />
                    )}

                    {/* 缺日期追问快捷回复 */}
                    {!msg.redacted && msg.status === "needs_clarification" && (
                      <div className="flex flex-wrap items-center gap-2 pt-1">
                        <span className="text-xs text-slate-500">快捷补充申请日：</span>
                        {["2026-06-30", "2026-07-01"].map((d) => (
                          <button
                            key={d}
                            type="button"
                            disabled={sending}
                            onClick={() => {
                              setApplyDate(d);
                              void sendQuestion(`申请日是 ${d}`, d);
                            }}
                            className="rounded-lg border border-teal-300 bg-teal-50 hover:bg-teal-100 text-teal-800 text-xs font-medium px-2.5 py-1 cursor-pointer"
                          >
                            按 {d} 核定
                          </button>
                        ))}
                      </div>
                    )}

                    {/* 附出处材料清单 */}
                    {!msg.redacted && msg.checklist.length > 0 && (
                      <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3 space-y-2">
                        <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                          <ClipboardList className="w-4 h-4 text-teal-700" />
                          附出处办理材料清单（{msg.checklist.length} 项）
                        </div>
                        <div className="space-y-1.5">
                          {msg.checklist.map((item, idx) => {
                            const key = `${msg.message_id}-cl-${idx}`;
                            const done = !!checkedItems[key];
                            return (
                              <div
                                key={key}
                                className="flex items-start justify-between gap-2 text-xs"
                              >
                                <label className="flex items-start gap-2 cursor-pointer flex-1">
                                  <input
                                    type="checkbox"
                                    checked={done}
                                    onChange={() =>
                                      setCheckedItems((prev) => ({
                                        ...prev,
                                        [key]: !prev[key],
                                      }))
                                    }
                                    className="mt-0.5 rounded border-slate-300 text-teal-700"
                                  />
                                  <span
                                    className={
                                      done ? "line-through text-slate-400" : "text-slate-700"
                                    }
                                  >
                                    {item.text.replace(/`([^`]+)`/g, "$1")}
                                  </span>
                                </label>
                                <button
                                  type="button"
                                  onClick={() => setActiveChunkId(item.chunk_id)}
                                  className="shrink-0 px-1.5 py-0.5 rounded bg-white border border-teal-200 text-teal-800 text-[11px] hover:bg-teal-50 cursor-pointer"
                                >
                                  [{item.citation_index}] {item.clause_code}
                                </button>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    {/* 引用来源条 */}
                    {!msg.redacted && msg.citations.length > 0 && (
                      <div className="pt-2 border-t border-slate-100 space-y-1.5">
                        <div className="text-[11px] font-medium text-slate-500">
                          点击引用卡片打开原文段落核对：
                        </div>
                        <div className="flex flex-wrap gap-2">
                          {msg.citations.map((cit) => (
                            <button
                              key={`${msg.message_id}-${cit.chunk_id}`}
                              type="button"
                              onClick={() => handleOpenCitation(cit)}
                              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 hover:border-teal-400 bg-slate-50 hover:bg-teal-50/50 px-2.5 py-1.5 text-left transition-colors cursor-pointer"
                            >
                              <span className="text-[11px] font-bold text-teal-800">
                                [{cit.citation_index}]
                              </span>
                              <span className="text-xs text-slate-800 font-medium">
                                {cit.doc_title}
                              </span>
                              <span className="text-[11px] text-slate-500">
                                {cit.version_label} · {cit.clause_code}
                              </span>
                            </button>
                          ))}
                        </div>
                      </div>
                    )}

                    {/* 按需展开的检索明细（默认收起） */}
                    {!msg.redacted && msg.retrieval_trace && (
                      <div className="pt-1">
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedTrace((prev) => ({
                              ...prev,
                              [msg.message_id]: !prev[msg.message_id],
                            }))
                          }
                          className="inline-flex items-center gap-1 text-[11px] text-slate-500 hover:text-slate-800 cursor-pointer"
                        >
                          {traceOpen ? (
                            <ChevronDown className="w-3.5 h-3.5" />
                          ) : (
                            <ChevronRight className="w-3.5 h-3.5" />
                          )}
                          展开检索明细（{msg.retrieval_trace.retrieval_mode} ·{" "}
                          {msg.retrieval_trace.total_ms} ms · 白名单{" "}
                          {msg.retrieval_trace.scoped_chunk_count} 段）
                        </button>
                        {traceOpen && (
                          <div className="mt-2 rounded-lg border border-slate-200 bg-slate-50 p-2.5 text-[11px] text-slate-600 space-y-1.5">
                            <div>
                              向量后端：{msg.retrieval_trace.embedding_backend}（
                              {msg.retrieval_trace.is_neural_embedding
                                ? "神经向量模型"
                                : "轻量词法 n-gram 向量，未启用神经向量模型"}
                              ） · BM25 {msg.retrieval_trace.bm25_ms} ms · 向量{" "}
                              {msg.retrieval_trace.dense_ms} ms
                            </div>
                            <div className="overflow-x-auto">
                              <table className="w-full text-left border-collapse">
                                <thead>
                                  <tr className="border-b border-slate-200 text-slate-500">
                                    <th className="py-1 pr-2">文档/条款</th>
                                    <th className="py-1 pr-2">BM25</th>
                                    <th className="py-1 pr-2">向量</th>
                                    <th className="py-1">RRF</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {msg.retrieval_trace.candidates.slice(0, 5).map((c) => (
                                    <tr key={c.chunk_id} className="border-b border-slate-100">
                                      <td className="py-1 pr-2">
                                        {c.policy_code} {c.version_label} · {c.clause_code}
                                      </td>
                                      <td className="py-1 pr-2">
                                        {c.bm25_rank ? `#${c.bm25_rank} (${c.bm25_score})` : "-"}
                                      </td>
                                      <td className="py-1 pr-2">
                                        {c.dense_rank ? `#${c.dense_rank} (${c.dense_score})` : "-"}
                                      </td>
                                      <td className="py-1">{c.rrf_score}</td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                          </div>
                        )}
                      </div>
                    )}
                  </article>
                );
              })}
              <div ref={bottomRef} />
            </div>
          )}
        </div>

        {/* 底部提问输入框 */}
        <form
          onSubmit={handleFormSubmit}
          className="bg-white border-t border-slate-200 p-4"
        >
          <div className="max-w-3xl mx-auto flex items-end gap-2">
            <textarea
              rows={2}
              value={queryInput}
              onChange={(e) => setQueryInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void sendQuestion();
                }
              }}
              placeholder="输入业务制度问题，例如：我提交一笔 6000 元差旅报销需要总监审批吗？（Enter 发送，Shift+Enter 换行）"
              className="flex-1 resize-none rounded-xl border border-slate-300 px-3.5 py-2.5 text-sm focus:border-teal-600 focus:outline-none focus:ring-2 focus:ring-teal-600/20"
            />
            {sending ? (
              <button
                type="button"
                onClick={() => abortRef.current?.abort()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-rose-600 hover:bg-rose-700 text-white text-xs font-medium px-4 py-3 cursor-pointer"
              >
                <Square className="w-3.5 h-3.5" />
                停止
              </button>
            ) : (
              <button
                type="submit"
                disabled={!queryInput.trim() || selectedKbIds.length === 0}
                className="inline-flex items-center gap-1.5 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-medium px-4 py-3 transition-colors cursor-pointer"
              >
                <Send className="w-3.5 h-3.5" />
                发送
              </button>
            )}
          </div>
        </form>
      </main>

      {/* 右侧原文条款核对抽屉 */}
      <ProvenanceDrawer
        chunkId={activeChunkId}
        onClose={() => setActiveChunkId(null)}
      />
    </div>
  );
}
