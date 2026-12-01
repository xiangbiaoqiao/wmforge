"""Heuristic static-region detection. Explicit --box always wins."""

from __future__ import annotations

import logging
from pathlib import Path

from . import constants
from .models import Region
from .tools import ToolError

logger = logging.getLogger(__name__)


def detect_static_regions(
    video_path: Path,
    frame_count: int = constants.DETECT_FRAME_COUNT,
    global_diff_threshold: float = constants.DETECT_GLOBAL_DIFF_THRESHOLD,
    pixel_diff_threshold: float = constants.DETECT_PIXEL_DIFF_THRESHOLD,
) -> list[Region]:
    import cv2
    import numpy as np

    frame_list = _sample_frames(video_path, frame_count)
    if len(frame_list) < constants.DETECT_MIN_FRAME_PAIRS:
        raise ToolError("视频帧不足，无法检测静态水印: %s" % video_path)
    gray_list = [cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) for frame in frame_list]
    diff_score = _build_diff_score(cv2, np, gray_list, global_diff_threshold)
    if diff_score is None:
        logger.warning("画面变化不足，检测跳过；请用 --box 明确指定水印位置")
        return []
    height, width = gray_list[0].shape
    region_list = _mask_to_regions(cv2, diff_score, pixel_diff_threshold, width, height)
    logger.info("检测完成 path=%s region_count=%s", video_path, len(region_list))
    return region_list


def _sample_frames(video_path: Path, frame_count: int) -> list:
    import cv2

    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise ToolError("无法打开视频: %s" % video_path)
    frame_list: list = []
    total_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    position_list = (
        [int(round(index * (total_frames - 1) / (frame_count - 1))) for index in range(frame_count)]
        if total_frames > 1 and frame_count > 1
        else list(range(frame_count))
    )
    for position in position_list:
        capture.set(cv2.CAP_PROP_POS_FRAMES, position)
        ok, frame = capture.read()
        if ok:
            frame_list.append(frame)
        if len(frame_list) >= frame_count:
            break
    capture.release()
    return frame_list


def _build_diff_score(cv2_module, np_module, gray_list: list, threshold: float):
    diff_score = None
    pair_count = 0
    for index in range(len(gray_list) - 1):
        frame_diff = cv2_module.absdiff(gray_list[index], gray_list[index + 1])
        if float(np_module.mean(frame_diff)) < threshold:
            continue
        diff_score = frame_diff if diff_score is None else np_module.maximum(diff_score, frame_diff)
        pair_count += 1
    if pair_count < constants.DETECT_MIN_FRAME_PAIRS:
        return None
    return diff_score


def _mask_to_regions(cv2_module, diff_score, pixel_threshold, width, height) -> list[Region]:
    raw_mask = (diff_score < pixel_threshold).astype("uint8") * 255
    kernel_size = constants.DETECT_MORPH_KERNEL_SIZE
    kernel = cv2_module.getStructuringElement(
        cv2_module.MORPH_ELLIPSE, (kernel_size, kernel_size)
    )
    closed_mask = cv2_module.morphologyEx(raw_mask, cv2_module.MORPH_CLOSE, kernel)
    component_count, _labels, stats, _centers = cv2_module.connectedComponentsWithStats(closed_mask)
    region_list: list[Region] = []
    for component_index in range(1, component_count):
        x_pos, y_pos, region_width, region_height, area = stats[component_index]
        area_ratio = float(area) / float(width * height)
        if area_ratio < constants.DETECT_MIN_AREA_RATIO:
            continue
        if area_ratio > constants.DETECT_MAX_AREA_RATIO:
            continue
        region_list.append(
            _padded_region(x_pos, y_pos, region_width, region_height, width, height)
        )
    region_list.sort(key=lambda region: region.width * region.height, reverse=True)
    return region_list[: constants.DETECT_MAX_REGION_COUNT]


def _padded_region(x_pos, y_pos, region_width, region_height, width, height) -> Region:
    padding = max(int(max(region_width, region_height) * constants.DETECT_PADDING_RATIO), 1)
    left = max(int(x_pos) - padding, 0)
    top = max(int(y_pos) - padding, 0)
    right = min(int(x_pos + region_width) + padding, width)
    bottom = min(int(y_pos + region_height) + padding, height)
    return Region(left, top, right - left, bottom - top)
