# SPDX-License-Identifier: Apache-2.0
"""Exercise the camera test without network access, files, or camera hardware."""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from live_vlm_webui import rtsp_probe as probe


URL = "rtsp://camera-user:secret@camera.example:8554/video?token=private"


def request(url):
    return SimpleNamespace(
        content_type="application/json", json=AsyncMock(return_value={"rtsp_url": url})
    )


class TestRtspProbe(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_input_never_opens_a_camera(self):
        invalid_urls = (
            None,
            [],
            "",
            "file:///x",
            "http://host",
            "rtsp://",
            "rtsp://h:88888",
            "rtsp://host\n/stream",
            "rtsp://host\\path",
            "rtsp://" + "x" * 4096,
        )
        with patch.object(probe, "_probe") as run:
            for url in invalid_urls:
                with self.subTest(url=url):
                    response = await probe.test_rtsp_connection(request(url))
                    self.assertEqual(response.status, 400)
            invalid = request(URL)
            invalid.json.side_effect = ValueError(URL)
            response = await probe.test_rtsp_connection(invalid)
            self.assertEqual(response.status, 400)
            self.assertNotIn("secret", response.text)
            invalid.content_type = "text/plain"
            response = await probe.test_rtsp_connection(invalid)
            self.assertEqual(response.status, 415)
            run.assert_not_called()
        self.assertTrue(probe._valid_url("rtsps://[::1]:8554/camera"))

    def test_source_always_closed_and_frame_required(self):
        for video, frames, ok in (([], [], False), ([1], [], False), ([1], [object()], True)):
            with patch.object(probe.av, "open") as open_source:
                source = open_source.return_value
                source.streams.video = video
                source.decode.return_value = iter(frames)
                self.assertIs(probe._decode_one(URL), ok)
                self.assertEqual(open_source.call_args.kwargs["format"], "rtsp")
                self.assertEqual(open_source.call_args.kwargs["timeout"], (4.0, 3.0))
                source.close.assert_called_once()
        with patch.object(probe.av, "open") as open_source:
            source = open_source.return_value
            source.streams.video = [1]
            source.decode.side_effect = OSError(URL)
            with self.assertRaises(OSError):
                probe._decode_one(URL)
            source.close.assert_called_once()

    async def test_credentials_only_travel_over_stdin(self):
        for code, status in ((0, 200), (1, 502), (2, 422)):
            child = Mock(returncode=code, communicate=AsyncMock())
            with patch.object(asyncio, "create_subprocess_exec", return_value=child) as spawn:
                response = await probe.test_rtsp_connection(request(URL))
                self.assertEqual(response.status, status)
                self.assertEqual(json.loads(response.text)["ok"], code == 0)
                self.assertNotIn("secret", str(spawn.call_args))
                self.assertEqual(spawn.call_args.kwargs["stderr"], asyncio.subprocess.DEVNULL)
                child.communicate.assert_awaited_once_with(URL.encode())
                self.assertNotIn("camera.example", response.text)
                self.assertNotIn("private", response.text)
                self.assertNotIn("secret", response.text)

    async def test_timeout_and_cancellation_reap_the_worker(self):
        for error in (asyncio.TimeoutError, asyncio.CancelledError):
            child = Mock(
                returncode=None, communicate=AsyncMock(side_effect=error), wait=AsyncMock()
            )
            with patch.object(asyncio, "create_subprocess_exec", return_value=child):
                if error is asyncio.TimeoutError:
                    response = await probe.test_rtsp_connection(request(URL))
                    self.assertEqual(response.status, 504)
                else:
                    with self.assertRaises(asyncio.CancelledError):
                        await probe.test_rtsp_connection(request(URL))
                child.kill.assert_called_once()
                child.wait.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
