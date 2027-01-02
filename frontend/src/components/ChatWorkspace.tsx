import { DocumentScope } from "./DocumentScope";
import { lazy, memo, Suspense, useCallback, useMemo, useEffect, useRef, useState, type FormEvent } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  BookmarkPlus,
  BookOpen,
  Calendar,
  ChevronDown,
  ChevronRight,
  ClipboardList,
  Eye,
  FileUp,
  Lock,
  Send,
  Square,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import type {
  ChatResponse,
  CitationItem,
  DocumentVersionSummary,
  HealthInfo,
  SessionMessageView,
  SpaceSummary,
  UserProfile,
} from "../types";
import "./reading.css";
import { ProvenanceDrawer } from "./ProvenanceDrawer";
import { SaveAnswerModal } from "./SaveAnswerModal";

const AnswerRenderer = memo(lazy(() => import("./AnswerRenderer").then(m => ({default: m.AnswerRenderer}))));

interface ChatWorkspaceProps {
  user: UserProfile;
  health?: HealthInfo | null;
  spaces: SpaceSummary[];
  initialKbIds?: string[] | null;
  activeSessionId?: string | null;
  resetNonce?: number;
  returnLibrary?: SpaceSummary | null;
  onActiveSessionChange?: (sessionId: string | null) => void;
  onReturnToLibrary?: (kbId: string) => void;
  onWikiDraft?: (kbId: string, pageId: string) => void;
  onAddDocumentsToLibrary?: (kbId: string) => void;
  onOpenLibrariesHome?: () => void;
  onSessionsChanged?: () => Promise<void>;
  onSpacesChanged?: () => Promise<void>;
}

function statusHint(status: string, redacted?: boolean): string | null {
  if (redacted || status === "redacted") return "权限已变更，原内容已隐藏";
  switch (status) {
    case "needs_document":
      return "请选择资料";
    case "needs_clarification":
      return "需要补充生效日期";
    case "version_unavailable":
      return "相关版本暂不可用";
    case "conflict":
      return "不同文档存在差异，请核对原文";
    default:
      return null;
  }
}

