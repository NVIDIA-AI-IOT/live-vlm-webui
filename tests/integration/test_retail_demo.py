"""The grid accepts live sources only. USB tests share the WebRTC preview helper."""

import asyncio
from contextlib import asynccontextmanager

import pytest
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import MediaStreamError

from tests.integration import test_multi_camera as camera_tests

client = camera_tests.client
BASE = camera_tests.BASE


@asynccontextmanager
async def preview(client, camera_id="camera-1"):
    peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    peer.addTransceiver("video", direction="recvonly")
    first_frame = asyncio.get_running_loop().create_future()
    readers = []

    @peer.on("track")
    def on_track(track):
        async def consume():
            try:
                while True:
                    frame = await track.recv()
                    if not first_frame.done():
                        first_frame.set_result(frame)
            except MediaStreamError:
                if not first_frame.done():
                    first_frame.set_exception(MediaStreamError("Preview closed before first frame"))

        readers.append(asyncio.create_task(consume()))

    try:
        await peer.setLocalDescription(await peer.createOffer())
        response = await client.post(
            f"{BASE}/test-session/cameras/{camera_id}/offer",
            json={"type": "offer", "sdp": peer.localDescription.sdp},
        )
        payload = await response.json()
        assert response.status == 200, payload
        await peer.setRemoteDescription(
            RTCSessionDescription(sdp=payload["sdp"], type=payload["type"])
        )
        yield await asyncio.wait_for(first_frame, timeout=5)
    finally:
        await peer.close()
        for reader in readers:
            reader.cancel()
        await asyncio.gather(*readers, return_exceptions=True)


async def test_grid_no_longer_advertises_recordings(client):
    assert (await client.get("/api/demo/videos")).status == 404
    page = await (await client.get("/multi-camera")).text()
    script = await (await client.get("/multi-camera.js")).text()
    assert 'value="demo"' not in page
    assert "Recorded store video" not in page
    assert "/api/demo/videos" not in script
    assert "source_url" not in script and "license_url" not in script


@pytest.mark.parametrize("field,value", [("source", "demo"), ("demo_id", "retired")])
async def test_reject_retired_sources(client, field, value):
    body = camera_tests.session_body()
    body["cameras"][0][field] = value
    assert (await client.post(BASE, json=body)).status == 400
