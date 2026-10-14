"""Guardrail tiers: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GuardrailTierStatus(StrEnum):
    """Where a guardrail tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GuardrailTier:
    """A guardrail tier. Its code is unique within a tenant."""

    code: str
    title: str
    locale: str
    summary: str
    sample_rate: float
    visible: bool
    retries: int
    revision: int
    channel: str
    status: GuardrailTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GuardrailTierStatus) -> bool:
        match self.status:
            case GuardrailTierStatus.CREATED:
                return next_ == GuardrailTierStatus.PUBLISHED
            case GuardrailTierStatus.VALIDATED:
                return next_ == GuardrailTierStatus.PUBLISHED or next_ == GuardrailTierStatus.RETIRED
            case GuardrailTierStatus.PUBLISHED:
                return next_ == GuardrailTierStatus.RETIRED
        return False

    def move_to(self, next_: GuardrailTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(float(self.retries) - float(self.revision), 2)

    def copy(self) -> GuardrailTier:
        return GuardrailTier(
            code=self.code,
            title=self.title,
            locale=self.locale,
            summary=self.summary,
            sample_rate=self.sample_rate,
            visible=self.visible,
            retries=self.retries,
            revision=self.revision,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_guardrail_tier(code: str, title: str) -> GuardrailTier:
    """Starts a guardrail tier in status created."""
    return GuardrailTier(
        code=code,
        title=title,
        locale="",
        summary="",
        sample_rate=0.0,
        visible=False,
        retries=0,
        revision=0,
        channel="",
        status=GuardrailTierStatus.CREATED,
    )


class GuardrailTierRule(Protocol):
    """A rule a guardrail tier must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailTier) -> list[str]: ...


@dataclass
class GuardrailTierAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: GuardrailTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is not allowed"]
        return []


@dataclass
class GuardrailTierRetriesRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailTier) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class GuardrailTierRequiredTitleRule:
    message: str

    def check(self, item: GuardrailTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailTierRevisionRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailTier) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailTierRequiredSummaryRule:
    message: str

    def check(self, item: GuardrailTier) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailTierValidator:
    """Runs every rule of a guardrail tier."""

    rules: list[GuardrailTierRule]

    def validate(self, item: GuardrailTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GuardrailTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_tier_validator() -> GuardrailTierValidator:
    return GuardrailTierValidator(
        rules=[GuardrailTierAllowedLocaleRule(allowed=["global"]), GuardrailTierRetriesRangeRule(min=32, max=86400), GuardrailTierRequiredTitleRule(message="guardrail tier needs a value"), GuardrailTierRevisionRangeRule(min=64, max=80), GuardrailTierRequiredSummaryRule(message="guardrail tier needs a value")],
    )


class GuardrailTierStore(Protocol):
    """Keeps guardrail tiers by code."""

    def find(self, code: str) -> GuardrailTier | None: ...

    def save(self, item: GuardrailTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailTier]: ...


@dataclass
class MemoryGuardrailTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailTier]
    order: list[str]

    def find(self, code: str) -> GuardrailTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailTier) -> None:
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

    def list(self) -> list[GuardrailTier]:
        out: list[GuardrailTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_tier_store() -> GuardrailTierStore:
    return MemoryGuardrailTierStore(items={}, order=[])


@dataclass
class CachedGuardrailTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailTierStore
    entries: dict[str, GuardrailTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailTier]:
        return self.inner.list()


def new_cached_guardrail_tier_store(inner: MemoryGuardrailTierStore, ttl: int, clock: Clock) -> GuardrailTierStore:
    return CachedGuardrailTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailTierQuery:
    """Selects guardrail tiers. Empty fields match all."""

    locale: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailTier) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailTier]) -> list[GuardrailTier]:
        matched: list[GuardrailTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_tiers(store: GuardrailTierStore, query: GuardrailTierQuery) -> list[GuardrailTier]:
    return query.apply(store.list())


@dataclass
class GuardrailTierView:
    """How screens and exports show a guardrail tier."""

    code: str
    title: str
    locale_text: str
    summary: str
    sample_rate: str
    visible: str
    retries_text: str
    revision: str
    channel: str
    status_label: str


def to_guardrail_tier_view(item: GuardrailTier) -> GuardrailTierView:
    return GuardrailTierView(
        code=item.code,
        title=item.title,
        locale_text=item.locale,
        summary=truncate(item.summary, 80),
        sample_rate=format(item.sample_rate, ".2f"),
        visible=f"{item.visible}",
        retries_text=str(item.retries),
        revision=str(item.revision),
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_tier_views(items: list[GuardrailTier]) -> list[GuardrailTierView]:
    views: list[GuardrailTierView] = []
    for item in items:
        views.append(to_guardrail_tier_view(item))
    return views


def sum_guardrail_tier_view(view: GuardrailTierView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_retries = int(view.retries_text)
    parsed_revision = int(view.revision)
    return parsed_sample_rate + float(parsed_retries) + float(parsed_revision)


@dataclass
class GuardrailTierReport:
    """Totals of guardrail tiers by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_guardrail_tier_report(title: str, items: list[GuardrailTier], clock: Clock) -> GuardrailTierReport:
    groups: dict[str, list[GuardrailTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GuardrailTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return GuardrailTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_guardrail_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("guardrail-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def guardrail_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def guardrail_tier_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
