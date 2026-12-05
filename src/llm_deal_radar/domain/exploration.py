"""Самонаводящаяся разведка: ссылки, виды направлений и бандит-выбор.

Чистые функции без ввода-вывода. Ссылки здесь — данные, а не инструкции:
они только становятся гипотезами для дешёвого пробного захода.
"""

import math
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlsplit

from llm_deal_radar.domain.states import EvidenceLinkKind

BANDIT_COST_FLOOR_USD = 0.00075
REWARD_CAP_VERIFIED_PER_CENT = 2.0
NEW_ARM_SCORE = 1.0
UCB_WEIGHT = 0.35
MAX_LINKS_PER_PAGE = 200
MAX_ANCHOR_CHARS = 300

MARKDOWN_LINK_RE = re.compile(r"\[([^\]]{0,300})\]\(\s*([^)\s]+)(?:\s+[^)]*)?\)")
BARE_URL_RE = re.compile(r"https?://[^\s<>()\[\]{}'\"]+")
TRAILING_PUNCTUATION = ".,;:!?»)]"


@dataclass(frozen=True)
class OutgoingLink:
    url: str
    anchor: str
    kind: EvidenceLinkKind


@dataclass(frozen=True)
class ArmMeasurement:
    trials: int
    leads: int
    verified: int
    cost_usd: float


def normalize_outgoing_url(url: str, base_url: str) -> str | None:
    joined = urljoin(base_url, url.strip())
    without_fragment, _fragment = urldefrag(joined)
    parts = urlsplit(without_fragment)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return without_fragment


def classify_link(url: str, anchor: str) -> EvidenceLinkKind:
    parts = urlsplit(url)
    hay = f"{parts.netloc} {parts.path} {anchor}".lower()
    if any(
        marker in hay
        for marker in (
            "awesome",
            "ai-coding-deals",
            "undercut.deals",
            "tokenthrift",
            "llmperks",
            "quotadex",
            "freellmradar",
            "free-llm-roster",
            "free-coding-llm-api",
        )
    ):
        return EvidenceLinkKind.AGGREGATOR
    if any(marker in hay for marker in ("pricing", "plans", "billing", "tariff", "limits")):
        return EvidenceLinkKind.PRICING
    if any(
        marker in hay
        for marker in ("promo", "deal", "discount", "credit", "coupon", "free", "offer", "% off")
    ):
        return EvidenceLinkKind.PROMO
    if any(marker in hay for marker in ("blog", "news", "changelog", "release", "announce")):
        return EvidenceLinkKind.BLOG
    return EvidenceLinkKind.OTHER


PROMISING_LINK_KINDS = frozenset(
    {
        EvidenceLinkKind.PRICING,
        EvidenceLinkKind.BLOG,
        EvidenceLinkKind.PROMO,
        EvidenceLinkKind.AGGREGATOR,
    }
)


def promising_link_kind(kind: EvidenceLinkKind) -> bool:
    return kind in PROMISING_LINK_KINDS


def _link(url: str, base_url: str, anchor: str) -> OutgoingLink | None:
    normalized = normalize_outgoing_url(url, base_url)
    if normalized is None:
        return None
    clean_anchor = re.sub(r"\s+", " ", anchor).strip()[:MAX_ANCHOR_CHARS]
    return OutgoingLink(
        url=normalized,
        anchor=clean_anchor,
        kind=classify_link(normalized, clean_anchor),
    )


def _dedupe(links: list[OutgoingLink]) -> tuple[OutgoingLink, ...]:
    by_url: dict[str, OutgoingLink] = {}
    for link in links:
        by_url.setdefault(link.url, link)
        if len(by_url) >= MAX_LINKS_PER_PAGE:
            break
    return tuple(by_url.values())


def extract_markdown_links(markdown: str, base_url: str) -> tuple[OutgoingLink, ...]:
    links: list[OutgoingLink] = []
    for match in MARKDOWN_LINK_RE.finditer(markdown):
        if match.start() > 0 and markdown[match.start() - 1] == "!":
            continue
        link = _link(match.group(2), base_url, match.group(1))
        if link is not None:
            links.append(link)
    plain_text = MARKDOWN_LINK_RE.sub(" ", markdown)
    for match in BARE_URL_RE.finditer(plain_text):
        raw = match.group(0).rstrip(TRAILING_PUNCTUATION)
        link = _link(raw, base_url, "")
        if link is not None:
            links.append(link)
    return _dedupe(links)


class _AnchorParser(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.links: list[OutgoingLink] = []
        self._href: str | None = None
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "a":
            return
        href = next((value for name, value in attrs if name.lower() == "href" and value), None)
        if href is not None:
            self._href = href
            self._parts = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() != "a" or self._href is None:
            return
        link = _link(self._href, self.base_url, "".join(self._parts))
        if link is not None:
            self.links.append(link)
        self._href = None
        self._parts = []


def extract_html_links(html: str, base_url: str) -> tuple[OutgoingLink, ...]:
    parser = _AnchorParser(base_url)
    parser.feed(html)
    parser.close()
    return _dedupe(parser.links)


def verified_per_cent(verified: int, cost_usd: float) -> float:
    return verified / (max(cost_usd, BANDIT_COST_FLOOR_USD) * 100.0)


def bandit_score(measurement: ArmMeasurement, total_trials: int) -> float:
    if measurement.trials == 0:
        return NEW_ARM_SCORE
    efficiency = verified_per_cent(measurement.verified, measurement.cost_usd)
    reward = min(efficiency, REWARD_CAP_VERIFIED_PER_CENT) / REWARD_CAP_VERIFIED_PER_CENT
    exploration = math.sqrt(2.0 * math.log(max(total_trials, 2)) / measurement.trials)
    return reward + UCB_WEIGHT * exploration


def rank_arm_keys(measurements: dict[str, ArmMeasurement]) -> list[str]:
    total_trials = sum(item.trials for item in measurements.values())
    return sorted(
        measurements,
        key=lambda key: (-bandit_score(measurements[key], total_trials), key),
    )
