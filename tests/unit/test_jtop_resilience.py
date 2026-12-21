"""Unit tests for Jetson jtop crash resilience and non-blocking GPU monitor loop."""

import asyncio
import sys
import threading
import types
from unittest.mock import patch

import pytest

from live_vlm_webui import server
from live_vlm_webui.gpu_monitor import JetsonOrinMonitor, JetsonThorMonitor


class _FakeJtop:
    """Controllable stand-in for jtop.jtop in unit tests."""

    def __init__(self, *, gpu=42, ram_used_kb=2 * 1024 * 1024, ram_tot_kb=8 * 1024 * 1024):
        self.started = False
        self.closed = False
        self.close_calls = 0
        self.healthy = True
        self.stats = {"GPU": gpu}
        self.memory = {"RAM": {"used": ram_used_kb, "tot": ram_tot_kb}}
        self.temperature = {"GPU": 54.0}
        self.power = {"VDD_GPU": {"power": 12000}}
        self.board = {"hardware": {"Model": "Jetson AGX Thor Developer Kit"}}

    def start(self):
        self.started = True

    def ok(self):
        return self.healthy

    def close(self):
        self.closed = True
        self.close_calls += 1


def _install_fake_jtop(monkeypatch, fake_jtop):
    mod = types.ModuleType("jtop")
    mod.jtop = lambda: fake_jtop
    monkeypatch.setitem(sys.modules, "jtop", mod)


class TestJetsonThorJtopResilience:
    """Verify JetsonThorMonitor recovers cleanly when jtop crashes at runtime."""

    def test_thor_falls_back_to_nvhost_podgov_when_jtop_stops_ok(self, monkeypatch, tmp_path):
        fake = _FakeJtop()
        _install_fake_jtop(monkeypatch, fake)

        gpc_load = tmp_path / "gpc_load"
        gpc_max = tmp_path / "gpc_max"
        gpc_load.write_text("500\n")
        gpc_max.write_text("1000\n")

        monitor = JetsonThorMonitor()
        # Fallback paths must be initialized even when jtop succeeded at startup.
        assert hasattr(monitor, "gpc_load_target")
        assert hasattr(monitor, "gpc_load_max")

        monitor.gpc_load_target = str(gpc_load)
        monitor.gpc_load_max = str(gpc_max)
        monitor.nvd_load_target = str(tmp_path / "missing_nvd_load")
        monitor.nvd_load_max = str(tmp_path / "missing_nvd_max")

        initial = monitor.get_stats()
        assert initial["platform"] == "Jetson Thor (jtop)"
        assert initial["gpu_percent"] == 42

        # Simulate jtop daemon crashing mid-session.
        fake.healthy = False
        fallback = monitor.get_stats()
        assert fallback["platform"] == "Jetson Thor (nvhost_podgov)"
        assert fallback["gpu_percent"] == pytest.approx(50.0)
        assert monitor.available is True
        assert monitor.use_jtop is False
        assert monitor.jtop_instance is None
        assert fake.closed is True
        assert fake.close_calls == 1

        # Subsequent polls continue using nvhost_podgov without re-opening jtop.
        gpc_load.write_text("750\n")
        subsequent = monitor.get_stats()
        assert subsequent["platform"] == "Jetson Thor (nvhost_podgov)"
        assert subsequent["gpu_percent"] == pytest.approx(75.0)

        # Cleanup is idempotent after jtop was already closed.
        monitor.cleanup()
        assert fake.close_calls == 1

    def test_thor_degrades_gracefully_when_jtop_and_sysfs_both_unavailable(
        self, monkeypatch, tmp_path
    ):
        fake = _FakeJtop()
        _install_fake_jtop(monkeypatch, fake)

        monitor = JetsonThorMonitor()
        monitor.gpc_load_target = str(tmp_path / "missing_load")
        monitor.gpc_load_max = str(tmp_path / "missing_max")

        # Simulate corrupted jtop stats payload.
        fake.stats = None
        after_crash = monitor.get_stats()
        assert after_crash["platform"] == "Jetson Thor (error)"
        assert "cpu_percent" in after_crash
        assert "ram_used_gb" in after_crash
        assert fake.closed is True
        assert monitor.available is False

        next_poll = monitor.get_stats()
        assert next_poll["platform"] == "Jetson Thor (monitoring unavailable)"
        assert "cpu_percent" in next_poll