export function ChatWorkspace({
  user,
  health = null,
  spaces,
  initialKbIds = null,
  activeSessionId: controlledSessionId = null,
  resetNonce = 0,
  returnLibrary = null,
  onActiveSessionChange,
  onReturnToLibrary,
  onWikiDraft,
  onAddDocumentsToLibrary,
  onOpenLibrariesHome,
  onSessionsChanged,
  onSpacesChanged,
}: ChatWorkspaceProps) {
  const isAdmin = user.system_role === "admin";
  const isPreviewMode = !health?.llm_configured;

  const [selectedKbIds, setSelectedKbIds] = useState<string[]>(() =>
    initialKbIds && initialKbIds.length > 0
      ? initialKbIds
      : spaces.map((s) => s.kb_id),
  );
  const [sessionId, setSessionId] = useState<string | null>(controlledSessionId);
  const [sessionTitle, setSessionTitle] = useState<string>("");
  const [messages, setMessages] = useState<SessionMessageView[]>([]);
  const [kbPickerOpen, setKbPickerOpen] = useState(false);
  const [showDateFilter, setShowDateFilter] = useState(false);
  const [applyDate, setApplyDate] = useState<string>("");
  const [asOfTime, setAsOfTime] = useState<string>("");
  const [recipientScope, setRecipientScope] = useState<string>("");
  const [clarifyDateDraft, setClarifyDateDraft] = useState<string>("");
  const [queryInput, setQueryInput] = useState("");
  const [documentIds, setDocumentIds] = useState<string[]>([]);
  const [sending, setSending] = useState(false);
  const [savingWiki, setSavingWiki] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState<{
    kbId: string;
    title: string;
  } | null>(null);
  const sourceTrigger = useRef<HTMLElement | null>(null);
  const openSource = useCallback((id: string) => {
    sourceTrigger.current = document.activeElement as HTMLElement | null;
    setActiveChunkId(id);
  }, []);
  const openCitation = useCallback((cit: CitationItem) => openSource(cit.chunk_id), [openSource]);
  const [activeChunkId, setActiveChunkId] = useState<string | null>(null);
  const [checkedItems, setCheckedItems] = useState<Record<string, boolean>>({});
  const [expandedSources, setExpandedSources] = useState<Record<string, boolean>>({});
  const [starterDocs, setStarterDocs] = useState<DocumentVersionSummary[]>([]);

  const [saveModal, setSaveModal] = useState<{
    sessionId: string;
    messageId: string;
    title: string;
    content: string;
    citations: CitationItem[];
    targetSpace: SpaceSummary;
  } | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const pickerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const allowed = new Set(spaces.map((s) => s.kb_id));
    setSelectedKbIds(prev => prev.filter(id => allowed.has(id)));
  }, [spaces]);

  useEffect(() => {
    if (resetNonce === 0) return;
    abortRef.current?.abort();
    setDocumentIds([]);
    setSelectedKbIds(initialKbIds ?? spaces.map(s => s.kb_id));
    setSessionId(null);
    setSessionTitle("");
    setMessages([]);
    setActiveChunkId(null);
    setErrorBanner(null);
    setSavedNotice(null);
    setApplyDate("");
    setShowDateFilter(false);
  }, [resetNonce]);

  // 加载外部选中的历史会话
  useEffect(() => {
    if (!controlledSessionId) return;
    if (controlledSessionId === sessionId && messages.length > 0) return;
    let cancelled = false;
    setErrorBanner(null);
    setActiveChunkId(null);

    async function loadSession() {
      try {
        const detail = await api.getSession(controlledSessionId!);
        if (cancelled) return;
        setSessionId(detail.session_id);
        setSessionTitle(detail.title);
        setMessages(detail.messages);
        setSelectedKbIds(detail.kb_ids);
        setDocumentIds(detail.document_ids ?? []);
        if (!detail.kb_ids.length) setErrorBanner("原来的资料范围已不可用，请重新选择知识库。");
        const lastDate = [...detail.messages]
          .reverse()
          .find((m) => m.apply_date && !m.redacted)?.apply_date;
        if (lastDate) {
          setApplyDate(lastDate);
          setShowDateFilter(true);
        } else {
          setApplyDate("");
        }
      } catch (err) {
        if (!cancelled) {
          setErrorBanner(
            err instanceof ApiError
              ? err.message
              : "加载会话失败，请稍后重试",
          );
        }
      }
    }
    void loadSession();
    return () => {
      cancelled = true;
    };
  }, [controlledSessionId]);

  // 按当前所选知识库加载真实文档标题，用于生成不硬编码的开场问题（仅在空对话时获取一次，绝不轮询）
  const primaryKbId = selectedKbIds[0] ?? null;
  const primarySpace = spaces.find((s) => s.kb_id === primaryKbId) ?? null;

  useEffect(() => {
    if (messages.length > 0 || !primarySpace || primarySpace.ready_versions === 0) {
      setStarterDocs([]);
      return;
    }
    let cancelled = false;
    api
      .listDocuments(primarySpace.kb_id, { status: "ready", sort: "updated_desc" })
      .then((list) => {
        if (!cancelled) setStarterDocs(list.slice(0, 3));
      })
      .catch(() => {
        if (!cancelled) setStarterDocs([]);
      });
    return () => {
      cancelled = true;
    };
  }, [primarySpace?.kb_id, primarySpace?.ready_versions, messages.length]);

  useEffect(() => {
    if (messages.length > 0 && typeof bottomRef.current?.scrollIntoView === "function") {
      bottomRef.current.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages.length, sending]);

  useEffect(() => {
    if (!kbPickerOpen) return;
    function handleOutside(e: MouseEvent) {
      if (pickerRef.current && !pickerRef.current.contains(e.target as Node)) {
        setKbPickerOpen(false);
      }
    }
    document.addEventListener("mousedown", handleOutside);
    return () => document.removeEventListener("mousedown", handleOutside);
  }, [kbPickerOpen]);

  function toggleKb(kbId: string) {
    setDocumentIds([]);
    setApplyDate("");
    setSelectedKbIds((prev) =>
      prev.includes(kbId) ? prev.filter((id) => id !== kbId) : [...prev, kbId],
    );
  }

  function evaluateSaveEligibility(msg: SessionMessageView): {
    allowed: boolean;
    targetSpace: SpaceSummary | null;
    reason: string;
  } {
    if (msg.redacted || msg.status !== "answered") {
      return {
        allowed: false,
        targetSpace: null,
        reason: "仅可保存已有依据的回答",
      };
    }
    if (!sessionId || msg.message_id.startsWith("tmp-")) {
      return {
        allowed: false,
        targetSpace: null,
        reason: "等待回答完成后可保存为文档",
      };
    }
    if (!msg.citations || msg.citations.length === 0) {
      return {
        allowed: false,
        targetSpace: null,
        reason: "缺少可核验的参考来源，暂不可保存为文档",
      };
    }
    const sourceKbIds = Array.from(new Set(msg.citations.map((c) => c.kb_id)));
    if (sourceKbIds.length !== 1) {
      return {
        allowed: false,
        targetSpace: null,
        reason: "该回答引用了多个知识库，暂仅支持保存回同一知识库",
      };
    }
    const target = spaces.find((s) => s.kb_id === sourceKbIds[0]) ?? null;
    if (!target) {
      return {
        allowed: false,
        targetSpace: null,
        reason: "来源知识库当前不可访问",
      };
    }
    const canWrite = isAdmin || target.user_role === "manager";
    if (!canWrite) {
      return {
        allowed: false,
        targetSpace: null,
        reason: `您在「${target.name}」为只读权限，需管理员权限才可保存为文档`,
      };
    }
    return {
      allowed: true,
      targetSpace: target,
      reason: `保存到「${target.name}」`,
    };
  }

  async function sendQuestion(customQuery?: string, customDate?: string | null) {
    const q = (customQuery ?? queryInput).trim();
    if (!q || sending || selectedKbIds.length === 0) return;
    const effectiveDate =
      customDate !== undefined ? customDate : applyDate.trim() || null;

    setErrorBanner(null);
    setSavedNotice(null);
    setKbPickerOpen(false);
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
          document_ids: documentIds.length ? documentIds : undefined,
          apply_date: effectiveDate,
          as_of_time: asOfTime.trim() || null,
          recipient_scope: recipientScope || null,
          session_id: sessionId,
        },
        {
          onMeta: (meta) => {
            if (meta.session_id) {
              setSessionId(meta.session_id);
              onActiveSessionChange?.(meta.session_id);
            }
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

      setSessionId(done.session_id);
      if (!sessionTitle) setSessionTitle(q.slice(0, 28));
      onActiveSessionChange?.(done.session_id);

      setMessages((prev) =>
        prev.map((m) =>
          m.message_id === tempAsstId
            ? {
                ...m,
                message_id: done.message_id,
                content: done.answer,
                status: done.status,
                response_mode: done.response_mode,
                llm_verification_status: done.llm_verification_status,
                apply_date: done.apply_date,
                citations: done.citations,
                checklist: done.checklist,
                rule_evaluations: done.rule_evaluations,
                applicable_versions: done.applicable_versions,
                unavailable_versions: done.unavailable_versions,
                retrieval_trace: done.retrieval_trace,
                clarification_prompt: done.clarification_prompt,
                claim_verifications: done.claim_verifications,
                dual_track: done.dual_track,
              }
            : m,
        ),
      );
      setSending(false);
      await onSessionsChanged?.();
    } catch (err) {
      setQueryInput(current => current || q);
      setMessages((prev) =>
        prev.filter(
          (m) => m.message_id !== tempAsstId && m.message_id !== tempUserId,
        ),
      );
      if (err instanceof DOMException && err.name === "AbortError") {
        setErrorBanner("已停止本次回答，可修改问题后重新发送。");
      } else if (err instanceof ApiError) {
        setErrorBanner(err.message);
      } else {
        setErrorBanner("发送失败，请检查网络连接或服务状态后重试。");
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

  const selectedSpaces = useMemo(() => spaces.filter(s => selectedKbIds.includes(s.kb_id)), [spaces, selectedKbIds]);
  const totalReadyDocs = selectedSpaces.reduce(
    (sum, s) => sum + s.ready_versions,
    0,
  );
  const firstManageableEmptySpace = selectedSpaces.find(
    (s) => s.ready_versions === 0 && (isAdmin || s.user_role === "manager"),
  );

  const starterPrompts = starterDocs.filter(doc => !documentIds.length || documentIds.includes(doc.doc_id)).map((doc, idx) => {
    if (idx === 0) return `「${doc.title}」的主要内容是什么？`;
    if (idx === 1) return `整理「${doc.title}」里的关键步骤或注意事项`;
    return `查找「${doc.title}」中的核心参数或要求`;
  });

  const kbTriggerLabel =
    selectedSpaces.length === 0
      ? "选择知识库"
      : selectedSpaces.length === 1
        ? selectedSpaces[0].name
        : `已选 ${selectedSpaces.length} 个知识库`;

  return (
    <div className="flex-1 flex min-h-0 overflow-hidden bg-white">
      <main className="flex-1 flex flex-col min-w-0 min-h-0 bg-white">
        {/* 极简顶部上下文栏 */}
        <div className="h-12 shrink-0 border-b border-slate-200/80 px-4 sm:px-6 flex items-center justify-between gap-3 bg-white">
          <div className="flex items-center gap-2.5 min-w-0">
            {returnLibrary && onReturnToLibrary && (
              <button
                type="button"
                onClick={() => onReturnToLibrary(returnLibrary.kb_id)}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 hover:border-vela-400 hover:text-vela-800 px-2.5 py-1 text-xs text-slate-600 cursor-pointer shrink-0"
              >
                <ArrowLeft className="w-3.5 h-3.5" />
                返回「{returnLibrary.name}」
              </button>
            )}
            <span className="text-[13px] font-medium text-slate-800 truncate">
              {sessionTitle || "新对话"}
            </span>
          </div>

          <div
            className="flex items-center gap-1.5 text-xs text-slate-500 shrink-0"
            title={
              isPreviewMode
                ? "检索预览：当前仅展示检索到的原文摘录"
                : "模型已接入，回答附带原文引用"
            }
          >
            <span
              className={`w-1.5 h-1.5 rounded-full ${
                isPreviewMode ? "bg-amber-500" : "bg-vela-600"
              }`}
            />
            <span className="font-medium text-slate-700">
              {isPreviewMode ? "检索预览" : "模型回答"}
            </span>
            {isPreviewMode && (
              <span className="hidden lg:inline text-slate-400">
                · 当前仅展示检索到的原文摘录
              </span>
            )}
          </div>
        </div>

        {/* 对话主内容区（易读行宽） */}
        <div className="flex-1 overflow-y-auto px-4 sm:px-8 py-6">
          <div className="max-w-[740px] mx-auto space-y-6">
            {errorBanner && (
              <div
                role="alert"
                className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-[13px] text-rose-800 flex items-center gap-2"
              >
                <AlertTriangle className="w-4 h-4 shrink-0" />
                <span>{errorBanner}</span>
              </div>
            )}

            {savedNotice && (
              <div
                role="status"
                className="rounded-xl border border-vela-200 bg-[#f4f6fc] px-4 py-3 text-[13px] text-vela-900 flex flex-wrap items-center justify-between gap-2"
              >
                <span>
                  已将回答保存为文档「{savedNotice.title}」，现在可以直接搜索和更新。
                </span>
                {onReturnToLibrary && (
                  <button
                    type="button"
                    onClick={() => onReturnToLibrary(savedNotice.kbId)}
                    className="font-medium underline cursor-pointer"
                  >
                    打开所在知识库
                  </button>
                )}
              </div>
            )}

            {messages.length === 0 ? (
              <div className="pt-8 sm:pt-14 space-y-6">
                <div className="space-y-2">
                  <h1 className="text-2xl font-semibold text-slate-900 tracking-tight">
                    有什么想查的？
                  </h1>
                  <p className="text-[13px] text-slate-500 leading-relaxed">
                    {isPreviewMode
                      ? "检索预览：当前未接入对话模型，回答仅展示检索到的原文摘录。"
                      : "选择下方的知识库开始提问，回答将附带可核对的原文出处。"}
                  </p>
                </div>

                {spaces.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-slate-300 p-6 space-y-3">
                    <div className="text-sm font-medium text-slate-900">
                      {isAdmin ? "还没有知识库" : "当前暂无可访问的知识库"}
                    </div>
                    <p className="text-xs text-slate-500">
                      {isAdmin
                        ? "先新建一个知识库并添加文档，就可以开始提问。"
                        : "请联系管理员为您添加知识库访问权限。"}
                    </p>
                    {isAdmin && onOpenLibrariesHome && (
                      <button
                        type="button"
                        onClick={onOpenLibrariesHome}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-vela-700 hover:bg-vela-800 text-white text-xs font-medium px-3.5 py-2 cursor-pointer"
                      >
                        前往新建知识库
                      </button>
                    )}
                  </div>
                ) : selectedSpaces.length === 0 ? (
                  <div className="rounded-xl border border-slate-200/80 p-5 text-[13px] text-slate-600">
                    请在下方输入框左下角选择至少一个知识库。
                  </div>
                ) : totalReadyDocs === 0 ? (
                  <div className="rounded-xl border border-dashed border-slate-300 p-6 space-y-3">
                    <div className="text-sm font-medium text-slate-900">
                      所选知识库里还没有可用文档
                    </div>
                    <p className="text-xs text-slate-500">
                      添加文档并解析完成后，就可以在这里直接提问并核对原文。
                    </p>
                    {firstManageableEmptySpace && onAddDocumentsToLibrary && (
                      <button
                        type="button"
                        onClick={() =>
                          onAddDocumentsToLibrary(
                            firstManageableEmptySpace.kb_id,
                          )
                        }
                        className="inline-flex items-center gap-1.5 rounded-lg bg-vela-700 hover:bg-vela-800 text-white text-xs font-medium px-3.5 py-2 cursor-pointer"
                      >
                        <FileUp className="w-3.5 h-3.5" />
                        添加文档
                      </button>
                    )}
                  </div>
                ) : starterPrompts.length > 0 ? (
                  <div className="space-y-2">
                    <div className="text-xs font-medium text-slate-400">
                      基于当前知识库「{primarySpace?.name}」试试这样问
                    </div>
                    <div className="divide-y divide-slate-200/70 border-y border-slate-200/80">
                      {starterPrompts.map((prompt) => (
                        <button
                          key={prompt}
                          type="button"
                          onClick={() => void sendQuestion(prompt)}
                          className="w-full py-3 text-left text-[13px] text-slate-700 hover:text-vela-800 flex items-center justify-between gap-3 transition-colors cursor-pointer"
                        >
                          <span className="truncate">{prompt}</span>
                          <ChevronRight className="w-3.5 h-3.5 text-slate-300 shrink-0" />
                        </button>
                      ))}
                    </div>
                  </div>
                ) : null}
              </div>
            ) : (
              messages.map((msg, msgIdx) => {
                if (msg.role === "user") {
                  return (
                    <div key={msg.message_id} className="flex justify-end">
                      <div className="max-w-[84%] rounded-2xl rounded-tr-sm bg-[#eff3fb] text-slate-900 px-4 py-2.5 wv-reading space-y-1">
                        <div className="whitespace-pre-wrap">{msg.content}</div>
                        {msg.apply_date && (
                          <div className="text-[13px] text-vela-800">
                            生效日期：{msg.apply_date}
                          </div>
                        )}
                      </div>
                    </div>
                  );
                }

                const hint = statusHint(msg.status, msg.redacted);
                const saveCheck = evaluateSaveEligibility(msg);
                const priorUserQuery =
                  msgIdx > 0 && messages[msgIdx - 1]?.role === "user"
                    ? messages[msgIdx - 1].content
                    : "问答整理笔记";
                const grouped = new Map<string, CitationItem[]>();
                for (const source of msg.citations) {
                  const key = source.version_id;
                  if (!grouped.has(key)) grouped.set(key, []);
                  grouped.get(key)!.push(source);
                }
                const sourcesOpen =
                  expandedSources[msg.message_id] ?? msg.citations.length <= 2;

                return (
                  <article
                    key={msg.message_id}
                    className="space-y-3 pb-5 border-b border-slate-200/60 last:border-b-0"
                  >
                    {/* 顶部精简状态与保存操作 */}
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <div className="flex flex-wrap items-center gap-2 text-slate-500">
                        <span className="font-medium text-slate-700">
                          {msg.redacted
                            ? "已隐藏"
                            : msg.response_mode === "llm_grounded"
                              ? "维拉 · 模型回答"
                              : "维拉 · 检索预览"}
                        </span>
                        {msg.retrieval_trace?.degradation && !msg.redacted && (
                          <span className="text-amber-800" title={msg.retrieval_trace.degradation}>
                            当前仅使用关键词检索
                          </span>
                        )}
                        {msg.llm_verification_status === "llm_fallback_preview" && (
                          <span className="text-amber-800">模型未完成回答，已显示原文摘录</span>
                        )}
                        {hint && (
                          <span className="text-amber-800">· {hint}</span>
                        )}
                        {!msg.redacted && msg.retrieval_trace?.followup_source && (
                          <span className="text-vela-800">· 围绕《{msg.retrieval_trace.followup_source}》追问</span>
                        )}
                        {msg.apply_date && !msg.redacted && (
                          <span className="text-slate-400">
                            · 生效日 {msg.apply_date}
                          </span>
                        )}
                      </div>

                      {saveCheck.allowed && onWikiDraft && saveCheck.targetSpace && (
                        <button type="button" className="wv-btn-secondary px-2 py-1"
                          disabled={savingWiki || sending}
                          onClick={async () => {
                            if (!saveCheck.targetSpace || savingWiki) return;
                            const kb = saveCheck.targetSpace;
                            if (!window.confirm("将此回答和来源保存为「" + kb.name + "」的 Wiki 草稿？该库的管理者可以查看。")) return;
                            setSavingWiki(true);
                            try {
                              const page = await api.saveWikiDraft({
                                kb_id: kb.kb_id, base_revision: 0,
                                title: priorUserQuery.trim().slice(0, 150) || "问答整理",
                                summary: "", content: msg.content, related_page_ids: [],
                                generated_by_model: msg.response_mode === "llm_grounded",
                                source_refs: msg.citations.map(c => ({
                                  doc_id: c.doc_id, version_id: c.version_id,
                                  chunk_id: c.chunk_id, ref_index: c.citation_index,
                                })),
                              });
                              onWikiDraft(kb.kb_id, page.page_id);
                            } catch (e) {
                              setErrorBanner(e instanceof ApiError ? e.message : "保存失败，请先检查 Wiki 目录");
                            } finally {
                              setSavingWiki(false);
                            }
                          }}>存为 Wiki 草稿</button>
                      )}
                      {!msg.redacted && msg.status === "answered" && (
                        <button
                          type="button"
                          disabled={!saveCheck.allowed}
                          title={saveCheck.reason}
                          onClick={() => {
                            if (
                              saveCheck.allowed &&
                              saveCheck.targetSpace &&
                              sessionId
                            ) {
                              setSaveModal({
                                sessionId,
                                messageId: msg.message_id,
                                title: priorUserQuery.replace(/[？?。!！]+$/, ""),
                                content: msg.content,
                                citations: msg.citations,
                                targetSpace: saveCheck.targetSpace,
                              });
                            }
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 hover:border-vela-400 hover:text-vela-800 disabled:opacity-45 disabled:cursor-not-allowed px-2.5 py-1 text-[13px] text-slate-600 cursor-pointer"
                        >
                          <BookmarkPlus className="w-3.5 h-3.5" />
                          保存为文档
                        </button>
                      )}
                    </div>

                    {!msg.redacted &&
                      msg.status === "answered" &&
                      !saveCheck.allowed && (
                        <div className="text-[13px] text-slate-400">
                          {saveCheck.reason}
                        </div>
                      )}

                    {/* 结构化规则结论（仅当命中了明确规则时显示） */}
                    {!msg.redacted && msg.rule_evaluations.length > 0 && (
                      <div className="space-y-2">
                        {msg.rule_evaluations.map((ev) => (
                          <div
                            key={`${msg.message_id}-${ev.rule_id}`}
                            className="rounded-xl border border-slate-200/90 bg-[#f7f9fd] px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2"
                          >
                            <div className="space-y-0.5">
                              <div className="text-[13px] font-medium text-slate-900">
                                {ev.outcome_text}
                              </div>
                              <div className="text-xs text-slate-500">
                                {ev.doc_title}（{ev.version_label} · {ev.clause_code}）：
                                {ev.metric_name} {ev.input_value} {ev.unit}（标准{" "}
                                {ev.operator} {ev.threshold_value} {ev.unit}）
                              </div>
                            </div>
                            {ev.citation_index && (
                              <button
                                type="button"
                                onClick={() => {
                                  const target = msg.citations.find(
                                    (c) =>
                                      c.citation_index === ev.citation_index,
                                  );
                                  if (target) openSource(target.chunk_id);
                                }}
                                className="text-xs font-medium text-vela-800 hover:underline cursor-pointer"
                              >
                                查看原文 [{ev.citation_index}]
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    )}

                    {/* E2/E6 引用核验、双轨披露与排序来源徽标 */}
                    {!msg.redacted &&
                      (msg.dual_track?.triggered ||
                        (msg.claim_verifications && msg.claim_verifications.length > 0) ||
                        (msg.retrieval_trace?.covered_entities && msg.retrieval_trace.covered_entities.length >= 2)) && (
                        <div className="flex flex-wrap items-center gap-1.5 text-xs">
                          {msg.dual_track?.triggered && (
                            <span className="inline-flex items-center rounded-full bg-amber-50 border border-amber-200 px-2.5 py-0.5 text-amber-800 font-medium">
                              财报/旧判断双轨分列（{msg.dual_track.company}）
                            </span>
                          )}
                          {msg.retrieval_trace?.covered_entities &&
                            msg.retrieval_trace.covered_entities.length >= 2 && (
                              <span className="inline-flex items-center rounded-full bg-[#eef3fb] border border-[#d6e0f5] px-2.5 py-0.5 text-vela-800">
                                同业分组召回：{msg.retrieval_trace.covered_entities.join(" / ")}
                              </span>
                            )}
                          {msg.claim_verifications && msg.claim_verifications.length > 0 && (
                            <span className="inline-flex items-center rounded-full bg-slate-100 px-2.5 py-0.5 text-slate-700">
                              逐项核验：{msg.claim_verifications.filter((c) => c.status === "supported").length} 已核验
                              {msg.claim_verifications.some((c) => c.status !== "supported")
                                ? ` · ${msg.claim_verifications.filter((c) => c.status !== "supported").length} 待补依据`
                                : ""}
                            </span>
                          )}
                        </div>
                      )}

                    {/* 回答正文 */}
                    {msg.redacted ? (
                      <p className="text-sm text-slate-500 flex items-center gap-2">
                        <Lock className="w-4 h-4 text-slate-400 shrink-0" />
                        {msg.content}
                      </p>
                    ) : (
                      <Suspense fallback={<p className="wv-source-text">{msg.content}</p>}>
                      <AnswerRenderer
                        text={msg.content || "正在检索相关资料…"}
                        citations={msg.citations}
                        onOpenCitation={openCitation}
                      />
                      </Suspense>
                    )}

                    {/* 无足够依据时的标准恢复引导 */}
                    {!msg.redacted &&
                      msg.status === "insufficient_evidence" &&
                      !msg.content.includes("请换个关键词") && (
                        <p className="text-xs text-slate-500">
                          未找到相关资料，请换个关键词或选择其他知识库。
                        </p>
                      )}

                    {/* 多版本需要补充日期时，按需出现通用日期选择器 */}
                    {!msg.redacted && msg.status === "needs_document" && (
                      <button type="button" className="text-sm text-vela-800 hover:underline"
                        disabled={sending || !!queryInput.trim()}
                        onClick={() => { setQueryInput(priorUserQuery); inputRef.current?.focus(); }}>
                        编辑刚才的问题
                      </button>
                    )}
                    {!msg.redacted && msg.status === "needs_clarification" && (
                      <div className="flex flex-wrap items-center gap-2 pt-1">
                        <input
                          type="date"
                          aria-label="补充生效日期"
                          value={clarifyDateDraft}
                          onChange={(e) => setClarifyDateDraft(e.target.value)}
                          className="rounded-lg border border-slate-300 px-2.5 py-1 text-xs"
                        />
                        <button
                          type="button"
                          disabled={!clarifyDateDraft || sending}
                          onClick={() => {
                            const chosen = clarifyDateDraft;
                            setApplyDate(chosen);
                            setShowDateFilter(true);
                            void sendQuestion(`适用日期是 ${chosen}`, chosen);
                          }}
                          className="rounded-lg bg-vela-700 hover:bg-vela-800 disabled:opacity-50 text-white text-xs font-medium px-3 py-1 cursor-pointer"
                        >
                          使用此日期
                        </button>
                      </div>
                    )}

                    {/* 清单 */}
                    {!msg.redacted && msg.checklist.length > 0 && (
                      <div className="rounded-xl border border-slate-200/80 bg-[#fafbfe] p-3.5 space-y-2">
                        <div className="flex items-center gap-1.5 text-xs font-medium text-slate-700">
                          <ClipboardList className="w-4 h-4 text-vela-700" />
                          核对清单（{msg.checklist.length} 项）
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
                                    className="mt-0.5 rounded border-slate-300 text-vela-700"
                                  />
                                  <span
                                    className={
                                      done
                                        ? "line-through text-slate-400"
                                        : "text-slate-700"
                                    }
                                  >
                                    {item.text.replace(/`([^`]+)`/g, "$1")}
                                  </span>
                                </label>
                                <button
                                  type="button"
                                  onClick={() => openSource(item.chunk_id)}
                                  className="shrink-0 text-vela-700 hover:underline text-[13px] cursor-pointer"
                                >
                                  查看原文 [{item.citation_index}]
                                </button>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    {/* 可展开的参考来源 */}
                    {!msg.redacted && msg.citations.length > 0 && (
                      <div className="pt-2">
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedSources((prev) => ({
                              ...prev,
                              [msg.message_id]: !sourcesOpen,
                            }))
                          }
                          className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-600 hover:text-vela-800 cursor-pointer"
                        >
                          {sourcesOpen ? (
                            <ChevronDown className="w-3.5 h-3.5" />
                          ) : (
                            <ChevronRight className="w-3.5 h-3.5" />
                          )}
                          参考来源（{grouped.size} 份文档 · {msg.citations.length} 处）
                        </button>

                        {sourcesOpen && (
                          <div className="mt-2 border-t border-slate-200/70 divide-y divide-slate-200/60">
                            {[...grouped.entries()].map(([versionId, refs]) => (
                              <section key={versionId} className="py-2">
                                <h4 className="text-sm font-medium">{refs[0].doc_title} · {refs[0].version_label}</h4>
                                {refs.map((cit) => (
                              <div
                                key={`${msg.message_id}-${cit.chunk_id}`}
                                className="py-2.5 flex items-start justify-between gap-3"
                              >
                                <div className="min-w-0 flex-1 space-y-0.5">
                                  <div className="flex flex-wrap items-center gap-1.5 text-xs">
                                    <span className="font-semibold text-vela-800">
                                      [{cit.citation_index}]
                                    </span>
                                    <span className="text-slate-400">
                                      {cit.section_path || cit.clause_code}
                                    </span>
                                  </div>
                                  <p className="text-xs text-slate-500 line-clamp-2">
                                    {cit.excerpt}
                                  </p>
                                </div>
                                <div className="flex shrink-0 flex-col items-end gap-2">
                                <button
                                  type="button"
                                  onClick={() => openSource(cit.chunk_id)}
                                  className="shrink-0 inline-flex items-center gap-1 rounded-lg border border-slate-200 hover:border-vela-400 hover:text-vela-800 px-2.5 py-1 text-xs text-slate-700 cursor-pointer"
                                >
                                  <Eye className="w-3.5 h-3.5" />
                                  查看原文
                                </button>
                                <button type="button" disabled={sending}
                                  className="text-xs text-vela-800 hover:underline disabled:opacity-50"
                                  onClick={() => {
                                    setSelectedKbIds([cit.kb_id]);
                                    setDocumentIds([cit.doc_id]);
                                    setApplyDate(msg.apply_date || "");
                                    inputRef.current?.focus();
                                  }}>
                                  只问这份文档
                                </button>
                                </div>
                              </div>
                                ))}
                              </section>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </article>
                );
              })
            )}
            <div ref={bottomRef} />
          </div>
        </div>

        {/* 底部输入区：就近选择知识库 */}
        <div className="shrink-0 bg-white px-4 sm:px-8 pb-4 pt-2 border-t border-slate-100">
          <form
            onSubmit={handleFormSubmit}
            className="max-w-[740px] mx-auto rounded-2xl border border-slate-300/90 focus-within:border-vela-600 focus-within:ring-2 focus-within:ring-vela-600/15 bg-white transition-all"
          >
            <div className="px-3 pt-2">
              <DocumentScope spaces={selectedSpaces} selected={documentIds} disabled={sending}
                onChange={ids => { setDocumentIds(ids); setApplyDate(""); }} />
            </div>
            <textarea
              ref={inputRef}
              rows={2}
              value={queryInput}
              onChange={(e) => setQueryInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void sendQuestion();
                }
              }}
              placeholder="输入问题，Enter 发送，Shift + Enter 换行…"
              className="w-full resize-none bg-transparent px-4 pt-3 pb-2 wv-reading text-slate-900 placeholder:text-slate-400 focus:outline-none"
            />

            <div className="px-3 pb-2.5 pt-1 flex flex-wrap items-center justify-between gap-2">
              {/* 左侧：就近选择知识库 + 可选生效日期 */}
              <div className="flex flex-wrap items-center gap-2">
                <div className="relative" ref={pickerRef}>
                  <button
                    type="button"
                    disabled={sending}
                    onClick={() => setKbPickerOpen((v) => !v)}
                    aria-expanded={kbPickerOpen}
                    className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs transition-colors cursor-pointer ${
                      selectedSpaces.length > 0
                        ? "border-vela-200 bg-[#f4f6fc] text-vela-900 font-medium"
                        : "border-slate-200 text-slate-600 hover:bg-slate-50"
                    }`}
                  >
                    <BookOpen className="w-3.5 h-3.5 text-vela-700" />
                    <span className="max-w-[180px] truncate">{kbTriggerLabel}</span>
                    <ChevronDown className="w-3 h-3 text-slate-400" />
                  </button>

                  {kbPickerOpen && (
                    <div className="absolute left-0 bottom-full mb-2 w-72 max-w-[80vw] rounded-xl border border-slate-200 bg-white shadow-lg p-2.5 z-30 space-y-2">
                      <div className="flex items-center justify-between px-1">
                        <span className="text-xs font-medium text-slate-700">
                          选择查询的知识库
                        </span>
                        {spaces.length > 1 && (
                          <button
                            type="button"
                            onClick={() => {
                              setDocumentIds([]);
                              setApplyDate("");
                              setSelectedKbIds(
                                selectedKbIds.length === spaces.length
                                  ? [spaces[0].kb_id]
                                  : spaces.map((s) => s.kb_id),
                              );
                            }}
                            className="text-[13px] text-vela-700 hover:underline cursor-pointer"
                          >
                            {selectedKbIds.length === spaces.length
                              ? "只选第一个"
                              : "全选"}
                          </button>
                        )}
                      </div>
                      {spaces.length === 0 ? (
                        <p className="px-1 py-2 text-xs text-slate-400">
                          暂无可访问知识库
                        </p>
                      ) : (
                        <div className="max-h-52 overflow-y-auto space-y-1">
                          {spaces.map((sp) => (
                            <label
                              key={sp.kb_id}
                              className="flex items-center justify-between gap-2 rounded-lg px-2 py-1.5 hover:bg-slate-50 cursor-pointer text-xs"
                            >
                              <span className="flex items-center gap-2 min-w-0">
                                <input
                                  type="checkbox"
                                  checked={selectedKbIds.includes(sp.kb_id)}
                                  onChange={() => toggleKb(sp.kb_id)}
                                  className="rounded border-slate-300 text-vela-700"
                                />
                                <span className="truncate text-slate-800">
                                  {sp.name}
                                </span>
                              </span>
                              <span className="text-[13px] text-slate-400 shrink-0">
                                {sp.ready_versions} 份
                              </span>
                            </label>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>

                {/* 可选生效日期、查询时点与接收方范围筛选（日常默认折叠） */}
                {showDateFilter ? (
                  <div className="inline-flex flex-wrap items-center gap-1.5 rounded-lg border border-slate-200 px-2 py-0.5 text-xs">
                    <Calendar className="w-3.5 h-3.5 text-vela-700" />
                    <input
                      aria-label="生效日期筛选"
                      type="date"
                      value={applyDate}
                      onChange={(e) => setApplyDate(e.target.value)}
                      className="text-xs text-slate-700 focus:outline-none"
                    />
                    <input
                      aria-label="查询时点筛选"
                      type="date"
                      title="查询时点（仅看该日期及之前发布的资料）"
                      value={asOfTime}
                      onChange={(e) => setAsOfTime(e.target.value)}
                      className="text-xs text-slate-700 border-l border-slate-200 pl-1.5 focus:outline-none"
                    />
                    <select
                      aria-label="接收方权限范围"
                      value={recipientScope}
                      onChange={(e) => setRecipientScope(e.target.value)}
                      className="text-xs text-slate-700 border-l border-slate-200 pl-1.5 bg-transparent focus:outline-none"
                    >
                      <option value="">默认内部权限</option>
                      <option value="external_unknown">未知外部受众（受限拦截）</option>
                    </select>
                    <button
                      type="button"
                      onClick={() => {
                        setApplyDate("");
                        setAsOfTime("");
                        setRecipientScope("");
                        setShowDateFilter(false);
                      }}
                      className="text-[13px] text-slate-400 hover:text-slate-700 cursor-pointer"
                    >
                      清除
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => setShowDateFilter(true)}
                    className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs text-slate-500 hover:bg-slate-100 hover:text-slate-800 cursor-pointer"
                  >
                    <Calendar className="w-3.5 h-3.5" />
                    按日期筛选
                  </button>
                )}
              </div>

              {/* 右侧：发送 / 停止 */}
              {sending ? (
                <button
                  type="button"
                  onClick={() => abortRef.current?.abort()}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-rose-600 hover:bg-rose-700 text-white text-xs font-medium px-3.5 py-2 cursor-pointer"
                >
                  <Square className="w-3.5 h-3.5" />
                  停止
                </button>
              ) : (
                <button
                  type="submit"
                  disabled={!queryInput.trim() || selectedKbIds.length === 0}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-vela-700 hover:bg-vela-800 disabled:opacity-45 text-white text-xs font-medium px-3.5 py-2 transition-colors cursor-pointer"
                >
                  <Send className="w-3.5 h-3.5" />
                  发送
                </button>
              )}
            </div>
          </form>
        </div>
      </main>

      {/* 侧面原文核对面板（桌面并排 / 窄屏全屏返回保留位置） */}
      <ProvenanceDrawer
        chunkId={activeChunkId}
        backLabel="返回原问题"
        onClose={() => {
          setActiveChunkId(null);
          const trigger = sourceTrigger.current;
          requestAnimationFrame(() => {
            if (trigger?.isConnected) {
              trigger.focus({ preventScroll: true });
              trigger.scrollIntoView({ block: "nearest" });
            }
          });
        }}
      />

      {saveModal && (
        <SaveAnswerModal
          sessionId={saveModal.sessionId}
          messageId={saveModal.messageId}
          defaultTitle={saveModal.title}
          defaultContent={saveModal.content}
          citations={saveModal.citations}
          targetSpace={saveModal.targetSpace}
          onClose={() => setSaveModal(null)}
          onSaved={(created: DocumentVersionSummary) => {
            setSaveModal(null);
            setSavedNotice({ kbId: created.kb_id, title: created.title });
            void onSpacesChanged?.();
          }}
        />
      )}
    </div>
  );
}
