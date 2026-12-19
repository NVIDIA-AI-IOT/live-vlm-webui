"""Local track resizing is independent of the removed recording catalog."""

import hashlib

import av
import pytest

from live_vlm_webui.local_video_track import VIDEO_TIME_BASE, LocalVideoTrack
from tests.unit.test_local_video_track import write_video


async def test_smaller_playback_preserves_frame_order_timing_and_original_file(tmp_path):
    path = write_video(tmp_path / "native25.mkv", fps=25, frames=6, width=1280, height=720)
    original_digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with av.open(str(path)) as container:
        source_trace = [
            int(frame.to_ndarray(format="bgr24").mean()) for frame in container.decode(video=0)
        ]
    assert len(set(source_trace)) == 6
    traces = []
    for width, height in [(960, 540), (640, 360)]:
        track = await LocalVideoTrack.create(path, max_width=width, max_height=height)
        try:
            frames = [await track.recv() for _ in range(10)]
            assert all((frame.width, frame.height) == (width, height) for frame in frames)
            assert all(frame.time_base == VIDEO_TIME_BASE for frame in frames)
            assert [frame.pts for frame in frames] == [index * 3600 for index in range(10)]
            assert track.loop_count == 1
            trace = [int(frame.to_ndarray(format="bgr24").mean()) for frame in frames]
            assert all(
                abs(value - source_trace[index % 6]) <= 1 for index, value in enumerate(trace)
            )
            traces.append(trace)
        finally:
            await track.aclose()
    assert traces[0] == traces[1]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == original_digest


@pytest.mark.parametrize(
    "size,expected",
    [((1280, 720), (640, 360)), ((720, 1280), (202, 360)), ((320, 180), (320, 180))],
)
async def test_smaller_bound_preserves_aspect_and_does_not_upscale(tmp_path, size, expected):
    track = await LocalVideoTrack.create(
        write_video(tmp_path / "aspect.mkv", fps=25, frames=1, width=size[0], height=size[1]),
        max_width=640,
        max_height=360,
    )
    try:
        frame = await track.recv()
        assert (frame.width, frame.height) == expected
        assert abs(frame.width / frame.height - size[0] / size[1]) < 0.005
        assert frame.pts == 0
    finally:
        await track.aclose()
