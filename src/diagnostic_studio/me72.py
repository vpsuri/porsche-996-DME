"""Strict ME7.2 read definitions, response validation, and fault decoding."""
from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files
import json
import math

from .safety import ME72_BLOCK_REQUESTS
from .temperature import celsius_to_fahrenheit

KNOWN_IDENTITY = ("996US02", "0041570264503613")
BLOCK_NAMES = {
    "2106": "Engine", "2104": "Fuel / oxygen · bank 1",
    "2105": "Fuel / oxygen · bank 2", "2107": "Tank / catalyst monitoring",
    "2108": "Misfire / roughness", "210A": "Pedal / throttle", "210B": "Sensor voltages",
}


class ReadResponseError(ValueError):
    """A complete response that cannot supply the requested reading."""


class NegativeResponse(ReadResponseError):
    def __init__(self, service: int, code: int):
        self.service, self.code = service, code
        super().__init__(f"DME refused service {service:02X} (response {code:02X}). No unlock was attempted.")


def kwp_payloads(response: str) -> list[bytes]:
    """Validate address, length and checksum of every returned KWP frame.

    Supports both short and explicit-length ISO 14230 frames. Adapter status
    text is never accepted as an empty or successful vehicle response.
    """
    payloads = []
    for line in response.splitlines():
        compact = "".join(line.split())
        if not compact:
            continue
        try:
            frame = bytes.fromhex(compact)
        except ValueError:
            raise ReadResponseError(f"Adapter response: {line.strip()}") from None
        if len(frame) < 5 or frame[0] & 0xC0 not in (0x80, 0xC0):
            raise ReadResponseError("Invalid KWP frame header.")
        if frame[1:3] != b"\xf1\x11":
            raise ReadResponseError("Response address does not match the ME7.2 DME.")
        length = frame[0] & 0x3F
        start = 3
        if not length:
            length, start = frame[3], 4
        if len(frame) != start + length + 1:
            raise ReadResponseError("Invalid KWP frame length.")
        if sum(frame[:-1]) & 0xFF != frame[-1]:
            raise ReadResponseError("Invalid KWP checksum.")
        payloads.append(frame[start:-1])
    if not payloads:
        raise ReadResponseError("No DME response.")
    return payloads


def positive_payload(response: str, prefix: bytes, service: int) -> bytes:
    payloads = kwp_payloads(response)
    if len(payloads) != 1:
        raise ReadResponseError("Expected one DME response.")
    payload = payloads[0]
    if len(payload) >= 3 and payload[:2] == bytes([0x7F, service]):
        raise NegativeResponse(service, payload[2])
    if not payload.startswith(prefix):
        raise ReadResponseError(f"Response does not match {prefix.hex(' ').upper()}.")
    return payload[len(prefix):]


@dataclass(frozen=True)
class ValueDefinition:
    identifier: str
    name: str
    request: str
    offset: int
    size: int
    signed: bool
    unit: str
    a: float
    b: float
    c: float
    d: float
    digits: int
    source_row: int

    @property
    def display_unit(self) -> str:
        return "°F" if self.unit == "°C" else self.unit

    def decode(self, data: bytes) -> dict:
        if self.offset + self.size > len(data):
            raise ReadResponseError(f"Short response for {self.name}.")
        raw_bytes = data[self.offset:self.offset + self.size]
        raw = int.from_bytes(raw_bytes, "little", signed=self.signed)
        # Formula 0: ((raw-C)/A)*D-B. Formula 1: (signed/A)*D-B.
        value = (raw - (0 if self.signed else self.c)) / self.a * self.d - self.b
        if not math.isfinite(value):
            raise ReadResponseError(f"Invalid result for {self.name}.")
        value = celsius_to_fahrenheit(value) if self.unit == "°C" else round(value, self.digits)
        return {"identifier": self.identifier, "name": self.name, "request": self.request,
                "value": value, "unit": self.display_unit, "raw": raw_bytes.hex().upper()}


def catalogue() -> dict:
    return json.loads(files("diagnostic_studio").joinpath("resources/me72.json").read_text(encoding="utf-8"))


def definitions() -> tuple[ValueDefinition, ...]:
    result = []
    for item in catalogue()["measurements"]:
        result.append(ValueDefinition(
            item["id"], item["name"], item["request"], item["offset"], item["size"],
            item["signed"], item["unit"], item["a"], item["b"], item["c"], item["d"],
            {"2106_00": 2, "2106_25": 1}.get(item["id"], item["digits"]), item["source_row"]))
    if {d.request for d in result} != ME72_BLOCK_REQUESTS or len(result) != 89:
        raise ValueError("Invalid bundled ME7.2 catalogue.")
    if any(d.size not in (1, 2) or d.a == 0 or d.offset < 0 for d in result):
        raise ValueError("Invalid bundled measurement definition.")
    return tuple(result)


VALUES = definitions()
BY_REQUEST = {request: tuple(d for d in VALUES if d.request == request) for request in BLOCK_NAMES}


def decode_block(request: str, response: str) -> list[dict]:
    if request not in ME72_BLOCK_REQUESTS:
        raise ValueError("Unknown ME7.2 measurement request.")
    data = positive_payload(response, bytes([0x61, int(request[2:], 16)]), 0x21)
    minimum = max(d.offset + d.size for d in BY_REQUEST[request])
    if len(data) < minimum:
        raise ReadResponseError(f"Short {request} block: {len(data)} bytes; at least {minimum} required.")
    return [d.decode(data) for d in BY_REQUEST[request]]


def decode_faults(response: str) -> list[dict]:
    """Decode only count + exact three-byte (big-endian ID, raw status) records.

    Other layouts are retained as raw evidence and reported as undecoded. We
    do not infer active/pending meaning from undocumented Porsche status bits.
    """
    payloads = kwp_payloads(response)
    first = payloads[0]
    if len(first) >= 3 and first[:2] == b"\x7f\x18":
        raise NegativeResponse(0x18, first[2])
    if len(first) < 2 or first[0] != 0x58:
        raise ReadResponseError("Unrecognized fault response. Raw response was saved.")
    count, records = first[1], first[2:]
    for continuation in payloads[1:]:
        if not continuation.startswith(b"\x58"):
            raise ReadResponseError("Unrecognized fault continuation. Raw response was saved.")
        records += continuation[1:]
    if len(records) != count * 3:
        raise ReadResponseError("Unrecognized fault record layout. Raw response was saved.")
    fault_map = {f["id"]: f for f in catalogue()["faults"]}
    result = []
    for pos in range(0, len(records), 3):
        identifier = int.from_bytes(records[pos:pos + 2], "big")
        item = fault_map.get(identifier, {})
        result.append({"id": identifier, "porsche_code": item.get("porsche_code", ""),
                       "pcode": "PCBU"[identifier >> 14] + str((identifier >> 12) & 3) + f"{identifier & 0xFFF:03X}",
                       "description": item.get("description", "Unknown ME7.2 fault ID"),
                       "status_raw": f"{records[pos + 2]:02X}"})
    return result
