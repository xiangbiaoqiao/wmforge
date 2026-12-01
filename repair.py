"""Repair adapters: OpenCV Telea, IOPaint HTTP, FFmpeg delogo, optional ProPainter."""

from __future__ import annotations

import logging
import shlex
import urllib.error
import urllib.request
from pathlib import Path

from . import constants
from .models import BackendKind, CleanRequest, MediaKind, Region
from .tools import ToolError, resolve_ffmpeg, run_command

logger = logging.getLogger(__name__)


def detect_media_kind(media_path: Path) -> MediaKind:
    suffix = media_path.suffix.lower()
    if suffix in constants.IMAGE_SUFFIXES:
        return MediaKind.IMAGE
    if suffix in constants.VIDEO_SUFFIXES:
        return MediaKind.VIDEO
    return MediaKind.UNKNOWN


def repair_image(clean_request: CleanRequest) -> Path:
    if not clean_request.regions:
        raise ToolError("图片修复必须提供 --box 区域")
    if clean_request.backend == BackendKind.IOPAINT:
        return _repair_image_with_iopaint(clean_request)
    return _repair_image_with_opencv(clean_request)


def repair_video(clean_request: CleanRequest) -> Path:
    if not clean_request.regions:
        raise ToolError("视频修复必须提供 --box 区域或先用 detect 命令检测")
    if clean_request.backend == BackendKind.PROPAINTER:
        return _repair_video_with_propainter(clean_request)
    if any(region.end_sec is not None for region in clean_request.regions):
        return _repair_video_segmented(clean_request)
    return _encode_segment(clean_request, clean_request.output_path, 0.0, None)


def build_mask_image(mask_path: Path, region_list: list[Region], width: int, height: int) -> Path:
    import cv2
    import numpy as np

    mask = np.zeros((height, width), dtype="uint8")
    for region in region_list:
        left = max(region.x, 0)
        top = max(region.y, 0)
        right = min(region.x + region.width, width)
        bottom = min(region.y + region.height, height)
        if right > left and bottom > top:
            cv2.rectangle(mask, (left, top), (right, bottom), 255, thickness=-1)
    if not cv2.imwrite(str(mask_path), mask):
        raise ToolError("写 mask 失败: %s" % mask_path)
    return mask_path


def _repair_image_with_opencv(clean_request: CleanRequest) -> Path:
    import cv2

    image = cv2.imread(str(clean_request.input_path))
    if image is None:
        raise ToolError("无法读取图片: %s" % clean_request.input_path)
    height, width = image.shape[:2]
    mask_path = clean_request.output_path.with_name(
        clean_request.output_path.stem + "_mask.png"
    )
    build_mask_image(mask_path, clean_request.regions, width, height)
    mask = cv2.imread(str(mask_path), cv2.IMREAD_GRAYSCALE)
    repaired_image = cv2.inpaint(image, mask, constants.INPAINT_RADIUS, cv2.INPAINT_TELEA)
    if not cv2.imwrite(str(clean_request.output_path), repaired_image):
        raise ToolError("写图片失败: %s" % clean_request.output_path)
    mask_path.unlink(missing_ok=True)
    return clean_request.output_path


def _repair_image_with_iopaint(clean_request: CleanRequest) -> Path:
    import cv2

    import numpy as np

    image_bytes = clean_request.input_path.read_bytes()
    image = cv2.imdecode(np.frombuffer(image_bytes, dtype="uint8"), cv2.IMREAD_COLOR)
    if image is None:
        raise ToolError("无法解码图片: %s" % clean_request.input_path)
    height, width = image.shape[:2]
    mask_path = clean_request.output_path.with_name(
        clean_request.output_path.stem + "_mask.png"
    )
    build_mask_image(mask_path, clean_request.regions, width, height)
    response_bytes = _post_iopaint(
        clean_request.iopaint_url, image_bytes, mask_path.read_bytes()
    )
    clean_request.output_path.write_bytes(response_bytes)
    mask_path.unlink(missing_ok=True)
    return clean_request.output_path


def _post_iopaint(base_url: str, image_bytes: bytes, mask_bytes: bytes) -> bytes:
    boundary = "----wmforge-boundary"
    body = b""
    for field_name, payload, file_name in (
        ("image", image_bytes, "image.png"),
        ("mask", mask_bytes, "mask.png"),
    ):
        body += b"--" + boundary.encode() + b"\r\n"
        body += (
            b'Content-Disposition: form-data; name="'
            + field_name.encode()
            + b'"; filename="'
            + file_name.encode()
            + b'"\r\n'
        )
        body += b"Content-Type: application/octet-stream\r\n\r\n"
        body += payload + b"\r\n"
    body += b"--" + boundary.encode() + b"--\r\n"
    url = base_url.rstrip("/") + constants.IOPAINT_INPAINT_PATH
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary},
    )
    try:
        with urllib.request.urlopen(
            request, timeout=constants.IOPAINT_REQUEST_TIMEOUT
        ) as response:
            return response.read()
    except (urllib.error.URLError, TimeoutError) as error:
        logger.error("IOPaint 请求失败 url=%s error=%s", url, error)
        raise ToolError("IOPaint 请求失败: %s" % error) from error


