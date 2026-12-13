"""Single-owner ME7.2 sessions for the desktop application.

The worker owns the serial port. UI actions enter a queue. No parallel vehicle
requests, security unlock, dynamically defined records, or command entry exist.
"""
from __future__ import annotations

from collections import deque
from dataclasses import asdict
from datetime import datetime, timezone
import csv
import json
from pathlib import Path
import queue
import threading
import time
from typing import Callable
from uuid import uuid4

from .me72 import (BY_REQUEST, KNOWN_IDENTITY, NegativeResponse, ReadResponseError,
                   decode_block, decode_faults, positive_payload)
from .phase3 import IDENTITY_READS, INIT, SETUP, decode_me72_identity
from .safety import ME72_BLOCK_REQUESTS, ME72_FAULT_READ, ME72_READ_ONLY, require_read_only_exact
from .transport import SerialAdapter, Traffic, TrafficLog


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SessionStore(TrafficLog):
    """Flush each exchange and reading to disk; retain a small traffic window."""
    def __init__(self, root: Path, demo: bool = False):
        self.path = root / f"{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex[:6]}{'_demo' if demo else ''}"
        self.path.mkdir(parents=True)
        self.items = deque(maxlen=500)
        self.metadata = {"schema": 1, "started_at": utc_now(), "mode": "demo" if demo else "live",
                         "read_only": True, "profile": "ME7.2", "identity": {}, "status": "connecting"}
        self.traffic_handle = (self.path / "traffic.jsonl").open("w", encoding="utf-8", buffering=1)
        self.events_handle = (self.path / "events.jsonl").open("w", encoding="utf-8", buffering=1)
        self.csv_handle = (self.path / "measurements.csv").open("w", newline="", encoding="utf-8-sig")
        self.csv_writer = csv.DictWriter(self.csv_handle, fieldnames=[
            "timestamp", "request", "identifier", "name", "value", "unit", "raw"])
        self.csv_writer.writeheader()
        self._save_metadata()

    def _save_metadata(self) -> None:
        temporary = self.path / "session.tmp"
        temporary.write_text(json.dumps(self.metadata, indent=2) + "\n", encoding="utf-8")
        # Windows readers and file scanners can briefly lock the destination.
        # Retry only this local atomic replace; never retry a vehicle exchange.
        for attempt in range(4):
            try:
                temporary.replace(self.path / "session.json")
                return
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(0.025 * (attempt + 1))

    def add(self, direction: str, message: str) -> None:
        item = Traffic(utc_now(), direction, message)
        self.items.append(item)
        self.traffic_handle.write(json.dumps(asdict(item)) + "\n")

    def event(self, event: dict) -> None:
        self.events_handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        if event["type"] == "block":
            for item in event["values"]:
                self.csv_writer.writerow({"timestamp": event["timestamp"], **item})
            self.csv_handle.flush()
        elif event["type"] == "identity":
            self.metadata["identity"][event["name"]] = event["entry"]
            self._save_metadata()
        elif event["type"] == "state":
            self.metadata["status"] = event["state"]
            self._save_metadata()

    def close(self, status: str) -> None:
        self.metadata.update(status=status, finished_at=utc_now())
        try:
            self._save_metadata()
        finally:
            for handle in (self.traffic_handle, self.events_handle, self.csv_handle):
                handle.close()


