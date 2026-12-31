"""QA-03A probe: one group read of two addresses on a stationary car.

Standard library only. Every step prints what it sends and what the adapter
answers; the whole transcript goes to a local log file outside the repository.

Safety rules encoded here:
- one link check, one control single-address read, one group exchange, no retry;
- the manual ISO-TP framing stage needs an explicit flag and a typed confirmation;
- the ECU identity is printed as length plus a hash, not as raw ROM bytes.

Usage:
    python tools/qa03a_probe.py --host 192.168.0.10
    python tools/qa03a_probe.py --host 192.168.0.10 --stage link
    python tools/qa03a_probe.py --host 192.168.0.10 --manual --i-accept-manual-framing
"""

from __future__ import annotations

import argparse
import hashlib
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# QA-02 approved one-byte definitions: relative engine load and coolant.
LOAD = "000007"
COOLANT = "000008"

PREFIX = "A800"  # opcode A8 and the fixed 00 byte
SINGLE_BODY = PREFIX + LOAD  # A8 00 + one 24-bit address, 5 bytes
GROUP_BODY = PREFIX + LOAD + COOLANT  # A8 00 + two 24-bit addresses, 8 bytes

SETUP = ("ATZ", "ATE0", "ATI", "ATSP6", "ATCAF1", "ATH0", "ATSH7E0", "ATCRA7E8")

STOP_WORDS = ("NO DATA", "STOPPED", "BUFFER FULL", "UNABLE TO CONNECT", "ERROR")


class Probe:
    def __init__(self, host: str, port: int, log: Path, hide_identity: bool) -> None:
        self.host = host
        self.port = port
        self.log = log
        self.hide_identity = hide_identity
        self.sock: socket.socket | None = None

    def say(self, text: str) -> None:
        stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
        line = f"[{stamp}] {text}"
        print(line)
        with self.log.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def open(self) -> None:
        self.sock = socket.create_connection((self.host, self.port), timeout=5)
        self.sock.settimeout(0.4)
        self.say(f"connected to {self.host}:{self.port}")

    def close(self) -> None:
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    def _read_until_prompt(self, window: float) -> str:
        assert self.sock is not None
        chunks: list[bytes] = []
        deadline = time.monotonic() + window
        while time.monotonic() < deadline:
            try:
                piece = self.sock.recv(4096)
            except socket.timeout:
                if chunks and b">" in b"".join(chunks):
                    break
                continue
            if not piece:
                break
            chunks.append(piece)
            if b">" in piece:
                break
        return b"".join(chunks).decode("ascii", "replace")

    def read_raw(self, window: float) -> str:
        return self._read_until_prompt(window)

    def command(self, cmd: str, window: float = 1.2) -> str:
        assert self.sock is not None
        self.sock.sendall(cmd.encode("ascii") + b"\r")
        raw = self._read_until_prompt(window)
        clean = raw.replace("\r", "\n")
        lines = [ln.strip() for ln in clean.split("\n") if ln.strip()]
        if lines and lines[0].replace(" ", "").upper() == cmd.replace(" ", "").upper():
            lines = lines[1:]
        text = " | ".join(ln for ln in lines if ln != ">")
        self.say(f"> {cmd}")
        self.say(f"< {text or '(пусто)'}")
        return text.upper()

    def at(self, cmd: str, window: float = 1.2) -> str:
        return self.command(cmd, window)

    def classify(self, text: str) -> str:
        for word in STOP_WORDS:
            if word in text:
                return word
        if text.startswith("E8"):
            return "OK"
        if text.startswith("EA"):
            return "IDENTITY"
        return "OTHER"


def require_ok(text: str, label: str) -> None:
    if "OK" not in text.split(" | ")[0] and text.strip() != "OK":
        raise SystemExit(f"стоп: {label} не подтверждён адаптером ({text!r})")


def confirm(question: str) -> None:
    answer = input(f"{question} Введите 'да' для продолжения: ").strip().lower()
    if answer not in ("да", "yes", "y"):
        raise SystemExit("остановлено оператором")


def stage_link(probe: Probe) -> None:
    probe.say("=== шаг 1: связь и конфигурация ===")
    probe.at("ATZ", 3.0)
    probe.at("ATE0")
    probe.at("ATI")
    for cmd in SETUP[3:]:
        probe.at(cmd)
    probe.say("канал настроен: ISO 15765-4 CAN 11/500, заголовок 7E0, приём 7E8")


