from __future__ import annotations

from server.config import ServiceConfig, settings
from server.store.base import ServiceRegistry


async def load_effective_services(registry: ServiceRegistry) -> list[ServiceConfig]:
    """Merge config.yaml services with dynamically-registered ones.

    config.yaml wins on name collisions — it's the curated/authoritative source, so an
    inline registration can never silently repoint an existing configured service.
    """
    config_services = settings.load_services()
    registry_services = await registry.list_all()

    by_name = {s.name: s for s in registry_services}
    by_name.update({s.name: s for s in config_services})
    return list(by_name.values())