def _repair_video_segmented(clean_request: CleanRequest) -> Path:
    import tempfile

    duration = _probe_duration(clean_request.input_path)
    boundary_list = _build_boundaries(clean_request.regions, duration)
    output_path = clean_request.output_path
    with tempfile.TemporaryDirectory(prefix="wmforge_segments_", dir=output_path.parent) as work_dir:
        work_path = Path(work_dir)
        segment_path_list: list[Path] = []
        for index in range(len(boundary_list) - 1):
            start_sec = boundary_list[index]
            end_sec = boundary_list[index + 1]
            active_region_list = [
                region
                for region in clean_request.regions
                if region.overlaps_interval(start_sec, end_sec)
            ]
            segment_path = work_path / ("%s%02d.mp4" % (constants.FFMPEG_SEGMENT_PREFIX, index))
            _encode_segment(
                clean_request, segment_path, start_sec, end_sec - start_sec, active_region_list
            )
            segment_path_list.append(segment_path)
        concat_path = work_path / constants.FFMPEG_CONCAT_LIST_NAME
        concat_path.write_text(
            "".join("file '%s'\n" % path.as_posix() for path in segment_path_list),
            encoding="utf-8",
        )
        _concat_segments(output_path, concat_path)
    return output_path


def _build_boundaries(region_list: list[Region], duration: float) -> list[float]:
    boundary_set = {0.0, duration}
    for region in region_list:
        if region.start_sec > 0.0:
            boundary_set.add(region.start_sec)
        if region.end_sec is not None and 0.0 < region.end_sec < duration:
            boundary_set.add(region.end_sec)
    return sorted(boundary_set)


def _encode_segment(
    clean_request: CleanRequest,
    output_path: Path,
    start_sec: float,
    duration_sec: float | None,
    region_list: list[Region] | None = None,
) -> Path:
    active_region_list = clean_request.regions if region_list is None else region_list
    ffmpeg_path = resolve_ffmpeg()
    command_list = [ffmpeg_path, "-y"]
    if start_sec > 0.0:
        command_list += ["-ss", "%s" % start_sec]
    command_list += ["-i", str(clean_request.input_path)]
    if duration_sec is not None:
        command_list += ["-t", "%s" % duration_sec]
    command_list += [
        "-map", "0:v:0", "-map", "0:a?",
        "-vf", _delogo_filter(active_region_list, clean_request.input_path),
        "-c:v", "libx264", "-crf", str(constants.FFMPEG_CRF), "-preset", constants.FFMPEG_PRESET,
        "-c:a", "aac",
        "-map_metadata", "0",
        "-movflags", constants.FFMPEG_METADATA_FLAG,
        str(output_path),
    ]
    run_command(command_list, constants.FFMPEG_ENCODE_TIMEOUT)
    return output_path


def _delogo_filter(region_list: list[Region], video_path: Path) -> str:
    if not region_list:
        return "null"
    video_width, video_height = _probe_video_size(video_path)
    filter_list: list[str] = []
    for region in region_list:
        width = min(max(region.width, constants.DELOGO_BAND * 2 + 2), video_width)
        height = min(max(region.height, constants.DELOGO_BAND * 2 + 2), video_height)
        x_pos = min(max(region.x, 0), video_width - width)
        y_pos = min(max(region.y, 0), video_height - height)
        filter_list.append(
            "delogo=x=%d:y=%d:w=%d:h=%d:show=0" % (x_pos, y_pos, width, height)
        )
    return ",".join(filter_list)


def _probe_video_size(video_path: Path) -> tuple[int, int]:
    import cv2

    capture = cv2.VideoCapture(str(video_path))
    width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
    capture.release()
    if width <= 0 or height <= 0:
        raise ToolError("无法读取视频尺寸: %s" % video_path)
    return width, height


def _probe_duration(video_path: Path) -> float:
    from .tools import probe_video_seconds

    return probe_video_seconds(video_path)


def _concat_segments(output_path: Path, concat_path: Path) -> Path:
    ffmpeg_path = resolve_ffmpeg()
    command_list = [
        ffmpeg_path, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_path),
        "-c", "copy", "-movflags", constants.FFMPEG_METADATA_FLAG, str(output_path),
    ]
    run_command(command_list, constants.FFMPEG_ENCODE_TIMEOUT)
    return output_path


def _repair_video_with_propainter(clean_request: CleanRequest) -> Path:
    if not clean_request.propainter_command:
        raise ToolError("ProPainter 后端需要提供 --propainter-cmd，且命令中含 {input} 和 {output}")
    video_width, video_height = _probe_video_size(clean_request.input_path)
    mask_path = clean_request.output_path.with_name(
        clean_request.output_path.stem + "_mask.png"
    )
    build_mask_image(mask_path, clean_request.regions, video_width, video_height)
    command_text = clean_request.propainter_command.format(
        input=str(clean_request.input_path),
        output=str(clean_request.output_path),
        mask=str(mask_path),
    )
    run_command(shlex.split(command_text), constants.FFMPEG_ENCODE_TIMEOUT)
    mask_path.unlink(missing_ok=True)
    return clean_request.output_path
