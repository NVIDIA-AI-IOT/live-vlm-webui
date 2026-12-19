#!/usr/bin/env python3
"""Check single-camera source selection and kiosk hooks with an offline mocked browser.

Run: python tests/e2e/check_single_kiosk_ui.py
Requires Playwright and Chromium. No model, GPU, or physical camera is used.
"""

import asyncio
import json
import mimetypes
from pathlib import Path
from urllib.parse import urlparse

from playwright.async_api import async_playwright

STATIC = Path(__file__).resolve().parents[2] / "src/live_vlm_webui/static"
CONFIG = {
    "type": "server_config",
    "model": "kiosk-cosmos",
    "api_base": "http://127.0.0.1:8012/v1",
    "backend": "edgellm",
    "prompt": "Describe the kiosk camera.",
    "max_tokens": 48,
    "process_every": 25,
    "temporal": {"enabled": True, "window_seconds": 2, "sample_fps": 2},
}
RESPONSE = 'Observed <img src=x onerror="window.injected=true"> safely.'
MOCK = r"""
window.__sockets = []; window.__sent = []; window.__mediaRequests = [];
window.__enumerated = false;
class MockSocket {
  static OPEN = 1;
  constructor() {
    this.readyState = 0; window.__sockets.push(this);
    setTimeout(() => {
      this.readyState = 1; this.onopen?.({});
      setTimeout(() => this.emit(window.__serverConfig), 5);
    }, 5);
  }
  emit(data) { this.onmessage?.({data: JSON.stringify(data)}); }
  send(data) { window.__sent.push(JSON.parse(data)); }
  close() { this.readyState = 3; this.onclose?.({}); }
}
window.WebSocket = MockSocket;
function cameraStream(color) {
  const canvas = document.createElement('canvas');
  canvas.width = 160;
  canvas.height = 120;
  const stream = canvas.captureStream(10);
  const context = canvas.getContext('2d');
  context.fillStyle = color;
  context.fillRect(0, 0, canvas.width, canvas.height);
  return stream;
}
class MockPeer extends EventTarget {
  constructor() {
    super();
    this.transceivers = [];
    this.senders = [];
    this.iceGatheringState = 'new';
    window.__lastPeer = this;
  }
  addTrack(track) {
    const sender = {track, async replaceTrack(next) { this.track = next; }};
    this.senders.push(sender);
    return sender;
  }
  getSenders() { return this.senders; }
  addTransceiver(kind, {direction}) { this.transceivers.push({kind, direction}); }
  async createOffer() { return {type: 'offer', sdp: 'mock-offer\r\n'}; }
  async setLocalDescription(value) {
    this.localDescription = value;
    this.iceGatheringState = 'gathering';
    setTimeout(() => {
      const candidate = 'a=candidate:1 1 UDP 2130706431 192.0.2.1 5000 typ host\r\n';
      this.localDescription = {...value, sdp: value.sdp + candidate};
      this.iceGatheringState = 'complete';
      this.dispatchEvent(new Event('icegatheringstatechange'));
    }, 40);
  }
  async setRemoteDescription() {
    this.iceConnectionState = 'connected';
    this.connectionState = 'connected';
    // The server returns a video track even when the browser sent its own.
    this.preview = cameraStream('green');
    this.ontrack?.({track: this.preview.getVideoTracks()[0], streams: [this.preview]});
    this.dispatchEvent(new Event('connectionstatechange'));
    this.onconnectionstatechange?.();
  }
  close() {
    this.preview?.getTracks().forEach(track => track.stop());
    this.iceConnectionState = this.connectionState = 'closed';
  }
}
window.RTCPeerConnection = MockPeer;
window.RTCSessionDescription = class { constructor(value) { Object.assign(this, value); } };
const mockBrowser = new URLSearchParams(location.search).get('mockBrowser');
Object.defineProperty(navigator, 'mediaDevices', {value: mockBrowser === 'absent' ? undefined : {
  async getUserMedia(constraints) {
    window.__mediaRequests.push(constraints);
    if (window.__cameraBusy) throw new DOMException('Camera is busy', 'NotReadableError');
    if (window.__mediaRequests.length === 1) {
      await new Promise(resolve => setTimeout(resolve, 150));
    }
    const id = constraints.video?.deviceId?.exact;
    return cameraStream(id === 'front' ? 'red' : 'blue');
  },
  async enumerateDevices() {
    window.__enumerated = true;
    if (mockBrowser === 'denied') throw new DOMException('Blocked', 'NotAllowedError');
    if (mockBrowser === 'locked' && !window.__mediaRequests.length) {
      return [{kind: 'videoinput', deviceId: '', label: ''}];
    }
    return [
      {kind: 'videoinput', deviceId: 'usb-kiosk', label: 'Kiosk camera'},
      {kind: 'videoinput', deviceId: 'front', label: 'Front camera'},
    ];
  },
  addEventListener() {},
}});
"""


