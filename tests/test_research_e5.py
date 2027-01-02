"""WikiVela E5 研究事件时点评测、分阶段回放、精排超时回退与恢复探测、修订提醒漏报/误报测试。"""

from __future__ import annotations

from scripts.evaluate_research_e5 import run_evaluation


def test_e5_research_events_replay_reranker_recovery_and_alert_audit():
    res = run_evaluation(write_reports=False)
    assert res["event_isolation_verified"] is True
    assert res["tuning_passed"] == res["tuning_total"]
    assert res["test_passed"] == res["test_total"]
    assert res["error_breakdown"]["acl_leak"] == 0
    assert res["error_breakdown"]["future_leak"] == 0
    assert res["error_breakdown"]["recall_miss"] == 0
    assert res["error_breakdown"]["ranking_drift"] == 0

    rr = res["reranker_fault_and_recovery"]
    assert rr["timeout_fallback_ok"] is True
    assert rr["recovery_probe_ok"] is True

    aud = res["revision_alert_audit"]
    assert aud["fp"] == 0 and aud["fn"] == 0
    assert aud["precision"] == 1.0 and aud["recall"] == 1.0
