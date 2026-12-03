# -*- coding: utf-8 -*-
"""视频审核网页入口：只读看板 + 写门 + 投票/轮次。

路由挂在最小 FastAPI app 上，用真实审核链模块（不 mock），数据集固定于
``<项目根>/.docmind/video-review``。每个用例在自己的临时项目里构造数据集，
验证读端点、``X-DocMind-Surface`` 写门与正常写流程。
"""

import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import api_routes.video_review as video_review_routes  # noqa: E402
from agent_runtime import video_event_benchmark as benchmark  # noqa: E402
from tests.test_video_review_agreement import make_dataset  # noqa: E402


class _Ctx:
    def __init__(self, root):
        self._root = root

    def _project_root_or_error(self):
        return self._root


def _client(project_root):
    app = FastAPI()
    app.include_router(video_review_routes.build_router(_Ctx(str(project_root))))
    return TestClient(app)


def _ballot_for(dataset_dir, case_id, reviewer="alice", decisions=None):
    dataset = benchmark.load_dataset(dataset_dir)
    case = next(row for row in dataset["cases"] if row["id"] == case_id)
    if decisions is None:
        decisions = ["confirm"] * len(case["annotation"]["events"])
    events = [
        {"name": event["name"], "decision": decision}
        for event, decision in zip(case["annotation"]["events"], decisions)
    ]
    return {
        "case_id": case_id,
        "reviewer_id": reviewer,
        "decision": "approve",
        "events": events,
        "forbidden_events": ["error_dialog"],
    }


@pytest.fixture()
def project(tmp_path):
    root = tmp_path / "proj"
    dataset = root / ".docmind" / "video-review"
    dataset.mkdir(parents=True)
    make_dataset(dataset)
    return root, dataset


def test_list_cases_reads_project_dataset(project):
    root, _dataset = project
    response = _client(root).get("/api/video-review/cases")
    assert response.status_code == 200
    assert response.json()["cases"][0]["case_id"] == "case-1"


def test_missing_dataset_returns_404(tmp_path):
    root = tmp_path / "empty-proj"
    root.mkdir()
    assert _client(root).get("/api/video-review/cases").status_code == 404


def test_write_requires_workbench_surface(project):
    root, dataset = project
    client = _client(root)
    response = client.post(
        "/api/video-review/ballots", json=_ballot_for(dataset, "case-1")
    )
    assert response.status_code == 403
    assert "开发台" in response.json()["detail"]
    create = client.post(
        "/api/video-review/rounds",
        json={
            "case_id": "case-1",
            "reviewers": ["alice", "bob", "carol"],
            "min_reviewers": 2,
            "min_agreement": 0.6,
        },
    )
    assert create.status_code == 403
    close = client.post("/api/video-review/rounds/" + "0" * 32 + "/close")
    assert close.status_code == 403


