# -*- coding: utf-8 -*-
"""视频审核网页入口：只读看板 + 写门 + 投票/轮次。

路由挂在最小 FastAPI app 上，用真实审核链模块（不 mock），数据集固定于
``<项目根>/.docmind/video-review``。每个用例在自己的临时项目里构造数据集，
验证读端点、``X-DocMind-Surface`` 写门与正常写流程。
"""

import os
import shutil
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


def test_case_frames_rejects_unknown_case(project):
    root, _dataset = project
    resp = _client(root).get("/api/video-review/cases/no-such-case/frames")
    assert resp.status_code == 400
    assert resp.json()["ok"] is False


def test_case_frames_rejects_out_of_range_max_frames(project):
    root, _dataset = project
    client = _client(root)
    for bad in (0, 25, 999):
        resp = client.get(f"/api/video-review/cases/case-1/frames?max_frames={bad}")
        assert resp.status_code == 400, resp.text
        assert resp.json()["ok"] is False


def test_case_frames_extracts_real_keyframes(tmp_path):
    """用已入库的真实录屏夹具验证按事件时间点抽帧返回 Base64 JPEG。"""
    import base64
    import json

    fixture = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "fixtures", "video-events", "real_workbench",
    )
    media_src = os.path.join(fixture, "chat_to_graph.mp4")
    annotation_src = os.path.join(fixture, "chat_to_graph.json")
    if not (os.path.isfile(media_src) and os.path.isfile(annotation_src)):
        pytest.skip("缺少真实录屏夹具")

    root = tmp_path / "proj-real"
    dataset = root / ".docmind" / "video-review"
    dataset.mkdir(parents=True)
    shutil.copy(media_src, dataset / "clip.mp4")
    shutil.copy(annotation_src, dataset / "case.json")
    media_hash = benchmark.sha256_file(dataset / "clip.mp4")
    manifest = {
        "schema_version": benchmark.DATASET_SCHEMA_VERSION,
        "id": "real-demo",
        "version": "1",
        "cases": [{
            "id": "case-real",
            "media": "clip.mp4",
            "annotation": "case.json",
            "media_sha256": media_hash,
        }],
    }
    (dataset / "dataset.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    resp = _client(root).get("/api/video-review/cases/case-real/frames?max_frames=12")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["frames"], "应至少抽到一帧"
    raw = base64.b64decode(body["frames"][0]["image_b64"])
    assert raw[:3] == b"\xff\xd8\xff", "首帧应是合法 JPEG"
    assert body["frames"][0]["labels"], "帧应带事件标签"


def test_case_frames_downsamples_when_events_exceed_limit(tmp_path):
    """事件过多、完整边界帧超上限时，降采样为「每事件一帧 + 首尾」而非直接失败。"""
    import json

    fixture = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "fixtures", "video-events", "real_workbench",
    )
    media_src = os.path.join(fixture, "chat_to_graph.mp4")
    if not os.path.isfile(media_src):
        pytest.skip("缺少真实录屏夹具")

    root = tmp_path / "proj-dense"
    dataset = root / ".docmind" / "video-review"
    dataset.mkdir(parents=True)
    shutil.copy(media_src, dataset / "clip.mp4")
    # 10 个密集事件：完整边界帧约 32 帧 > 上限 12，降采样后 = 首尾2 + 10 = 12
    events = [
        {"name": f"ev{i}", "timestamp_s": 1.0 + i * 1.8, "tolerance_s": 0.5}
        for i in range(10)
    ]
    media_hash = benchmark.sha256_file(dataset / "clip.mp4")
    annotation = {
        "schema_version": "video-events-v1", "id": "ann-dense", "title": "dense",
        "annotation_kind": "model_assisted", "media_sha256": media_hash,
        "duration_s": 20.0, "events": events, "forbidden_events": [],
    }
    (dataset / "case.json").write_text(
        json.dumps(annotation, ensure_ascii=False), encoding="utf-8")
    manifest = {
        "schema_version": benchmark.DATASET_SCHEMA_VERSION,
        "id": "dense", "version": "1",
        "cases": [{"id": "dense-case", "media": "clip.mp4",
                   "annotation": "case.json", "media_sha256": media_hash}],
    }
    (dataset / "dataset.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    resp = _client(root).get("/api/video-review/cases/dense-case/frames?max_frames=12")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    # 降采样成功返回画面，而非因超限整段空手（2 首尾 + 10 事件 ≤ 12）。
    assert len(body["frames"]) <= 12
    assert len(body["frames"]) >= 11


def test_case_frames_thins_when_events_exceed_limit_even_after_downsample(tmp_path):
    """事件绝对数量过多（降采样后仍超上限）时，按时间均匀抽样而非报错。"""
    import json

    fixture = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "fixtures", "video-events", "real_workbench",
    )
    media_src = os.path.join(fixture, "chat_to_graph.mp4")
    if not os.path.isfile(media_src):
        pytest.skip("缺少真实录屏夹具")

    root = tmp_path / "proj-many"
    dataset = root / ".docmind" / "video-review"
    dataset.mkdir(parents=True)
    shutil.copy(media_src, dataset / "clip.mp4")
    # 30 个事件：降采样后 30+2=32 > 24，必须再均匀抽样到 ≤24。
    events = [
        {"name": f"e{i}", "timestamp_s": 0.5 + i * 0.6, "tolerance_s": 0.1}
        for i in range(30)
    ]
    media_hash = benchmark.sha256_file(dataset / "clip.mp4")
    annotation = {
        "schema_version": "video-events-v1", "id": "ann-many", "title": "many",
        "annotation_kind": "model_assisted", "media_sha256": media_hash,
        "duration_s": 20.0, "events": events, "forbidden_events": [],
    }
    (dataset / "case.json").write_text(
        json.dumps(annotation, ensure_ascii=False), encoding="utf-8")
    manifest = {
        "schema_version": benchmark.DATASET_SCHEMA_VERSION,
        "id": "many", "version": "1",
        "cases": [{"id": "many-case", "media": "clip.mp4",
                   "annotation": "case.json", "media_sha256": media_hash}],
    }
    (dataset / "dataset.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    resp = _client(root).get("/api/video-review/cases/many-case/frames?max_frames=12")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    # 均匀抽样到 ≤12（首尾 + 中间抽样），不因事件太多整段失败。
    assert 1 < len(body["frames"]) <= 12
