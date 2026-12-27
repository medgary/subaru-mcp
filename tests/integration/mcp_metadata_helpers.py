"""Shared in-process MCP peer and independently specified simulator tasks."""

import json

from sprint06_oracle import MODES
from test_mcp_stdio import Peer

from subaru_mcp.mcp.application import Application
from subaru_mcp.mcp.wire import Endpoint

RIGHTS = frozenset({"read", "control", "configure"})


class LocalPeer(Peer):
    """Use the normal handshake and JSON frames without process timing."""

    def __init__(self, service, *, extended=True, rights=RIGHTS):
        super().__init__(None)
        self.endpoint = Endpoint(
            Application(service, rights, diagnostic_metadata=extended)
        )

    async def send(self, data, reply=True):
        frame = await self.endpoint.process(data)
        if not reply:
            assert frame is None
            return None
        return json.loads(frame)


def expected_tasks(mode, *, changed=False):
    _, parameters, critical = MODES[mode]
    tasks = []
    for name, (_, initial) in sorted(parameters.items()):
        hz = 20 if changed and name == critical else initial
        priority = (
            "critical" if name == critical else "low" if name == "coolant" else "high"
        )
        tasks.append(
            {
                "parameter_id": name,
                "target_hz": hz,
                "interval_ns": str(1_000_000_000 // hz),
                "priority": priority,
            }
        )
    return tasks
