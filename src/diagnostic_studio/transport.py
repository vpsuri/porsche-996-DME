from __future__ import annotations
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
import json
import time
from typing import Protocol
from .safety import require_allowed, require_read_only_exact

@dataclass
class Traffic:
    timestamp: str
    direction: str
    message: str

class Adapter(Protocol):
    def transact(self, command: str, timeout: float = 5.0) -> str: ...
    def close(self) -> None: ...

class TrafficLog:
    def __init__(self) -> None: self.items: list[Traffic] = []
    def add(self, direction: str, message: str) -> None:
        self.items.append(Traffic(datetime.now(timezone.utc).isoformat(), direction, message))
    def write_jsonl(self, path: Path) -> None:
        path.write_text("".join(json.dumps(asdict(i)) + "\n" for i in self.items), encoding="utf-8")

class SerialAdapter:
    def __init__(self, port: str, baudrate: int, traffic: TrafficLog):
        import serial
        self.serial = serial.Serial(port, baudrate=baudrate, timeout=0.05, write_timeout=2)
        self.traffic = traffic
    def transact(self, command: str, timeout: float = 5.0) -> str:
        return self._exchange(require_allowed(command), timeout)

    def transact_exact(self, command: str, allowed: frozenset[str], timeout: float = 5.0) -> str:
        """Exchange one command from a caller's fixed, auditable sequence."""
        if command not in allowed:
            raise ValueError(f"Blocked command: {command!r}")
        return self._exchange(require_read_only_exact(command), timeout)

    def _exchange(self, command: str, timeout: float) -> str:
        require_read_only_exact(command)
        self.serial.reset_input_buffer()
        self.traffic.add("tx", command)
        self.serial.write((command + "\r").encode("ascii"))
        self.serial.flush()
        deadline, raw = time.monotonic() + timeout, bytearray()
        while time.monotonic() < deadline:
            chunk = self.serial.read(128)
            if chunk:
                raw.extend(chunk)
                if b">" in raw:
                    response = raw.decode("ascii", errors="replace").replace(">", "").strip()
                    self.traffic.add("rx", response)
                    return response
        self.traffic.add("timeout", command)
        raise TimeoutError(f"No adapter prompt after {timeout}s for {command}")
    def close(self) -> None: self.serial.close()
