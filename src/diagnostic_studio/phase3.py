"""One-shot, logged ME7.2 connection and read probe for the 2000 996 DME."""
from __future__ import annotations

from datetime import datetime, timezone
from collections.abc import Callable
import time

from .transport import SerialAdapter
from .temperature import celsius_to_fahrenheit


# KWP fast-init StartCommunication (0x81) to DME 0x11 from tester 0xF1.
# The final 0x44 is the modulo-256 sum of C1 11 F1 81.
SETUP = (
    "ATZ", "ATE0", "ATL0", "ATS0", "ATH1", "STPC", "STP25",
    "ATTAF1", "ATAL", "STPTO 1000", "ATSH8011F1",
)
INIT = "STIFI 25, 25, C111F18144"
READ = "2106"
ALLOWED = frozenset((*SETUP, INIT, READ))

# Read-only Informations entries in the Durametric ME7.2 definition.
IDENTITY_READS = {
    # ME7.2 acknowledges these 21 10 XX requests as 61 10, without echoing XX.
    "ignition_ranges": ("211003", b"\x61\x10"),
    "operating_hours": ("211005", b"\x61\x10"),
    "vin": ("211007", b"\x61\x10"),
    "data_version": ("1A9B", b"\x5a\x9b"),
    "dme_type_id": ("211008", b"\x61\x10"),
    "order_type": ("21100B", b"\x61\x10"),
    "country_code": ("21100C", b"\x61\x10"),
    "transmission_type": ("21100E", b"\x61\x10"),
    "transmission_number": ("21100F", b"\x61\x10"),
    "interior_equipment": ("211019", b"\x61\x10"),
}
IDENTITY_ALLOWED = frozenset((*SETUP, INIT, *(command for command, _ in IDENTITY_READS.values())))
STREAM_ALLOWED = IDENTITY_ALLOWED | {READ}

# ME7.2 ActualValue entries with ReqBlock="21,06" in POR_KWP2_01_ME72.xml.
# Each tuple is (name, byte offset, width, signed, divisor, scale, offset, digits).
# Keep the existing finer RPM and hot-film MAF precision in the report.
BLOCK_06_FIELDS = (
    ("rpm", 0, 2, False, 1, 0.25, 0, 2),
    ("engine_load_pct", 2, 2, False, 65536, 1536, 0, 2),
    ("actual_engine_torque_pct", 7, 2, False, 65536, 100, 0, 2),
    ("ambient_pressure_hpa", 22, 1, False, 1, 5, 0, 0),
    ("maf_kg_per_h", 25, 2, False, 1, 0.1, 0, 1),
    ("altitude_correction_factor", 28, 1, False, 256, 4, 0, 2),
    ("supply_voltage_v", 30, 1, False, 256, 19.46, 0, 2),
    ("intake_air_temp_f", 31, 1, False, 1, 0.75, 48, 1),
    ("engine_temp_f", 32, 1, False, 1, 0.75, 48, 1),
    ("engine_compartment_temp_f", 33, 1, False, 1, 0.75, 48, 1),
    ("oil_temp_f", 34, 1, False, 1, 0.75, 48, 1),
    ("catalytic_converter_temp_f", 35, 1, False, 1, 5, 50, 1),
    ("ignition_angle_deg_crank", 37, 1, True, 255, 191.25, 0, 2),
    ("specified_rpm", 40, 1, False, 1, 10, 0, 0),
    ("idle_loss_adaptation_pct", 45, 2, True, 32768, 100, 0, 2),
    ("ignition_timing_ms", 47, 2, False, 65536, 209.6, 0, 1),
    ("camshaft_position_1_deviation_deg_crank", 49, 2, True, 64, 1, 0, 2),
    ("camshaft_position_2_deviation_deg_crank", 51, 2, True, 64, 1, 0, 2),
    ("camshaft_bank_1_actual_angle_deg_crank", 53, 2, True, 256, 1, 0, 2),
    ("camshaft_bank_2_actual_angle_deg_crank", 55, 2, True, 256, 1, 0, 2),
    ("mass_air_flow_kg_per_h", 57, 2, False, 1, 0.1, 0, 1),
    ("carbon_canister_load", 59, 2, True, 65536, 128, 0, 2),
)

