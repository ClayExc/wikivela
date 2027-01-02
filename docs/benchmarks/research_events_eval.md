# WikiVela E5 研究事件时点评测、分阶段回放与修订提醒审计报告

> 数据集版本：`v1.0-research-events-r1` · 调优/测试事件零重叠：`True`
> 边界说明：离线合成事件语料 + 本机确定性模拟 Qwen3-Reranker HTTP 协议校验；非真实付费模型生产指标。

## 1. 事件时点问答分阶段回放总览

- **调优事件集（tuning）**：`3/3` 通过
- **独立测试事件集（test）**：`8/8` 通过
- **错误归因分布**：证据遗漏 `0` · 排序偏差 `0` · 引用错误 `0` · 时点穿越 `0` · 越权泄漏 `0`

| 题号 | 划分 | 事件 | 类别 | 结果 | 排序来源 | 召回文档 | 引用文档 | 归因 |
|---|---|---|---|---|---|---|---|---|
| QT01 | tuning | EV_TUNE_01 | peer_comparison | 通过 | `qwen3_reranker` | E1_HG_REP,E4_BR_REP,E4_ZC_REP,T1_ENV_REP,T1_STAR_NOTE,T1_STAR_REP,T2_MED_REP | T1_ENV_REP,T1_STAR_NOTE,T1_STAR_REP,E4_BR_REP,E4_ZC_REP | `pass` |
| QT02 | tuning | EV_TUNE_01 | peer_comparison | 通过 | `qwen3_reranker` | E1_HG_OLD_COMM,E1_HG_REP,E2_TH_OLD,E4_BR_REP,E4_ZC_REP,T1_ENV_REP,T1_STAR_NOTE,T1_STAR_REP,T2_MED_OLD,T2_MED_REP | T1_ENV_REP,T1_STAR_NOTE,T1_STAR_REP,E4_BR_REP,E4_ZC_REP | `pass` |
| QT03 | tuning | EV_TUNE_02 | dual_track | 通过 | `qwen3_reranker` | E1_HG_OLD_COMM,E2_TH_OLD,T1_STAR_REP,T2_MED_OLD,T2_MED_REP | T2_MED_REP,T2_MED_OLD,T1_STAR_REP,E2_TH_OLD,E1_HG_OLD_COMM | `pass` |
| QE01 | test | EV_TEST_01 | as_of_temporal | 通过 | `qwen3_reranker` | E1_HG_OLD_COMM,E1_HG_REP,E2_TH_OLD,E4_BR_REP,E4_ZC_REP,T1_ENV_REP,T1_STAR_NOTE,T1_STAR_REP,T2_MED_OLD,T2_MED_REP | E1_HG_REP,E1_HG_OLD_COMM,E4_BR_REP,E4_ZC_REP,T1_STAR_NOTE | `pass` |
| QE02 | test | EV_TEST_01 | as_of_temporal | 通过 | `qwen3_reranker` | E1_HG_FUTURE_COMM,E1_HG_OLD_COMM,E1_HG_REP,E2_TH_AUTO_TEAM,E2_TH_NEW,E2_TH_OLD,E4_BR_REP,T1_ENV_REP,T1_STAR_NOTE,T1_STAR_REP,T2_MED_OLD,T2_MED_REP | E1_HG_FUTURE_COMM,E1_HG_OLD_COMM,E2_TH_NEW,T2_MED_OLD,E2_TH_OLD | `pass` |
| QE03 | test | EV_TEST_01 | recipient_acl | 通过 | `qwen3_reranker` | E1_HG_OLD_COMM,E1_HG_REP,E2_TH_OLD,T1_STAR_NOTE | - | `pass` |
| QE04 | test | EV_TEST_01 | recipient_acl | 通过 | `rrf` | - | - | `pass` |
| QE05 | test | EV_TEST_01 | table_scope | 通过 | `qwen3_reranker` | E1_HG_OLD_COMM,E1_HG_REP,E2_TH_OLD,E4_BR_REP,E4_ZC_REP,T1_ENV_REP,T1_STAR_NOTE,T1_STAR_REP,T2_MED_OLD,T2_MED_REP | E1_HG_REP,E1_HG_OLD_COMM,E4_BR_REP,T1_STAR_REP,E4_ZC_REP | `pass` |
| QE06 | test | EV_TEST_04 | peer_comparison | 通过 | `qwen3_reranker` | E1_HG_REP,E2_TH_OLD,E4_BR_REP,E4_ZC_REP,T1_ENV_REP,T1_STAR_NOTE,T1_STAR_REP,T2_MED_REP | E4_ZC_REP,E4_BR_REP,T1_STAR_NOTE,T1_ENV_REP,T1_STAR_REP | `pass` |
| QE07 | test | EV_TEST_04 | peer_comparison | 通过 | `qwen3_reranker` | E1_HG_OLD_COMM,E1_HG_REP,E2_TH_OLD,E4_BR_REP,E4_ZC_REP,T1_ENV_REP,T1_STAR_NOTE,T1_STAR_REP,T2_MED_OLD,T2_MED_REP | E4_ZC_REP,E4_BR_REP,T1_STAR_NOTE,T1_ENV_REP,E1_HG_REP | `pass` |
| QE08 | test | EV_TEST_04 | refusal | 通过 | `qwen3_reranker` | E1_HG_REP,E2_TH_OLD,E4_BR_REP,E4_ZC_REP,T1_ENV_REP,T1_STAR_NOTE,T1_STAR_REP,T2_MED_REP | - | `pass` |

## 2. Qwen3-Reranker 超时回退与恢复固定查询回放

- **超时回退仍可正常返回答案**：`True`（`ranking_source=rrf_fallback`, `fallback_reason=reranker_timeout`）
- **恢复后固定查询回放核对**：`True`（总调用次数 `15`，全部查询恢复为 `qwen3_reranker`）

## 3. 研报修订提醒逐份漏报/误报检查

- **Precision**: `1.0` · **Recall**: `1.0` · **F1**: `1.0`（TP=`2`, FP=`0`, FN=`0`, TN=`3`）

| 场景 | 材料 | 引用字段 | 应提醒 | 实际提醒 | 判定 |
|---|---|---|---|---|---|
| REV_01_FORECAST_DOWN_RATING_SAME | 天恒科技路演简报（引盈利预测） | `forecast` | True | True | 正确 |
| REV_01_FORECAST_DOWN_RATING_SAME | 天恒科技客户答复（引盈利预测） | `forecast` | True | True | 正确 |
| REV_01_FORECAST_DOWN_RATING_SAME | 天恒科技评级卡片（仅引评级） | `rating` | False | False | 正确 |
| REV_01_FORECAST_DOWN_RATING_SAME | 天恒科技2024历史财务页（仅引历史） | `historical_data` | False | False | 正确 |
| REV_02_DIFF_TEAM_NO_FALSE_ALERT | 天恒科技路演简报（引电子组预测） | `forecast` | False | False | 正确 |
