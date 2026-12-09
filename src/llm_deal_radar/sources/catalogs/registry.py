from collections.abc import Callable
from dataclasses import dataclass

from llm_deal_radar.domain.catalogs import CatalogParseResult
from llm_deal_radar.sources.catalogs.cheahjs import parse_cheahjs
from llm_deal_radar.sources.catalogs.freellmapihub import parse_freellmapihub
from llm_deal_radar.sources.catalogs.models_dev import parse_models_dev
from llm_deal_radar.sources.catalogs.nvidia import parse_nvidia
from llm_deal_radar.sources.catalogs.openrouter import parse_openrouter


@dataclass(frozen=True)
class CatalogCollector:
    key: str
    name: str
    url: str
    official: bool
    parser: Callable[[str], CatalogParseResult]


CATALOG_COLLECTORS: tuple[CatalogCollector, ...] = (
    CatalogCollector(
        key="openrouter-models",
        name="OpenRouter models",
        url="https://openrouter.ai/api/v1/models",
        official=True,
        parser=parse_openrouter,
    ),
    CatalogCollector(
        key="models-dev-api",
        name="models.dev api.json",
        url="https://models.dev/api.json",
        official=False,
        parser=parse_models_dev,
    ),
    CatalogCollector(
        key="nvidia-nim-models",
        name="NVIDIA NIM models",
        url="https://integrate.api.nvidia.com/v1/models",
        official=True,
        parser=parse_nvidia,
    ),
    CatalogCollector(
        key="cheahjs-free-llm-api-resources",
        name="cheahjs free LLM API resources",
        url="https://raw.githubusercontent.com/tiennm99/cheahjs-free-llm-api-resources/main/README.md",
        official=False,
        parser=parse_cheahjs,
    ),
    CatalogCollector(
        key="freellmapihub-providers",
        name="Free LLM API Hub providers",
        url="https://freellmapihub.com/api/v1/providers.json",
        official=False,
        parser=parse_freellmapihub,
    ),
)
