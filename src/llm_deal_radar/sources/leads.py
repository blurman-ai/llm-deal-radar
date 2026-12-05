"""Сторонние агрегаторы промо — источники лидов, не официальные доказательства.

Адреса проверены HTTP 200 05.12.2026. Они дают `reported`-находки и поводы для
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
)
