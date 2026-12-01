"""Command line interface: doctor, detect, clean, live, qc."""

from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import json
import logging
import shutil
import sys
import urllib.request
from pathlib import Path

from . import constants
from .detect import detect_static_regions
from .livephoto import find_live_pairs, process_live_pair, read_content_id
from .models import (
    BackendKind,
    CleanRequest,
    LivePhotoPair,
    Region,
    RepairMethod,
    ToolStatus,
)
from .pipeline import clean_media
from .qc import build_contact_sheet
from .tools import resolve_ffmpeg

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=constants.APP_NAME, description="统一去水印编排工具")
    command_parser = parser.add_subparsers(dest="command", required=True)

    command_parser.add_parser("doctor", help="检查本地依赖与后端可用性")

    detect_parser = command_parser.add_parser("detect", help="检测视频中位置固定的水印区域")
    detect_parser.add_argument("--video", required=True, type=Path)
    detect_parser.add_argument("--frames", type=int, default=constants.DETECT_FRAME_COUNT)
    detect_parser.add_argument("--global-diff", type=float, default=constants.DETECT_GLOBAL_DIFF_THRESHOLD)
    detect_parser.add_argument("--pixel-diff", type=float, default=constants.DETECT_PIXEL_DIFF_THRESHOLD)

    clean_parser = command_parser.add_parser("clean", help="处理图片或视频")
    clean_parser.add_argument("--input", required=True, type=Path)
    clean_parser.add_argument("--output", required=True, type=Path)
    clean_parser.add_argument("--box", action="append", default=[], metavar="X,Y,W,H[,START,END]")
    clean_parser.add_argument("--method", choices=constants.SUPPORTED_METHODS, default=constants.METHOD_AUTO)
    clean_parser.add_argument("--backend", choices=constants.SUPPORTED_BACKENDS, default=constants.BACKEND_AUTO)
    clean_parser.add_argument("--iopaint-url", default=constants.IOPAINT_DEFAULT_URL)
    clean_parser.add_argument("--propainter-cmd")
    clean_parser.add_argument("--qc-dir", type=Path)

    live_parser = command_parser.add_parser("live", help="处理 Live Photo 配对目录或指定配对")
    live_group = live_parser.add_mutually_exclusive_group(required=True)
    live_group.add_argument("--input-dir", type=Path)
    live_group.add_argument("--still", type=Path)
    live_parser.add_argument("--video", type=Path)
    live_parser.add_argument("--output-dir", required=True, type=Path)
    live_parser.add_argument("--still-box", action="append", default=[], metavar="X,Y,W,H")
    live_parser.add_argument("--video-box", action="append", default=[], metavar="X,Y,W,H[,START,END]")
    live_parser.add_argument("--method", choices=constants.SUPPORTED_METHODS, default=constants.METHOD_AUTO)
    live_parser.add_argument("--backend", choices=constants.SUPPORTED_BACKENDS, default=constants.BACKEND_AUTO)
    live_parser.add_argument("--iopaint-url", default=constants.IOPAINT_DEFAULT_URL)
    live_parser.add_argument("--propainter-cmd")

    qc_parser = command_parser.add_parser("qc", help="生成前后对比联系图")
    qc_parser.add_argument("--before", required=True, type=Path)
    qc_parser.add_argument("--after", required=True, type=Path)
    qc_parser.add_argument("--out", required=True, type=Path)
    qc_parser.add_argument("--timestamps", default=",".join(str(item) for item in constants.QC_TIMESTAMPS))
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format=constants.LOG_FORMAT)
    argument_list = sys.argv[1:] if argv is None else argv
    argument_namespace = build_parser().parse_args(argument_list)
    try:
        return _dispatch(argument_namespace)
    except Exception as error:
        logger.exception("命令执行失败: %s", error)
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
        return 1


