"""Hardware detection and (rough) model-fit estimation.

Everything here is best-effort: unavailable metrics are reported as ``None``,
never invented. Fit estimates are heuristics, not guarantees - the UI must label
them as estimates. Ollama's own /api/ps (``size_vram``) is the ground truth once
a model is loaded.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from enum import Enum
from typing import Callable

import psutil

from app.winproc import no_window

GIB = 1024 ** 3
MIB = 1024 ** 2


@dataclass(frozen=True)
class HardwareProfile:
    total_ram: int
    available_ram: int
    gpu_name: str | None = None
    vram_total: int | None = None
    vram_free: int | None = None
    notes: tuple[str, ...] = ()


def _query_nvidia_smi(run: Callable = subprocess.run) -> tuple[str, int, int] | None:
    """Return (name, total_bytes, free_bytes) of the GPU with the most VRAM, or None."""
    try:
        out = run(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.free",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, creationflags=no_window(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if getattr(out, "returncode", 1) != 0:
        return None
    best: tuple[str, int, int] | None = None
    for line in (out.stdout or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        try:
            total, free = int(parts[-2]) * MIB, int(parts[-1]) * MIB
        except ValueError:
            continue
        name = ",".join(parts[:-2])
        if best is None or total > best[1]:
            best = (name, total, free)
    return best


def detect_hardware(
    *, vram_override_bytes: int | None = None, run: Callable = subprocess.run
) -> HardwareProfile:
    vm = psutil.virtual_memory()
    notes: list[str] = []
    gpu = _query_nvidia_smi(run)
    name = total = free = None
    if gpu:
        name, total, free = gpu
    else:
        notes.append("No NVIDIA GPU info available (nvidia-smi not found); GPU-fit estimates are unavailable.")
    if vram_override_bytes is not None:
        total = vram_override_bytes
        free = min(free, total) if free is not None else None
        notes.append("VRAM size set manually in settings.")
    return HardwareProfile(vm.total, vm.available, name, total, free, tuple(notes))


class FitLevel(str, Enum):
    GPU_FULL = "gpu_full"            # expected to fit entirely in VRAM
    PARTIAL_OFFLOAD = "partial"      # split across GPU and system RAM (slower)
    CPU_ONLY = "cpu"                 # fits in RAM; no usable GPU info/space (slowest)
    TOO_LARGE = "too_large"          # unlikely to load at all


@dataclass(frozen=True)
class FitEstimate:
    level: FitLevel
    needed_bytes: int
    gpu_fraction: float
    note: str


def estimate_needed_bytes(model_size_bytes: int, context_tokens: int = 4096) -> int:
    """Weights (+10% runtime overhead) + a rough KV-cache allowance that scales with
    context length and model size. Deliberately approximate."""
    weights = model_size_bytes * 1.10
    size_gb = model_size_bytes / GIB
    kv = context_tokens * 128 * 1024 * max(0.5, size_gb / 4.5)
    return int(weights + kv)


def estimate_fit(model_size_bytes: int, hw: HardwareProfile, context_tokens: int = 4096) -> FitEstimate:
    need = estimate_needed_bytes(model_size_bytes, context_tokens)
    ram_budget = hw.available_ram * 0.90
    vram_budget = None
    if hw.vram_total:
        vram_budget = (hw.vram_free if hw.vram_free is not None else hw.vram_total * 0.85) * 0.95

    if vram_budget and need <= vram_budget:
        return FitEstimate(FitLevel.GPU_FULL, need, 1.0, "Estimated to fit fully in GPU memory.")
    if vram_budget and need <= ram_budget + vram_budget:
        frac = max(0.0, min(1.0, vram_budget / need))
        return FitEstimate(
            FitLevel.PARTIAL_OFFLOAD, need, frac,
            f"Estimated ~{frac:.0%} on GPU, the rest in system RAM; expect slower generation.",
        )
    if need <= ram_budget:
        return FitEstimate(FitLevel.CPU_ONLY, need, 0.0, "Estimated to run from system RAM (CPU); expect slow generation.")
    return FitEstimate(FitLevel.TOO_LARGE, need, 0.0, "Estimated to exceed available memory.")
