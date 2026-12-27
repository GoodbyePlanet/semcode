from __future__ import annotations

import pytest

from server.config import ServiceConfig
from server.store.base import Stores

pytestmark = pytest.mark.integration


async def test_empty_before_the_first_registration(stores: Stores) -> None:
    assert await stores.registry.list_all() == []


async def test_round_trip(stores: Stores) -> None:
    minimal = ServiceConfig(name="a", repo="org/a")
    full = ServiceConfig(
        name="b",
        source="gitlab",
        repo="group/sub/b",
        ref="dev",
        root="src",
        exclude=["**/vendor/**", "*.gen.go"],
    )

    await stores.registry.upsert(minimal)
    await stores.registry.upsert(full)

    services = await stores.registry.list_all()
    assert sorted(services, key=lambda s: s.name) == [minimal, full]


async def test_registering_a_name_again_replaces_it(stores: Stores) -> None:
    await stores.registry.upsert(ServiceConfig(name="a", repo="org/old", root="src"))
    new = ServiceConfig(name="a", repo="org/new")
    await stores.registry.upsert(new)

    assert await stores.registry.list_all() == [new]
