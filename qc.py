"""Contact sheet QC: before/after frames side by side at fixed timestamps."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Sequence

from . import constants
from .tools import ToolError

logger = logging.getLogger(__name__)


def build_contact_sheet(
    before_path: Path,
    after_path: Path,
    output_path: Path,
    timestamps: Sequence[float] = constants.QC_TIMESTAMPS,
) -> Path:
    import cv2
    from PIL import Image, ImageDraw

    before_frame_list = _read_frames(cv2, before_path, timestamps)
    after_frame_list = _read_frames(cv2, after_path, timestamps)
    if not before_frame_list or not after_frame_list:
        raise ToolError("QC 无法读取输入媒体")
    if len(before_frame_list) != len(after_frame_list):
        raise ToolError("QC 前后媒体帧数不一致，无法生成联系图")
    thumbnail_list: list[Image.Image] = []
    for before_frame, after_frame in zip(before_frame_list, after_frame_list):
        thumbnail_list.append(_to_thumbnail(before_frame))
        thumbnail_list.append(_to_thumbnail(after_frame))
    sheet = _compose_sheet(Image, ImageDraw, thumbnail_list, timestamps)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output_path)
    logger.info("QC 联系图已生成 path=%s", output_path)
    return output_path


def _read_frames(cv2_module, media_path: Path, timestamps: Sequence[float]) -> list:
    image = cv2_module.imread(str(media_path))
    if image is not None:
        return [image for _timestamp in timestamps]
    capture = cv2_module.VideoCapture(str(media_path))
    if not capture.isOpened():
        raise ToolError("无法读取媒体: %s" % media_path)
    frame_list: list = []
    for timestamp in timestamps:
        capture.set(
            cv2_module.CAP_PROP_POS_MSEC,
            timestamp * constants.MILLISECONDS_PER_SECOND,
        )
        ok, frame = capture.read()
        if ok:
            frame_list.append(frame)
            continue
        if frame_list:
            logger.warning("时间点 %.1fs 超出媒体时长，QC 复用最后一帧", timestamp)
            frame_list.append(frame_list[-1])
    capture.release()
    return frame_list


def _to_thumbnail(frame):
    from PIL import Image

    height, width = frame.shape[:2]
    thumb_height = max(int(height * constants.QC_THUMB_WIDTH / width), 1)
    rgb_frame = Image.fromarray(frame[:, :, ::-1])
    return rgb_frame.resize((constants.QC_THUMB_WIDTH, thumb_height))


def _compose_sheet(image_module, draw_module, thumbnail_list: list, timestamps: Sequence[float]):
    row_count = max(len(timestamps), 1)
    cell_height = max(thumbnail.height for thumbnail in thumbnail_list)
    cell_width = constants.QC_THUMB_WIDTH
    sheet_width = cell_width * 2 + constants.QC_GAP * 3
    row_height = cell_height + constants.QC_LABEL_HEIGHT + constants.QC_GAP
    sheet_height = row_height * row_count + constants.QC_GAP
    sheet = image_module.new(
        "RGB", (sheet_width, sheet_height), constants.QC_BACKGROUND_COLOR
    )
    draw = draw_module.Draw(sheet)
    for index, timestamp in enumerate(timestamps):
        top = constants.QC_GAP + index * row_height
        left_before = constants.QC_GAP
        left_after = constants.QC_GAP * 2 + cell_width
        sheet.paste(thumbnail_list[index * 2], (left_before, top + constants.QC_LABEL_HEIGHT))
        sheet.paste(thumbnail_list[index * 2 + 1], (left_after, top + constants.QC_LABEL_HEIGHT))
        label = "%.1fs  before" % timestamp
        after_label = "%.1fs  after" % timestamp
        draw.text((left_before, top), label, fill=constants.QC_LABEL_COLOR)
        draw.text((left_after, top), after_label, fill=constants.QC_LABEL_COLOR)
    return sheet