def stage_identity(probe: Probe) -> None:
    probe.say("=== шаг 2: идентификация ECU (AA), ответ прячем ===")
    text = probe.at("AA", 4.0)
    kind = probe.classify(text)
    if kind == "IDENTITY":
        payload = text.split(" | ")[0].replace(" ", "")
        digest = hashlib.sha256(payload.encode()).hexdigest()[:16]
        probe.say(f"identity: длина {len(payload) // 2} байт, sha256[:16]={digest}")
        if not probe.hide_identity:
            probe.say(f"identity raw: {payload}")
    else:
        probe.say(f"идентификация не получена: {kind}")
        raise SystemExit("стоп: нет ответа на AA, дальше не идём")


def stage_single(probe: Probe) -> None:
    probe.say(f"=== шаг 3: контрольное одиночное чтение p1 (адрес 0x{LOAD}) ===")
    text = probe.at(SINGLE_BODY, 2.0)
    kind = probe.classify(text)
    probe.say(f"результат: {kind}")
    if kind != "OK":
        raise SystemExit("стоп: одиночное чтение не подтверждено, группу не отправляем")


def stage_group(probe: Probe) -> str:
    probe.say(f"=== шаг 4: один групповой обмен N=2, тело {len(GROUP_BODY) // 2} байт ===")
    text = probe.at(GROUP_BODY, 3.0)
    kind = probe.classify(text)
    probe.say(f"результат группы: {kind} ({text or 'пусто'})")
    return kind


def stage_manual(probe: Probe) -> None:
    probe.say("=== шаг 5: ручная сегментация, ATCAF0 ===")
    probe.say("внимание: кадры уходят на шину вручную, ответ ECU может быть сырым")
    confirm("Отправляем первый кадр ISO-TP вручную?")
    probe.at("ATCAF0")
    probe.at("ATSH7E0")
    probe.at("ATCRA7E8")
    first = "1008A80000000700"  # PCI 10 08 + A8 00 00 00 07 00
    probe.at(first, 2.0)
    time.sleep(0.2)
    flow = probe.read_raw(1.5)
    probe.say(f"< FC: {flow.replace(chr(13), ' ').replace(chr(10), ' ').strip() or '(нет)'}")
    confirm("Пришёл flow control и отправляем второй кадр?")
    probe.at("2100080000000000", 2.0)  # 21 00 08 + padding
    time.sleep(0.3)
    tail = probe.read_raw(2.0)
    probe.say(f"< ответ: {tail.replace(chr(13), ' ').replace(chr(10), ' ').strip() or '(нет)'}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="IP адаптера в Wi-Fi сети")
    parser.add_argument("--port", type=int, default=35000)
    parser.add_argument(
        "--stage",
        choices=("all", "link", "identity", "single", "group"),
        default="all",
        help="all: связь, идентификация, контроль, группа",
    )
    parser.add_argument("--manual", action="store_true", help="добавить ручную сегментацию")
    parser.add_argument(
        "--i-accept-manual-framing",
        action="store_true",
        help="подтверждение, что ручные кадры разрешены владельцем",
    )
    parser.add_argument("--log", default="qa03a-probe.log")
    parser.add_argument("--show-identity", action="store_true")
    args = parser.parse_args()

    if args.manual and not args.i_accept_manual_framing:
        print("ручная сегментация требует флага --i-accept-manual-framing")
        return 2

    probe = Probe(args.host, args.port, Path(args.log), not args.show_identity)
    probe.say(f"=== QA-03A probe, {datetime.now(timezone.utc).isoformat()} ===")
    try:
        probe.open()
        if args.stage in ("all", "link"):
            stage_link(probe)
        if args.stage in ("all", "identity"):
            stage_identity(probe)
        if args.stage in ("all", "single"):
            stage_single(probe)
        if args.stage in ("all", "group"):
            kind = stage_group(probe)
            probe.say(f"итог по группе: {kind}")
            if kind != "OK" and args.manual:
                stage_manual(probe)
            elif kind != "OK":
                probe.say(
                    "группа не прошла; ручная сегментация не запрошена, "
                    "реальный путь остаётся выключенным"
                )
    finally:
        probe.close()
        probe.say("=== конец ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
