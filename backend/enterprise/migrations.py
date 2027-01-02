"""v0.7 版本化数据库迁移引擎（schema_migrations，含校验和与幂等升级验证）。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from backend.storage.db import Database, utc_now_iso


@dataclass(frozen=True)
class MigrationSpec:
    version: str
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.strip().encode("utf-8")).hexdigest()[:16]


ENTERPRISE_MIGRATIONS: tuple[MigrationSpec, ...] = (
    MigrationSpec(
        version="0001",
        name="enterprise_sso_and_department_rbac",
        sql="""
        CREATE TABLE IF NOT EXISTS sso_providers (
            provider_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            protocol TEXT NOT NULL DEFAULT 'oidc'
                CHECK(protocol IN ('oidc', 'oauth2')),
            issuer_url TEXT NOT NULL DEFAULT '',
            authorization_endpoint TEXT NOT NULL,
            token_endpoint TEXT NOT NULL,
            userinfo_endpoint TEXT NOT NULL,
            client_id TEXT NOT NULL,
            client_secret_alias TEXT NOT NULL DEFAULT '',
            scopes TEXT NOT NULL DEFAULT 'openid profile email',
            default_department TEXT NOT NULL DEFAULT '企业成员',
            auto_provision INTEGER NOT NULL DEFAULT 1,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sso_states (
            state TEXT PRIMARY KEY,
            provider_id TEXT NOT NULL,
            nonce TEXT NOT NULL,
            code_verifier TEXT NOT NULL,
            redirect_uri TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            consumed INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY(provider_id) REFERENCES sso_providers(provider_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_sso_states_exp ON sso_states(expires_at);

        CREATE TABLE IF NOT EXISTS department_kb_bindings (
            binding_id TEXT PRIMARY KEY,
            department TEXT NOT NULL,
            kb_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('reader', 'manager')),
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(department, kb_id),
            FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_dept_kb_dept ON department_kb_bindings(department);
        """,
    ),
    MigrationSpec(
        version="0002",
        name="persistent_rate_limit_and_audit_chain",
        sql="""
        CREATE TABLE IF NOT EXISTS rate_limit_buckets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bucket_key TEXT NOT NULL,
            hit_ts REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_ratelimit_bucket_ts
            ON rate_limit_buckets(bucket_key, hit_ts);

        CREATE TABLE IF NOT EXISTS enterprise_audit_chain (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_user_id TEXT,
            action TEXT NOT NULL,
            resource_type TEXT NOT NULL,
            resource_id TEXT NOT NULL,
            kb_id TEXT,
            outcome TEXT NOT NULL,
            detail_json TEXT NOT NULL DEFAULT '{}',
            prev_hash TEXT NOT NULL,
            entry_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_audit_chain_action
            ON enterprise_audit_chain(action, created_at DESC);
        """,
    ),
    MigrationSpec(
        version="0003",
        name="async_ingestion_batches",
        sql="""
        CREATE TABLE IF NOT EXISTS ingestion_batches (
            batch_id TEXT PRIMARY KEY,
            kb_id TEXT NOT NULL,
            actor_user_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK(status IN ('queued', 'running', 'completed', 'partial_failed', 'failed')),
            total_files INTEGER NOT NULL DEFAULT 0,
            succeeded_files INTEGER NOT NULL DEFAULT 0,
            failed_files INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_ingest_batches_kb
            ON ingestion_batches(kb_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS ingestion_batch_items (
            item_id TEXT PRIMARY KEY,
            batch_id TEXT NOT NULL,
            filename TEXT NOT NULL,
            file_format TEXT NOT NULL,
            file_size INTEGER NOT NULL DEFAULT 0,
            staged_path TEXT NOT NULL,
            title_override TEXT,
            tags_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK(status IN ('queued', 'running', 'ready', 'failed')),
            doc_id TEXT,
            version_id TEXT,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            error_message TEXT,
            elapsed_ms REAL NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(batch_id) REFERENCES ingestion_batches(batch_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_ingest_items_batch
            ON ingestion_batch_items(batch_id);
        """,
    ),
    MigrationSpec(
        version="0004",
        name="v08_faq_rerank_and_active_deliveries",
        sql="""
        CREATE TABLE IF NOT EXISTS faq_entries (
            faq_id TEXT PRIMARY KEY,
            kb_id TEXT NOT NULL,
            standard_question TEXT NOT NULL,
            normalized_question TEXT NOT NULL,
            similar_questions_json TEXT NOT NULL DEFAULT '[]',
            negative_examples_json TEXT NOT NULL DEFAULT '[]',
            answer TEXT NOT NULL,
            source_doc_id TEXT,
            source_note TEXT NOT NULL DEFAULT '',
            tags_json TEXT NOT NULL DEFAULT '[]',
            review_status TEXT NOT NULL DEFAULT 'draft'
                CHECK(review_status IN ('draft', 'approved', 'rejected')),
            enabled INTEGER NOT NULL DEFAULT 1,
            revision INTEGER NOT NULL DEFAULT 1,
            vector_blob BLOB NOT NULL DEFAULT x'',
            embedding_backend TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_faq_kb_status
            ON faq_entries(kb_id, review_status, enabled);
        CREATE INDEX IF NOT EXISTS idx_faq_norm_q
            ON faq_entries(normalized_question);

        CREATE TABLE IF NOT EXISTS faq_revisions (
            rev_id TEXT PRIMARY KEY,
            faq_id TEXT NOT NULL,
            revision INTEGER NOT NULL,
            snapshot_json TEXT NOT NULL,
            actor_user_id TEXT NOT NULL,
            change_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY(faq_id) REFERENCES faq_entries(faq_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_faq_revisions_faq
            ON faq_revisions(faq_id, revision DESC);

        CREATE TABLE IF NOT EXISTS rerank_settings (
            id INTEGER PRIMARY KEY CHECK(id = 1),
            revision INTEGER NOT NULL DEFAULT 0,
            enabled INTEGER NOT NULL DEFAULT 0,
            provider TEXT NOT NULL DEFAULT 'openai_compatible',
            base_url TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            top_n INTEGER NOT NULL DEFAULT 12,
            enable_query_rewrite INTEGER NOT NULL DEFAULT 0,
            updated_by TEXT,
            updated_at TEXT
        );
        INSERT OR IGNORE INTO rerank_settings (id, revision, enabled) VALUES (1, 0, 0);

        CREATE TABLE IF NOT EXISTS channel_active_deliveries (
            delivery_id TEXT PRIMARY KEY,
            channel_id TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            target_id TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('dry_run', 'sent', 'blocked', 'failed')),
            http_status INTEGER,
            receipt_json TEXT NOT NULL DEFAULT '{}',
            error_message TEXT,
            created_at TEXT NOT NULL,
            UNIQUE(channel_id, idempotency_key)
        );
        CREATE INDEX IF NOT EXISTS idx_channel_deliveries_chn
            ON channel_active_deliveries(channel_id, created_at DESC);
        """,
    ),
    MigrationSpec(
        version="0005",
        name="v09_folders_chunk_edits_patrol_and_knowledge_graph",
        sql="""
        CREATE TABLE IF NOT EXISTS kb_folders (
            folder_id TEXT PRIMARY KEY,
            kb_id TEXT NOT NULL,
            parent_id TEXT,
            name TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                ON DELETE CASCADE,
            FOREIGN KEY(parent_id) REFERENCES kb_folders(folder_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_kb_folders_kb_parent
            ON kb_folders(kb_id, parent_id);

        CREATE TABLE IF NOT EXISTS document_folder_links (
            doc_id TEXT PRIMARY KEY,
            kb_id TEXT NOT NULL,
            folder_id TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(doc_id) REFERENCES documents(doc_id)
                ON DELETE CASCADE,
            FOREIGN KEY(folder_id) REFERENCES kb_folders(folder_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_doc_folder_kb
            ON document_folder_links(kb_id, folder_id);

        CREATE TABLE IF NOT EXISTS chunk_revisions (
            rev_id TEXT PRIMARY KEY,
            chunk_id TEXT NOT NULL,
            version_id TEXT NOT NULL,
            doc_id TEXT NOT NULL,
            kb_id TEXT NOT NULL,
            revision INTEGER NOT NULL,
            content TEXT NOT NULL,
            original_content TEXT NOT NULL,
            editor_user_id TEXT NOT NULL,
            change_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY(chunk_id) REFERENCES chunks(chunk_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_chunk_rev_chunk
            ON chunk_revisions(chunk_id, revision DESC);

        CREATE TABLE IF NOT EXISTS wiki_patrol_resolutions (
            issue_id TEXT PRIMARY KEY,
            kb_id TEXT NOT NULL,
            issue_type TEXT NOT NULL,
            target_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'resolved',
            resolution_note TEXT NOT NULL DEFAULT '',
            actor_user_id TEXT NOT NULL,
            resolved_at TEXT NOT NULL,
            FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_wiki_patrol_kb
            ON wiki_patrol_resolutions(kb_id, resolved_at DESC);

        CREATE TABLE IF NOT EXISTS kg_entities (
            entity_id TEXT PRIMARY KEY,
            kb_id TEXT NOT NULL,
            canonical_name TEXT NOT NULL,
            entity_type TEXT NOT NULL DEFAULT 'concept',
            disambiguator TEXT NOT NULL DEFAULT '',
            aliases_json TEXT NOT NULL DEFAULT '[]',
            description TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(kb_id, canonical_name, entity_type, disambiguator),
            FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_kg_entities_kb_name
            ON kg_entities(kb_id, canonical_name);

        CREATE TABLE IF NOT EXISTS kg_relations (
            relation_id TEXT PRIMARY KEY,
            kb_id TEXT NOT NULL,
            source_entity_id TEXT NOT NULL,
            target_entity_id TEXT NOT NULL,
            relation_type TEXT NOT NULL,
            source_doc_id TEXT NOT NULL,
            source_version_id TEXT NOT NULL,
            source_chunk_id TEXT NOT NULL,
            evidence_excerpt TEXT NOT NULL DEFAULT '',
            confidence REAL NOT NULL DEFAULT 0.8,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK(status IN ('active', 'revoked')),
            created_by TEXT NOT NULL DEFAULT 'system',
            created_at TEXT NOT NULL,
            FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id)
                ON DELETE CASCADE,
            FOREIGN KEY(source_entity_id) REFERENCES kg_entities(entity_id)
                ON DELETE CASCADE,
            FOREIGN KEY(target_entity_id) REFERENCES kg_entities(entity_id)
                ON DELETE CASCADE,
            FOREIGN KEY(source_version_id) REFERENCES document_versions(version_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_kg_rel_kb_src
            ON kg_relations(kb_id, source_entity_id, status);
        CREATE INDEX IF NOT EXISTS idx_kg_rel_kb_tgt
            ON kg_relations(kb_id, target_entity_id, status);
        CREATE INDEX IF NOT EXISTS idx_kg_rel_ver
            ON kg_relations(source_version_id);
        """,
    ),
    MigrationSpec(
        version="0006",
        name="v010_agent_memories_approvals_and_mcp_server_tokens",
        sql="""
        CREATE TABLE IF NOT EXISTS agent_memories (
            memory_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            kb_id TEXT,
            memory_type TEXT NOT NULL DEFAULT 'preference'
                CHECK(memory_type IN ('preference', 'fact')),
            content TEXT NOT NULL,
            source_session_id TEXT,
            source_doc_id TEXT,
            source_chunk_id TEXT,
            source_note TEXT NOT NULL DEFAULT '',
            confirmed INTEGER NOT NULL DEFAULT 1,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(user_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_agent_mem_user_kb
            ON agent_memories(user_id, kb_id, enabled);

        CREATE TABLE IF NOT EXISTS agent_approval_guards (
            approval_id TEXT PRIMARY KEY,
            fingerprint TEXT NOT NULL,
            impact_summary TEXT NOT NULL DEFAULT '',
            target_version_snapshot_json TEXT NOT NULL DEFAULT '{}',
            receipt_key TEXT NOT NULL UNIQUE,
            receipt_status TEXT NOT NULL DEFAULT 'pending'
                CHECK(receipt_status IN ('pending', 'committed', 'rejected', 'expired')),
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS mcp_server_tokens (
            token_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            token_prefix TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            owner_user_id TEXT NOT NULL,
            scopes_json TEXT NOT NULL DEFAULT '["mcp:read"]',
            kb_ids_json TEXT NOT NULL DEFAULT '[]',
            allowed_tools_json TEXT NOT NULL DEFAULT '["search_knowledge","read_source","query_wiki","ask_faq"]',
            expires_at TEXT,
            revoked_at TEXT,
            last_used_at TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(owner_user_id) REFERENCES users(user_id)
                ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_mcp_srv_tokens_owner
            ON mcp_server_tokens(owner_user_id);
        """,
    ),
    MigrationSpec(
        version="0007",
        name="v10_research_assistant_and_dual_index",
        sql="""
        CREATE TABLE IF NOT EXISTS document_research_meta (
            doc_id TEXT PRIMARY KEY,
            version_id TEXT NOT NULL,
            kb_id TEXT NOT NULL,
            doc_type TEXT NOT NULL DEFAULT 'general'
                CHECK(doc_type IN ('financial_report','research_commentary','roadshow_brief','client_reply','policy','general')),
            company TEXT NOT NULL DEFAULT '',
            research_team TEXT NOT NULL DEFAULT '',
            reporting_period TEXT NOT NULL DEFAULT '',
            published_at TEXT NOT NULL,
            correction_status TEXT NOT NULL DEFAULT 'normal'
                CHECK(correction_status IN ('normal','correcting','corrected','retracted')),
            correction_priority INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_doc_research_comp_pub
            ON document_research_meta(company, doc_type, published_at DESC);
        CREATE INDEX IF NOT EXISTS idx_doc_research_kb
            ON document_research_meta(kb_id, published_at DESC);

        CREATE TABLE IF NOT EXISTS research_claims (
            claim_id TEXT PRIMARY KEY,
            doc_id TEXT NOT NULL,
            version_id TEXT NOT NULL,
            kb_id TEXT NOT NULL,
            chunk_id TEXT NOT NULL,
            company TEXT NOT NULL,
            research_team TEXT NOT NULL DEFAULT '',
            forecast_period TEXT NOT NULL DEFAULT '',
            claim_kind TEXT NOT NULL CHECK(claim_kind IN ('forecast','rating','historical_data')),
            metric_name TEXT NOT NULL DEFAULT '',
            metric_value REAL,
            unit TEXT NOT NULL DEFAULT '',
            rating_value TEXT NOT NULL DEFAULT '',
            quote_span TEXT NOT NULL,
            as_of_date TEXT NOT NULL DEFAULT '',
            extracted_by TEXT NOT NULL DEFAULT 'rule',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_research_claims_key
            ON research_claims(company, research_team, forecast_period, claim_kind);
        CREATE INDEX IF NOT EXISTS idx_research_claims_doc
            ON research_claims(doc_id, version_id);

        CREATE TABLE IF NOT EXISTS citation_lineage (
            lineage_id TEXT PRIMARY KEY,
            kb_id TEXT NOT NULL,
            target_type TEXT NOT NULL CHECK(target_type IN ('roadshow_brief','wiki_page','faq','client_reply')),
            target_id TEXT NOT NULL,
            target_title TEXT NOT NULL DEFAULT '',
            target_section_id TEXT NOT NULL DEFAULT '',
            source_doc_id TEXT NOT NULL,
            source_version_id TEXT NOT NULL,
            source_chunk_id TEXT NOT NULL,
            cited_claim_kind TEXT NOT NULL CHECK(cited_claim_kind IN ('forecast','rating','historical_data')),
            cited_metric TEXT NOT NULL DEFAULT '',
            cited_excerpt TEXT NOT NULL DEFAULT '',
            is_archived INTEGER NOT NULL DEFAULT 0,
            owner_user_id TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_lineage_source
            ON citation_lineage(source_doc_id, source_chunk_id, cited_claim_kind);
        CREATE INDEX IF NOT EXISTS idx_lineage_target
            ON citation_lineage(target_type, target_id);

        CREATE TABLE IF NOT EXISTS revision_review_tasks (
            task_id TEXT PRIMARY KEY,
            change_event_id TEXT NOT NULL,
            kb_id TEXT NOT NULL,
            company TEXT NOT NULL,
            research_team TEXT NOT NULL DEFAULT '',
            forecast_period TEXT NOT NULL DEFAULT '',
            target_type TEXT NOT NULL,
            target_id TEXT NOT NULL,
            target_title TEXT NOT NULL DEFAULT '',
            target_section_id TEXT NOT NULL DEFAULT '',
            reason_code TEXT NOT NULL,
            changed_fields_json TEXT NOT NULL DEFAULT '{}',
            skipped_reason TEXT NOT NULL DEFAULT '',
            confidence TEXT NOT NULL DEFAULT 'exact_lineage'
                CHECK(confidence IN ('exact_lineage','semantic_candidate')),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','reviewed','updated','dismissed')),
            is_archived_target INTEGER NOT NULL DEFAULT 0,
            owner_user_id TEXT,
            resolution_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_review_tasks_kb_status
            ON revision_review_tasks(kb_id, status, created_at DESC);

        CREATE TABLE IF NOT EXISTS roadshow_briefs (
            brief_id TEXT PRIMARY KEY,
            kb_id TEXT NOT NULL,
            title TEXT NOT NULL,
            company TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','published')),
            revision INTEGER NOT NULL DEFAULT 1,
            created_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(kb_id) REFERENCES knowledge_bases(kb_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS roadshow_brief_sections (
            section_id TEXT PRIMARY KEY,
            brief_id TEXT NOT NULL,
            section_order INTEGER NOT NULL DEFAULT 1,
            heading TEXT NOT NULL,
            body TEXT NOT NULL,
            researcher_notes TEXT NOT NULL DEFAULT '',
            source_doc_id TEXT,
            source_version_id TEXT,
            source_chunk_id TEXT,
            cited_claim_kind TEXT NOT NULL DEFAULT 'forecast'
                CHECK(cited_claim_kind IN ('forecast','rating','historical_data')),
            has_conflict INTEGER NOT NULL DEFAULT 0,
            conflict_suggestion TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            FOREIGN KEY(brief_id) REFERENCES roadshow_briefs(brief_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_brief_sections_brief
            ON roadshow_brief_sections(brief_id, section_order);

        CREATE TABLE IF NOT EXISTS faq_correction_pauses (
            faq_id TEXT PRIMARY KEY,
            source_doc_id TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            paused_at TEXT NOT NULL,
            resumed_at TEXT
        );

        CREATE TABLE IF NOT EXISTS dual_index_snapshots (
            snapshot_id TEXT PRIMARY KEY,
            doc_id TEXT NOT NULL,
            kb_id TEXT NOT NULL,
            active_version_id TEXT NOT NULL,
            fts_version_id TEXT NOT NULL,
            vector_version_id TEXT NOT NULL,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            chunk_fingerprint TEXT NOT NULL,
            diff_stats_json TEXT NOT NULL DEFAULT '{}',
            switched_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_dual_idx_doc
            ON dual_index_snapshots(doc_id, switched_at DESC);

        CREATE TABLE IF NOT EXISTS archived_client_replies (
            reply_id TEXT PRIMARY KEY,
            kb_id TEXT NOT NULL,
            company TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL,
            query_text TEXT NOT NULL,
            answer_text TEXT NOT NULL,
            recipient_user_id TEXT,
            recipient_scope TEXT NOT NULL DEFAULT '',
            source_citations_json TEXT NOT NULL DEFAULT '[]',
            claim_verifications_json TEXT NOT NULL DEFAULT '[]',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_archived_replies_kb
            ON archived_client_replies(kb_id, created_at DESC);
        """,
    ),
)


def apply_enterprise_migrations(db: Database) -> list[str]:
    """按版本号顺序幂等执行企业级迁移，并记录校验和。"""
    applied_now: list[str] = []
    with db.connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                checksum TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        existing = {
            r["version"]: r["checksum"]
            for r in conn.execute("SELECT version, checksum FROM schema_migrations").fetchall()
        }
        for mig in ENTERPRISE_MIGRATIONS:
            if mig.version in existing:
                if existing[mig.version] != mig.checksum:
                    raise RuntimeError(
                        f"迁移脚本 {mig.version} ({mig.name}) 校验和不匹配，拒绝继续升级"
                    )
                continue
            conn.executescript(mig.sql)
            conn.execute(
                "INSERT INTO schema_migrations (version, name, checksum, applied_at) VALUES (?, ?, ?, ?)",
                (mig.version, mig.name, mig.checksum, utc_now_iso()),
            )
            applied_now.append(mig.version)
    return applied_now


def list_migrations(db: Database) -> list[dict[str, str]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version ASC"
        ).fetchall()
    return [dict(r) for r in rows]
