"""Typed data carriers. No bare dicts cross module boundaries."""

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import List, Optional, Sequence

from . import constants


class MediaKind(str, Enum):
    IMAGE = "image"
    VIDEO = "video"
    LIVE_PHOTO = "live_photo"
    UNKNOWN = "unknown"


class RepairMethod(str, Enum):
    AUTO = constants.METHOD_AUTO
    DELOGO = constants.METHOD_DELOGO
    TELEA = constants.METHOD_TELEA


class BackendKind(str, Enum):
    AUTO = constants.BACKEND_AUTO
    LOCAL = constants.BACKEND_LOCAL
    IOPAINT = constants.BACKEND_IOPAINT
    PROPAINTER = constants.BACKEND_PROPAINTER


@dataclass(frozen=True)
class Region:
    x: int
    y: int
    width: int
    height: int
    start_sec: float = 0.0
    end_sec: Optional[float] = None

    def overlaps_interval(self, start_sec: float, end_sec: float) -> bool:
        region_end = self.end_sec if self.end_sec is not None else float("inf")
        return self.start_sec < end_sec and start_sec < region_end

    @classmethod
    def parse_boxes(cls, box_args: Sequence[str]) -> List["Region"]:
        region_list: List[Region] = []
        for box_arg in box_args:
            part_list = [part.strip() for part in box_arg.split(",")]
            if len(part_list) not in (4, 6):
                raise ValueError("box 格式应为 x,y,w,h 或 x,y,w,h,start,end，收到: %s" % box_arg)
            try:
                x_pos, y_pos, width, height = (int(part) for part in part_list[:4])
                start_sec = float(part_list[4]) if len(part_list) == 6 else 0.0
                end_sec = float(part_list[5]) if len(part_list) == 6 else None
            except ValueError as error:
                raise ValueError("box 含非数字: %s" % box_arg) from error
            if width <= 0 or height <= 0:
                raise ValueError("box 宽高必须为正: %s" % box_arg)
            region_list.append(cls(x_pos, y_pos, width, height, start_sec, end_sec))
        return region_list


@dataclass
class CleanRequest:
    input_path: Path
    output_path: Path
    regions: List[Region] = field(default_factory=list)
    method: RepairMethod = RepairMethod.AUTO
    backend: BackendKind = BackendKind.AUTO
    iopaint_url: str = constants.IOPAINT_DEFAULT_URL
    propainter_command: Optional[str] = None
    qc_dir: Optional[Path] = None


@dataclass
class CleanResult:
    ok: bool
    output_path: Optional[Path]
    message: str
    regions: List[Region] = field(default_factory=list)
    qc_path: Optional[Path] = None


@dataclass(frozen=True)
class LivePhotoPair:
    still_path: Path
    video_path: Path
    content_id: Optional[str]


@dataclass(frozen=True)
class ToolStatus:
    name: str
    available: bool
    detail: str


@dataclass
class LivePhotoResult:
    still_output_path: Path
    video_output_path: Path
    content_id_before: Optional[str]
    content_id_after: Optional[str]
    warning_list: List[str] = field(default_factory=list)