class DesktopSession:
    def __init__(self, root: Path, emit: Callable[[dict], None], port: str = "COM3",
                 baud: int = 115200, demo: bool = False, adapter_factory=None):
        self.root, self.emit_callback = root, emit
        self.port, self.baud, self.demo = port, baud, demo
        self.adapter_factory = adapter_factory
        self.stop = threading.Event()
        self.actions: queue.Queue = queue.Queue()
        self.selected = ("2106",)
        self.interval = 2.0
        self.polling = True
        self.store: SessionStore | None = None
        self.adapter = None
        self.verified = False
        self.last_start = 0.0

    def configure(self, requests, interval: float, polling: bool) -> None:
        selected = tuple(dict.fromkeys(requests))
        if not selected or not set(selected) <= ME72_BLOCK_REQUESTS or interval < 1.5:
            raise ValueError("Select known ME7.2 read blocks and an interval of at least 1.5 seconds.")
        self.actions.put(("configure", (selected, interval, bool(polling))))

    def read_faults(self) -> None:
        self.actions.put(("faults", None))

    def read_once(self) -> None:
        self.actions.put(("once", None))

    def _emit(self, kind: str, **values) -> None:
        event = {"type": kind, "timestamp": utc_now(), **values}
        if self.store:
            self.store.event(event)
        self.emit_callback(event)

    def _exchange(self, command: str) -> str:
        require_read_only_exact(command)
        if self.stop.is_set():
            raise InterruptedError("Session stopped.")
        # Every command is spaced, including manual reads and keep-alives.
        delay = self.last_start + self.interval - time.monotonic()
        if delay > 0 and self.stop.wait(delay):
            raise InterruptedError("Session stopped.")
        self.last_start = time.monotonic()
        return self.adapter.transact_exact(command, ME72_READ_ONLY, timeout=8.0)

    def _identify(self) -> None:
        self._emit("state", state="connecting", message="Checking the adapter…")
        # Setup has no polling delay; vehicle requests use the spaced queue.
        identity = self.adapter.transact_exact("STI", ME72_READ_ONLY)
        if "STN" not in identity.upper():
            raise ValueError("The adapter must support STN commands. Select the OBDLink SX port.")
        self._emit("adapter", firmware=identity)
        for command in SETUP:
            if self.stop.is_set():
                raise InterruptedError()
            reply = self.adapter.transact_exact(command, ME72_READ_ONLY)
            if command != "STPC" and ("?" in reply or "ERROR" in reply.upper()):
                raise ValueError(f"Adapter rejected {command}.")
        reply = self.adapter.transact_exact(INIT, ME72_READ_ONLY, timeout=8.0)
        key_bytes = positive_payload(reply, b"\xc1", 0x81)
        if len(key_bytes) != 2:
            raise ReadResponseError("Invalid StartCommunication key bytes.")
        self.last_start = time.monotonic()
        self._emit("state", state="identifying", message="Reading DME type and data version…")
        actual = []
        for name in ("dme_type_id", "data_version"):
            command, prefix = IDENTITY_READS[name]
            raw = self._exchange(command)
            positive_payload(raw, prefix, int(command[:2], 16))
            entry = decode_me72_identity(raw, name)
            self._emit("identity", name=name, entry=entry)
            if entry.get("status") != "decoded":
                raise ReadResponseError(f"Cannot verify {name}. Raw response was saved.")
            actual.append(entry["value"])
        if actual[0] != KNOWN_IDENTITY[0]:
            raise ValueError(f"Unverified DME type: {actual[0]}. "
                             f"Expected {KNOWN_IDENTITY[0]}. Live reads are blocked.")
        self.verified = True
        self._emit("state", state="verified", message="DME type matches the ME7.2 profile. Data version recorded.")

    def _information(self) -> None:
        for name, (command, prefix) in IDENTITY_READS.items():
            if name in {"dme_type_id", "data_version"}:
                continue
            try:
                raw = self._exchange(command)
                positive_payload(raw, prefix, int(command[:2], 16))
                entry = decode_me72_identity(raw, name)
            except ReadResponseError as exc:
                entry = {"status": "unavailable", "error": str(exc)}
            self._emit("identity", name=name, entry=entry)

    def _block(self, request: str) -> None:
        if not self.verified:
            raise ValueError("DME identity is not verified.")
        try:
            raw = self._exchange(request)
            self._emit("block", request=request, values=decode_block(request, raw))
        except ReadResponseError as exc:
            self._emit("read_error", request=request, message=str(exc))
            # Access denial never starts security access. No retry storm.
            raise

    def _faults(self) -> None:
        if not self.verified:
            raise ValueError("DME identity is not verified.")
        raw = self._exchange(ME72_FAULT_READ)
        try:
            faults = decode_faults(raw)
        except ReadResponseError as exc:
            self._emit("faults", status="undecoded", faults=[], raw=raw, message=str(exc))
        else:
            self._emit("faults", status="decoded", faults=faults, raw=raw,
                       message=f"{len(faults)} fault(s) read." if faults else "No faults reported by the DME.")

    def run(self) -> None:
        status = "closed"
        try:
            self.store = SessionStore(self.root, self.demo)
            self._emit("session", path=str(self.store.path), demo=self.demo)
            factory = self.adapter_factory or (DemoME72Adapter if self.demo else
                      lambda traffic: SerialAdapter(self.port, self.baud, traffic))
            self.adapter = factory(self.store)
            self._identify()
            # Show a useful measurement immediately, before optional history reads.
            self._block("2106")
            self._information()
            self._emit("state", state="ready", message="Read-only session ready.")
            index = 0
            unavailable = set()
            while not self.stop.is_set():
                try:
                    action, value = self.actions.get(timeout=0.05)
                except queue.Empty:
                    action, value = "tick", None
                if action == "configure":
                    self.selected, self.interval, self.polling = value
                    index = 0
                elif action == "faults":
                    self._faults()
                elif action == "once":
                    for request in self.selected:
                        if request not in unavailable:
                            try:
                                self._block(request)
                            except ReadResponseError:
                                unavailable.add(request)
                elif self.polling:
                    active = [r for r in self.selected if r not in unavailable]
                    if active:
                        request = active[index % len(active)]
                        index += 1
                        try:
                            self._block(request)
                        except ReadResponseError:
                            unavailable.add(request)
                    elif time.monotonic() - self.last_start >= 1.8:
                        positive_payload(self._exchange("3E"), b"\x7e", 0x3E)
                elif time.monotonic() - self.last_start >= 1.8:
                    positive_payload(self._exchange("3E"), b"\x7e", 0x3E)
        except InterruptedError:
            pass
        except Exception as exc:
            status = "failed"
            try:
                self._emit("state", state="failed", message=str(exc))
            except OSError:
                self.emit_callback({"type": "state", "timestamp": utc_now(), "state": "failed",
                                    "message": f"Session stopped: {exc}. Check the recording folder."})
        finally:
            self.verified = False
            if self.adapter:
                try:
                    self.adapter.close()
                except OSError as exc:
                    status = "failed"
                    self.emit_callback({"type": "state", "timestamp": utc_now(), "state": "failed", "message": str(exc)})
            if self.store:
                try:
                    self.store.close(status)
                except OSError as exc:
                    status = "failed"
                    self.emit_callback({"type": "state", "timestamp": utc_now(), "state": "failed", "message": str(exc)})
            self.emit_callback({"type": "closed", "timestamp": utc_now(), "status": status,
                                "path": str(self.store.path) if self.store else ""})