class TestJetsonOrinJtopResilience:
    """Verify JetsonOrinMonitor closes crashed jtop and falls back cleanly."""

    def test_orin_closes_dead_jtop_and_uses_nvidia_smi_fallback(self, monkeypatch):
        fake = _FakeJtop(gpu=35)
        fake.board = {"hardware": {"Model": "Jetson AGX Orin Developer Kit"}}
        _install_fake_jtop(monkeypatch, fake)

        with patch("subprocess.check_output", return_value="NVIDIA Orin\n"):
            monitor = JetsonOrinMonitor()

        initial = monitor.get_stats()
        assert initial["platform"] == "Jetson Orin (jtop)"
        assert initial["gpu_percent"] == 35

        # Simulate jtop dying at runtime.
        fake.healthy = False
        with patch("subprocess.check_output", return_value="65, 2048, 8192\n"):
            after_crash = monitor.get_stats()
            assert after_crash["platform"] == "Jetson Orin (jtop error)"
            assert after_crash["gpu_percent"] == pytest.approx(65.0)
            assert after_crash["vram_used_gb"] == pytest.approx(2.0)
            assert after_crash["vram_total_gb"] == pytest.approx(8.0)
            assert fake.closed is True
            assert monitor.use_jtop is False
            assert monitor.jtop_instance is None

            # Next poll does not touch dead jtop and continues reporting fallback stats.
            subsequent = monitor.get_stats()
            assert subsequent["platform"] == "Jetson Orin (nvidia-smi fallback)"
            assert subsequent["gpu_percent"] == pytest.approx(65.0)


class TestGPUMonitorLoopResilience:
    """Verify server.gpu_monitor_loop never freezes or dies on monitor faults."""

    @pytest.mark.asyncio
    async def test_loop_stays_responsive_when_get_stats_hangs(self, monkeypatch):
        started = threading.Event()
        release = threading.Event()
        calls = 0

        class HangingMonitor:
            def get_stats(self):
                nonlocal calls
                calls += 1
                started.set()
                release.wait(timeout=5.0)
                return {"platform": "test", "gpu_percent": 10}

            def update_history(self, stats):
                pass

            def get_history(self):
                return {}

        broadcasted = []
        monkeypatch.setattr(server, "gpu_monitor", HangingMonitor())
        monkeypatch.setattr(server, "GPU_STATS_TIMEOUT_SECONDS", 0.05)
        monkeypatch.setattr(server, "broadcast_gpu_stats", broadcasted.append)

        loop_task = asyncio.create_task(server.gpu_monitor_loop())
        try:
            # Wait until get_stats() is actively blocked in the worker thread.
            assert await asyncio.to_thread(started.wait, 2.0)

            # Event loop must remain responsive while get_stats() is blocked.
            ping = asyncio.create_task(asyncio.sleep(0.01, result="ok"))
            assert await asyncio.wait_for(ping, timeout=0.5) == "ok"

            # Wait past timeout and confirm no duplicate overlapping thread was spawned.
            await asyncio.sleep(0.15)
            assert calls == 1

            # Unblock get_stats() and verify broadcasting resumes automatically.
            release.set()
            for _ in range(40):
                if broadcasted:
                    break
                await asyncio.sleep(0.05)
            assert broadcasted
            assert broadcasted[0]["gpu_percent"] == 10
        finally:
            release.set()
            loop_task.cancel()
            await loop_task

    @pytest.mark.asyncio
    async def test_loop_recovers_after_get_stats_exception(self, monkeypatch):
        attempts = 0

        class FlakyMonitor:
            def get_stats(self):
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    raise RuntimeError("transient jtop failure")
                return {"platform": "test", "gpu_percent": 25}

            def update_history(self, stats):
                pass

            def get_history(self):
                return {}

        broadcasted = []
        monkeypatch.setattr(server, "gpu_monitor", FlakyMonitor())
        monkeypatch.setattr(server, "broadcast_gpu_stats", broadcasted.append)

        real_sleep = asyncio.sleep

        async def fast_sleep(_delay):
            await real_sleep(0.01)

        monkeypatch.setattr(server.asyncio, "sleep", fast_sleep)

        loop_task = asyncio.create_task(server.gpu_monitor_loop())
        try:
            for _ in range(50):
                if broadcasted:
                    break
                await real_sleep(0.01)
            assert attempts >= 2
            assert broadcasted
            assert broadcasted[0]["gpu_percent"] == 25
        finally:
            loop_task.cancel()
            await loop_task
