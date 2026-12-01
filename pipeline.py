"""Unified entry point for image and video cleaning."""

from __future__ import annotations

import logging
from pathlib import Path

from . import constants
from .models import CleanRequest, CleanResult, MediaKind
from .qc import build_contact_sheet
from .repair import detect_media_kind, repair_image, repair_video
from .tools import ToolError

logger = logging.getLogger(__name__)


def clean_media(clean_request: CleanRequest) -> CleanResult:
    media_kind = detect_media_kind(clean_request.input_path)
    if media_kind == MediaKind.UNKNOWN:
        return CleanResult(
            ok=False,
            output_path=None,
            message="不支持的媒体后缀: %s" % clean_request.input_path.suffix,
            regions=clean_request.regions,
        )
    clean_request.output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        output_path = (
            repair_image(clean_request)
            if media_kind == MediaKind.IMAGE
            else repair_video(clean_request)
        )
        qc_path = _build_qc_if_requested(clean_request, output_path)
    except ToolError as error:
        logger.error("清理失败 path=%s error=%s", clean_request.input_path, error)
        return CleanResult(
            ok=False, output_path=None, message=str(error), regions=clean_request.regions
        )
    return CleanResult(
        ok=True,
        output_path=output_path,
        message="完成: %s" % media_kind.value,
        regions=clean_request.regions,
        qc_path=qc_path,
    )


def _build_qc_if_requested(clean_request: CleanRequest, output_path: Path) -> Path | None:
    if clean_request.qc_dir is None:
        return None
    qc_path = clean_request.qc_dir / (output_path.stem + "_qc.png")
    return build_contact_sheet(
        clean_request.input_path, output_path, qc_path, constants.QC_TIMESTAMPS
    )
