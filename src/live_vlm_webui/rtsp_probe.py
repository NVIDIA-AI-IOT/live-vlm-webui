# SPDX-License-Identifier: Apache-2.0
"""Verify one video frame without changing any running camera session."""

import asyncio
import sys
from contextlib import closing, suppress
from urllib.parse import urlsplit

import av
from aiohttp import web

_capacity = asyncio.Semaphore(4)
_TIMEOUT = 10


def _valid_url(url):
    if not isinstance(url, str) or not 1 <= len(url) <= 4096:
        return False
    if not url.isprintable() or " " in url or "\\" in url:
        return False
    try:
        parsed = urlsplit(url)
        return parsed.scheme in ("rtsp", "rtsps") and bool(parsed.hostname) and parsed.port != 0
    except ValueError:
        return False


def _decode_one(url):
    # Match the TCP transport and first video stream used by RTSPVideoTrack.
    with closing(
        av.open(url, format="rtsp", options={"rtsp_transport": "tcp"}, timeout=(4.0, 3.0))
    ) as source:
        return bool(source.streams.video) and next(source.decode(video=0), None) is not None


async def _probe(url):
    # Bound DNS, native decoding and streams that never deliver a keyframe.
    # Neither process arguments nor FFmpeg diagnostics should expose credentials.
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        __file__,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await asyncio.wait_for(child.communicate(url.encode("utf-8")), _TIMEOUT)
        return child.returncode
    finally:
        if child.returncode is None:
            with suppress(ProcessLookupError):
                child.kill()
            await child.wait()


async def test_rtsp_connection(request):
    """POST one RTSP URL. Return only fixed messages, never raw exceptions."""

    def result(status, message):
        return web.json_response({"ok": status == 200, "message": message}, status=status)

    if request.content_type != "application/json":
        return result(415, "Expected a JSON request.")
    try:
        data = await request.json()
    except (ValueError, TypeError, LookupError):
        return result(400, "Invalid JSON request.")
    if not isinstance(data, dict) or not _valid_url(data.get("rtsp_url")):
        return result(400, "Enter a valid rtsp:// or rtsps:// stream URL.")
    if _capacity.locked():
        return result(429, "Camera tests are busy. Try again shortly.")
    async with _capacity:
        try:
            code = await _probe(data["rtsp_url"])
        except asyncio.TimeoutError:
            return result(504, "Camera timed out. Check network access from the Jetson.")
        except OSError:
            return result(503, "The camera test could not start.")
    if code == 0:
        return result(200, "Connected. Decoded a video frame.")
    if code == 2:
        return result(422, "Connected but no video frame was available.")
    return result(502, "No video received. Check the stream URL, credentials and network.")


if __name__ == "__main__":
    try:
        ok = _decode_one(sys.stdin.buffer.read().decode("utf-8"))
    except Exception:
        sys.exit(1)
    sys.exit(0 if ok else 2)
