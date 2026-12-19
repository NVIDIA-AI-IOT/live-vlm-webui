"""Server-attached USB sources use the existing remote preview and inference flow."""

import asyncio

import pytest
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

from live_vlm_webui import multi_camera, server
from live_vlm_webui.vlm_service import VLMService
from tests.integration import test_multi_camera as camera_tests
from tests.integration.test_retail_demo import preview
from tests.integration.test_temporal_api import wait_until

client = camera_tests.client
inference_api = camera_tests.inference_api
BASE = camera_tests.BASE


@pytest.fixture
def usb_sources(monkeypatch):
    tracks = []
    catalog = [{"device_id": f"video{i * 2}", "label": f"USB camera {i + 1}"} for i in range(4)]
    monkeypatch.setattr(multi_camera, "discover_usb_cameras", lambda: list(catalog))

    async def create(device_id):
        track = camera_tests.SyntheticCamera(brightness=40 + int(device_id[5:]) * 20)
        tracks.append(track)
        return track

    monkeypatch.setattr(multi_camera.USBVideoTrack, "create", staticmethod(create))
    return catalog, tracks


def usb_body(count=2, **kwargs):
    body = camera_tests.session_body(count, source="usb", **kwargs)
    for index, camera in enumerate(body["cameras"]):
        camera["usb_device_id"] = f"video{index * 2}"
    return body


async def test_usb_catalog_is_server_catalog(client, usb_sources):
    response = await client.get("/api/usb-cameras")
    assert response.status == 200
    assert (await response.json())["cameras"] == usb_sources[0]
    assert not usb_sources[1], "Listing devices must not start a camera"


async def test_browser_camera_infers_with_usb_present_without_consuming_return_video(
    client, usb_sources, inference_api, monkeypatch
):
    """Single camera displays the local stream while the server analyzes the upload."""
    defaults = VLMService("test-model", api_base=inference_api.api_base)
    monkeypatch.setattr(server, "vlm_service", defaults)
    peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    source = camera_tests.SyntheticCamera(brightness=60)
    peer.addTrack(source)
    try:
        await peer.setLocalDescription(await peer.createOffer())
        response = await client.post(
            "/offer",
            json={
                "type": "offer",
                "sdp": peer.localDescription.sdp,
                "stream_id": "browser-webcam",
                "local_ice": True,
            },
        )
        assert response.status == 200
        await peer.setRemoteDescription(RTCSessionDescription(**await response.json()))
        await asyncio.wait_for(inference_api.arrivals.get(), timeout=5)
        assert not usb_sources[1]
        assert list(client.app[server.SINGLE_PROCESSORS_KEY].values()) == ["browser-webcam"]
    finally:
        await peer.close()
        source.stop()
        await defaults.client.close()
    await wait_until(lambda: not server.pcs)
    assert not client.app[server.SINGLE_PROCESSORS_KEY]


@pytest.fixture
async def single_usb():
    peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    try:
        peer.addTransceiver("video", direction="recvonly")
        await peer.setLocalDescription(await peer.createOffer())
        yield peer, {
            "type": "offer",
            "sdp": peer.localDescription.sdp,
            "stream_id": "single-webcam",
            "usb_device_id": "video0",
        }
    finally:
        await peer.close()


async def test_single_usb_preview_inference_and_device_ownership(
    client, usb_sources, single_usb, inference_api, monkeypatch
):
    peer, offer = single_usb
    tracks = usb_sources[1]
    defaults = VLMService("test-model", api_base=inference_api.api_base)
    monkeypatch.setattr(server, "vlm_service", defaults)
    try:
        response = await client.post("/offer", json=offer)
        answer = await response.json()
        assert response.status == 200, answer
        await peer.setRemoteDescription(RTCSessionDescription(**answer))
        frame = await asyncio.wait_for(peer.getReceivers()[0].track.recv(), timeout=5)
        assert (frame.width, frame.height) == (64, 48)
        await asyncio.wait_for(inference_api.arrivals.get(), timeout=5)
        assert list(client.app[server.SINGLE_PROCESSORS_KEY].values()) == ["single-webcam"]
        # A second offer must not release the first owner's camera.
        assert (await client.post("/offer", json=offer)).status == 409
        assert (await client.post(BASE, json=usb_body())).status == 409
        assert len(tracks) == 1
        await peer.close()
        await wait_until(lambda: not server.pcs)
        assert tracks[0].readyState == "ended"
        assert not client.app[server.SINGLE_PROCESSORS_KEY]
        await camera_tests.create_session(client, usb_body())
        assert (await client.post("/offer", json=offer)).status == 409
        assert (await client.delete(f"{BASE}/test-session")).status == 200
    finally:
        await defaults.client.close()


async def test_single_usb_rejects_invalid_offers_before_open(client, usb_sources, single_usb):
    _, offer = single_usb
    for override in (
        {"usb_device_id": None},
        {"usb_device_id": "../video0"},
        {"usb_device_id": "video99"},
        {"rtsp_url": "rtsp://camera/stream"},
        {"sdp": offer["sdp"].replace("a=recvonly", "a=sendonly")},
    ):
        response = await client.post("/offer", json={**offer, **override})
        assert response.status == 400 and (await response.json())["error"]
    assert not usb_sources[1] and not server.pcs


