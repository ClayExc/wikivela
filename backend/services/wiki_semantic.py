"""按库内既有索引寻找跨文档主题，不外发资料，不自动发布。"""
from collections import defaultdict
import hashlib
import json

import numpy as np

from backend.core.exceptions import ConflictError, ValidationError


def _unit(vector):
    norm = np.linalg.norm(vector)
    if not np.isfinite(norm) or norm == 0:
        raise ValidationError("资料向量为空或无效，请检查索引")
    return vector / norm


def semantic_topics(conn, kb, plain, mapped):
    # 同一文档只聚合当前最新就绪版本。窗口内全部片段参与中心向量计算。
    rows = conn.execute("""
        WITH active AS (
            SELECT doc_id,version_id,created_at,version_label,
                   row_number() OVER (PARTITION BY doc_id ORDER BY updated_at DESC,rowid DESC) AS n
            FROM document_versions WHERE kb_id=? AND is_active=1 AND index_status='ready'
        )
        SELECT c.doc_id,c.version_id,c.chunk_id,c.chunk_index,c.embedding_backend,c.vector_blob,
               d.title,v.version_label,substr(c.content,1,500) AS excerpt
        FROM active v JOIN chunks c ON c.version_id=v.version_id AND c.doc_id=v.doc_id
        JOIN documents d ON d.doc_id=c.doc_id AND d.kb_id=c.kb_id
        WHERE v.n=1 AND c.kb_id=? ORDER BY d.created_at,d.doc_id,c.chunk_index LIMIT 10001
    """, (kb,kb))
    docs = defaultdict(list)
    vectors = []
    identity = None
    for row in rows:
        if len(vectors) >= 10000 or (len(docs) >= 500 and row["doc_id"] not in docs):
            raise ValidationError("本地主题分析限 500 份文档、10000 个片段，请改用标签整理")
        vec = np.frombuffer(row["vector_blob"],dtype=np.float32)
        model = row["embedding_backend"]
        if ":v1:" not in model or (identity and identity != (model,vec.size)):
            raise ConflictError("资料来自不同向量空间或旧版索引，请重建后再按内容整理")
        identity = (model,vec.size)
        docs[row["doc_id"]].append((row,len(vectors)))
        vectors.append(_unit(vec))
    if not docs:
        return
    neural = not identity[0].startswith("ngram_cosine:")
    threshold = 0.64 if neural else 0.24
    ids = list(docs)
    centers = np.stack([_unit(np.mean([vectors[i] for _,i in docs[key]],axis=0)) for key in ids])
    similarities = centers @ centers.T
    # 新成员必须与组内每份资料相关，避免通过中间文档串连无关主题。
    groups = []
    for i in range(len(ids)):
        score, index = max(((float(similarities[i,group].min()), j)
                            for j,group in enumerate(groups) if len(group)<48),default=(-1,-1))
        if score >= threshold:
            groups[index].append(i)
        else:
            groups.append([i])

    previous = {key: {ref["doc_id"] for ref in json.loads(row["payload"])["source_refs"]}
                for key,row in mapped.items() if key.startswith("semantic:")}
    for members in groups:
        if len(members) < 2:
            continue
        members_ids = {ids[i] for i in members}
        # 相同来源或新增资料时延用旧主题；不把不相干的旧页面拿来覆盖。
        matches = [key for key, old in previous.items() if old and old <= members_ids]
        key = (max(matches,key=lambda k:len(previous[k])) if matches else
               "semantic:"+hashlib.sha256(json.dumps(sorted(members_ids)).encode()).hexdigest())
        center = _unit(centers[members].mean(axis=0))
        ranked = sorted(members,key=lambda i: -float(centers[i] @ center))
        titles = [docs[ids[i]][0][0]["title"] for i in ranked]
        title = " · ".join(dict.fromkeys(titles[:2]))[:180] + "｜专题"
        refs, lines, seen = [], [], {}
        for i in ranked:
            candidates = sorted(docs[ids[i]],key=lambda pair: -float(vectors[pair[1]] @ center))
            chosen = candidates[:min(3,48//len(members))]
            for row,_ in sorted(chosen,key=lambda pair:pair[0]["chunk_index"]):
                text = plain(row["excerpt"])[:240]
                label = len(refs)+1
                refs.append(dict(ref_index=label,doc_id=row["doc_id"],version_id=row["version_id"],chunk_id=row["chunk_id"]))
                if text in seen:
                    lines[seen[text]] += f" [{label}]"
                else:
                    seen[text] = len(lines)
                    lines.append(f"- **{plain(row['title'])}**　{text} [{label}]")
        data = dict(title=title,summary=f"{len(members)} 份相关资料 · {len(refs)} 处来源",
                    content="\n\n".join(lines),source_refs=refs,related_page_ids=[],generated_by_model=False)
        yield key, data, 0, titles, "neural" if neural else "lexical"
