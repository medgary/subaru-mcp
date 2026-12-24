"""Deterministic, in-memory virtual ECU model."""

from collections.abc import Mapping


class VirtualEcuError(ValueError):
    """Invalid virtual ECU configuration, address or request."""


def _validate_address(address: int) -> None:
    if type(address) is not int or not 0 <= address <= 0xFFFFFF:
        raise VirtualEcuError("Invalid address")


def _validate_value(value: int) -> None:
    if type(value) is not int or not 0 <= value <= 255:
        raise VirtualEcuError("Invalid byte value")


class VirtualEcu:
    def __init__(
        self,
        *,
        ssm_id: bytes,
        rom_id: bytes,
        capabilities: bytes,
        memory: Mapping[int, int],
    ) -> None:
        if not isinstance(ssm_id, bytes) or len(ssm_id) != 3:
            raise VirtualEcuError("Invalid SSM ID")
        if not isinstance(rom_id, bytes) or len(rom_id) != 5:
            raise VirtualEcuError("Invalid ROM ID")
        if not isinstance(capabilities, bytes) or len(capabilities) > 246:
            raise VirtualEcuError("Invalid capabilities")
        if not isinstance(memory, Mapping):
            raise VirtualEcuError("Invalid memory mapping")
        self._memory = dict(memory)
        for address, value in self._memory.items():
            _validate_address(address)
            _validate_value(value)
        self._identity = ssm_id + rom_id + capabilities

    def read_address(self, address: int) -> int:
        _validate_address(address)
        if address not in self._memory:
            raise VirtualEcuError("Unknown address")
        return self._memory[address]

    def set_value(self, address: int, value: int) -> None:
        self.read_address(address)
        _validate_value(value)
        self._memory[address] = value

    def handle_request(self, body: bytes, *, is_can: bool) -> bytes:
        if not isinstance(body, bytes) or not isinstance(is_can, bool):
            raise VirtualEcuError("Invalid request type")
        if body == (b"\xaa" if is_can else b"\xbf"):
            return (b"\xea" if is_can else b"\xff") + self._identity
        if not body.startswith(b"\xa8\x00") or not 5 <= len(body) <= 254:
            raise VirtualEcuError("Unsupported or malformed request")
        if (len(body) - 2) % 3:
            raise VirtualEcuError("Incomplete address")
        addresses = [
            int.from_bytes(body[i : i + 3], "big") for i in range(2, len(body), 3)
        ]
        return b"\xe8" + bytes(self.read_address(address) for address in addresses)