def kwp_frame(payload: bytes) -> str:
    """Construct simulator/test responses. This never writes to a vehicle."""
    header = bytes([0x80 | len(payload), 0xF1, 0x11]) if len(payload) <= 63 else bytes([0x80, 0xF1, 0x11, len(payload)])
    frame = header + payload
    return (frame + bytes([sum(frame) & 0xFF])).hex().upper()


class DemoME72Adapter:
    """Synthetic data for every block; no serial port is opened."""
    def __init__(self, traffic):
        self.traffic, self.counter = traffic, 0

    def transact_exact(self, command, allowed, timeout=5.0):
        if command not in allowed:
            raise ValueError("Blocked demo command.")
        require_read_only_exact(command)
        self.traffic.add("tx", command)
        if command == "STI":
            result = "STN2232 DEMO — no vehicle connection"
        elif command == INIT:
            result = kwp_frame(b"\xc1\xef\x8f")
        elif command == "3E":
            result = kwp_frame(b"\x7e")
        elif command in ME72_BLOCK_REQUESTS:
            self.counter += 1
            data = bytearray(max(d.offset + d.size for d in BY_REQUEST[command]))
            for i, d in enumerate(BY_REQUEST[command]):
                value = 20 + i * 5 + self.counter % 8
                if d.name == "RPM":
                    value = 3200 + self.counter % 60
                elif d.unit == "°C":
                    value = 150 if "Oil" in d.name else 170
                elif d.name == "Supply voltage":
                    value = 182
                data[d.offset:d.offset + d.size] = int(value).to_bytes(d.size, "little", signed=d.signed)
            result = kwp_frame(bytes([0x61, int(command[2:], 16)]) + data)
        elif command == ME72_FAULT_READ:
            result = kwp_frame(b"\x58\x01\x01\x02\x20")
        else:
            name = next((n for n, (c, _) in IDENTITY_READS.items() if c == command), None)
            if name:
                values = {"dme_type_id": KNOWN_IDENTITY[0].encode(), "data_version": KNOWN_IDENTITY[1].encode(),
                          "vin": b"WP0AA2990YS620123", "operating_hours": b"\xc1\xa3",
                          "ignition_ranges": bytes.fromhex("E2880000151A0000"),
                          "order_type": bytes.fromhex("0F330E"), "country_code": b"\x02",
                          "transmission_type": b"66Y", "transmission_number": b"G9600", "interior_equipment": b"CM"}
                result = kwp_frame(IDENTITY_READS[name][1] + values[name])
            else:
                result = "OK"
        self.traffic.add("rx", result)
        return result

    def close(self):
        pass
