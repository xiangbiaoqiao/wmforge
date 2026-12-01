"""External tool discovery and subprocess execution."""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

from . import constants

logger = logging.getLogger(__name__)


class ToolError(RuntimeError):
    """Raised when an external tool is missing or exits with failure."""


def tail_text(text: str) -> str:
    detail = (text or "").strip()
    if len(detail) <= constants.MAX_ERROR_DETAIL_CHARS:
        return detail
    return detail[-constants.MAX_ERROR_DETAIL_CHARS:]


def resolve_ffmpeg() -> str:
    try:
        import imageio_ffmpeg

        ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
        if Path(ffmpeg_path).is_file():
            return ffmpeg_path
        logger.warning("imageio-ffmpeg 返回的路径不存在: %s", ffmpeg_path)
    except ImportError as error:
        logger.warning("imageio-ffmpeg 不可用，尝试系统 PATH: %s", error)
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg is None:
        raise ToolError("未找到 ffmpeg：请 pip install imageio-ffmpeg 或把 ffmpeg 加入 PATH")
    return system_ffmpeg


def run_command(command_list: list[str], timeout_seconds: int) -> str:
    logger.info("执行: %s", " ".join(command_list))
    try:
        completed = subprocess.run(
            command_list,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        logger.error("命令超时 cmd=%s timeout=%s", command_list[0], timeout_seconds)
        raise ToolError("命令超时: %s" % command_list[0]) from error
    if completed.returncode != 0:
        detail = tail_text(completed.stderr or completed.stdout)
        logger.error("命令失败 exit=%s cmd=%s detail=%s", completed.returncode, command_list, detail)
        raise ToolError("命令失败 (%s): %s" % (command_list[0], detail))
    return completed.stdout


def probe_video_seconds(video_path: Path) -> float:
    try:
        import imageio_ffmpeg

        _frame_count, seconds = imageio_ffmpeg.count_frames_and_secs(str(video_path))
        return float(seconds)
    except Exception as error:
        logger.warning("读取视频时长失败 path=%s error=%s，回退用 ffmpeg", video_path, error)
    ffmpeg_path = resolve_ffmpeg()
    output = subprocess.run(
        [ffmpeg_path, "-i", str(video_path)],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    ).stderr
    for line in output.splitlines():
        if "Duration:" in line:
            time_text = line.split("Duration:")[1].split(",")[0].strip()
            hour_text, minute_text, second_text = time_text.split(":")
            return (
                int(hour_text) * constants.SECONDS_PER_HOUR
                + int(minute_text) * constants.SECONDS_PER_MINUTE
                + float(second_text)
            )
    raise ToolError("无法读取视频时长: %s" % video_path)
