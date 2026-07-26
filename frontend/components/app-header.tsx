"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  BookOpenText,
  Clock3,
  Database,
  FileStack,
  Gauge,
  Menu,
  MessageSquareText,
  PanelRight,
  Plus,
  ShieldCheck,
  X,
} from "lucide-react";
import Link from "next/link";
import {
  getRuntimeMetrics,
  getQualityStats,
  getOperationalStats,
  getKnowledgeBaseIntegrity,
  getInfrastructureStats,
  type KnowledgeBaseStats,
} from "@/lib/api";

interface AppHeaderProps {
  active: "chat" | "documents";
  stats?: KnowledgeBaseStats;
  onNewChat?: () => void;
  onOpenLibrary?: () => void;
  onOpenDetails?: () => void;
}

export function AppHeader({
  active,
  stats,
  onNewChat,
  onOpenLibrary,
  onOpenDetails,
}: AppHeaderProps) {
  const metricsQuery = useQuery({
    queryKey: ["runtime-metrics"],
    queryFn: getRuntimeMetrics,
    refetchInterval: 10_000,
  });
  const qualityQuery = useQuery({
    queryKey: ["quality-stats"],
    queryFn: getQualityStats,
    refetchInterval: 30_000,
  });
  const integrityQuery = useQuery({
    queryKey: ["kb-integrity"],
    queryFn: getKnowledgeBaseIntegrity,
    refetchInterval: 30_000,
  });
  const operationalQuery = useQuery({
    queryKey: ["operational-stats"],
    queryFn: getOperationalStats,
    refetchInterval: 30_000,
  });
  const infrastructureQuery = useQuery({
    queryKey: ["infrastructure-stats"],
    queryFn: getInfrastructureStats,
    refetchInterval: 10_000,
  });
  const metrics = metricsQuery.data;
  const quality = qualityQuery.data;
  const integrity = integrityQuery.data;
  const operational = operationalQuery.data;
  const infrastructure = infrastructureQuery.data;

  function formatDuration(seconds: number) {
    if (seconds < 60) return `${Math.round(seconds)} 秒`;
    if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟`;
    return `${Math.floor(seconds / 3600)} 小时 ${Math.floor(
      (seconds % 3600) / 60,
    )} 分`;
  }

  return (
    <header className="app-header">
      <div className="brand-block">
        <div className="brand-mark" aria-hidden="true">
          <BookOpenText size={20} strokeWidth={2.1} />
        </div>
        <div>
          <div className="brand-name">知问</div>
          <div className="brand-caption">个人知识库工作台</div>
        </div>
      </div>

      <nav className="main-nav" aria-label="主导航">
        <Link
          href="/"
          className={active === "chat" ? "nav-link is-active" : "nav-link"}
        >
          <MessageSquareText size={16} />
          对话
        </Link>
        <Link
          href="/documents"
          className={
            active === "documents" ? "nav-link is-active" : "nav-link"
          }
        >
          <FileStack size={16} />
          文档
        </Link>
      </nav>

      <div className="header-actions">
        <Dialog.Root>
          <Dialog.Trigger asChild>
            <button className="runtime-trigger">
              <span
                className={
                  metricsQuery.isError
                    ? "health-dot is-error"
                    : "health-dot"
                }
              />
              <Activity size={15} />
              运行状态
              {metrics?.streams_active ? (
                <span className="runtime-live">
                  {metrics.streams_active} 个生成中
                </span>
              ) : null}
            </button>
          </Dialog.Trigger>
          <Dialog.Portal>
            <Dialog.Overlay className="dialog-overlay metrics-overlay" />
            <Dialog.Content className="dialog-content metrics-dialog">
              <div className="dialog-head">
                <div>
                  <p className="eyebrow">运行指标</p>
                  <Dialog.Title>本机运行状态</Dialog.Title>
                </div>
                <Dialog.Close className="icon-button" aria-label="关闭运行状态">
                  <X size={18} />
                </Dialog.Close>
              </div>
              {metrics ? (
                <>
                  <div className="metrics-summary">
                    <div>
                      <Activity size={17} />
                      <small>运行时长</small>
                      <strong>{formatDuration(metrics.uptime_seconds)}</strong>
                    </div>
                    <div>
                      <Gauge size={17} />
                      <small>缓存命中率</small>
                      <strong>
                        {(metrics.cache_hit_rate * 100).toFixed(1)}%
                      </strong>
                    </div>
                    <div>
                      <Clock3 size={17} />
                      <small>问答 P95</small>
                      <strong>
                        {(metrics.chat_latency.p95_ms / 1000).toFixed(1)} 秒
                      </strong>
                    </div>
                    <div>
                      <ShieldCheck size={17} />
                      <small>引用有效率</small>
                      <strong>
                        {(
                          (metrics.citation_validity_rate ?? 1) * 100
                        ).toFixed(1)}
                        %
                      </strong>
                    </div>
                  </div>
                  <div className="metrics-table">
                    <div>
                      <span>请求</span>
                      <strong>{metrics.requests_total}</strong>
                      <small>{metrics.requests_failed} 个失败</small>
                    </div>
                    <div>
                      <span>问答</span>
                      <strong>{metrics.chats_total}</strong>
                      <small>{metrics.chats_failed} 个失败</small>
                    </div>
                    <div>
                      <span>检索平均</span>
                      <strong>
                        {metrics.retrieval_latency.average_ms.toFixed(0)} ms
                      </strong>
                      <small>
                        P95 {metrics.retrieval_latency.p95_ms.toFixed(0)} ms
                      </small>
                    </div>
                    <div>
                      <span>缓存</span>
                      <strong>{metrics.cache_hits} 次命中</strong>
                      <small>{metrics.cache_misses} 次未命中</small>
                    </div>
                    <div>
                      <span>引用校验</span>
                      <strong>
                        {(metrics.citations_total ?? 0) -
                          (metrics.invalid_citations_removed ?? 0)}{" "}
                        个有效
                      </strong>
                      <small>
                        已拦截 {metrics.invalid_citations_removed ?? 0} 个越界编号
                      </small>
                    </div>
                    <div>
                      <span>上下文压缩</span>
                      <strong>
                        {(
                          (metrics.context_compression_rate ?? 0) * 100
                        ).toFixed(1)}
                        %
                      </strong>
                      <small>
                        {metrics.context_candidates_total ?? 0} →{" "}
                        {metrics.context_selected_total ?? 0} 个分块
                      </small>
                    </div>
                    <div>
                      <span>流式任务</span>
                      <strong>{metrics.streams_active} 个活跃</strong>
                      <small>{metrics.streams_cancelled} 次取消</small>
                    </div>
                    <div>
                      <span>精排保护</span>
                      <strong>{metrics.rerank_fallbacks} 次降级</strong>
                      <small>
                        {metrics.rerank_timeouts} 次超时 /{" "}
                        {metrics.rerank_attempts} 次尝试
                      </small>
                    </div>
                    <div>
                      <span>Subagent 任务</span>
                      <strong>{metrics.agent_tasks_active} 个活跃</strong>
                      <small>
                        {metrics.agent_tasks_total} 次执行 /{" "}
                        {metrics.agent_idempotent_hits} 次幂等复用
                      </small>
                    </div>
                    <div>
                      <span>文档变更</span>
                      <strong>{metrics.documents_uploaded} 次上传</strong>
                      <small>{metrics.documents_deleted} 次删除</small>
                    </div>
                  </div>
                  <div className="metrics-subheading">
                    <span>
                      跨重启累计
                      {operational
                        ? `（最近 ${operational.retention_days} 天）`
                        : ""}
                    </span>
                    <small>SQLite 多进程聚合</small>
                  </div>
                  <div className="quality-grid">
                    <div>
                      <small>累计请求</small>
                      <strong>{operational?.requests_total ?? "—"}</strong>
                    </div>
                    <div>
                      <small>请求失败率</small>
                      <strong>
                        {operational
                          ? `${(
                              operational.request_failure_rate * 100
                            ).toFixed(1)}%`
                          : "—"}
                      </strong>
                    </div>
                    <div>
                      <small>
                        累计 Token
                        {quality?.estimated_token_audits ? "（含估算）" : ""}
                      </small>
                      <strong>
                        {operational?.total_tokens.toLocaleString() ?? "—"}
                      </strong>
                    </div>
                    <div>
                      <small>估算成本</small>
                      <strong>
                        {operational
                          ? `$${operational.estimated_cost_usd.toFixed(4)}`
                          : "—"}
                      </strong>
                    </div>
                  </div>
                  <div className="metrics-subheading">
                    <span>持久化质量审计</span>
                    <small>
                      {quality?.answers_total ?? 0} 次已完成问答
                    </small>
                  </div>
                  <div className="quality-grid">
                    <div>
                      <small>引用覆盖率</small>
                      <strong>
                        {quality
                          ? `${(quality.citation_coverage_rate * 100).toFixed(1)}%`
                          : "—"}
                      </strong>
                    </div>
                    <div>
                      <small>历史引用有效率</small>
                      <strong>
                        {quality
                          ? `${(quality.citation_validity_rate * 100).toFixed(1)}%`
                          : "—"}
                      </strong>
                    </div>
                    <div>
                      <small>平均来源数</small>
                      <strong>
                        {quality?.average_source_count.toFixed(1) ?? "—"}
                      </strong>
                    </div>
                    <div>
                      <small>
                        平均 Token
                        {quality?.estimated_token_audits ? "（含估算）" : ""}
                      </small>
                      <strong>
                        {quality?.average_total_tokens.toFixed(0) ?? "—"}
                      </strong>
                    </div>
                  </div>
                  {quality?.estimated_token_audits ? (
                    <p className="token-estimate-note">
                      其中 {quality.estimated_token_audits} 次问答由本地分词器估算
                      Token；新请求会优先采用模型网关返回的精确用量。
                    </p>
                  ) : null}
                  <div className="metrics-subheading">
                    <span>高性能 / 高并发 / 高可用</span>
                    <small>Redis 协调与 Worker 保护</small>
                  </div>
                  <div
                    className={
                      infrastructure?.redis.available
                        ? "integrity-card is-healthy"
                        : "integrity-card is-warning"
                    }
                  >
                    <span className="health-dot" />
                    <div>
                      <strong>
                        {infrastructure
                          ? infrastructure.redis.available
                            ? `Redis ${infrastructure.redis.mode} 已连接`
                            : infrastructure.redis.enabled
                              ? "Redis 不可用，服务已安全降级"
                              : "Redis 未启用"
                          : "正在检查 Redis 与 Worker"}
                      </strong>
                      <small>
                        {infrastructure
                          ? `${infrastructure.worker_id} · ${infrastructure.configured_workers} Worker · 问答并发 ${infrastructure.local_chat_limit}/进程、${infrastructure.global_chat_limit}/全局 · 缓存命中 ${infrastructure.redis_operations.cache_hits ?? 0} 次`
                          : "读取基础设施状态"}
                      </small>
                    </div>
                  </div>
                  <div
                    className={
                      integrity?.consistent
                        ? "integrity-card is-healthy"
                        : "integrity-card is-warning"
                    }
                  >
                    <span className="health-dot" />
                    <div>
                      <strong>
                        {integrity
                          ? integrity.consistent
                            ? "知识库数据一致"
                            : "知识库需要检查"
                          : "正在检查知识库一致性"}
                      </strong>
                      <small>
                        {integrity
                          ? integrity.consistent
                            ? `SQLite ${integrity.sqlite_chunks} 个分块 · Chroma ${integrity.vector_count} 个向量`
                            : integrity.issues.join("；")
                          : "比较原始文件、SQLite 与 Chroma"}
                      </small>
                    </div>
                  </div>
                  <p className="metrics-note">
                    当前进程指标用于实时排障；累计指标与质量审计仅保存数值特征，
                    不包含问题、文档内容或会话标识。Redis 故障默认降级为进程内
                    能力；成本需要在后端配置模型单价，未配置时显示为 $0。
                  </p>
                </>
              ) : (
                <div className="center-status">
                  {metricsQuery.isError
                    ? "暂时无法读取运行指标"
                    : "正在读取运行指标…"}
                </div>
              )}
            </Dialog.Content>
          </Dialog.Portal>
        </Dialog.Root>
        {stats ? (
          <div className="kb-health" title="知识库状态">
            <span className="health-dot" />
            <Database size={15} />
            <span>{stats.document_count} 份资料</span>
            <span className="health-divider" />
            <span>{stats.chunk_count} 个分块</span>
          </div>
        ) : (
          <div className="kb-health is-loading">正在连接知识库…</div>
        )}
        {active === "chat" && onNewChat ? (
          <button className="button button-primary header-new" onClick={onNewChat}>
            <Plus size={16} />
            新对话
          </button>
        ) : null}
        {onOpenLibrary ? (
          <button
            className="icon-button mobile-only"
            onClick={onOpenLibrary}
            aria-label="打开资料选择"
          >
            <Menu size={19} />
          </button>
        ) : null}
        {onOpenDetails ? (
          <button
            className="icon-button mobile-only"
            onClick={onOpenDetails}
            aria-label="打开来源详情"
          >
            <PanelRight size={19} />
          </button>
        ) : null}
      </div>
    </header>
  );
}
