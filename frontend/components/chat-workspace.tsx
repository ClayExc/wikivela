"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  ArrowUp,
  Bot,
  ChevronDown,
  FilePlus2,
  History,
  Lightbulb,
  LoaderCircle,
  MessageSquareText,
  Square,
  UserRound,
  X,
} from "lucide-react";
import Link from "next/link";
import {
  FormEvent,
  KeyboardEvent,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { AppHeader } from "./app-header";
import { AnswerText } from "./answer-text";
import { KnowledgePanel } from "./knowledge-panel";
import {
  AnswerDetails,
  RetrievalDetails,
} from "./retrieval-details";
import {
  ApiError,
  FileType,
  FilterNotice,
  SourceInfo,
  getChatHistory,
  getKnowledgeBaseStats,
  listChatSessions,
  listDocuments,
  streamChat,
} from "@/lib/api";
import { buildChatPayload } from "@/lib/chat-payload";
import {
  LocalSession,
  PENDING_DOC_IDS_KEY,
  getActiveSessionId,
  readLocalSessions,
  removeLocalSession,
  setActiveSessionId,
  upsertLocalSession,
} from "@/lib/session-store";

interface WorkspaceMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  details?: AnswerDetails;
  streaming?: boolean;
}

const SUGGESTED_QUESTIONS = [
  "这批资料的核心主题是什么？",
  "如何构建 RAG 与知识库？",
  "请归纳文档中的关键实施步骤",
  "资料中有哪些风险和注意事项？",
];

