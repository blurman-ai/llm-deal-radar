"""Сторонние агрегаторы промо — источники лидов, не официальные доказательства.

Адреса проверены HTTP 200 05.12.2026: первые три — разведкой,
семь добавлены по списку владельца тем же днём. Они дают `reported`-находки и поводы для
перехода на официальные страницы, но не заменяют документацию провайдера.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class LeadSource:
    key: str
    name: str
    url: str
    official: bool = False


LEAD_SOURCES: tuple[LeadSource, ...] = (
    LeadSource(
        key="lead:ai-coding-deals",
        name="codertesla ai-coding-deals",
        url="https://github.com/codertesla/ai-coding-deals",
    ),
    LeadSource(
        key="lead:undercut-deals",
        name="Undercut deals",
        url="https://undercut.deals/",
    ),
    LeadSource(
        key="lead:tokenthrift",
        name="Token Thrift deals",
        url="https://tokenthrift.io/",
    ),
    LeadSource(
        key="lead:llmperks",
        name="LLM Perks",
        url="https://llmperks.com/",
    ),
    LeadSource(
        key="lead:awesome-free-ai-coding",
        name="awesome-free-ai-coding",
        url="https://mvalentsev.github.io/awesome-free-ai-coding/",
    ),
    LeadSource(
        key="lead:upcurrent-coding",
        name="Upcurrent free coding models",
        url="https://upcurrent.dev/free-ai-models/coding/",
    ),
    LeadSource(
        key="lead:quotadex",
        name="Quotadex free tier",
        url="https://quotadex.com/free/",
    ),
    LeadSource(
        key="lead:freellmradar-tools",
        name="FreeLLM Radar tools",
        url="https://freellmradar.com/tools",
    ),
    LeadSource(
        key="lead:free-llm-roster",
        name="free-llm-roster",
        url="https://github.com/cabanj/free-llm-roster",
    ),
    LeadSource(
        key="lead:freellmapi-coding",
        name="FreeLLM API coding",
        url="https://freellmapi.co/free-coding-llm-api",
    ),
)