async def test_single_usb_failed_open_can_retry_and_unplug_releases_peer(
    client, usb_sources, single_usb, monkeypatch
):
    _, offer = single_usb

    async def unavailable(_device_id):
        raise RuntimeError("USB device busy")

    with monkeypatch.context() as patch:
        patch.setattr(multi_camera.USBVideoTrack, "create", staticmethod(unavailable))
        response = await client.post("/offer", json=offer)
        assert response.status == 502 and "USB camera" in (await response.json())["error"]
    assert not server.pcs
    assert (await client.post("/offer", json=offer)).status == 200
    # aiortc ends the sender track on a device read failure, even if ICE remains active.
    processor = next(iter(client.app[server.SINGLE_PROCESSORS_KEY]))
    processor.stop()
    await wait_until(lambda: not server.pcs)
    assert usb_sources[1][0].readyState == "ended"
    assert not client.app[server.SINGLE_PROCESSORS_KEY]


@pytest.mark.parametrize("count", [2, 4])
async def test_usb_sources_infer_independently_and_stream_recvonly(
    client, usb_sources, inference_api, count
):
    body = usb_body(count, api_base=inference_api.api_base)
    created = await camera_tests.create_session(client, body)
    try:
        assert [c["usb_device_id"] for c in created["cameras"]] == [
            f"video{i * 2}" for i in range(count)
        ]
        ws = await client.ws_connect(f"{BASE}/test-session/ws")
        results = await camera_tests.receive_camera_results(ws, count)
        assert len({r["text"] for r in results.values()}) == count
        async with preview(client) as frame:
            assert frame.width == 64 and frame.height == 48
        await ws.close()
    finally:
        assert (await client.delete(f"{BASE}/test-session")).status == 200
    assert len(usb_sources[1]) == count
    assert all(track.readyState == "ended" for track in usb_sources[1])


@pytest.mark.parametrize(
    "device_id", [None, "", "/dev/video0", "../../etc/passwd", "video0\n", 0, "video99"]
)
async def test_usb_rejects_invalid_or_missing_devices_before_open(client, usb_sources, device_id):
    body = usb_body()
    body["cameras"][0]["usb_device_id"] = device_id
    response = await client.post(BASE, json=body)
    assert response.status == 400
    assert not usb_sources[1]
    assert not client.app[multi_camera.MULTI_CAMERA_KEY].sessions


async def test_usb_rejects_duplicate_device_in_one_session(client, usb_sources):
    body = usb_body()
    body["cameras"][1]["usb_device_id"] = "video0"
    response = await client.post(BASE, json=body)
    assert response.status == 400
    assert "different USB camera" in (await response.json())["error"]
    assert not usb_sources[1]


async def test_usb_rejects_device_field_on_browser_source(client, usb_sources):
    body = usb_body()
    body["cameras"][0]["source"] = "webrtc"
    assert (await client.post(BASE, json=body)).status == 400
    assert not usb_sources[1]


async def test_usb_device_ownership_released_after_stop(client, usb_sources):
    await camera_tests.create_session(client, usb_body())
    try:
        conflict = await client.post(BASE, json=usb_body(session_id="second"))
        assert conflict.status == 409
        assert len(usb_sources[1]) == 2
    finally:
        await client.delete(f"{BASE}/test-session")
    await camera_tests.create_session(client, usb_body(session_id="second"))
    assert (await client.delete(f"{BASE}/second")).status == 200
    assert len(usb_sources[1]) == 4
    assert all(track.readyState == "ended" for track in usb_sources[1])


async def test_failed_usb_open_cleans_partial_session_and_releases_devices(
    client, usb_sources, monkeypatch
):
    create = multi_camera.USBVideoTrack.create

    async def fail_second(device_id):
        if device_id == "video2":
            raise RuntimeError("Camera unplugged during open")
        return await create(device_id)

    monkeypatch.setattr(multi_camera.USBVideoTrack, "create", staticmethod(fail_second))
    response = await client.post(BASE, json=usb_body())
    assert response.status == 502
    assert "USB cameras" in await response.text()
    assert all(track.readyState == "ended" for track in usb_sources[1])
    assert not client.app[multi_camera.MULTI_CAMERA_KEY].sessions
    monkeypatch.setattr(multi_camera.USBVideoTrack, "create", staticmethod(create))
    await camera_tests.create_session(client, usb_body())
    await client.delete(f"{BASE}/test-session")


async def test_cancelled_usb_create_releases_opened_device(usb_sources, monkeypatch):
    manager = multi_camera.MultiCameraManager(lambda: None)
    entered = asyncio.Event()
    create = multi_camera.USBVideoTrack.create

    async def block_second(device_id):
        if device_id == "video2":
            entered.set()
            await asyncio.Future()
        return await create(device_id)

    monkeypatch.setattr(multi_camera.USBVideoTrack, "create", staticmethod(block_second))
    pending = asyncio.create_task(manager.create(usb_body()))
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert not manager.sessions
        assert all(track.readyState == "ended" for track in usb_sources[1])
    finally:
        await manager.close()