BLOCK_06_DISPLAY = (
    ("rpm", "RPM", "rpm", "live"),
    ("engine_load_pct", "Engine load", "%", "live"),
    ("actual_engine_torque_pct", "Actual engine torque", "%", "live"),
    ("ambient_pressure_hpa", "Ambient pressure", "hPa", "reference"),
    ("maf_kg_per_h", "Hot film MAF", "kg/h", "live"),
    ("altitude_correction_factor", "Altitude correction factor", "", "reference"),
    ("supply_voltage_v", "Supply voltage", "V", "live"),
    ("intake_air_temp_f", "Intake air temperature", "°F", "live"),
    ("engine_temp_f", "Engine temperature", "°F", "live"),
    ("engine_compartment_temp_f", "Engine compartment temperature", "°F", "reference"),
    ("oil_temp_f", "Oil temperature", "°F", "live"),
    ("catalytic_converter_temp_f", "Catalytic converter temperature", "°F", "live"),
    ("ignition_angle_deg_crank", "Ignition angle", "° crank", "live"),
    ("specified_rpm", "Specified RPM", "rpm", "live"),
    ("idle_loss_adaptation_pct", "Idle loss adaptation", "%", "reference"),
    ("ignition_timing_ms", "Ignition timing", "ms", "live"),
    ("camshaft_position_1_deviation_deg_crank", "Camshaft 1 deviation", "° crank", "reference"),
    ("camshaft_position_2_deviation_deg_crank", "Camshaft 2 deviation", "° crank", "reference"),
    ("camshaft_bank_1_actual_angle_deg_crank", "Camshaft bank 1 actual angle", "° crank", "reference"),
    ("camshaft_bank_2_actual_angle_deg_crank", "Camshaft bank 2 actual angle", "° crank", "reference"),
    ("mass_air_flow_kg_per_h", "Mass air flow", "kg/h", "live"),
    ("carbon_canister_load", "Carbon canister load", "", "reference"),
)


def decode_me72_block_06(response: str) -> dict[str, float]:
    """Decode all mapped numeric fields from a complete ME7.2 61 06 frame."""
    lines = _hex_lines(response)
    frames = [line for line in lines if len(line) >= 6 and line[1:5] == b"\xf1\x11\x61\x06"]
    if len(frames) != 1:
        raise ValueError("Expected exactly one ME7.2 61 06 frame")
    frame = frames[0]
    if frame[0] & 0xC0 != 0x80 or (frame[0] & 0x3F) != len(frame) - 4:
        raise ValueError("Invalid KWP2000 frame length")
    if sum(frame[:-1]) & 0xFF != frame[-1]:
        raise ValueError("Invalid KWP2000 checksum")
    data = frame[5:-1]
    if len(data) < 61:
        raise ValueError("Short ME7.2 block 06 response")
    values = {}
    for name, pos, width, signed, divisor, scale, offset, digits in BLOCK_06_FIELDS:
        raw = int.from_bytes(data[pos:pos + width], "little", signed=signed)
        decoded = raw / divisor * scale - offset
        values[name] = celsius_to_fahrenheit(decoded) if name.endswith("_temp_f") else round(decoded, digits)
    return values


def _hex_lines(response: str) -> list[bytes]:
    lines = []
    for line in response.splitlines():
        compact = "".join(line.split())
        if len(compact) >= 2 and len(compact) % 2 == 0:
            try:
                lines.append(bytes.fromhex(compact))
            except ValueError:
                pass
    return lines


