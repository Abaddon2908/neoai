"""Менеджер оборудования: GPU (NVIDIA NVML), CPU, RAM, диск.

Правило: если показатель недоступен, возвращается None — никаких выдуманных значений.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import psutil

try:  # nvidia-ml-py
    import pynvml  # type: ignore
except Exception:  # pragma: no cover
    pynvml = None

# Архитектуры NVIDIA по compute capability (major, minor)
ARCHS = [
    ((12, 0), "Blackwell (GeForce RTX 50)"),
    ((10, 0), "Blackwell (дата-центр)"),
    ((9, 0), "Hopper"),
    ((8, 9), "Ada Lovelace (RTX 40)"),
    ((8, 6), "Ampere (RTX 30)"),
    ((8, 0), "Ampere (A100)"),
    ((7, 5), "Turing (RTX 20 / GTX 16)"),
    ((7, 0), "Volta"),
    ((6, 0), "Pascal"),
    ((5, 0), "Maxwell"),
]


def arch_name(cc: tuple[int, int] | None) -> str | None:
    if not cc:
        return None
    for (mj, mn), name in ARCHS:
        if cc >= (mj, mn):
            return name
    return "Kepler или старше"


def compute_features(cc: tuple[int, int] | None, cuda_driver: str | None) -> list[str]:
    feats: list[str] = []
    if cuda_driver:
        feats.append(f"CUDA {cuda_driver} (драйвер)")
    if not cc:
        return feats
    feats.append(f"Compute Capability {cc[0]}.{cc[1]}")
    if cc >= (7, 0):
        feats.append("Tensor Cores")
        feats.append("FP16")
    if cc >= (8, 0):
        feats.append("BF16")
        feats.append("Flash Attention 2 (CUDA)")
    if cc >= (8, 9):
        feats.append("FP8")
    if cc >= (10, 0):
        feats.append("FP4 (NVFP4)")
    if cc >= (12, 0):
        feats.append("требуется CUDA ≥ 12.8 / PyTorch cu128+")
    return feats


@dataclass
class GPUInfo:
    index: int
    name: str
    vendor: str = "NVIDIA"
    uuid: str | None = None
    vram_total_mb: int | None = None
    vram_used_mb: int | None = None
    vram_free_mb: int | None = None
    temperature_c: int | None = None
    utilization_pct: int | None = None
    mem_utilization_pct: int | None = None
    clock_graphics_mhz: int | None = None
    clock_memory_mhz: int | None = None
    clock_sm_max_mhz: int | None = None
    power_w: float | None = None
    power_limit_w: float | None = None
    fan_pct: int | None = None
    compute_capability: tuple[int, int] | None = None
    architecture: str | None = None
    pcie_gen: int | None = None
    pcie_width: int | None = None
    features: list[str] = field(default_factory=list)


class HardwareManager:
    def __init__(self) -> None:
        self._nvml_ok = False
        self._lock = threading.Lock()
        self._static_cache: dict[str, Any] | None = None
        self.driver_version: str | None = None
        self.cuda_driver_version: str | None = None
        self._init_nvml()
        psutil.cpu_percent(None)  # первый вызов «заряжает» счётчик

    # ------------------------------------------------------------------ NVML
    def _init_nvml(self) -> None:
        if pynvml is None:
            return
        try:
            pynvml.nvmlInit()
            self._nvml_ok = True
            self.driver_version = _s(pynvml.nvmlSystemGetDriverVersion())
            try:
                v = pynvml.nvmlSystemGetCudaDriverVersion_v2()
                self.cuda_driver_version = f"{v // 1000}.{(v % 1000) // 10}"
            except Exception:
                pass
        except Exception:
            self._nvml_ok = False

    @property
    def nvml_available(self) -> bool:
        return self._nvml_ok

    def gpus(self) -> list[GPUInfo]:
        if self._nvml_ok:
            try:
                return self._gpus_nvml()
            except Exception:
                pass
        return self._gpus_smi()

    def _gpus_nvml(self) -> list[GPUInfo]:
        out: list[GPUInfo] = []
        with self._lock:
            n = pynvml.nvmlDeviceGetCount()
            for i in range(n):
                h = pynvml.nvmlDeviceGetHandleByIndex(i)
                g = GPUInfo(index=i, name=_s(pynvml.nvmlDeviceGetName(h)))
                g.uuid = _try(lambda: _s(pynvml.nvmlDeviceGetUUID(h)))
                mem = _try(lambda: pynvml.nvmlDeviceGetMemoryInfo(h))
                if mem is not None:
                    g.vram_total_mb = int(mem.total // 2**20)
                    g.vram_used_mb = int(mem.used // 2**20)
                    g.vram_free_mb = int(mem.free // 2**20)
                g.temperature_c = _try(lambda: int(pynvml.nvmlDeviceGetTemperature(h, pynvml.NVML_TEMPERATURE_GPU)))
                util = _try(lambda: pynvml.nvmlDeviceGetUtilizationRates(h))
                if util is not None:
                    g.utilization_pct = int(util.gpu)
                    g.mem_utilization_pct = int(util.memory)
                g.clock_graphics_mhz = _try(lambda: int(pynvml.nvmlDeviceGetClockInfo(h, pynvml.NVML_CLOCK_GRAPHICS)))
                g.clock_memory_mhz = _try(lambda: int(pynvml.nvmlDeviceGetClockInfo(h, pynvml.NVML_CLOCK_MEM)))
                g.clock_sm_max_mhz = _try(lambda: int(pynvml.nvmlDeviceGetMaxClockInfo(h, pynvml.NVML_CLOCK_SM)))
                p = _try(lambda: pynvml.nvmlDeviceGetPowerUsage(h))
                g.power_w = round(p / 1000, 1) if p is not None else None
                pl = _try(lambda: pynvml.nvmlDeviceGetEnforcedPowerLimit(h))
                g.power_limit_w = round(pl / 1000, 1) if pl is not None else None
                g.fan_pct = _try(lambda: int(pynvml.nvmlDeviceGetFanSpeed(h)))
                cc = _try(lambda: pynvml.nvmlDeviceGetCudaComputeCapability(h))
                g.compute_capability = (int(cc[0]), int(cc[1])) if cc else None
                g.pcie_gen = _try(lambda: int(pynvml.nvmlDeviceGetCurrPcieLinkGeneration(h)))
                g.pcie_width = _try(lambda: int(pynvml.nvmlDeviceGetCurrPcieLinkWidth(h)))
                g.architecture = arch_name(g.compute_capability)
                g.features = compute_features(g.compute_capability, self.cuda_driver_version)
                out.append(g)
        return out

    def _gpus_smi(self) -> list[GPUInfo]:
        """Запасной путь через nvidia-smi (если NVML недоступен из Python)."""
        exe = shutil.which("nvidia-smi")
        if not exe and sys.platform == "win32":
            cand = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
            exe = str(cand) if cand.exists() else None
        if not exe:
            return []
        fields = ("index,name,memory.total,memory.used,memory.free,temperature.gpu,utilization.gpu,"
                  "clocks.gr,clocks.mem,power.draw,power.limit,driver_version,compute_cap")
        try:
            res = subprocess.run([exe, f"--query-gpu={fields}", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10, **_no_window())
        except Exception:
            return []
        out = []
        for line in res.stdout.strip().splitlines():
            p = [x.strip() for x in line.split(",")]
            if len(p) < 13:
                continue
            cc = None
            if re.match(r"^\d+\.\d+$", p[12]):
                a, b = p[12].split(".")
                cc = (int(a), int(b))
            g = GPUInfo(index=int(p[0]), name=p[1], vram_total_mb=_num(p[2]), vram_used_mb=_num(p[3]),
                        vram_free_mb=_num(p[4]), temperature_c=_num(p[5]), utilization_pct=_num(p[6]),
                        clock_graphics_mhz=_num(p[7]), clock_memory_mhz=_num(p[8]),
                        power_w=_flt(p[9]), power_limit_w=_flt(p[10]), compute_capability=cc)
            self.driver_version = self.driver_version or p[11]
            g.architecture = arch_name(cc)
            g.features = compute_features(cc, self.cuda_driver_version)
            out.append(g)
        return out

    # ------------------------------------------------------------------- CPU/RAM
    def cpu_name(self) -> str:
        if sys.platform == "win32":
            try:
                import winreg  # type: ignore

                k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
                return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
            except Exception:
                pass
        try:
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
        return platform.processor() or platform.machine()

    def cpu_features(self) -> list[str]:
        flags: set[str] = set()
        try:
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.startswith("flags"):
                    flags = set(line.split(":", 1)[1].split())
                    break
        except OSError:
            pass
        known = {"avx": "AVX", "avx2": "AVX2", "avx512f": "AVX-512", "fma": "FMA", "f16c": "F16C"}
        return [v for k, v in known.items() if k in flags]

    def static_info(self) -> dict:
        if self._static_cache is None:
            freq = _try(psutil.cpu_freq)
            self._static_cache = {
                "os": f"{platform.system()} {platform.release()} ({platform.version()})",
                "arch": platform.machine(),
                "cpu_name": self.cpu_name(),
                "cpu_cores_physical": psutil.cpu_count(logical=False),
                "cpu_cores_logical": psutil.cpu_count(logical=True),
                "cpu_max_mhz": int(freq.max) if freq and freq.max else None,
                "cpu_features": self.cpu_features(),
                "ram_total_mb": int(psutil.virtual_memory().total // 2**20),
            }
        return dict(self._static_cache)

    def snapshot(self, disk_path: Path | None = None) -> dict:
        vm = psutil.virtual_memory()
        disk = None
        if disk_path is not None:
            try:
                du = shutil.disk_usage(disk_path)
                disk = {"path": str(disk_path), "total_mb": du.total // 2**20, "free_mb": du.free // 2**20}
            except OSError:
                disk = None
        freq = _try(psutil.cpu_freq)
        return {
            "time": time.time(),
            "nvml": self._nvml_ok,
            "driver_version": self.driver_version,
            "cuda_driver_version": self.cuda_driver_version,
            "gpus": [_gpu_dict(g) for g in self.gpus()],
            "cpu_percent": psutil.cpu_percent(None),
            "cpu_mhz": int(freq.current) if freq and freq.current else None,
            "cpu_temperature_c": _cpu_temp(),
            "ram_total_mb": vm.total // 2**20,
            "ram_used_mb": (vm.total - vm.available) // 2**20,
            "ram_available_mb": vm.available // 2**20,
            "disk": disk,
            "static": self.static_info(),
        }


# ---------------------------------------------------------------- helpers
def _gpu_dict(g: GPUInfo) -> dict:
    d = asdict(g)
    d["compute_capability"] = f"{g.compute_capability[0]}.{g.compute_capability[1]}" if g.compute_capability else None
    return d


def _s(v: Any) -> str:
    return v.decode() if isinstance(v, bytes) else str(v)


def _try(fn):
    try:
        return fn()
    except Exception:
        return None


def _num(v: str) -> int | None:
    try:
        return int(float(v))
    except ValueError:
        return None


def _flt(v: str) -> float | None:
    try:
        return round(float(v), 1)
    except ValueError:
        return None


def _cpu_temp() -> float | None:
    fn = getattr(psutil, "sensors_temperatures", None)
    if not fn:
        return None  # Windows: psutil не даёт температуру CPU без драйвера
    try:
        temps = fn()
    except Exception:
        return None
    for key in ("coretemp", "k10temp", "cpu_thermal", "zenpower"):
        if temps.get(key):
            return round(temps[key][0].current, 1)
    return None


def _no_window() -> dict:
    if sys.platform == "win32":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}


no_window = _no_window
hardware = HardwareManager()