async def main():
    checks = []
    state = {"offers": [], "discoveries": [], "enumerated_on_offer": []}
    usb_catalog = [{"device_id": "video0", "label": "Server webcam"}]
    errors = []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=True, args=["--no-sandbox", "--disable-gpu"]
        )
        context = await browser.new_context()
        await context.add_init_script("window.__serverConfig = " + json.dumps(CONFIG) + ";" + MOCK)
        page = await context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))

        async def route(request):
            url = urlparse(request.request.url)
            path = url.path
            if url.hostname != "127.0.0.1":
                # Upstream's icon and markdown CDNs are optional in kiosk mode.
                return await request.fulfill(body="", content_type="application/javascript")
            if path in ("/models", "/detect-services"):
                state["discoveries"].append(path)
                return await request.fulfill(
                    json={
                        "configured_model": CONFIG["model"],
                        "api_base": CONFIG["api_base"],
                        "backend": "edgellm",
                        "models": [{"id": CONFIG["model"], "current": True}],
                    }
                )
            if path == "/api/usb-cameras":
                return await request.fulfill(json={"cameras": usb_catalog})
            if path == "/offer":
                state["offers"].append(request.request.post_data_json)
                state["enumerated_on_offer"].append(await page.evaluate("window.__enumerated"))
                return await request.fulfill(json={"type": "answer", "sdp": "mock-answer"})
            asset = STATIC / ("index.html" if path == "/" else path.lstrip("/"))
            if asset.is_file():
                return await request.fulfill(
                    path=asset,
                    content_type=mimetypes.guess_type(str(asset))[0] or "application/octet-stream",
                )
            return await request.fulfill(status=404, body="Mock route unavailable")

        await context.route("**/*", route)
        await page.goto("http://127.0.0.1:18766/?autostart=1")
        await page.wait_for_function("isAnalysisRunning")
        assert len(state["offers"]) == 1
        assert state["enumerated_on_offer"] == [True]
        assert state["offers"][0]["temporal"] == CONFIG["temporal"]
        assert "usb_device_id" not in state["offers"][0]
        assert await page.locator("#cameraSelect").input_value() == "webrtc:usb-kiosk"
        assert state["discoveries"] == []
        assert await page.locator("#modelSelect").input_value() == CONFIG["model"]
        assert await page.locator("#apiBaseUrl").input_value() == CONFIG["api_base"]
        assert await page.locator("#promptText").input_value() == CONFIG["prompt"]
        assert await page.locator("#maxTokens").input_value() == str(CONFIG["max_tokens"])
        assert await page.locator("#processEvery").input_value() == str(CONFIG["process_every"])
        assert not any(
            message["type"] in ("update_model", "update_prompt", "update_processing")
            for message in await page.evaluate("window.__sent")
        )
        checks.append("autostart waits for enumeration and preserves server inference defaults")

        await page.evaluate("Promise.all([start(), start()])")
        await page.evaluate("window.__sockets[0].emit(window.__serverConfig)")
        assert len(state["offers"]) == 1
        checks.append("duplicate starts and repeated configuration do not create extra peers")

        await page.evaluate(
            "text => window.__sockets[0].emit({type:'vlm_response', text, "
            "metrics:{last_request_succeeded:true,total_inferences:1}})",
            RESPONSE,
        )
        assert await page.locator("#resultTextContent").text_content() == RESPONSE
        assert await page.locator("#resultTextContent img").count() == 0
        assert await page.evaluate("window.injected") is None
        checks.append("offline CDN fallbacks render model text safely")

        original_stream = await page.evaluate("streamId")
        await page.locator("#stopBtn").click()
        assert not await page.evaluate("isAnalysisRunning")
        assert len(state["offers"]) == 1
        await page.evaluate("window.__sockets[0].close()")
        await page.wait_for_function("old => streamId !== old", arg=original_stream)
        await page.wait_for_function("isAnalysisRunning")
        assert len(state["offers"]) == 2
        checks.append("upstream websocket reconnection reloads and restarts the kiosk")

        manual_url = "http://127.0.0.1:18766/"
        await page.goto(manual_url)
        await page.wait_for_function("websocket && websocket.readyState === WebSocket.OPEN")
        await page.wait_for_function("window.__enumerated")
        await page.wait_for_function("videoUnderstanding.value === 'temporal'")
        assert not await page.evaluate("isAnalysisRunning")
        assert await page.evaluate("peerConnection") is None
        assert len(state["offers"]) == 2
        assert "/models" in state["discoveries"]
        assert await page.locator("#videoUnderstanding").input_value() == "temporal"
        assert await page.locator("#temporalWindow").input_value() == "2"
        checks.append("normal single-camera URL remains manual with existing temporal controls")

        picker = page.locator("#cameraSelect")
        usb = picker.locator('option[value="usb:video0"]')
        local = picker.locator('option[value="webrtc:usb-kiosk"]')
        assert (await usb.text_content()).startswith("Jetson USB · Server webcam")
        assert await local.text_content() == "Kiosk camera"
        assert await page.evaluate("window.__mediaRequests") == []
        checks.append("Webcam lists browser and Jetson cameras without opening a local camera")

        async def check_browser_preview():
            assert await page.evaluate(
                """() => {
                    const [sender] = peerConnection.getSenders();
                    return sender?.track.kind === 'video' && sender.track.readyState === 'live'
                        && videoElement.srcObject === localStream
                        && videoElement.srcObject !== peerConnection.preview
                        && sender.track === localStream.getVideoTracks()[0];
                }"""
            )

        async def check_cycle(**source):
            count = len(state["offers"])
            await page.locator("#startBtn").click()
            await page.wait_for_function("isAnalysisRunning && !isAnalysisStarting")
            assert len(state["offers"]) == count + 1
            offer = state["offers"][-1]
            assert offer["stream_id"] == await page.evaluate("streamId")
            assert offer["temporal"] == CONFIG["temporal"]
            source_keys = ("usb_device_id", "rtsp_url")
            assert {key: offer[key] for key in source_keys if key in offer} == source
            if source:
                assert await page.evaluate("window.__lastPeer.transceivers") == [
                    {"kind": "video", "direction": "recvonly"}
                ]
                assert await page.evaluate("videoElement.srcObject === window.__lastPeer.preview")
                assert await page.evaluate("window.__mediaRequests") == []
            else:
                assert "a=candidate:" in offer["sdp"]
                await check_browser_preview()
            await page.locator("#stopBtn").click()
            await page.wait_for_function("!isAnalysisRunning && !peerConnection")
            assert await page.evaluate("window.__lastPeer.iceConnectionState") == "closed"
            assert await page.evaluate("videoElement.srcObject") is None

        await picker.select_option("usb:video0")
        await check_cycle(usb_device_id="video0")
        assert await picker.input_value() == "usb:video0"
        await check_cycle(usb_device_id="video0")
        checks.append("Jetson USB receives a preview, stops and reopens without local capture")

        await page.locator('.input-source-tab[data-source="rtsp"]').click()
        rtsp_url = "rtsp://camera.invalid/stream"
        await page.locator("#rtspUrl").fill(rtsp_url)
        await check_cycle(rtsp_url=rtsp_url)
        await page.locator('.input-source-tab[data-source="webcam"]').click()
        await picker.select_option("webrtc:usb-kiosk")
        await check_cycle()
        requests = await page.evaluate("window.__mediaRequests")
        assert len(requests) == 1 and requests[0]["video"]["deviceId"]["exact"] == "usb-kiosk"
        checks.append("RTSP and browser capture still work after USB with separate source settings")

        count = len(state["offers"])
        await page.evaluate("window.__cameraBusy = true")
        await page.locator("#startBtn").click()
        await page.wait_for_function("!isAnalysisStarting")
        assert not await page.evaluate("isAnalysisRunning")
        assert len(state["offers"]) == count
        assert await usb.is_enabled()
        assert await page.locator("#startBtn").is_enabled()
        hint = await page.locator("#cameraHint").inner_text()
        assert any(
            word in hint.lower()
            for word in ("busy", "in use", "already using", "unavailable", "could not open")
        ), hint

        await page.evaluate("window.__cameraBusy = false")
        await page.locator("#startBtn").click()
        await page.wait_for_function("isAnalysisRunning && !isAnalysisStarting")
        assert len(state["offers"]) == count + 1
        assert "a=candidate:" in state["offers"][-1]["sdp"]
        assert await page.locator("#cameraHint").inner_text() != hint
        await check_browser_preview()
        checks.append("a busy browser camera reports an inline error and retries with ICE ready")

        await page.evaluate("window.__firstTrack = localStream.getVideoTracks()[0]")
        await picker.select_option("webrtc:front")
        await page.wait_for_function(
            "!cameraSelect.disabled && window.__firstTrack.readyState === 'ended'"
        )
        assert len(state["offers"]) == count + 1
        assert await page.evaluate("window.__mediaRequests.at(-1).video.deviceId.exact") == "front"
        await check_browser_preview()
        await page.locator("#stopBtn").click()
        assert await page.evaluate("window.__lastPeer.getSenders()[0].track.readyState") == "ended"
        checks.append("switching cameras preserves the local preview and replaces the sender track")

        await page.goto(manual_url + "?mockBrowser=absent")
        await page.wait_for_function("videoUnderstanding.value === 'temporal'")
        await picker.select_option("usb:video0")
        await check_cycle(usb_device_id="video0")
        checks.append("Jetson USB works without browser media APIs")

        await page.goto(manual_url + "?mockBrowser=locked")
        await picker.select_option("usb:video0")
        assert await page.evaluate("window.__mediaRequests") == []
        await page.locator("#enableBrowserCameras").click()
        assert await local.text_content() == "Kiosk camera"
        assert await picker.input_value() == "usb:video0"
        checks.append("granting local camera access preserves the selected Jetson camera")

        usb_catalog.clear()
        await page.evaluate("refreshUsbCameras()")
        assert await picker.input_value() == "usb:video0"
        assert await usb.is_disabled()
        assert await page.locator("#startBtn").is_disabled()
        usb_catalog.append({"device_id": "video0", "label": "Server webcam"})
        await page.evaluate("refreshUsbCameras()")
        assert await picker.input_value() == "usb:video0"
        assert await page.locator("#startBtn").is_enabled()
        checks.append("unplug and reconnect never silently switch to a browser camera")

        await page.goto(manual_url + "?mockBrowser=denied")
        await page.wait_for_function("videoUnderstanding.value === 'temporal'")
        await picker.select_option("usb:video0")
        await check_cycle(usb_device_id="video0")
        checks.append("denying local camera access still allows direct USB capture")
        assert not errors, errors
        await browser.close()
    print(json.dumps({"checks": checks, "page_errors": errors}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