def decode_me72_identity(response: str, name: str) -> dict:
    """Conservatively interpret a single mapped ME7.2 identification reply."""
    import re

    command, positive_prefix = IDENTITY_READS[name]
    if "NO DATA" in response.upper():
        return {"request": command, "status": "no_data", "raw": response}
    for frame in _hex_lines(response):
        if len(frame) < 6 or frame[1:3] != b"\xf1\x11":
            continue
        if (frame[0] & 0xC0) not in (0x80, 0xC0) or (frame[0] & 0x3F) != len(frame) - 4:
            continue
        if sum(frame[:-1]) & 0xFF != frame[-1]:
            continue
        payload = frame[3:-1]
        if payload.startswith(b"\x7f") and len(payload) >= 3:
            return {"request": command, "status": "negative_response", "code": f"{payload[2]:02X}", "raw": response}
        if not payload.startswith(positive_prefix):
            continue
        content = payload[len(positive_prefix):]
        result = {"request": command, "status": "positive_response", "raw": response}
        if name == "ignition_ranges" and len(content) >= 8:
            result["value"] = {
                "range_1": {
                    "ignitions": int.from_bytes(content[4:6], "little"),
                    "hours_at_event": int.from_bytes(content[0:2], "little") / 10,
                },
                "range_2": {
                    "ignitions": int.from_bytes(content[6:8], "little"),
                    "hours_at_event": int.from_bytes(content[2:4], "little") / 10,
                },
            }
            result["status"] = "decoded"
        elif name == "operating_hours" and len(content) >= 2:
            result["value"] = int.from_bytes(content[0:2], "little") / 10
            result["status"] = "decoded"
        elif name == "order_type" and len(content) >= 3:
            result["value"] = int.from_bytes(content[0:3], "big")
            result["status"] = "decoded"
        elif name == "country_code" and content:
            result["value"] = content[0]
            result["status"] = "decoded"
        elif name == "vin":
            text = "".join(chr(byte) if 32 <= byte < 127 else " " for byte in content).strip()
            match = re.search(r"[A-HJ-NPR-Z0-9]{17}", text)
            if match:
                result["value"] = match.group()
                result["status"] = "decoded"
        else:
            if content and all(byte == 0 or 32 <= byte < 127 for byte in content):
                text = content.decode("ascii").strip("\x00 ")
                if text:
                    result["value"] = text
                    result["status"] = "decoded"
            else:
                text = "".join(chr(byte) if 32 <= byte < 127 else " " for byte in content).strip()
                if text:
                    result["text_candidate"] = text
        return result
    return {"request": command, "status": "unrecognized_response", "raw": response}


def run_phase3_info(adapter: SerialAdapter) -> dict:
    """Read mapped DME identity fields once and preserve raw replies."""
    report = {
        "phase": "3", "mode": "live", "identity": True, "read_only": True,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "target": "996 ME7.2 DME address 0x11", "setup": {}, "init": None,
        "reads": {}, "security_attempted": False, "errors": [],
    }
    try:
        for command in SETUP:
            response = adapter.transact_exact(command, IDENTITY_ALLOWED)
            report["setup"][command] = response
            if command != "STPC" and ("?" in response or "ERROR" in response.upper()):
                raise ValueError(f"Adapter rejected {command}: {response!r}")
        report["init"] = adapter.transact_exact(INIT, IDENTITY_ALLOWED, timeout=8.0)
        if not any(0xC1 in line for line in _hex_lines(report["init"])):
            raise ValueError(f"No positive StartCommunication response: {report['init']!r}")
        report["reads"] = _read_me72_information(adapter, IDENTITY_ALLOWED)
    except (ValueError, TimeoutError, OSError) as exc:
        report["errors"].append(str(exc))
    finally:
        adapter.close()
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
    return report


def _read_me72_information(
    adapter: SerialAdapter,
    allowed: frozenset[str],
    on_info: Callable[[str, dict], None] | None = None,
) -> dict[str, dict]:
    """Read each mapped information item once in the current DME session."""
    reads = {}
    for name, (command, _) in IDENTITY_READS.items():
        try:
            response = adapter.transact_exact(command, allowed, timeout=8.0)
            entry = decode_me72_identity(response, name)
        except (ValueError, TimeoutError, OSError) as exc:
            entry = {"request": command, "status": "error", "error": str(exc)}
        reads[name] = entry
        if on_info:
            on_info(name, entry)
    return reads


