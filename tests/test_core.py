"""End-to-end checks with synthetic media. No external model download required."""

from pathlib import Path

import cv2
import numpy as np

from wmforge import constants
from wmforge.detect import detect_static_regions
from wmforge.livephoto import find_live_pairs, process_live_pair, read_content_id
from wmforge.models import BackendKind, CleanRequest, Region, RepairMethod
from wmforge.pipeline import clean_media
from wmforge.qc import build_contact_sheet
from wmforge.repair import repair_image

CONTENT_ID = "1B9A6F2E-4C3D-4E51-9A7B-0D2E3F4A5B6C"


def _write_video(video_path: Path, frame_count: int = 24) -> tuple[int, int]:
    width, height = 128, 96
    writer = cv2.VideoWriter(str(video_path), cv2.VideoWriter_fourcc(*"mp4v"), 12, (width, height))
    assert writer.isOpened()
    random_generator = np.random.default_rng(20261201)
    for frame_index in range(frame_count):
        frame = random_generator.integers(20, 120, (height, width, 3), dtype=np.uint8)
        cv2.rectangle(frame, (8, 8), (48, 20), (255, 255, 255), thickness=-1)
        writer.write(frame)
    writer.release()
    return width, height


def test_parse_boxes():
    region_list = Region.parse_boxes(["10,20,30,40", "1,2,3,4,5.5,8.0"])
    assert len(region_list) == 2
    assert region_list[0].width == 30
    assert region_list[1].start_sec == 5.5


def test_detect_static_region(tmp_path):
    video_path = tmp_path / "watermark.mp4"
    _write_video(video_path)
    region_list = detect_static_regions(video_path)
    assert region_list
    assert any(region.x <= 12 and region.y <= 12 for region in region_list)


def test_repair_image(tmp_path):
    image_path = tmp_path / "still.png"
    image = np.full((80, 100, 3), 90, dtype=np.uint8)
    cv2.rectangle(image, (10, 10), (40, 24), (255, 255, 255), thickness=-1)
    cv2.imwrite(str(image_path), image)
    output_path = tmp_path / "still_clean.png"
    clean_request = CleanRequest(
        input_path=image_path,
        output_path=output_path,
        regions=[Region(8, 8, 34, 18)],
        method=RepairMethod.TELEA,
        backend=BackendKind.LOCAL,
    )
    repaired_path = repair_image(clean_request)
    assert repaired_path.is_file()
    assert cv2.imread(str(repaired_path)).shape == image.shape


def test_clean_video_delogo(tmp_path):
    video_path = tmp_path / "clip.mp4"
    _write_video(video_path)
    output_path = tmp_path / "clip_clean.mp4"
    clean_request = CleanRequest(
        input_path=video_path,
        output_path=output_path,
        regions=[Region(8, 8, 40, 12)],
        method=RepairMethod.DELOGO,
        backend=BackendKind.LOCAL,
        qc_dir=tmp_path / "qc",
    )
    clean_result = clean_media(clean_request)
    assert clean_result.ok, clean_result.message
    assert output_path.is_file()
    assert clean_result.qc_path is not None and clean_result.qc_path.is_file()
    capture = cv2.VideoCapture(str(output_path))
    assert capture.isOpened()
    capture.release()


def test_live_pair_flow(tmp_path):
    still_path = tmp_path / "IMG_0001.jpg"
    video_path = tmp_path / "IMG_0001.mov"
    image = np.full((80, 100, 3), 80, dtype=np.uint8)
    cv2.rectangle(image, (10, 10), (40, 24), (255, 255, 255), thickness=-1)
    cv2.imwrite(str(still_path), image)
    still_path.write_bytes(still_path.read_bytes() + CONTENT_ID.encode())
    _write_video(video_path)
    video_path.write_bytes(CONTENT_ID.encode() + video_path.read_bytes())

    assert read_content_id(still_path) == CONTENT_ID.lower()
    assert read_content_id(video_path) == CONTENT_ID.lower()
    pair_list = find_live_pairs(tmp_path)
    assert len(pair_list) == 1
    pair = pair_list[0]
    assert pair.content_id == CONTENT_ID.lower()

    live_result = process_live_pair(
        pair,
        tmp_path / "out",
        [Region(8, 8, 34, 18)],
        [Region(8, 8, 40, 12)],
        RepairMethod.DELOGO,
        BackendKind.LOCAL,
        constants.IOPAINT_DEFAULT_URL,
        None,
    )
    assert live_result.still_output_path.is_file()
    assert live_result.video_output_path.is_file()
    assert live_result.content_id_before == CONTENT_ID.lower()
    assert live_result.content_id_after == CONTENT_ID.lower()
    assert cv2.imread(str(live_result.still_output_path)) is not None
    video_capture = cv2.VideoCapture(str(live_result.video_output_path))
    assert video_capture.isOpened()
    video_capture.release()


def test_contact_sheet(tmp_path):
    image_path = tmp_path / "a.jpg"
    cv2.imwrite(str(image_path), np.zeros((60, 80, 3), dtype=np.uint8))
    output_path = tmp_path / "qc.png"
    build_contact_sheet(image_path, image_path, output_path, (0.0, 1.0))
    assert output_path.is_file()
