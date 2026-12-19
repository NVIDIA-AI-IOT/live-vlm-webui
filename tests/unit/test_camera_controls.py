"""Per-camera reasoning controls and opt-in JSON diagnostics."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from openai import AsyncOpenAI
from PIL import Image

from live_vlm_webui import vlm_service
from live_vlm_webui.multi_camera import MultiCameraManager, validate_vlm
from live_vlm_webui.vlm_service import VLMService


@pytest.fixture
async def requests(monkeypatch):
    bodies = []
    clients = []

    def complete(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "model": "gemma-4-E2B-it",
                "id": "completion-1",
                "object": "chat.completion",
                "created": 0,
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "Blue circle",
                            "reasoning_content": "private trace",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 50, "completion_tokens": 3, "total_tokens": 53},
            },
        )

    def factory(**kwargs):
        client = AsyncOpenAI(
            **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(complete))
        )
        clients.append(client)
        return client

    monkeypatch.setattr(vlm_service, "AsyncOpenAI", factory)
    yield bodies
    for client in clients:
        await client.close()


@pytest.mark.parametrize("effort", ["", "none", "low", "medium", "high"])
async def test_local_gemma_request_controls(requests, effort):
    service = VLMService("gemma-4-E2B-it", reasoning_effort=effort)
    frame = Image.new("RGB", (16, 16))
    await service.process_frame(frame)
    await service.process_video([frame, frame], [0, 0.5])
    assert len(requests) == 2
    assert not service.debug_payloads
    for body in requests:
        if effort:
            assert body["reasoning_effort"] == effort
            assert body["chat_template_kwargs"]["enable_thinking"] is (effort != "none")
        else:
            assert "reasoning_effort" not in body
            assert "chat_template_kwargs" not in body


async def test_other_providers_receive_only_standard_effort(requests):
    service = VLMService(
        "gemma-4-E2B-it", api_base="https://models.example.org/v1", reasoning_effort="medium"
    )
    await service.process_frame(Image.new("RGB", (8, 8)))
    assert requests[0]["reasoning_effort"] == "medium"
    assert "chat_template_kwargs" not in requests[0]


@pytest.mark.parametrize(
    "invalid",
    [
        {"debug_request": 1},
        {"debug_response": "true"},
        {"reasoning_effort": "on"},
        {"reasoning_effort": True},
        {"reasoning_effort": None},
    ],
)
def test_invalid_controls(invalid):
    with pytest.raises(ValueError):
        validate_vlm(invalid)


async def test_debug_events_are_scoped_and_redacted(requests):
    manager = MultiCameraManager(lambda: None)
    session = await manager.create(
        {
            "vlm": {
                "model": "gemma-4-E2B-it",
                "api_key": "real-key",
                "debug_request": True,
                "reasoning_effort": "none",
            },
            "cameras": [
                {"camera_id": "front"},
                {"camera_id": "rear", "vlm": {"debug_request": False, "debug_response": True}},
            ],
        }
    )
    events = asyncio.Queue()
    session.subscribers.add(events)
    try:
        frame = Image.new("RGB", (24, 24))
        front = session.cameras["front"].service
        rear = session.cameras["rear"].service
        await front.process_video([frame, frame], [0, 1], "real-key rtsp://user:pw@cam")
        await rear.process_frame(frame)
        results = {}
        while not events.empty():
            event = events.get_nowait()
            if event["type"] == "vlm_response":
                results[event["camera_id"]] = event
        assert "debug_request" not in results["rear"]
        assert "debug_response" not in results["front"]
        assert results["rear"]["debug_response"]["usage"]["total_tokens"] == 53
        assert results["front"]["debug_request"]["reasoning_effort"] == "none"
        assert "data:image" in json.dumps(requests[0])
        for secret in ["private trace", "real-key", "user:pw", "data:image", "base64"]:
            assert secret not in json.dumps(results)
        assert "debug_" not in json.dumps(session.snapshot())
        assert not front.debug_payloads and not rear.debug_payloads
    finally:
        await manager.delete(session.session_id)


def test_reasoning_limit_without_a_final_answer():
    message = SimpleNamespace(content=None)
    result = SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="length")])
    with pytest.raises(ValueError, match="Increase Max Tokens"):
        VLMService._description(result)