function createMessageId() {
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

function MobilePanel({
  open,
  onOpenChange,
  title,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  children: React.ReactNode;
}) {
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="dialog-overlay" />
        <Dialog.Content className="dialog-content">
          <div className="dialog-head">
            <Dialog.Title>{title}</Dialog.Title>
            <Dialog.Close className="icon-button" aria-label={`关闭${title}`}>
              <X size={18} />
            </Dialog.Close>
          </div>
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function ErrorBanner({
  error,
  onDismiss,
}: {
  error: ApiError;
  onDismiss: () => void;
}) {
  return (
    <div className="error-banner" role="alert">
      <AlertCircle size={17} />
      <div>
        <strong>{error.message}</strong>
        {error.traceId ? <small>Trace ID：{error.traceId}</small> : null}
      </div>
      <button className="icon-button" onClick={onDismiss} aria-label="关闭错误">
        <X size={16} />
      </button>
    </div>
  );
}

export function ChatWorkspace() {
  const [messages, setMessages] = useState<WorkspaceMessage[]>([]);
  const [input, setInput] = useState("");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [localSessions, setLocalSessions] = useState<LocalSession[]>([]);
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);
  const [fileTypes, setFileTypes] = useState<FileType[]>([]);
  const [debugEnabled, setDebugEnabled] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const [streamStatus, setStreamStatus] = useState("");
  const messageScrollRef = useRef<HTMLDivElement>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  const queryClient = useQueryClient();

  const documentsQuery = useQuery({
    queryKey: ["documents"],
    queryFn: listDocuments,
  });
  const statsQuery = useQuery({
    queryKey: ["kb-stats"],
    queryFn: getKnowledgeBaseStats,
  });
  const sessionsQuery = useQuery({
    queryKey: ["chat-sessions", 1, 20],
    queryFn: () => listChatSessions(1, 20),
  });

  const documents = useMemo(
    () => documentsQuery.data?.list ?? [],
    [documentsQuery.data?.list],
  );
  const readyDocumentIds = useMemo(
    () =>
      new Set(
        documents
          .filter((document) => document.status === "ready")
          .map((document) => document.doc_id),
      ),
    [documents],
  );
  const latestDetails = useMemo(
    () =>
      [...messages]
        .reverse()
        .find((message) => message.role === "assistant" && message.details)
        ?.details,
    [messages],
  );
  const sessionOptions = useMemo<LocalSession[]>(
    () =>
      sessionsQuery.data?.list.map((session) => ({
        id: session.session_id,
        title: session.title,
        updatedAt: session.updated_at,
      })) ?? localSessions,
    [localSessions, sessionsQuery.data?.list],
  );

  async function loadSession(id: string) {
    abortControllerRef.current?.abort();
    setHistoryLoading(true);
    setError(null);
    try {
      const history = await getChatHistory(id);
      setMessages(
        history.messages.map((message) => ({
          id: createMessageId(),
          role: message.role,
          content: message.content,
        })),
      );
      setSessionId(id);
      setActiveSessionId(id);
    } catch (reason) {
      const apiError =
        reason instanceof ApiError
          ? reason
          : new ApiError("无法加载这段会话");
      setError(apiError);
      if (apiError.status === 404) {
        setLocalSessions(removeLocalSession(id));
        setSessionId(null);
      }
    } finally {
      setHistoryLoading(false);
    }
  }

  useEffect(() => {
    // 延迟到 hydration 完成后的任务中读取浏览器状态，避免服务端首屏与本地缓存
    // 直接产生同步级联渲染。
    const timer = window.setTimeout(() => {
      setLocalSessions(readLocalSessions());
      const activeId = getActiveSessionId();
      if (activeId) void loadSession(activeId);

      try {
        const pending = JSON.parse(
          window.localStorage.getItem(PENDING_DOC_IDS_KEY) ?? "[]",
        ) as string[];
        if (Array.isArray(pending) && pending.length) {
          setSelectedDocIds(
            pending.filter((value) => typeof value === "string"),
          );
          window.localStorage.removeItem(PENDING_DOC_IDS_KEY);
        }
      } catch {
        window.localStorage.removeItem(PENDING_DOC_IDS_KEY);
      }
    }, 0);
    return () => window.clearTimeout(timer);
  }, []);

  useEffect(() => {
    if (!documentsQuery.isSuccess) return;
    const timer = window.setTimeout(() => {
      setSelectedDocIds((current) =>
        current.filter((docId) => readyDocumentIds.has(docId)),
      );
    }, 0);
    return () => window.clearTimeout(timer);
  }, [documentsQuery.isSuccess, readyDocumentIds]);

  useEffect(() => {
    // 只滚动消息容器。scrollIntoView 还可能推动页面根节点，造成工具栏和输入框
    // 看似“消失”；流式输出期间使用即时滚动，避免每个 token 叠加动画。
    const frame = window.requestAnimationFrame(() => {
      const container = messageScrollRef.current;
      if (!container) return;
      container.scrollTo({
        top: container.scrollHeight,
        behavior: streaming ? "auto" : "smooth",
      });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [messages, streaming]);

  function newConversation() {
    abortControllerRef.current?.abort();
    setMessages([]);
    setSessionId(null);
    setActiveSessionId(null);
    setError(null);
    setInput("");
    setStreaming(false);
    setStreamStatus("");
  }

  async function submitQuestion(query: string) {
    const normalized = query.trim();
    // React 状态更新不是同步锁；连续点击或 Enter+按钮可能在同一帧进入两次。
    // AbortController 引用会同步写入，因此用它阻止重复提交更可靠。
    if (!normalized || streaming || abortControllerRef.current) return;
    const assistantId = createMessageId();
    const firstQuestion =
      messages.find((message) => message.role === "user")?.content ??
      normalized;
    const payload = buildChatPayload({
      query: normalized,
      sessionId,
      selectedDocIds,
      fileTypes,
      debugRetrieval: debugEnabled,
    });
    let streamNotice: FilterNotice | undefined;
    const controller = new AbortController();
    abortControllerRef.current = controller;
    setStreaming(true);
    setStreamStatus("正在连接知识库");
    setError(null);
    setMessages((current) => [
      ...current,
      {
        id: createMessageId(),
        role: "user",
        content: normalized,
      },
      {
        id: assistantId,
        role: "assistant",
        content: "",
        streaming: true,
      },
    ]);
    setInput("");
    try {
      const response = await streamChat(
        payload,
        {
          onStatus: (status) => setStreamStatus(status.message),
          onFilterNotice: (notice) => {
            streamNotice = notice;
          },
          onDelta: ({ content }) => {
            setMessages((current) =>
              current.map((message) =>
                message.id === assistantId
                  ? { ...message, content: message.content + content }
                  : message,
              ),
            );
          },
        },
        controller.signal,
      );
      setMessages((current) =>
        current.map((message) =>
          message.id === assistantId
            ? {
                ...message,
                content: response.answer,
                streaming: false,
                details: {
                  sources: response.sources,
                  notice: response.filter_notice ?? streamNotice,
                  debug: response.retrieval_debug,
                  elapsed: response.elapsed,
                },
              }
            : message,
        ),
      );
      setSessionId(response.session_id);
      setActiveSessionId(response.session_id);
      setLocalSessions(
        upsertLocalSession({
          id: response.session_id,
          title:
            firstQuestion.length > 28
              ? `${firstQuestion.slice(0, 28)}…`
              : firstQuestion,
          updatedAt: new Date().toISOString(),
        }),
      );
      if (response.filter_notice?.ignored_doc_ids.length) {
        const ignored = new Set(response.filter_notice.ignored_doc_ids);
        setSelectedDocIds((current) =>
          current.filter((docId) => !ignored.has(docId)),
        );
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["chat-sessions"] }),
        queryClient.invalidateQueries({ queryKey: ["runtime-metrics"] }),
        queryClient.invalidateQueries({ queryKey: ["quality-stats"] }),
        queryClient.invalidateQueries({ queryKey: ["operational-stats"] }),
        queryClient.invalidateQueries({ queryKey: ["kb-stats"] }),
      ]);
    } catch (reason) {
      const aborted =
        reason instanceof DOMException && reason.name === "AbortError";
      setMessages((current) =>
        current
          .map((message) =>
            message.id === assistantId
              ? { ...message, streaming: false }
              : message,
          )
          .filter(
            (message) =>
              message.id !== assistantId || Boolean(message.content.trim()),
          ),
      );
      if (!aborted) {
        setError(
          reason instanceof ApiError
            ? reason
            : new ApiError("问答请求失败，请稍后重试"),
        );
      }
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
      }
      setStreaming(false);
      setStreamStatus("");
    }
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    void submitQuestion(input);
  }

  function handleComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void submitQuestion(input);
    }
  }

  const knowledgePanel = (
    <KnowledgePanel
      documents={documents}
      loading={documentsQuery.isLoading}
      selectedDocIds={selectedDocIds}
      fileTypes={fileTypes}
      onSelectedDocIdsChange={setSelectedDocIds}
      onFileTypesChange={setFileTypes}
    />
  );
  const detailsPanel = (
    <RetrievalDetails
      details={latestDetails}
      debugEnabled={debugEnabled}
      onDebugEnabledChange={setDebugEnabled}
    />
  );

  return (
    <main className="workspace-page">
      <AppHeader
        active="chat"
        stats={statsQuery.data}
        onNewChat={newConversation}
        onOpenLibrary={() => setLibraryOpen(true)}
        onOpenDetails={() => setDetailsOpen(true)}
      />

      <div className="workspace-grid">
        <aside className="workspace-aside aside-left">{knowledgePanel}</aside>

        <section className="conversation-column">
          <div className="conversation-toolbar">
            <div>
              <p className="eyebrow">AI 问答</p>
              <h1>{sessionId ? "继续这段对话" : "从资料中找到答案"}</h1>
            </div>
            <div className="session-picker">
              <History size={15} />
              <select
                value={sessionId ?? ""}
                onChange={(event) => {
                  if (event.target.value) void loadSession(event.target.value);
                }}
                aria-label="切换最近会话"
              >
                <option value="">最近会话</option>
                {sessionOptions.map((session) => (
                  <option value={session.id} key={session.id}>
                    {session.title}
                  </option>
                ))}
              </select>
              <ChevronDown size={14} aria-hidden="true" />
            </div>
          </div>

          {error ? <ErrorBanner error={error} onDismiss={() => setError(null)} /> : null}

          <div className="message-scroll" ref={messageScrollRef}>
            {historyLoading ? (
              <div className="center-status">
                <LoaderCircle className="spin" size={22} />
                正在恢复会话…
              </div>
            ) : messages.length ? (
              <div className="message-list">
                {messages.map((message) => (
                  <article
                    className={`message message-${message.role}`}
                    key={message.id}
                  >
                    <div className="message-avatar">
                      {message.role === "assistant" ? (
                        <Bot size={17} />
                      ) : (
                        <UserRound size={17} />
                      )}
                    </div>
                    <div className="message-body">
                      <div className="message-meta">
                        {message.role === "assistant" ? "知问助手" : "你"}
                        {message.details?.elapsed != null ? (
                          <span>{message.details.elapsed.toFixed(1)} 秒</span>
                        ) : null}
                      </div>
                      {message.role === "assistant" ? (
                        message.content ? (
                          <AnswerText
                            content={message.content}
                            streaming={message.streaming}
                            citationCount={
                              message.details?.sources.length ?? 0
                            }
                          />
                        ) : (
                          <div className="thinking-row">
                            <span />
                            <span />
                            <span />
                            {streamStatus || "正在准备回答"}
                          </div>
                        )
                      ) : (
                        <p className="message-text">{message.content}</p>
                      )}
                      {message.details?.notice ? (
                        <button
                          className="inline-notice"
                          onClick={() => setDetailsOpen(true)}
                        >
                          <AlertCircle size={14} />
                          检索范围已调整，查看说明
                        </button>
                      ) : null}
                      {message.details?.sources.length ? (
                        <div className="inline-sources">
                          {message.details.sources
                            .slice(0, 3)
                            .map((source: SourceInfo, index: number) => (
                              <button
                                onClick={() => setDetailsOpen(true)}
                                key={`${source.filename}-${index}`}
                              >
                                [{index + 1}] {source.filename}
                              </button>
                            ))}
                        </div>
                      ) : null}
                    </div>
                  </article>
                ))}
              </div>
            ) : (
              <div className="conversation-empty">
                <div className="empty-orbit">
                  <MessageSquareText size={27} />
                </div>
                <h2>把问题交给你的资料</h2>
                <p>
                  选择全部资料，或在左侧精确指定文件和类型。回答会附带来源，
                  也可以展开查看每一步检索结果。
                </p>
                {documents.length ? (
                  <div className="suggestion-grid">
                    {SUGGESTED_QUESTIONS.map((question) => (
                      <button
                        key={question}
                        onClick={() => void submitQuestion(question)}
                      >
                        <Lightbulb size={15} />
                        {question}
                      </button>
                    ))}
                  </div>
                ) : (
                  <Link className="button button-primary" href="/documents">
                    <FilePlus2 size={16} />
                    先添加文档
                  </Link>
                )}
              </div>
            )}
          </div>

          <div className="composer-wrap">
            <form className="composer" onSubmit={handleSubmit}>
              <textarea
                value={input}
                onChange={(event) => setInput(event.target.value)}
                onKeyDown={handleComposerKeyDown}
                placeholder="询问这批资料中的任何内容…"
                rows={1}
                maxLength={2000}
                aria-label="输入问题"
              />
              <button
                className={streaming ? "send-button is-stop" : "send-button"}
                type={streaming ? "button" : "submit"}
                disabled={!streaming && !input.trim()}
                onClick={
                  streaming
                    ? () => {
                        setStreamStatus("正在停止生成");
                        abortControllerRef.current?.abort();
                      }
                    : undefined
                }
                aria-label={streaming ? "停止生成" : "发送问题"}
              >
                {streaming ? (
                  <Square size={15} fill="currentColor" />
                ) : (
                  <ArrowUp size={18} />
                )}
              </button>
            </form>
            <div className="composer-footer">
              <span>
                {selectedDocIds.length || fileTypes.length
                  ? `限定范围：${selectedDocIds.length} 份指定文档${
                      fileTypes.length
                        ? ` · ${fileTypes.map((type) => type.toUpperCase()).join(" / ")}`
                        : ""
                    }`
                  : "范围：全部可检索资料"}
              </span>
              <span>
                {streaming
                  ? streamStatus || "正在生成，可随时停止"
                  : "Enter 发送 · Shift + Enter 换行"}
              </span>
            </div>
          </div>
        </section>

        <aside className="workspace-aside aside-right">{detailsPanel}</aside>
      </div>

      <MobilePanel
        open={libraryOpen}
        onOpenChange={setLibraryOpen}
        title="选择知识来源"
      >
        {knowledgePanel}
      </MobilePanel>
      <MobilePanel
        open={detailsOpen}
        onOpenChange={setDetailsOpen}
        title="来源与检索"
      >
        {detailsPanel}
      </MobilePanel>
    </main>
  );
}
