from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class BusinessSearchRequest:
    query: str
    city: str = "Москва"
    limit: int = 25
    include_all: bool = False
    headless: bool = True
    require_contacts: bool = False
    site_filter: str = "all"  # all | no_site | clients_site | has_site


@dataclass
class OrderSearchRequest:
    query: str = ""
    category: str = ""
    limit: int = 25
    feed_url: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class BaseBusinessSource(ABC):
    source_code: str = ""

    @abstractmethod
    def search(
        self,
        req: BusinessSearchRequest,
        *,
        on_found_total: Callable[[int], None] | None = None,
        on_item: Callable[[int, dict[str, Any] | None, bool], None] | None = None,
    ) -> list[dict[str, Any]]:
        """Collect business cards matching the search request."""


class BaseOrderSource(ABC):
    source_code: str = ""

    @abstractmethod
    def search(
        self,
        req: OrderSearchRequest,
        *,
        on_found_total: Callable[[int], None] | None = None,
    ) -> list[dict[str, Any]]:
        """Collect published IT service orders matching the search request."""