def test_submit_ballot_via_surface_header(project):
    root, dataset = project
    response = _client(root).post(
        "/api/video-review/ballots",
        json=_ballot_for(dataset, "case-1"),
        headers={"x-docmind-surface": "workbench"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    assert (dataset / "independent-reviews").is_dir()


def test_create_and_close_round(project):
    root, _dataset = project
    client = _client(root)
    headers = {"x-docmind-surface": "workbench"}
    created = client.post(
        "/api/video-review/rounds",
        json={
            "case_id": "case-1",
            "reviewers": ["alice", "bob", "carol"],
            "min_reviewers": 2,
            "min_agreement": 0.6,
            "created_by": "web",
        },
        headers=headers,
    )
    assert created.status_code == 200, created.text
    round_id = created.json()["round"]["round_id"]
    listed = client.get("/api/video-review/rounds")
    assert [row["round_id"] for row in listed.json()["rounds"]] == [round_id]
    closed = client.post(f"/api/video-review/rounds/{round_id}/close", headers=headers)
    assert closed.status_code == 200
    assert closed.json()["round"]["status"] == "closed"


def test_lint_is_read_only_and_returns_counts(project):
    root, _dataset = project
    response = _client(root).get("/api/video-review/lint")
    assert response.status_code == 200, response.text
    lint = response.json()["lint"]
    assert lint["counts"]["cases"] == 1
    assert "status" in lint


def test_export_verify_import_bundle_roundtrip(project):
    root, _dataset = project
    client = _client(root)
    headers = {"x-docmind-surface": "workbench"}
    # 导出需要写门。
    assert client.post("/api/video-review/bundles").status_code == 403
    exported = client.post("/api/video-review/bundles", headers=headers)
    assert exported.status_code == 200, exported.text
    bundle = exported.json()["bundle"]
    assert bundle["sha256"]
    name = bundle["name"]
    # 列出应能看到新包。
    listed = client.get("/api/video-review/bundles").json()["bundles"]
    assert name in [row["name"] for row in listed]
    # 校验。
    verified = client.post(
        f"/api/video-review/bundles/{name}/verify", headers=headers
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["ok"] is True
    # 导入恢复到新目录。
    imported = client.post(
        f"/api/video-review/bundles/{name}/import", headers=headers
    )
    assert imported.status_code == 200, imported.text
    assert (root / ".docmind" / "video-review" / "audit-bundles" / imported.json()["imported"]["name"]).is_dir()


def test_bundle_name_traversal_is_rejected(project):
    root, _dataset = project
    client = _client(root)
    headers = {"x-docmind-surface": "workbench"}
    # 非法名（含 .. / 斜杠）不能落到 audit-bundles 之外。
    for bad in ("..%2F..%2Fdataset", "a%2Fb", "a..b"):
        resp = client.post(
            f"/api/video-review/bundles/{bad}/verify", headers=headers
        )
        assert resp.status_code in (400, 404), resp.text


def test_adjudication_preview_is_read_only_and_apply_requires_surface(project):
    root, dataset = project
    client = _client(root)
    # 无投票时预览必须 fail-closed：返回 400 + 明确原因，而不是伪造一个 200 结果。
    preview = client.get("/api/video-review/adjudication/case-1")
    assert preview.status_code == 400, preview.text
    assert preview.json()["ok"] is False
    # apply 是写操作，缺 surface 必须 403（先于仲裁可行性判定）。
    blocked = client.post(
        "/api/video-review/adjudication/case-1/apply", json={}
    )
    assert blocked.status_code == 403


def test_adjudication_apply_promotes_when_reviewers_agree(project):
    root, dataset = project
    client = _client(root)
    headers = {"x-docmind-surface": "workbench"}
    # 三名审核员一致确认两个事件 → 达成门槛。
    for reviewer in ("alice", "bob", "carol"):
        ballot = _ballot_for(dataset, "case-1", reviewer=reviewer)
        resp = client.post("/api/video-review/ballots", json=ballot, headers=headers)
        assert resp.status_code == 200, resp.text
    preview = client.get("/api/video-review/adjudication/case-1")
    assert preview.status_code == 200, preview.text
    assert preview.json()["adjudication"]["report"]["passed"] is True
    applied = client.post(
        "/api/video-review/adjudication/case-1/apply",
        json={"min_reviewers": 2, "min_agreement": 0.8},
        headers=headers,
    )
    assert applied.status_code == 200, applied.text
    applied_body = applied.json()["applied"]
    assert applied_body["gold_eligible"] is True
    assert applied_body["action"] == "approve"
    cases = client.get("/api/video-review/cases").json()["cases"]
    assert cases[0]["gold_eligible"] is True


def test_report_generation_json_and_html(project):
    root, _dataset = project
    client = _client(root)
    headers = {"x-docmind-surface": "workbench"}
    # 生成报告是写操作。
    assert client.post("/api/video-review/reports").status_code == 403
    created = client.post("/api/video-review/reports", headers=headers)
    assert created.status_code == 200, created.text
    name = created.json()["report"]["name"]
    # 列表能看到。
    listed = client.get("/api/video-review/reports").json()["reports"]
    assert name in [row["name"] for row in listed]
    # JSON 视图。
    as_json = client.get(f"/api/video-review/reports/{name}")
    assert as_json.status_code == 200
    assert as_json.json()["schema_version"]
    # HTML 视图是自包含文档。
    as_html = client.get(f"/api/video-review/reports/{name}/html")
    assert as_html.status_code == 200
    assert as_html.headers["content-type"].startswith("text/html")
    assert "<!doctype html>" in as_html.text.lower()


def test_report_name_traversal_is_rejected(project):
    root, _dataset = project
    client = _client(root)
    for bad in ("..%2F..%2Fdataset", "a%2Fb", "a..b"):
        resp = client.get(f"/api/video-review/reports/{bad}")
        assert resp.status_code in (400, 404), resp.text
