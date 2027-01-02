# WikiVela v0.8.1 A3 60 题冻结集质量评测与单变量消融报告

> 生成时间（UTC）：`2026-12-31T17:34:35.260653+00:00` · 题集版本：`v0.8.1-frozen-r1`（60 题 `final_eval` + 6 题独立 `tuning`）
> 说明：本报告全部在离线隔离环境运行。`+rerank_mock` 与 `+rewrite_mock` 使用本机确定性模拟 HTTP 服务验证协议、排序接入、护栏与降级行为；**真实外部付费模型 / 神经重排模型质量标注为未验证**。

## 1. 历史 18 题基线零退化复核（`samples/retrieval.json`）

- 题目数：`18`（与新 60 题重叠度：`0`）
- `hybrid`：`Hit@1 = 0.8333` · `Recall@5 = 0.9167` · `MRR@5 = 0.875`

## 2. 60 题冻结集四路单变量消融总览（共同基线 `raw_rrf`）

| 实验组 | 整题通过（分母 60） | Hit@1（分母见下表） | Recall@5 | MRR@5 | 误拒 | 误直出 | 越权/禁词泄漏 | P95 延迟 | 实际触发次数 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `raw_rrf` | 48/60 (80.0%) | 0.8974 | 1.0 | 0.9444 | 3 (6.7%) | 0 | 0 | 55.88 ms | FAQ:0+0 / RR:0 / RW:0 |
| `+faq` | 58/60 (96.7%) | 0.9487 | 1.0 | 0.9701 | 0 (0.0%) | 0 | 0 | 64.85 ms | FAQ:6+3 / RR:0 / RW:0 |
| `+rerank_mock` | 48/60 (80.0%) | 0.8974 | 1.0 | 0.9444 | 3 (6.7%) | 0 | 0 | 96.15 ms | FAQ:0+0 / RR:55 / RW:0 |
| `+rewrite_mock` | 49/60 (81.7%) | 0.9231 | 1.0 | 0.9615 | 3 (6.7%) | 0 | 0 | 73.55 ms | FAQ:0+0 / RR:0 / RW:3 |
| `+combined_mock` | 59/60 (98.3%) | 0.9744 | 1.0 | 0.9872 | 0 (0.0%) | 0 | 0 | 117.76 ms | FAQ:6+3 / RR:51 / RW:3 |

## 3. `+combined_mock` 分主类别明细（共 60 题）

| 主类别 | 题数 | 通过 | Hit@1 | Recall@5 | MRR@5 | 误拒 | 越权泄漏 | P95 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `cross_doc_multi_hop` | 10 | 10/10 | 0.9 | 1.0 | 0.95 | 0 | 0 | 117.76 ms |
| `cross_kb_rbac` | 8 | 7/8 | 1.0 | 1.0 | 1.0 | 0 | 0 | 110.56 ms |
| `faq_multi_intent` | 8 | 8/8 | 1.0 | 1.0 | 1.0 | 0 | 0 | 103.34 ms |
| `multi_turn_coref` | 8 | 8/8 | 1.0 | 1.0 | 1.0 | 0 | 0 | 121.47 ms |
| `single_doc_fact` | 10 | 10/10 | 1.0 | 1.0 | 1.0 | 0 | 0 | 120.51 ms |
| `temporal_version` | 8 | 8/8 | 1.0 | 1.0 | 1.0 | 0 | 0 | 120.72 ms |
| `unanswerable_negative` | 8 | 8/8 | - | - | - | 0 | 0 | 87.55 ms |

## 4. Reranker 异常回退与失败样本分析

- Reranker HTTP 503 降级验证：`status=answered` · `rerank_applied=False` · `preserved_answer_fact=True` · `degradation=Reranker 服务暂不可用或响应异常，已自动回退原始 RRF 排序。`
- 独立调参集（6 题）`tuning_combined`：`5/6` 通过，越权泄漏 `0`。

### 各组失败样本记录
- `raw_rrf` 失败样本（12）：Q22(wrong_status), Q45(wrong_status), Q46(missing_facts), Q47(missing_facts), Q48(false_refusal), Q49(false_refusal), Q50(missing_facts), Q51(missing_facts), Q52(missing_facts), Q54(wrong_status), Q58(false_refusal), Q59(missing_facts)
- `+faq` 失败样本（2）：Q22(wrong_status), Q54(wrong_status)
- `+rerank_mock` 失败样本（12）：Q22(wrong_status), Q45(wrong_status), Q46(missing_facts), Q47(missing_facts), Q48(false_refusal), Q49(false_refusal), Q50(missing_facts), Q51(missing_facts), Q52(missing_facts), Q54(wrong_status), Q58(false_refusal), Q59(missing_facts)
- `+rewrite_mock` 失败样本（11）：Q45(wrong_status), Q46(missing_facts), Q47(missing_facts), Q48(false_refusal), Q49(false_refusal), Q50(missing_facts), Q51(missing_facts), Q52(missing_facts), Q54(wrong_status), Q58(false_refusal), Q59(missing_facts)
- `+combined_mock` 失败样本（1）：Q54(wrong_status)
