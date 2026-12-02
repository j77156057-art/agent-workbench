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
