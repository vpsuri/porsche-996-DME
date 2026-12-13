"""The live command boundary. Keep it deliberately small and auditable."""
import re

STATIC_COMMANDS = {
    "ATI", "STI", "ATZ", "ATE0", "ATL0", "ATS0", "ATH1", "ATSP0", "ATDP", "ATDPN", "ATRV", "0100",
    # Standard SAE J1979 Mode 01 reads implemented by the streaming engine.
    "0103", "0104", "0105", "0106", "0107", "0108", "0109", "010A", "010B", "010C", "010D", "010E",
    "010F", "0110", "0111", "0114", "0115", "0116", "0117", "0118", "0119", "011A", "011B", "011F",
    "012F", "0133", "0142", "0149", "014A", "014B", "015C", "015E",
    # Read-only SAE J1979 identity / DTC services; never clear (Mode 04).
    "0900", "0902", "0904", "0906", "090A", "03", "07", "0A",
}
PID_BITMAPS = {"0100", "0120", "0140", "0160", "0180", "01A0"}

# Fixed ME7.2 policy. A caller-supplied allowlist can narrow this policy only.
# 0x21 reads local identifiers; the second byte is the exact record number.
ME72_BLOCK_REQUESTS = frozenset({"2104", "2105", "2106", "2107", "2108", "210A", "210B"})
ME72_SETUP = frozenset({
    "ATZ", "ATE0", "ATL0", "ATS0", "ATH1", "STPC", "STP25", "ATTAF1",
    "ATAL", "STPTO 1000", "ATSH8011F1", "STIFI 25, 25, C111F18144",
})
ME72_IDENTITY = frozenset({
    "211003", "211005", "211007", "1A9B", "211008", "21100B",
    "21100C", "21100E", "21100F", "211019",
})
ME72_FAULT_READ = "1800FF00"
ME72_READ_ONLY = ME72_SETUP | ME72_IDENTITY | ME72_BLOCK_REQUESTS | {ME72_FAULT_READ, "3E", "82", "ATI", "STI"}


def require_read_only_exact(command: str) -> str:
    """Enforce the global wire policy, including caller-supplied command sets.

    No normalization: spaces, suffixes, CR/LF injection and alternate encodings
    must not change the meaning of an audited command.
    """
    if command not in ME72_READ_ONLY and command not in STATIC_COMMANDS and command not in PID_BITMAPS:
        raise ValueError(f"Blocked by read-only wire policy: {command!r}")
    return command

def is_allowed(command: str) -> bool:
    command = command.strip().upper()
    return command in STATIC_COMMANDS or command in PID_BITMAPS

def require_allowed(command: str) -> str:
    normalized = command.strip().upper()
    if not is_allowed(normalized):
        raise ValueError(f"Blocked by read-only policy: {command!r}")
    if not re.fullmatch(r"(?:AT[A-Z0-9]+|STI|[0-9A-F]{2}|[0-9A-F]{4})", normalized):
        raise ValueError("Malformed command")
    return normalized
