"""Fault injection for the core-banking API, switched at runtime from /admin/faults.

Round-2 drills use this: make one endpoint slow or flaky and find it from the dashboards alone.
"""

import asyncio
import random
from dataclasses import asdict, dataclass

from opentelemetry import metrics

_injected = metrics.get_meter("voice_banking_agent.corebank").create_counter(
    "corebank_faults_injected", description="Requests a fault was injected into, by kind and target"
)


@dataclass
class Fault:
    target: str  # substring of the path ("transactions", "cards", "verify"), or "*" for everything
    latency_ms: int = 0
    error_rate: float = 0.0  # 0..1, answered with 503
    timeout: bool = False  # hang for 30 s, as a dead upstream would


# Known limit: in-process state, one uvicorn worker. Move to Redis if the API ever runs more than one process.
_faults: dict[str, Fault] = {}


def set_fault(fault: Fault) -> None:
    _faults[fault.target] = fault


def clear(target: str | None = None) -> None:
    if target is None:
        _faults.clear()
    else:
        _faults.pop(target, None)


def active() -> list[dict]:
    return [asdict(f) for f in _faults.values()]


def matching(path: str) -> list[Fault]:
    return [f for f in _faults.values() if f.target == "*" or f.target in path]


async def apply(path: str, rng: random.Random | None = None) -> int | None:
    """Sleep and/or fail as configured. Returns an HTTP status to answer with, or None to carry on."""
    for f in matching(path):
        if f.timeout:
            _injected.add(1, {"kind": "timeout", "target": f.target})
            await asyncio.sleep(30)
            return 504
        if f.latency_ms:
            _injected.add(1, {"kind": "latency", "target": f.target})
            await asyncio.sleep(f.latency_ms / 1000)
        if f.error_rate and (rng or random).random() < f.error_rate:
            _injected.add(1, {"kind": "error", "target": f.target})
            return 503
    return None