def run_phase3_probe(adapter: SerialAdapter) -> dict:
    """Stop after the first enhanced read; record every raw adapter response."""
    report = {
        "phase": "3", "mode": "live", "started_at": datetime.now(timezone.utc).isoformat(),
        "target": "996 ME7.2 DME address 0x11", "setup": {}, "init": None,
        "read": None, "measurements": {}, "security_attempted": False, "errors": [],
    }
    try:
        for command in SETUP:
            response = adapter.transact_exact(command, ALLOWED)
            report["setup"][command] = response
            if command != "STPC" and ("?" in response or "ERROR" in response.upper()):
                raise ValueError(f"Adapter rejected {command}: {response!r}")
        report["init"] = adapter.transact_exact(INIT, ALLOWED, timeout=8.0)
        if not any(0xC1 in line for line in _hex_lines(report["init"])):
            raise ValueError(f"No positive StartCommunication response: {report['init']!r}")
        report["read"] = adapter.transact_exact(READ, ALLOWED, timeout=8.0)
        if any(b"\x7f\x21" in line for line in _hex_lines(report["read"])):
            report["read_status"] = "negative response"
        elif any(line[1:5] == b"\xf1\x11\x61\x06" for line in _hex_lines(report["read"])):
            report["read_status"] = "positive response"
            report["measurements"] = decode_me72_block_06(report["read"])
        else:
            raise ValueError(f"No interpretable 21 06 response: {report['read']!r}")
    except (ValueError, TimeoutError, OSError) as exc:
        report["errors"].append(str(exc))
    finally:
        adapter.close()
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
    return report


def run_phase3_stream(
    adapter: SerialAdapter,
    duration_s: float,
    interval_s: float = 2.0,
    on_block: Callable[[dict], None] | None = None,
    on_info: Callable[[str, dict], None] | None = None,
) -> dict:
    """Read information once, then poll complete 21 06 blocks."""
    if interval_s < 1.5:
        raise ValueError("Phase 3 interval must be at least 1.5 seconds")
    report = {
        "phase": "3", "mode": "live", "stream": True, "read_only": True,
        "started_at": datetime.now(timezone.utc).isoformat(), "target": "996 ME7.2 DME address 0x11",
        "interval_s": interval_s, "setup": {}, "init": None, "identity_reads": {}, "samples": [],
        "measurements": {}, "security_attempted": False, "errors": [],
    }
    try:
        for command in SETUP:
            response = adapter.transact_exact(command, STREAM_ALLOWED)
            report["setup"][command] = response
            if command != "STPC" and ("?" in response or "ERROR" in response.upper()):
                raise ValueError(f"Adapter rejected {command}: {response!r}")
        report["init"] = adapter.transact_exact(INIT, STREAM_ALLOWED, timeout=8.0)
        if not any(0xC1 in line for line in _hex_lines(report["init"])):
            raise ValueError(f"No positive StartCommunication response: {report['init']!r}")

        report["identity_reads"] = _read_me72_information(adapter, STREAM_ALLOWED, on_info)

        started = time.monotonic()
        next_due = started
        failures = 0
        while duration_s <= 0 or time.monotonic() - started < duration_s:
            delay = next_due - time.monotonic()
            if delay > 0:
                time.sleep(min(delay, 0.1))
                continue
            sent_at = time.monotonic()
            try:
                response = adapter.transact_exact(READ, STREAM_ALLOWED, timeout=8.0)
                values = decode_me72_block_06(response)
                sample = {"timestamp": datetime.now(timezone.utc).isoformat(), "measurements": values}
                report["samples"].append(sample)
                report["measurements"] = values
                if on_block:
                    on_block(sample)
                failures = 0
            except (ValueError, TimeoutError, OSError) as exc:
                failures += 1
                report["errors"].append(f"21 06: {exc}")
                if failures >= 3:
                    break
            next_due = max(sent_at + interval_s, time.monotonic() + 0.25)
    except KeyboardInterrupt:
        report["interrupted"] = True
    except (ValueError, TimeoutError, OSError) as exc:
        report["errors"].append(str(exc))
    finally:
        adapter.close()
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
    return report
