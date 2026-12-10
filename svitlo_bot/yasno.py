"""Client for the public YASNO blackout API (Kyiv city = region 25, DSO 902 / DTEK Kyiv Electric Networks)."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import httpx

log = logging.getLogger(__name__)

BASE_URL = "https://app.yasno.ua/api/blackout-service/public/shutdowns"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36"
)


class YasnoError(RuntimeError):
    pass


@dataclass(frozen=True)
class Street:
    id: int
    name: str


@dataclass(frozen=True)
class House:
    id: int
    name: str


class YasnoClient:
    def __init__(
        self,
        region_id: int = 25,
        dso_id: int = 902,
        client: httpx.AsyncClient | None = None,
        retries: int = 3,
    ) -> None:
        self.region_id = region_id
        self.dso_id = dso_id
        self.retries = retries
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(20.0),
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        last_error: Exception | None = None
        for attempt in range(self.retries):
            try:
                resp = await self._client.get(f"{BASE_URL}{path}", params=params)
                resp.raise_for_status()
                # The API sometimes answers with an anti-bot HTML stub instead of JSON.
                return resp.json()
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                log.warning("YASNO request %s failed (attempt %d): %s", path, attempt + 1, exc)
                if attempt + 1 < self.retries:
                    await asyncio.sleep(2 ** (attempt + 1))
        raise YasnoError(f"YASNO API недоступен: {last_error}")

    def _addr_params(self, **extra: Any) -> dict[str, Any]:
        return {"regionId": self.region_id, "dsoId": self.dso_id, **extra}

    async def search_streets(self, query: str) -> list[Street]:
        data = await self._get("/addresses/v2/streets", self._addr_params(query=query))
        return [Street(int(item["id"]), str(item["value"])) for item in data or []]

    async def search_houses(self, street_id: int, query: str) -> list[House]:
        data = await self._get(
            "/addresses/v2/houses", self._addr_params(streetId=street_id, query=query)
        )
        return [House(int(item["id"]), str(item["value"])) for item in data or []]

    async def get_group(self, street_id: int, house_id: int) -> str:
        data = await self._get(
            "/addresses/v2/group", self._addr_params(streetId=street_id, houseId=house_id)
        )
        try:
            return f"{int(data['group'])}.{int(data['subgroup'])}"
        except (KeyError, TypeError, ValueError) as exc:
            raise YasnoError(f"Неожиданный ответ при определении группы: {data!r}") from exc

    async def planned_outages(self) -> dict[str, Any]:
        data = await self._get(f"/regions/{self.region_id}/dsos/{self.dso_id}/planned-outages")
        if not isinstance(data, dict):
            raise YasnoError(f"Неожиданный формат графика: {type(data).__name__}")
        return data
