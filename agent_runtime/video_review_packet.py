"""Deterministic, offline evidence packets for human video-annotation review."""

from __future__ import annotations

import hashlib
import html
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any

from .video_event_benchmark import load_dataset, sha256_file

PACKET_SCHEMA_VERSION = "video-annotation-review-packet-v1"
DEFAULT_MAX_FRAMES_PER_CASE = 24
MAX_FRAMES_PER_CASE = 60
MAX_FRAME_SIZE = (640, 360)
MAX_PTS_FRAMES = 200_000
MAX_MEDIA_COPY_BYTES = 2 * 1024 * 1024 * 1024


class PacketError(ValueError):
    pass


def _safe_name(case_id: str, used: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", case_id).strip("._-")[:80] or "case"
    digest = hashlib.sha256(case_id.encode("utf-8")).hexdigest()[:8]
    name = f"{base}-{digest}"
    if name in used:
        raise PacketError("数据集用例 ID 导致证据包目录名冲突。")
    used.add(name)
    return name


def _frame_plan(
    annotation: dict[str, Any], max_frames: int, last_frame_s: float
) -> list[dict[str, Any]]:
    duration = float(annotation["duration_s"])
    last = max(0.0, min(duration, last_frame_s))
    requested: list[tuple[float, list[str]]] = [
        (0.0, ["片段开始"]),
        (last, ["片段结束"]),
    ]
    for event in annotation["events"]:
        stamp = float(event["timestamp_s"])
        tolerance = float(event["tolerance_s"])
        label = f"{event['name']} @ {stamp:.3f}s ±{tolerance:.3f}s"
        requested.extend(
            [
                (max(0.0, stamp - tolerance), [f"{label} 前边界"]),
                (stamp, [label]),
                (min(last, stamp + tolerance), [f"{label} 后边界"]),
            ]
        )
    requested.sort(key=lambda row: row[0])
    merged: list[dict[str, Any]] = []
    for stamp, labels in requested:
        if merged and abs(merged[-1]["requested_s"] - stamp) <= 1e-9:
            merged[-1]["labels"].extend(labels)
        else:
            merged.append({"requested_s": stamp, "labels": labels})
    if len(merged) > max_frames:
        raise PacketError(
            f"用例 {annotation['id']} 需要 {len(merged)} 帧，超过上限 {max_frames}。"
        )
    return merged


def _read_pts(media_path: Path) -> list[float]:
    try:
        import imageio_ffmpeg

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise PacketError("证据包需要可用的 FFmpeg。") from exc
    try:
        process = subprocess.Popen(
            [
                ffmpeg,
                "-hide_banner",
                "-i",
                str(media_path),
                "-map",
                "0:v:0",
                "-vf",
                "showinfo",
                "-an",
                "-f",
                "null",
                "-",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as exc:
        raise PacketError(f"无法读取视频 PTS：{exc}") from exc
    points = []
    lines = queue.Queue(maxsize=4096)
    stop_event = threading.Event()
    assert process.stderr is not None

    def read_lines():
        for line in process.stderr:
            while not stop_event.is_set():
                try:
                    lines.put(line, timeout=0.1)
                    break
                except queue.Full:
                    continue
            if stop_event.is_set():
                break
        while not stop_event.is_set():
            try:
                lines.put(None, timeout=0.1)
                break
            except queue.Full:
                continue

    reader_thread = threading.Thread(target=read_lines, daemon=True)
    reader_thread.start()
    started = time.monotonic()
    try:
        while True:
            if time.monotonic() - started > 300:
                raise PacketError("视频 PTS 解析时间超过证据包上限。")
            try:
                line = lines.get(timeout=1)
            except queue.Empty:
                continue
            if line is None:
                break
            match = re.search(r"\bpts_time:(-?[0-9]+(?:\.[0-9]+)?)", line)
            if match:
                points.append(float(match.group(1)))
            if len(points) > MAX_PTS_FRAMES:
                raise PacketError("视频帧数超过证据包上限。")
        returncode = process.wait(timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        raise PacketError(f"无法读取视频 PTS：{exc}") from exc
    finally:
        stop_event.set()
        if process.poll() is None:
            process.kill()
            process.wait()
        reader_thread.join(timeout=5)
        process.stderr.close()
    if returncode != 0:
        raise PacketError("FFmpeg 无法解析视频帧时间戳。")
    if not points or any(not math.isfinite(value) or value < 0 for value in points):
        raise PacketError("视频没有有效的呈现时间戳（PTS）。")
    if points != sorted(points):
        raise PacketError("视频 PTS 顺序无效。")
    return points


@contextmanager
def _pin_media(path: Path):
    if os.name != "nt":
        with open(path, "rb") as handle:
            yield handle
        return
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
    ]
    create_file.restype = ctypes.c_void_p
    close = kernel32.CloseHandle
    close.argtypes = [ctypes.c_void_p]
    handle = create_file(str(path), 0x80000000, 3, None, 3, 0x80, None)
    invalid = (1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1
    if handle in (None, 0, -1, invalid):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield handle
    finally:
        close(handle)


def _extract_frames(
    media_handle,
    media_path: Path,
    annotation: dict[str, Any],
    max_frames: int,
    expected_media_hash: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    media_size = media_path.stat().st_size
    if media_size > MAX_MEDIA_COPY_BYTES:
        raise PacketError("媒体超过证据包 2GB 副本上限。")
    if shutil.disk_usage(tempfile.gettempdir()).free < media_size + 16 * 1024 * 1024:
        raise PacketError("系统临时盘剩余空间不足。")
    fd, temporary = tempfile.mkstemp(prefix="review-media-", suffix=media_path.suffix)
    try:
        copied = 0
        with os.fdopen(fd, "wb") as target:
            while True:
                chunk = media_handle.read(1024 * 1024)
                if not chunk:
                    break
                copied += len(chunk)
                if copied > MAX_MEDIA_COPY_BYTES:
                    raise PacketError("媒体超过证据包 2GB 副本上限。")
                target.write(chunk)
            target.flush()
            os.fsync(target.fileno())
        if copied != media_size:
            raise PacketError("媒体在复制期间发生变化。")
        if sha256_file(temporary) != expected_media_hash:
            raise PacketError("媒体副本哈希与数据集记录不一致。")
        return _extract_frames_from_path(
            Path(temporary), annotation, max_frames, expected_media_hash
        )
    finally:
        Path(temporary).unlink(missing_ok=True)


def _decode_selected(media_path: Path, indices: list[int]) -> dict[int, Any]:
    try:
        import imageio_ffmpeg
        from PIL import Image
    except ImportError as exc:
        raise PacketError("证据包需要 FFmpeg 与 Pillow。") from exc
    unique = sorted(set(indices))
    expression = "+".join(f"eq(n\\,{index})" for index in unique)
    with tempfile.TemporaryDirectory(prefix="review-frames-") as directory:
        pattern = str(Path(directory) / "frame_%06d.jpg")
        try:
            result = subprocess.run(
                [
                    imageio_ffmpeg.get_ffmpeg_exe(),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(media_path),
                    "-map",
                    "0:v:0",
                    "-vf",
                    f"select={expression}",
                    "-fps_mode",
                    "vfr",
                    "-q:v",
                    "2",
                    pattern,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise PacketError(f"关键帧解码超时或失败：{exc}") from exc
        if result.returncode != 0:
            raise PacketError("FFmpeg 关键帧解码失败。")
        files = sorted(Path(directory).glob("frame_*.jpg"))
        if len(files) != len(unique):
            raise PacketError("FFmpeg 解码出的关键帧数量与选择不一致。")
        decoded = {}
        for index, path in zip(unique, files):
            try:
                with Image.open(path) as source:
                    image = source.convert("RGB")
                    image.thumbnail(MAX_FRAME_SIZE)
                    decoded[index] = image
            except Exception as exc:
                raise PacketError(f"关键帧图像无法读取：{exc}") from exc
        return decoded


def _extract_frames_from_path(
    media_path: Path,
    annotation: dict[str, Any],
    max_frames: int,
    expected_media_hash: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    try:
        import imageio
    except ImportError as exc:
        raise PacketError("证据包需要 imageio 与 Pillow。") from exc
    before_info = media_path.stat()
    if sha256_file(media_path) != expected_media_hash:
        raise PacketError("媒体哈希在抽帧前发生变化。")
    try:
        reader = imageio.get_reader(str(media_path))
    except Exception as exc:
        raise PacketError(f"视频无法打开：{media_path}：{exc}") from exc
    try:
        try:
            meta = reader.get_meta_data()
        except Exception as exc:
            raise PacketError(f"视频元数据无法读取：{exc}") from exc
        try:
            fps = float(meta.get("fps") or 0.0)
        except (TypeError, ValueError, OverflowError):
            fps = 0.0
        pts = _read_pts(media_path)
        if not math.isfinite(fps) or fps <= 0:
            deltas = [b - a for a, b in zip(pts, pts[1:]) if b > a]
            fps = 1.0 / (sorted(deltas)[len(deltas) // 2]) if deltas else 1.0
        plan = _frame_plan(annotation, max_frames, pts[-1])
        indexed = []
        for item in plan:
            index = min(
                range(len(pts)),
                key=lambda candidate: (
                    abs(pts[candidate] - item["requested_s"]),
                    candidate,
                ),
            )
            indexed.append((item, index))
        decoded = _decode_selected(media_path, [index for _item, index in indexed])
        frames = []
        for item, index in indexed:
            frames.append(
                {
                    **item,
                    "frame_index": index,
                    "actual_s": round(pts[index], 6),
                    "image": decoded[index].copy(),
                }
            )
        try:
            media_duration = float(meta.get("duration") or 0.0)
        except (TypeError, ValueError, OverflowError):
            media_duration = 0.0
        after_info = media_path.stat()
        if (
            after_info.st_dev,
            after_info.st_ino,
        ) != (before_info.st_dev, before_info.st_ino) or sha256_file(
            media_path
        ) != expected_media_hash:
            raise PacketError("媒体在抽帧期间被替换。")
        info = {
            "fps": fps,
            "frame_count": len(pts),
            "duration_s": (
                media_duration
                if math.isfinite(media_duration) and media_duration > 0
                else float(annotation["duration_s"])
            ),
            "timestamp_basis": "ffmpeg_showinfo_pts_time",
        }
        return frames, info
    finally:
        close = getattr(reader, "close", None)
        if close:
            close()


def _contact_sheet(frames: list[dict[str, Any]], target: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.load_default()
    for candidate in ("msyh.ttc", "simhei.ttf", "DejaVuSans.ttf"):
        try:
            font = ImageFont.truetype(candidate, 14)
            break
        except OSError:
            continue
    thumb_w, thumb_h, label_h = 320, 180, 58
    cols = min(4, max(1, len(frames)))
    rows = (len(frames) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * thumb_w, rows * (thumb_h + label_h)), (18, 22, 28))
    draw = ImageDraw.Draw(sheet)
    for index, frame in enumerate(frames):
        image = frame["image"].copy()
        image.thumbnail((thumb_w, thumb_h))
        x = (index % cols) * thumb_w
        y = (index // cols) * (thumb_h + label_h)
        sheet.paste(image, (x, y))
        label = f"#{frame['frame_index']}  {frame['actual_s']:.3f}s"
        draw.text((x + 6, y + thumb_h + 4), label, fill=(255, 255, 255), font=font)
        for offset, text in enumerate(frame["labels"][:2]):
            draw.text(
                (x + 6, y + thumb_h + 20 + offset * 16),
                text[:46],
                fill=(150, 220, 255),
                font=font,
            )
    sheet.save(target, quality=88)


def _render_html(manifest: dict[str, Any]) -> str:
    escape = html.escape
    rows = []
    for case in manifest["cases"]:
        event_rows = "".join(
            "<tr>"
            f"<td>{escape(str(event['name']))}</td>"
            f"<td>{event['timestamp_s']:.3f}</td>"
            f"<td>{event['tolerance_s']:.3f}</td>"
            f"<td>{'必选' if event['required'] else '可选'}</td>"
            "</tr>"
            for event in case["events"]
        )
        source = case.get("source") or {}
        source_text = (
            f"{escape(str(source.get('start_s')))}–"
            f"{escape(str(source.get('end_s')))} 秒"
            if source
            else "无"
        )
        review = case["annotation_review"]
        rows.append(
            "<section>"
            f"<h2>{escape(case['case_id'])}</h2>"
            f"<h3>标注标题</h3><p>{escape(case['title'])}</p>"
            f"<p>来源：{escape(case['annotation_kind'])}｜审核：{escape(review['status'])}｜"
            f"金标准：{'是' if case['gold_eligible'] else '否'}｜"
            f"源区间：{source_text}</p>"
            f"<h3>预期事件</h3><table><thead><tr><th>事件</th><th>片段时间</th>"
            "<th>容差</th><th>级别</th></tr></thead><tbody>"
            f"{event_rows}</tbody></table>"
            f'<h3>关键帧联系表</h3><img src="{escape(case["contact_sheet"])}" '
            'alt="关键帧联系表">'
            "<h3>逐帧时间</h3><ul>"
            + "".join(
                f"<li>{frame['actual_s']:.3f}s｜{escape('；'.join(frame['labels']))}</li>"
                for frame in case["frames"]
            )
            + "</ul></section>"
        )
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        "<title>视频标注审核证据包</title><style>"
        "body{font:16px/1.6 system-ui,sans-serif;max-width:1200px;margin:32px auto;"
        "padding:0 20px;color:#17202a;background:#f6f8fa}"
        "section{background:white;border:1px solid #d9e0e7;border-radius:12px;"
        "padding:20px;margin:24px 0}table{border-collapse:collapse;width:100%}"
        "th,td{border:1px solid #d9e0e7;padding:8px;text-align:left}"
        "img{max-width:100%;height:auto;border-radius:8px}code{background:#eef2f6;"
        "padding:2px 6px;border-radius:4px}</style>"
        f"<h1>视频标注审核证据包</h1><p>数据集："
        f"{escape(manifest['dataset_id'])}@{escape(manifest['dataset_version'])}</p>"
        f"<p>数据集哈希：<code>{escape(manifest['dataset_hash'])}</code></p>"
        "<p>本证据包只抽帧与展示标注，不调用视觉模型。审核后请使用 "
        "<code>video_annotation_review approve/reject</code> 写入审核账本。</p>"
        + "".join(rows)
        + "</html>"
    )


def _directory_identity(path: Path) -> tuple[int, int]:
    info = path.stat()
    return info.st_dev, info.st_ino


@contextmanager
def _pin_directory(path: Path):
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            yield fd
        finally:
            os.close(fd)
        return
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
    ]
    create_file.restype = ctypes.c_void_p
    close = kernel32.CloseHandle
    close.argtypes = [ctypes.c_void_p]
    handle = create_file(str(path), 0x80000000, 3, None, 3, 0x02000000, None)
    invalid = (1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1
    if handle in (None, 0, -1, invalid):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield handle
    finally:
        close(handle)


def _reject_output_links(path: Path) -> None:
    for candidate in (path, *path.parents):
        is_junction = getattr(candidate, "is_junction", lambda: False)()
        try:
            attributes = getattr(os.lstat(candidate), "st_file_attributes", 0)
        except OSError:
            attributes = 0
        if candidate.is_symlink() or is_junction or attributes & 0x400:
            raise PacketError("证据包输出路径不能包含符号链接或 junction。")


def _publish_noreplace(source: Path, target: Path, parent_fd=None) -> None:
    if os.name == "nt":
        os.rename(source, target)
        return
    if sys.platform.startswith("linux"):
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        renameat2 = getattr(libc, "renameat2", None)
        if renameat2 is not None:
            renameat2.argtypes = [
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_uint,
            ]
            renameat2.restype = ctypes.c_int
            if parent_fd is not None:
                result = renameat2(
                    parent_fd,
                    os.fsencode(source.name),
                    parent_fd,
                    os.fsencode(target.name),
                    1,
                )
            else:
                result = renameat2(
                    -100, os.fsencode(source), -100, os.fsencode(target), 1
                )
            if result == 0:
                return
            error = ctypes.get_errno()
            if error == 17:
                raise FileExistsError(str(target))
            raise OSError(error, os.strerror(error), str(target))
    target.mkdir()
    try:
        for child in source.iterdir():
            os.replace(child, target / child.name)
        source.rmdir()
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise


def build_packet(
    dataset_dir: str | Path,
    output_dir: str | Path,
    *,
    max_frames_per_case: int = DEFAULT_MAX_FRAMES_PER_CASE,
) -> dict[str, Any]:
    if (
        isinstance(max_frames_per_case, bool)
        or not isinstance(max_frames_per_case, int)
        or not 1 <= max_frames_per_case <= MAX_FRAMES_PER_CASE
    ):
        raise PacketError(f"max_frames_per_case 必须是 1 到 {MAX_FRAMES_PER_CASE}。")
    dataset = load_dataset(dataset_dir)
    raw_output = Path(output_dir)
    _reject_output_links(raw_output)
    output = raw_output.resolve()
    if output.exists() or output.is_symlink():
        raise PacketError("证据包输出目录已存在，请换一个新目录。")
    output.parent.mkdir(parents=True, exist_ok=True)
    stack = ExitStack()
    temporary = None
    try:
        parent_fd = stack.enter_context(_pin_directory(output.parent))
        if os.name == "nt":
            parent_identity = _directory_identity(output.parent)
        else:
            parent_info = os.fstat(parent_fd)
            parent_identity = (parent_info.st_dev, parent_info.st_ino)
        temporary = Path(tempfile.mkdtemp(prefix=output.name + ".", dir=output.parent))
        manifest: dict[str, Any] = {
            "schema_version": PACKET_SCHEMA_VERSION,
            "dataset_id": dataset["id"],
            "dataset_version": dataset["version"],
            "dataset_hash": dataset["dataset_hash"],
            "max_frames_per_case": max_frames_per_case,
            "cases": [],
        }
        used = set()
        for case in dataset["cases"]:
            annotation = case["annotation"]
            with (
                _pin_media(case["media_path"]),
                open(case["media_path"], "rb") as media_handle,
            ):
                frames, media_info = _extract_frames(
                    media_handle,
                    case["media_path"],
                    annotation,
                    max_frames_per_case,
                    case["media_sha256"],
                )
            case_name = _safe_name(case["id"], used)
            case_dir = temporary / case_name
            case_dir.mkdir()
            frame_rows = []
            for index, frame in enumerate(frames):
                filename = f"frame_{index:03d}.jpg"
                frame["image"].save(case_dir / filename, quality=88)
                source = case.get("source") or {}
                frame_rows.append(
                    {
                        "file": f"{case_name}/{filename}",
                        "frame_index": frame["frame_index"],
                        "requested_s": frame["requested_s"],
                        "actual_s": frame["actual_s"],
                        "labels": frame["labels"],
                        "source_s": (
                            round(float(source["start_s"]) + frame["actual_s"], 6)
                            if source
                            else None
                        ),
                    }
                )
            contact_sheet = f"{case_name}/contact.jpg"
            _contact_sheet(frames, temporary / contact_sheet)
            source = case.get("source") or {}
            source_summary = (
                {
                    "sha256": source["sha256"],
                    "start_s": source["start_s"],
                    "end_s": source["end_s"],
                }
                if source
                else None
            )
            manifest["cases"].append(
                {
                    "case_id": case["id"],
                    "title": annotation["title"],
                    "annotation_kind": annotation["annotation_kind"],
                    "annotation_review": annotation["review"],
                    "gold_eligible": annotation["review"]["gold_eligible"],
                    "media_sha256": case["media_sha256"],
                    "media_info": media_info,
                    "source": source_summary,
                    "events": annotation["events"],
                    "forbidden_events": annotation["forbidden_events"],
                    "contact_sheet": contact_sheet,
                    "frames": frame_rows,
                }
            )
            frames.clear()
        (temporary / "packet.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        (temporary / "index.html").write_text(_render_html(manifest), encoding="utf-8")
        if os.name == "nt":
            current_parent_identity = _directory_identity(output.parent)
        else:
            current_parent_info = os.fstat(parent_fd)
            current_parent_identity = (
                current_parent_info.st_dev,
                current_parent_info.st_ino,
            )
        if current_parent_identity != parent_identity:
            raise PacketError("证据包输出父目录在生成期间发生变化。")
        try:
            parent_path_info = os.lstat(output.parent)
        except OSError as exc:
            raise PacketError("证据包输出父目录在发布前不可访问。") from exc
        if (
            parent_path_info.st_dev,
            parent_path_info.st_ino,
        ) != parent_identity:
            raise PacketError("证据包输出父目录在生成期间发生变化。")
        _publish_noreplace(temporary, output, parent_fd=parent_fd)
        temporary = None
        return manifest
    except BaseException:
        if temporary is not None:
            shutil.rmtree(temporary, ignore_errors=True)
        raise
    finally:
        stack.close()
