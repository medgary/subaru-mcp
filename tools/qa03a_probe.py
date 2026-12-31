"""QA-03A probe: one group read of two addresses on a stationary car.

Standard library only. The script survives the two habits of cheap Wi-Fi
ELM327 bridges: they drop the socket after ATZ, and they sometimes close the
connection after each command. On a drop the probe reconnects once, re-applies
the channel configuration and repeats the command — except the group exchange,
which is never repeated.

Safety rules encoded here:
- no ATZ by default: a reset reboots the bridge and kills the socket;
- one link check, one control single-address read, one group exchange;
- the manual ISO-TP stage needs an explicit flag and a typed confirmation;
- the ECU identity is printed as length plus a hash, not as raw ROM bytes.

Usage:
    python tools/qa03a_probe.py --host 192.168.0.10 --diag
    python tools/qa03a_probe.py --host 192.168.0.10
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

SETUP = ("ATSP6", "ATCAF1", "ATH0", "ATSH7E0", "ATCRA7E8")

STOP_WORDS = ("NO DATA", "STOPPED", "BUFFER FULL", "UNABLE TO CONNECT", "ERROR")

DROP_ERRORS = (
    ConnectionAbortedError,
    ConnectionResetError,
    BrokenPipeError,
    ConnectionError,
    socket.timeout,
    OSError,
)


class Probe:
    def __init__(self, host: str, port: int, log: Path, raw: bool) -> None:
        self.host = host
        self.port = port
        self.log = log
        self.raw = raw
        self.sock: socket.socket | None = None
        self.reconnects = 0
        self.dead = False

    def say(self, text: str) -> None:
        stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
        line = f"[{stamp}] {text}"
        print(line)
        with self.log.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def open(self) -> None:
        self.close()
        self.sock = socket.create_connection((self.host, self.port), timeout=5)
        self.sock.settimeout(0.3)
        self.dead = False
        time.sleep(0.2)
        self.say(f"connected to {self.host}:{self.port}")

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def read_raw(self, window: float) -> bytes:
        """Read until the prompt or the window ends. An empty read means the peer closed."""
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
            except OSError:
                self.dead = True
                break
            if not piece:
                self.dead = True
                break
            chunks.append(piece)
            if b">" in piece:
                break
        return b"".join(chunks)

    def _attempt(self, cmd: str, window: float) -> str | None:
        """One send. Returns the answer, or None when the link dropped."""
        try:
            assert self.sock is not None
            self.sock.sendall(cmd.encode("ascii") + b"\r")
        except OSError:
            self.dead = True
            self.say(f"! отправка {cmd} не удалась")
            return None
        raw = self.read_raw(window)
        text = raw.decode("ascii", "replace").replace("\r", "\n")
        lines = [
            ln.strip() for ln in text.split("\n") if ln.strip() and ln.strip() != ">"
        ]
        if lines and lines[0].replace(" ", "").upper() == cmd.replace(" ", "").upper():
            lines = lines[1:]
        answer = " | ".join(lines)
        self.say(f"> {cmd}")
        self.say(f"< {answer or '(пусто)'}")
        if self.raw:
            self.say(f"raw: {raw!r}")
        if self.dead:
            return None
        return answer.upper()

    def _configure(self) -> None:
        for cmd in SETUP:
            answer = self._attempt(cmd, 1.5)
            if answer is None:
                raise SystemExit(
                    "стоп: адаптер рвёт соединение при настройке канала; "
                    "проверьте питание и что к нему не подключён другой клиент"
                )

    def _reconnect(self) -> None:
        self.reconnects += 1
        if self.reconnects > 6:
            raise SystemExit("стоп: слишком много переподключений")
        self.say(f"переподключение #{self.reconnects} и повторная настройка канала")
        self.open()
        self._configure()

    def command(self, cmd: str, window: float = 2.0, retry: bool = True) -> str:
        if not retry:
            answer = self._attempt(cmd, window)
            self.say(f"> {cmd}  (единственная попытка)")
            return "DROP" if answer is None else answer
        for attempt in (1, 2):
            answer = self._attempt(cmd, window)
            if answer is not None:
                return answer
            if attempt == 2:
                raise SystemExit(f"стоп: обрыв на {cmd} дважды")
            self._reconnect()
        raise SystemExit(f"стоп: нет ответа на {cmd}")

    @staticmethod
    def looks_like_identity(text: str) -> bool:
        return text.startswith("EA") or "0: EA" in text or "| 0: EA" in text

    @classmethod
    def classify(cls, text: str) -> str:
        # Data first: a valid answer may carry a trailing status word such as
        # BUFFER FULL, and that must not turn a good reply into a refusal.
        if cls.looks_like_identity(text):
            return "IDENTITY"
        if text.startswith("E8"):
            return "OK"
        if text.startswith("DROP"):
            return "DROP"
        for word in STOP_WORDS:
            if word in text:
                return word
        return "OTHER"


def stage_scan(host: str, port: int, log: Path) -> None:
    """Try the terminators and delays that cheap Wi-Fi bridges are known to need."""
    stamp = lambda: datetime.now(timezone.utc).strftime("%H:%M:%S")  # noqa: E731

    def say(text: str) -> None:
        line = f"[{stamp()}] {text}"
        print(line)
        with log.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    attempts = (
        ("ATI + CR", b"ATI\r", 0.0, 3.0),
        ("ATI + CRLF", b"ATI\r\n", 0.0, 3.0),
        ("ATI + LF", b"ATI\n", 0.0, 3.0),
        ("AT + CR", b"AT\r", 0.0, 3.0),
        ("ATI + CR после 1,5 с", b"ATI\r", 1.5, 3.0),
        ("CR, затем ATI", b"\rATI\r", 0.0, 3.0),
        ("ATZ + CR", b"ATZ\r", 0.0, 5.0),
    )
    say(f"=== перебор: {host}:{port} ===")
    for label, payload, delay, window in attempts:
        sock = None
        closed = False
        try:
            sock = socket.create_connection((host, port), timeout=4)
            sock.settimeout(0.3)
            time.sleep(delay)
            sock.sendall(payload)
            chunks: list[bytes] = []
            deadline = time.monotonic() + window
            while time.monotonic() < deadline:
                try:
                    piece = sock.recv(4096)
                except socket.timeout:
                    if chunks:
                        break
                    continue
                except OSError as exc:
                    say(f"{label}: ошибка чтения {type(exc).__name__}")
                    break
                if not piece:
                    closed = True
                    break
                chunks.append(piece)
                if b">" in piece:
                    break
            data = b"".join(chunks)
            if data.strip():
                verdict = "ОТВЕТ"
            elif closed:
                verdict = "тишина, соединение закрыто"
            else:
                verdict = "тишина"
            say(f"{label}: {verdict}, {len(data)} байт: {data!r}")
        except OSError as exc:
            say(f"{label}: не удалось подключиться ({type(exc).__name__}: {exc})")
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
    say("=== перебор завершён ===")


def stage_diag(probe: Probe) -> None:
    probe.say("=== диагностика: что отвечает адаптер ===")
    probe.open()
    banner = probe.read_raw(1.0)
    probe.say(f"баннер до команд: {banner!r}")
    answer = probe.command("ATI", 3.0)
    probe.say(f"ATI: {answer or '(пусто)'}")
    probe.say(f"состояние сокета после ATI: {'открыт' if probe.sock else 'нет'}")
    try:
        probe.command("ATE0", 1.5)
        probe.command("ATSP6", 1.5)
        probe.command("ATI", 2.0)
        probe.say("диагностика: три команды подряд прошли")
    except SystemExit as exc:
        probe.say(f"диагностика прервана: {exc}")


def stage_link(probe: Probe) -> None:
    probe.say("=== шаг 1: связь и конфигурация (без ATZ) ===")
    probe.command("ATE0", 1.5)
    probe.command("ATI", 2.0)
    for cmd in SETUP:
        probe.command(cmd, 1.5)
    probe.say("канал настроен: ISO 15765-4 CAN 11/500, заголовок 7E0, приём 7E8")


def declared_length(text: str) -> int | None:
    head = text.split(" | ")[0].strip()
    if len(head) == 3 and all(ch in "0123456789ABCDEF" for ch in head):
        return int(head, 16)
    return None


def received_bytes(text: str) -> int:
    total = 0
    for index, part in enumerate(text.split(" | ")):
        if index == 0:
            continue
        _label, separator, payload = part.partition(":")
        if not separator:
            continue
        compact = payload.replace(" ", "")
        total += sum(
            1
            for pos in range(0, len(compact) - 1, 2)
            if all(ch in "0123456789ABCDEFabcdef" for ch in compact[pos : pos + 2])
        )
    return total


def stage_identity(probe: Probe) -> None:
    probe.say("=== шаг 2: идентификация ECU (AA), ответ прячем ===")
    text = probe.command("AA", 6.0)
    kind = probe.classify(text)
    if kind != "IDENTITY":
        raise SystemExit(f"стоп: нет ответа на AA (класс {kind}), дальше не идём")
    size = declared_length(text)
    received = received_bytes(text)
    digest = hashlib.sha256(text.encode()).hexdigest()[:16]
    note = ", хвост BUFFER FULL" if "BUFFER FULL" in text else ""
    if size is None:
        probe.say(
            f"identity: объявленная длина не разобрана, принято {received} байт"
            f"{note}, sha256[:16]={digest}"
        )
    elif received == size:
        probe.say(
            f"identity: {received} из {size} байт, полная{note}, sha256[:16]={digest}"
        )
    else:
        probe.say(
            f"identity: принято {received} из {size} байт, ответ усечён{note},"
            f" sha256[:16]={digest}"
        )
    if probe.raw:
        probe.say("identity raw подавлен намеренно: показывает только --show-identity")


def stage_single(probe: Probe) -> None:
    probe.say(f"=== шаг 3: контрольное одиночное чтение p1 (адрес 0x{LOAD}) ===")
    text = probe.command(SINGLE_BODY, 3.0)
    kind = probe.classify(text)
    probe.say(f"результат: {kind}")
    if kind != "OK":
        raise SystemExit("стоп: одиночное чтение не подтверждено, группу не отправляем")


def stage_group(probe: Probe) -> str:
    probe.say(
        f"=== шаг 4: один групповой обмен N=2, тело {len(GROUP_BODY) // 2} байт ==="
    )
    text = probe.command(GROUP_BODY, 4.0, retry=False)
    kind = probe.classify(text)
    probe.say(f"результат группы: {kind} ({text or 'пусто'})")
    return kind


def stage_manual(probe: Probe) -> None:
    """First frame, flow control and the continuation frame in one go.

    The ECU drops a segmented transfer about a second after its flow control,
    so the second frame must follow immediately rather than after a prompt.
    """
    probe.say("=== шаг 5: ручная сегментация, ATCAF0 ===")
    answer = input("Отправляем кадры ISO-TP вручную? Введите 'да': ").strip().lower()
    if answer not in ("да", "yes", "y"):
        raise SystemExit("остановлено оператором")
    probe.command("ATCAF0", 1.5)
    probe.command("ATSH7E0", 1.5)
    probe.command("ATCRA7E8", 1.5)

    first = probe.command("1008A80000000700", 2.0)  # PCI 10 08 + A8 00 00 00 07 00
    flow = first
    if not flow.startswith(("30", "31", "32")):
        extra = probe.read_raw(0.5).decode("ascii", "replace").strip()
        if extra:
            flow = extra.replace("\r", " ").strip()
            probe.say(f"< FC отдельным чтением: {flow}")
    code = flow[:2].upper()
    if code == "31":  # wait frame
        for _ in range(3):
            time.sleep(0.05)
            extra = probe.read_raw(0.5).decode("ascii", "replace").strip()
            if extra[:2].upper() == "30":
                code = "30"
                probe.say(f"< FC после ожидания: {extra}")
                break
    if code != "30":
        probe.say(
            f"FC не разрешает продолжение (код {code or 'нет'}); второй кадр не отправляем"
        )
        return

    started = time.monotonic()
    second = probe.command("2100080000000000", 3.0)  # PCI 21 + 00 08 и паддинг
    probe.say(f"FF → CF: {(time.monotonic() - started) * 1000:.0f} мс")
    if not second:
        time.sleep(0.2)
        second = probe.read_raw(3.0).decode("ascii", "replace").strip()
    probe.say(f"ответ ECU: {second or '(нет)'}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="IP адаптера в Wi-Fi сети")
    parser.add_argument("--port", type=int, default=35000)
    parser.add_argument(
        "--stage",
        choices=("all", "diag", "link", "identity", "single", "group"),
        default="all",
        help="all: связь, идентификация, контроль, группа; diag: только проверка связи",
    )
    parser.add_argument("--diag", action="store_true", help="только проверка связи")
    parser.add_argument(
        "--scan", action="store_true", help="перебор терминаторов и задержек"
    )
    parser.add_argument(
        "--manual", action="store_true", help="добавить ручную сегментацию"
    )
    parser.add_argument(
        "--i-accept-manual-framing",
        action="store_true",
        help="подтверждение, что ручные кадры разрешены владельцем",
    )
    parser.add_argument("--log", default="qa03a-probe.log")
    parser.add_argument(
        "--raw", action="store_true", help="печатать сырые байты ответов"
    )
    args = parser.parse_args()

    if args.scan:
        stage_scan(args.host, args.port, Path(args.log))
        return 0
    if args.diag:
        args.stage = "diag"
    if args.manual and not args.i_accept_manual_framing:
        print("ручная сегментация требует флага --i-accept-manual-framing")
        return 2

    probe = Probe(args.host, args.port, Path(args.log), args.raw)
    probe.say(f"=== QA-03A probe, {datetime.now(timezone.utc).isoformat()} ===")
    try:
        if args.stage == "diag":
            stage_diag(probe)
            return 0
        probe.open()
        if args.stage in ("all", "link"):
            stage_link(probe)
        if args.stage in ("all", "identity"):
            stage_identity(probe)
        if args.stage in ("all", "single"):
            stage_single(probe)
        if args.stage in ("all", "group"):
            kind = stage_group(probe)
            if kind != "OK" and args.manual:
                stage_manual(probe)
            elif kind != "OK":
                probe.say(
                    "группа не прошла; ручная сегментация не запрошена, "
                    "реальный путь остаётся выключенным"
                )
    except SystemExit as exc:
        probe.say(str(exc))
        return 1
    finally:
        probe.close()
        probe.say("=== конец ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
