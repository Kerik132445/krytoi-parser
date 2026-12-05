from app.sources.base import BaseBusinessSource, BaseOrderSource
from app.sources.habr_freelance import HabrFreelanceSource
from app.sources.rss_generic import FlRuSource, GenericRssOrderSource
from app.sources.yandex_maps import YandexMapsSource

BUSINESS_ADAPTERS: dict[str, BaseBusinessSource] = {
    "yandex_maps": YandexMapsSource(),
}

ORDER_ADAPTERS: dict[str, BaseOrderSource] = {
    "habr_freelance": HabrFreelanceSource(),
    "fl_ru": FlRuSource(),
    "rss_custom": GenericRssOrderSource(),
}


def get_business_adapter(source_code: str) -> BaseBusinessSource:
    adapter = BUSINESS_ADAPTERS.get(source_code)
    if not adapter:
        raise ValueError(f"Неизвестный источник компаний: {source_code}")
    return adapter


def get_order_adapter(source_code: str) -> BaseOrderSource:
    adapter = ORDER_ADAPTERS.get(source_code)
    if not adapter:
        raise ValueError(f"Неизвестный источник заказов: {source_code}")
    return adapter
