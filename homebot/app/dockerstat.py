"""Docker Engine API (unix socket) 로 컨테이너 상태 조회. GET 요청만 사용한다."""
from __future__ import annotations

import os
from dataclasses import dataclass

import httpx


@dataclass
class Container:
    name: str
    state: str          # running / exited / restarting ...
    status: str         # "Up 3 hours (healthy)"
    health: str | None  # healthy / unhealthy / starting / None


async def list_containers(socket_path: str) -> list[Container] | None:
    if not os.path.exists(socket_path):
        return None
    transport = httpx.AsyncHTTPTransport(uds=socket_path)
    async with httpx.AsyncClient(transport=transport, base_url="http://docker", timeout=5) as c:
        r = await c.get("/containers/json", params={"all": "true"})
        r.raise_for_status()
    out = []
    for item in r.json():
        status = item.get("Status", "")
        health = None
        for h in ("healthy", "unhealthy", "health: starting"):
            if f"({h})" in status:
                health = h.replace("health: ", "")
        out.append(Container(
            name=(item.get("Names") or ["?"])[0].lstrip("/"),
            state=item.get("State", "?"),
            status=status,
            health=health,
        ))
    return sorted(out, key=lambda x: x.name)
