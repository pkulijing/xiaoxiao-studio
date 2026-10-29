"""显式 fixture 验证遥测单位与失败语义。"""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("moss_monitor", ROOT / "scripts/moss_monitor.py")
sut = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sut)


def test_parsers():
    assert sut.parse_gpu("2026/10/29 12:00:00.000, 0, 24001, 24564, 99\n")[0] == {
        "timestamp": "2026/10/29 12:00:00.000",
        "index": 0,
        "memory_used_MiB": 24001,
        "memory_total_MiB": 24564,
        "utilization_percent": 99,
    }
    assert sut.parse_proc(
        "Name:\tComfy\nVmRSS:\t1234 kB\nVmHWM:\t5678 kB\n", ("VmRSS", "VmHWM")
    ) == {"VmRSS_KiB": 1234, "VmHWM_KiB": 5678}
    assert (
        sut.parse_proc(
            "MemTotal: 10000 kB\nMemAvailable: 4000 kB\nSwapTotal: 2000 kB\nSwapFree: 1000 kB\n",
            ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"),
        )["MemAvailable_KiB"]
        == 4000
    )


def test_na_is_not_zero():
    gpu = sut.parse_gpu("2026/10/29, 0, N/A, 24564, [Not Supported]\n")[0]
    assert gpu["memory_used_MiB"] is None
    assert gpu["utilization_percent"] is None
    assert sut.parse_proc("Name: gone\n", ("VmRSS", "VmHWM")) == {
        "VmRSS_KiB": None,
        "VmHWM_KiB": None,
    }


def test_sample_and_summary_happy_path():
    class Result:
        stdout = "2026/10/29, 0, 50, 100, 90\n"

    def read(path):
        if path == Path("/proc/meminfo"):
            return (
                "MemTotal: 10000 kB\nMemAvailable: 4000 kB\nSwapTotal: 2000 kB\nSwapFree: 1000 kB\n"
            )
        return "VmRSS: 1234 kB\nVmHWM: 5678 kB\n"

    sample = sut.collect(
        42, run=lambda *a, **k: Result(), read=read, clock=lambda: 3.0, wall=lambda: "fixed"
    )
    assert sample["errors"] == []
    assert sample["monotonic_seconds"] == 3.0
    assert sample["process"]["VmRSS_KiB"] == 1234
    summary = sut.summarize([sample, sample])
    assert summary["sample_count"] == 2
    assert summary["gpu"]["0"]["peak_memory_used_MiB"] == 50
    assert summary["system_peak_used_KiB"] == 6000


def test_failures_recorded():
    def fail(*args, **kwargs):
        raise OSError("fixture unavailable")

    sample = sut.collect(42, run=fail, read=fail, clock=lambda: 0, wall=lambda: "fixed")
    assert len(sample["errors"]) == 3
    assert sample["gpus"] is None
    assert sample["process"] is None
    summary = sut.summarize([sample])
    assert summary["system_peak_used_KiB"] is None
    assert summary["gpu"] == {}
