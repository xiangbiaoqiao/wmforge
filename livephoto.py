"""Live Photo pairing: unpack HEIC/JPG + MOV, repair separately, keep ContentIdentifier."""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

from . import constants
from .models import (
    BackendKind,
    CleanRequest,
    LivePhotoPair,
    LivePhotoResult,
    Region,
    RepairMethod,
)
from .repair import repair_image, repair_video
from .tools import ToolError, run_command

logger = logging.getLogger(__name__)


def read_content_id(media_path: Path) -> str | None:
    with media_path.open("rb") as media_file:
        data = media_file.read(constants.CONTENT_ID_SEARCH_LIMIT)
    text = data.decode("latin-1")
    key_text = constants.QUICKTIME_UUID_KEY.decode("latin-1")
    key_position = text.find(key_text)
    search_text = text[key_position:] if key_position >= 0 else text
    match = re.search(constants.UUID_PATTERN, search_text)
    return match.group(0).lower() if match else None


def find_live_pairs(input_dir: Path) -> list[LivePhotoPair]:
    still_map: dict[str, Path] = {}
    video_map: dict[str, Path] = {}
    for media_path in sorted(input_dir.iterdir()):
        if not media_path.is_file():
            continue
        suffix = media_path.suffix.lower()
        if suffix in constants.LIVE_STILL_SUFFIXES:
            still_map.setdefault(media_path.stem, media_path)
        if suffix in constants.LIVE_VIDEO_SUFFIXES:
            video_map.setdefault(media_path.stem, media_path)
    pair_list: list[LivePhotoPair] = []
    for stem in sorted(still_map.keys() & video_map.keys()):
        still_path = still_map[stem]
        video_path = video_map[stem]
        pair_list.append(
            LivePhotoPair(
                still_path=still_path,
                video_path=video_path,
                content_id=read_content_id(still_path) or read_content_id(video_path),
            )
        )
    return pair_list


def process_live_pair(
    pair: LivePhotoPair,
    output_dir: Path,
    still_region_list: list[Region],
    video_region_list: list[Region],
    method: RepairMethod,
    backend: BackendKind,
    iopaint_url: str,
    propainter_command: str | None,
) -> LivePhotoResult:
    output_dir.mkdir(parents=True, exist_ok=True)
    warning_list: list[str] = []
    still_suffix = ".jpg" if pair.still_path.suffix.lower() in {".heic", ".heif"} else pair.still_path.suffix
    still_output_path = output_dir / (pair.still_path.stem + still_suffix)
    video_output_path = output_dir / pair.video_path.name

    still_request = CleanRequest(
        input_path=pair.still_path,
        output_path=still_output_path,
        regions=still_region_list,
        method=method,
        backend=backend,
        iopaint_url=iopaint_url,
        propainter_command=propainter_command,
    )
    repair_image(still_request)
    video_request = CleanRequest(
        input_path=pair.video_path,
        output_path=video_output_path,
        regions=video_region_list,
        method=method,
        backend=backend,
        iopaint_url=iopaint_url,
        propainter_command=propainter_command,
    )
    repair_video(video_request)

    _restore_content_id(pair.still_path, still_output_path, pair.content_id, warning_list)
    _restore_content_id(pair.video_path, video_output_path, pair.content_id, warning_list)
    content_id_after = read_content_id(video_output_path) or read_content_id(still_output_path)
    warning_list.extend(_build_pairing_warnings(pair, content_id_after))
    return LivePhotoResult(
        still_output_path=still_output_path,
        video_output_path=video_output_path,
        content_id_before=pair.content_id,
        content_id_after=content_id_after,
        warning_list=warning_list,
    )


def _restore_content_id(
    original_path: Path,
    output_path: Path,
    content_id: str | None,
    warning_list: list[str],
) -> None:
    if content_id is None or read_content_id(output_path) == content_id:
        return
    exiftool_path = shutil.which(constants.EXIFTOOL_COMMAND)
    if exiftool_path is None:
        _append_content_id(output_path, content_id)
        fallback_warning = (
            "exiftool 未安装，已将 ContentIdentifier 以原始字节追加；iOS 相册配对仍需 exiftool 写入 EXIF/QuickTime 标签"
        )
        if fallback_warning not in warning_list:
            warning_list.append(fallback_warning)
        return
    command_list = [
        exiftool_path,
        "-overwrite_original",
        constants.EXIFTOOL_TAGS_FROM,
        str(original_path),
        constants.EXIFTOOL_CONTENT_ID_TAG,
        constants.EXIFTOOL_QUICKTIME_TAG,
        str(output_path),
    ]
    try:
        run_command(command_list, constants.EXIFTOOL_TIMEOUT)
    except ToolError as error:
        logger.warning("exiftool 回填失败 path=%s error=%s", output_path, error)
        warning_list.append("exiftool 回填失败: %s" % error)
    if read_content_id(output_path) != content_id:
        _append_content_id(output_path, content_id)
        warning_list.append("exiftool 回填后未识别 ContentIdentifier，已追加原始字节")


def _append_content_id(output_path: Path, content_id: str) -> None:
    with output_path.open("ab") as output_file:
        output_file.write(content_id.encode("ascii"))


def _build_pairing_warnings(pair: LivePhotoPair, content_id_after: str | None) -> list[str]:
    warning_list: list[str] = []
    if pair.content_id is None:
        warning_list.append("原文件未找到 ContentIdentifier，按文件名配对；导入相册前请用 exiftool 补齐")
    if content_id_after is None:
        warning_list.append("输出文件未找到 ContentIdentifier，Live Photo 可能无法配对播放")
    if pair.content_id is not None and content_id_after != pair.content_id:
        warning_list.append(
            "ContentIdentifier 变化: %s -> %s" % (pair.content_id, content_id_after)
        )
    if pair.still_path.suffix.lower() in {".heic", ".heif"}:
        warning_list.append("HEIC 封面已转存为 JPG；原图 UUID 与 EXIF 需 exiftool 回填")
    return warning_list
