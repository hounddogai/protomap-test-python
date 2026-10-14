"""Retention estimates: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RetentionEstimateStatus(StrEnum):
    """Where a retention estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RetentionEstimate:
    """A retention estimate. Its code is unique within a tenant."""

    code: str
    title: str
    duration_minutes: int
    contact_email: str
    ceiling: float
    watermark: int
    retries: int
    country: str
    status: RetentionEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RetentionEstimateStatus) -> bool:
        match self.status:
            case RetentionEstimateStatus.REQUESTED:
                return next_ == RetentionEstimateStatus.GRANTED
            case RetentionEstimateStatus.GRANTED:
                return next_ == RetentionEstimateStatus.REVOKED or next_ == RetentionEstimateStatus.EXPIRED
            case RetentionEstimateStatus.REVOKED:
                match next_:
                    case RetentionEstimateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_value(self) -> float:
        return round(float(self.duration_minutes) * self.ceiling, 2)

    def copy(self) -> RetentionEstimate:
        return RetentionEstimate(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            contact_email=self.contact_email,
            ceiling=self.ceiling,
            watermark=self.watermark,
            retries=self.retries,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_retention_estimate(code: str, title: str) -> RetentionEstimate:
    """Starts a retention estimate in status requested."""
    return RetentionEstimate(
        code=code,
        title=title,
        duration_minutes=0,
        contact_email="",
        ceiling=0.0,
        watermark=0,
        retries=0,
        country="",
        status=RetentionEstimateStatus.REQUESTED,
    )


class RetentionEstimateRule(Protocol):
    """A rule a retention estimate must pass. Check returns its problems, or none."""

    def check(self, item: RetentionEstimate) -> list[str]: ...


@dataclass
class RetentionEstimateCountryLengthRule:
    max_length: int

    def check(self, item: RetentionEstimate) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionEstimateWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: RetentionEstimate) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class RetentionEstimateAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RetentionEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class RetentionEstimateValidator:
    """Runs every rule of a retention estimate."""

    rules: list[RetentionEstimateRule]

    def validate(self, item: RetentionEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_estimate_validator() -> RetentionEstimateValidator:
    return RetentionEstimateValidator(
        rules=[RetentionEstimateCountryLengthRule(max_length=86400), RetentionEstimateWatermarkRangeRule(min=120, max=255), RetentionEstimateAllowedTitleRule(allowed=[])],
    )


class RetentionEstimateStore(Protocol):
    """Keeps retention estimates by code."""

    def find(self, code: str) -> RetentionEstimate | None: ...

    def save(self, item: RetentionEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionEstimate]: ...


@dataclass
class MemoryRetentionEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionEstimate]
    order: list[str]

    def find(self, code: str) -> RetentionEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionEstimate) -> None:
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

    def list(self) -> list[RetentionEstimate]:
        out: list[RetentionEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_estimate_store() -> RetentionEstimateStore:
    return MemoryRetentionEstimateStore(items={}, order=[])


@dataclass
class CachedRetentionEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionEstimateStore
    entries: dict[str, RetentionEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionEstimate]:
        return self.inner.list()


def new_cached_retention_estimate_store(
    inner: MemoryRetentionEstimateStore,
    ttl: int,
    clock: Clock,
) -> RetentionEstimateStore:
    return CachedRetentionEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionEstimateQuery:
    """Selects retention estimates. Empty fields match all."""

    country: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionEstimate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionEstimate]) -> list[RetentionEstimate]:
        matched: list[RetentionEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_estimates(
    store: RetentionEstimateStore,
    query: RetentionEstimateQuery,
) -> list[RetentionEstimate]:
    return query.apply(store.list())


@dataclass
class RetentionEstimateView:
    """How screens and exports show a retention estimate."""

    code: str
    title_text: str
    duration_minutes: str
    contact_email_text: str
    ceiling: str
    watermark_text: str
    retries: str
    country: str
    status_label: str


def to_retention_estimate_view(item: RetentionEstimate) -> RetentionEstimateView:
    return RetentionEstimateView(
        code=truncate(item.code, 80),
        title_text=item.title,
        duration_minutes=str(item.duration_minutes),
        contact_email_text=item.contact_email,
        ceiling=format(item.ceiling, ".2f"),
        watermark_text=str(item.watermark),
        retries=str(item.retries),
        country=truncate(item.country, 120),
        status_label=f"{item.status}".upper(),
    )


def to_retention_estimate_views(items: list[RetentionEstimate]) -> list[RetentionEstimateView]:
    views: list[RetentionEstimateView] = []
    for item in items:
        views.append(to_retention_estimate_view(item))
    return views


def sum_retention_estimate_view(view: RetentionEstimateView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_ceiling = float(view.ceiling)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_duration_minutes) + parsed_ceiling + float(parsed_watermark)


@dataclass
class RetentionEstimateReport:
    """Totals of retention estimates by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_retention_estimate_report(
    title: str,
    items: list[RetentionEstimate],
    clock: Clock,
) -> RetentionEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return RetentionEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RetentionEstimateService:
    """Moves retention estimates through their life cycle and keeps a journal of what it did."""

    store: RetentionEstimateStore
    validator: RetentionEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionEstimateStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionEstimateStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_retention_estimate_service(store: RetentionEstimateStore, clock: Clock) -> RetentionEstimateService:
    return RetentionEstimateService(
        store=store,
        validator=default_retention_estimate_validator(),
        clock=clock,
        journal=[],
    )


def retention_estimate_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_retention_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def retention_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_retention_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
