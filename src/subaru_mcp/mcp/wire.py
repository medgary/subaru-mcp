"""Bounded newline-delimited UTF-8 JSON-RPC framing for stdio."""

import asyncio
import json
import math
from typing import Any, BinaryIO, NoReturn

from mcp import types
from pydantic import ValidationError

from subaru_mcp.mcp.application import Application
from subaru_mcp.mcp.models import TOOLS, describe

MAX_BYTES = 256 * 1024
VERSION = "2025-11-25"
type RequestId = str | int | None
type Object = dict[str, Any]


def _json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _response(key: RequestId, result: Object) -> bytes:
    return _json({"jsonrpc": "2.0", "id": key, "result": result}).encode()


def _error(key: RequestId, code: int, message: str) -> bytes:
    return _json(
        {"jsonrpc": "2.0", "id": key, "error": {"code": code, "message": message}}
    ).encode()


def _failure(key: RequestId, code: str) -> bytes:
    return _response(
        key, {"isError": True, "content": [{"type": "text", "text": code}]}
    )


def encode_result(key: RequestId, data: Object, cursor: str | None = None) -> bytes:
    def encode(payload: Object) -> bytes:
        return _response(
            key,
            {
                "isError": False,
                "content": [{"type": "text", "text": _json(payload)}],
                "structuredContent": payload,
            },
        )

    result = encode(data)
    if len(result) <= MAX_BYTES:
        return result
    if not cursor:
        return _failure(key, "limit_exceeded")
    rows = data["items"]
    low, high = 1, len(rows) - 1
    best = _failure(key, "limit_exceeded")
    while low <= high:
        size = (low + high) // 2
        candidate = encode(
            {**data, "items": rows[:size], "next_key": rows[size][cursor]}
        )
        if len(candidate) <= MAX_BYTES:
            low = size + 1
            best = candidate
        else:
            high = size - 1
    return best


def _pairs(items: list[tuple[str, Any]]) -> Object:
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("Duplicate JSON key")
    return obj


def _reject(_: str) -> NoReturn:
    raise ValueError("Non-finite JSON number")


def _float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        _reject(value)
    return number


def _valid_params(args: object) -> bool:
    if not isinstance(args, dict):
        return False
    meta = args.get("_meta", {})
    return isinstance(meta, dict) and (
        "progressToken" not in meta or type(meta["progressToken"]) in (str, int)
    )


class Endpoint:
    def __init__(self, app: Application) -> None:
        self.app = app
        self.phase = "new"

    async def process(self, line: bytes) -> bytes | None:
        try:
            msg = json.loads(
                line.decode("utf-8"),
                object_pairs_hook=_pairs,
                parse_constant=_reject,
                parse_float=_float,
            )
        except (ValueError, RecursionError):
            return _error(None, -32700, "Parse error")
        if (
            not isinstance(msg, dict)
            or msg.get("jsonrpc") != "2.0"
            or not isinstance(msg.get("method"), str)
            or msg.keys() - {"jsonrpc", "id", "method", "params"}
        ):
            return _error(None, -32600, "Invalid request")
        method = msg["method"]
        args = msg.get("params", {})
        if "id" not in msg:
            if (
                method == "notifications/initialized"
                and self.phase == "negotiated"
                and _valid_params(args)
                and not args.keys() - {"_meta"}
            ):
                self.phase = "ready"
            return None
        key = msg["id"]
        if (
            type(key) not in (str, int)
            or (isinstance(key, str) and not (key.isprintable() and len(key) <= 128))
            or (isinstance(key, int) and not -(2**63) <= key < 2**63)
        ):
            return _error(None, -32600, "Invalid request")
        if not _valid_params(args):
            return _error(key, -32602, "Invalid params")
        if method == "ping":
            return _response(key, {})
        if method == "initialize" and self.phase == "new":
            try:
                request = types.InitializeRequestParams.model_validate(
                    args, strict=True
                )
            except ValidationError:
                return _error(key, -32602, "Invalid params")
            if request.protocolVersion != VERSION:
                return _error(key, -32602, "Unsupported protocol version")
            self.phase = "negotiated"
            return _response(
                key,
                {
                    "protocolVersion": VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "subaru-mcp", "version": "0.1.0"},
                },
            )
        if self.phase != "ready" or method == "initialize":
            return _error(key, -32600, "Invalid lifecycle state")
        if method == "tools/list":
            if args.keys() - {"_meta"}:
                return _error(key, -32602, "Invalid params")
            tools = [
                describe(n, diagnostic_metadata=self.app.diagnostic_metadata)
                for n in self.app.names
            ]
            return _response(key, {"tools": tools})
        if method != "tools/call":
            return _error(key, -32601, "Method not found")
        name = args.get("name")
        arguments = args.get("arguments", {})
        if (
            args.keys() - {"name", "arguments", "_meta"}
            or not isinstance(name, str)
            or not isinstance(arguments, dict)
        ):
            return _error(key, -32602, "Invalid params")
        if name not in TOOLS:
            return _error(key, -32602, "Unknown tool")
        try:
            data = await self.app.call(name, arguments)
            cursor = {
                "query_samples": "sequence",
                "get_events": "trigger_sequence",
            }.get(name)
            return encode_result(key, data, cursor)
        except PermissionError:
            return _failure(key, "forbidden")
        except (ValueError, RuntimeError) as exc:
            code = str(exc)
            if code not in {
                "wrong_session",
                "busy",
                "limit_exceeded",
                "archive_unavailable",
                "revision_conflict",
                "invalid_profile",
            }:
                code = "invalid_profile"
            return _failure(key, code)
        except Exception:  # noqa: BLE001
            # Never include paths, raw evidence or diagnostic exceptions on the wire.
            return _failure(key, "archive_unavailable")


def _read(stream: BinaryIO) -> bytes:
    part = stream.readline(MAX_BYTES + 2)
    if not part or part.endswith(b"\n"):
        return part
    while part and not part.endswith(b"\n"):
        part = stream.readline(MAX_BYTES + 2)
    return b" " * (MAX_BYTES + 1)


async def serve(app: Application, reader: BinaryIO, writer: BinaryIO) -> None:
    endpoint = Endpoint(app)
    while frame := await asyncio.to_thread(_read, reader):
        reply: bytes | None
        line = frame.removesuffix(b"\n").removesuffix(b"\r")
        if len(line) > MAX_BYTES:
            reply = _error(None, -32600, "Message too large")
        else:
            reply = await endpoint.process(line)
        if reply is not None:
            await asyncio.to_thread(_write, writer, reply)


def _write(writer: BinaryIO, reply: bytes) -> None:
    writer.write(reply + b"\n")
    writer.flush()
