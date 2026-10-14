"""Tiered topic tiers: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredTopicTierStatus(StrEnum):
    """Where a tiered topic tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredTopicTier:
    """A tiered topic tier as the topic team keeps it."""

    code: str
    name: str
    null_ratio: float
    score: float
    owner_team: str
    external_ref: str
    sequence: int
    accuracy: float
    reviewer: str
    contact_email: str
    status: TieredTopicTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredTopicTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredTopicTierStatus) -> bool:
        match self.status:
            case TieredTopicTierStatus.OPEN:
                return next_ == TieredTopicTierStatus.IN_REVIEW
            case TieredTopicTierStatus.IN_REVIEW:
                match next_:
                    case TieredTopicTierStatus.ARCHIVED:
                        return True
                return False
            case TieredTopicTierStatus.RESOLVED:
                return next_ == TieredTopicTierStatus.REOPENED or next_ == TieredTopicTierStatus.ARCHIVED
            case TieredTopicTierStatus.REOPENED:
                match next_:
                    case TieredTopicTierStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredTopicTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered topic tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_load(self) -> float:
        return round(float(self.sequence) - self.score, 2)

    def copy(self) -> TieredTopicTier:
        return TieredTopicTier(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            score=self.score,
            owner_team=self.owner_team,
            external_ref=self.external_ref,
            sequence=self.sequence,
            accuracy=self.accuracy,
            reviewer=self.reviewer,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_topic_tier(code: str, name: str) -> TieredTopicTier:
    """Starts a tiered topic tier in status open."""
    return TieredTopicTier(
        code=code,
        name=name,
        null_ratio=0.0,
        score=0.0,
        owner_team="",
        external_ref="",
        sequence=0,
        accuracy=0.0,
        reviewer="",
        contact_email="",
        status=TieredTopicTierStatus.OPEN,
    )


class TieredTopicTierRule(Protocol):
    """A rule a tiered topic tier must pass. Check returns its problems, or none."""

    def check(self, item: TieredTopicTier) -> list[str]: ...


@dataclass
class TieredTopicTierNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredTopicTier) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class TieredTopicTierAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: TieredTopicTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is unknown"]
        return []


@dataclass
class TieredTopicTierCodeLengthRule:
    max_length: int

    def check(self, item: TieredTopicTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredTopicTierExternalRefLengthRule:
    max_length: int

    def check(self, item: TieredTopicTier) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredTopicTierRequiredOwnerTeamRule:
    message: str

    def check(self, item: TieredTopicTier) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredTopicTierOwnerTeamLengthRule:
    max_length: int

    def check(self, item: TieredTopicTier) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredTopicTierValidator:
    """Runs every rule of a tiered topic tier."""

    rules: list[TieredTopicTierRule]

    def validate(self, item: TieredTopicTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredTopicTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredTopicTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_topic_tier_validator() -> TieredTopicTierValidator:
    return TieredTopicTierValidator(
        rules=[TieredTopicTierNullRatioRangeRule(min=3.9, max=2495.5), TieredTopicTierAllowedExternalRefRule(allowed=[]), TieredTopicTierCodeLengthRule(max_length=64), TieredTopicTierExternalRefLengthRule(max_length=3600), TieredTopicTierRequiredOwnerTeamRule(message="tiered topic tier needs an entry"), TieredTopicTierOwnerTeamLengthRule(max_length=3600)],
    )


class TieredTopicTierStore(Protocol):
    """Keeps tiered topic tiers by code."""

    def find(self, code: str) -> TieredTopicTier | None: ...

    def save(self, item: TieredTopicTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredTopicTier]: ...


@dataclass
class MemoryTieredTopicTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredTopicTier]
    order: list[str]

    def find(self, code: str) -> TieredTopicTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredTopicTier) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[TieredTopicTier]:
        out: list[TieredTopicTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_topic_tier_store() -> TieredTopicTierStore:
    return MemoryTieredTopicTierStore(items={}, order=[])


@dataclass
class CachedTieredTopicTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredTopicTierStore
    entries: dict[str, TieredTopicTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredTopicTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredTopicTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredTopicTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredTopicTier]:
        return self.inner.list()


def new_cached_tiered_topic_tier_store(
    inner: MemoryTieredTopicTierStore,
    ttl: int,
    clock: Clock,
) -> TieredTopicTierStore:
    return CachedTieredTopicTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredTopicTierQuery:
    """Selects tiered topic tiers. Empty fields match all."""

    owner_team: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredTopicTier) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredTopicTier]) -> list[TieredTopicTier]:
        matched: list[TieredTopicTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_topic_tiers(store: TieredTopicTierStore, query: TieredTopicTierQuery) -> list[TieredTopicTier]:
    return query.apply(store.list())


@dataclass
class TieredTopicTierView:
    """How screens and exports show a tiered topic tier."""

    code: str
    name: str
    null_ratio: str
    score_text: str
    owner_team: str
    external_ref: str
    sequence: str
    accuracy: str
    reviewer: str
    contact_email: str
    status_label: str


def to_tiered_topic_tier_view(item: TieredTopicTier) -> TieredTopicTierView:
    return TieredTopicTierView(
        code=truncate(item.code, 80),
        name=item.name,
        null_ratio=format(item.null_ratio, ".2f"),
        score_text=format(item.score, ".2f"),
        owner_team=item.owner_team,
        external_ref=truncate(item.external_ref, 120),
        sequence=str(item.sequence),
        accuracy=format(item.accuracy, ".2f"),
        reviewer=item.reviewer,
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_topic_tier_views(items: list[TieredTopicTier]) -> list[TieredTopicTierView]:
    views: list[TieredTopicTierView] = []
    for item in items:
        views.append(to_tiered_topic_tier_view(item))
    return views


def sum_tiered_topic_tier_view(view: TieredTopicTierView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_score = float(view.score_text)
    parsed_sequence = int(view.sequence)
    return parsed_null_ratio + parsed_score + float(parsed_sequence)


@dataclass
class TieredTopicTierReport:
    """Totals of tiered topic tiers by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_tiered_topic_tier_report(title: str, items: list[TieredTopicTier], clock: Clock) -> TieredTopicTierReport:
    groups: dict[str, list[TieredTopicTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredTopicTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return TieredTopicTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_topic_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_tiered_topic_tier_code(code: str) -> str:
    """Puts a tiered topic tier code in its canonical TTT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TTT-"):
        return clean
    return f"TTT-{clean.replace(' ', '-')}"


def classify_tiered_topic_tier(score: float) -> str:
    """Names the band a tiered topic tier score falls in."""
    if score < 16.6:
        return "watch"
    if score < 27.6:
        return "low"
    return "ok"