def _dispatch(argument_namespace: argparse.Namespace) -> int:
    command_name = argument_namespace.command
    if command_name == "doctor":
        _print_json([dataclasses.asdict(status) for status in _doctor_status_list()])
        return 0
    if command_name == "detect":
        region_list = detect_static_regions(
            argument_namespace.video,
            argument_namespace.frames,
            argument_namespace.global_diff,
            argument_namespace.pixel_diff,
        )
        _print_json([dataclasses.asdict(region) for region in region_list])
        return 0
    if command_name == "clean":
        return _run_clean(argument_namespace)
    if command_name == "live":
        return _run_live(argument_namespace)
    if command_name == "qc":
        timestamp_list = [float(part) for part in argument_namespace.timestamps.split(",")]
        output_path = build_contact_sheet(
            argument_namespace.before, argument_namespace.after, argument_namespace.out, timestamp_list
        )
        _print_json({"ok": True, "qc_path": str(output_path)})
        return 0
    raise ValueError("未知命令: %s" % command_name)


def _run_clean(argument_namespace: argparse.Namespace) -> int:
    clean_request = CleanRequest(
        input_path=argument_namespace.input,
        output_path=argument_namespace.output,
        regions=Region.parse_boxes(argument_namespace.box),
        method=RepairMethod(argument_namespace.method),
        backend=BackendKind(argument_namespace.backend),
        iopaint_url=argument_namespace.iopaint_url,
        propainter_command=argument_namespace.propainter_cmd,
        qc_dir=argument_namespace.qc_dir,
    )
    clean_result = clean_media(clean_request)
    _print_json(dataclasses.asdict(clean_result))
    return 0 if clean_result.ok else 1


def _run_live(argument_namespace: argparse.Namespace) -> int:
    if argument_namespace.input_dir is not None:
        pair_list = find_live_pairs(argument_namespace.input_dir)
    else:
        if argument_namespace.video is None:
            raise ValueError("指定 --still 时必须同时指定 --video")
        pair_list = [
            LivePhotoPair(
                still_path=argument_namespace.still,
                video_path=argument_namespace.video,
                content_id=read_content_id(argument_namespace.still)
                or read_content_id(argument_namespace.video),
            )
        ]
    if not pair_list:
        raise ValueError("未找到 Live Photo 配对")
    still_region_list = Region.parse_boxes(argument_namespace.still_box)
    video_region_list = Region.parse_boxes(argument_namespace.video_box)
    live_result_list = []
    for pair in pair_list:
        live_result = process_live_pair(
            pair,
            argument_namespace.output_dir / pair.still_path.stem,
            still_region_list,
            video_region_list,
            RepairMethod(argument_namespace.method),
            BackendKind(argument_namespace.backend),
            argument_namespace.iopaint_url,
            argument_namespace.propainter_cmd,
        )
        live_result_list.append(dataclasses.asdict(live_result))
    _print_json(live_result_list)
    return 0


def _doctor_status_list() -> list[ToolStatus]:
    status_list: list[ToolStatus] = []
    for module_name in ("numpy", "cv2", "PIL", "imageio_ffmpeg"):
        available = importlib.util.find_spec(module_name) is not None
        status_list.append(ToolStatus(module_name, available, "Python 依赖"))
    try:
        ffmpeg_path = resolve_ffmpeg()
        status_list.append(ToolStatus("ffmpeg", True, ffmpeg_path))
    except Exception as error:
        logger.warning("ffmpeg 探测失败: %s", error)
        status_list.append(ToolStatus("ffmpeg", False, str(error)))
    try:
        urllib.request.urlopen(
            constants.IOPAINT_DEFAULT_URL, timeout=constants.IOPAINT_HEALTH_TIMEOUT
        ).close()
        status_list.append(ToolStatus("iopaint", True, constants.IOPAINT_DEFAULT_URL))
    except Exception as error:
        logger.warning("IOPaint 探测失败: %s", error)
        status_list.append(ToolStatus("iopaint", False, str(error)))
    propainter_path = shutil.which("propainter")
    status_list.append(
        ToolStatus("propainter", propainter_path is not None, propainter_path or "未安装，可用 --propainter-cmd 指定")
    )
    return status_list


def _print_json(payload) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    raise SystemExit(main())
