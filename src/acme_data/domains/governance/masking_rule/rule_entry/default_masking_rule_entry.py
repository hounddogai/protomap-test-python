"""Default masking rule entries: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultMaskingRuleEntryStatus(StrEnum):
    """Where a default masking rule entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultMaskingRuleEntry:
    """The record of a default masking rule entry and its current status."""

    code: str
    title: str
    locale: str
    threshold: float
    bytes_scanned: int
    revision: int
    attributes: dict[str, str]
    partition: str
    row_count: int
    ends_at: int
    status: DefaultMaskingRuleEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultMaskingRuleEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultMaskingRuleEntryStatus) -> bool:
        match self.status:
            case DefaultMaskingRuleEntryStatus.NEW:
                match next_:
                    case DefaultMaskingRuleEntryStatus.FAILED:
                        return True
                return False
            case DefaultMaskingRuleEntryStatus.QUEUED:
                return next_ == DefaultMaskingRuleEntryStatus.RUNNING or next_ == DefaultMaskingRuleEntryStatus.DONE
            case DefaultMaskingRuleEntryStatus.RUNNING:
                return next_ == DefaultMaskingRuleEntryStatus.DONE
            case DefaultMaskingRuleEntryStatus.DONE:
                return next_ == DefaultMaskingRuleEntryStatus.FAILED
        return False

    def move_to(self, next_: DefaultMaskingRuleEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default masking rule entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.bytes_scanned) - self.threshold, 2)

    def copy(self) -> DefaultMaskingRuleEntry:
        return DefaultMaskingRuleEntry(
            code=self.code,
            title=self.title,
            locale=self.locale,
            threshold=self.threshold,
            bytes_scanned=self.bytes_scanned,
            revision=self.revision,
            attributes=self.attributes,
            partition=self.partition,
            row_count=self.row_count,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_default_masking_rule_entry(code: str, title: str) -> DefaultMaskingRuleEntry:
    """Starts a default masking rule entry in status new."""
    return DefaultMaskingRuleEntry(
        code=code,
        title=title,
        locale="",
        threshold=0.0,
        bytes_scanned=0,
        revision=0,
        attributes={},
        partition="",
        row_count=0,
        ends_at=0,
        status=DefaultMaskingRuleEntryStatus.NEW,
    )


class DefaultMaskingRuleEntryRule(Protocol):
    """A rule a default masking rule entry must pass. Check returns its problems, or none."""

    def check(self, item: DefaultMaskingRuleEntry) -> list[str]: ...


@dataclass
class DefaultMaskingRuleEntryRequiredCodeRule:
    message: str

    def check(self, item: DefaultMaskingRuleEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultMaskingRuleEntryRowCountRangeRule:
    min: int
    max: int

    def check(self, item: DefaultMaskingRuleEntry) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class DefaultMaskingRuleEntryLocaleLengthRule:
    max_length: int

    def check(self, item: DefaultMaskingRuleEntry) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultMaskingRuleEntryCodePrefixRule:
    prefix: str

    def check(self, item: DefaultMaskingRuleEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultMaskingRuleEntryTitleLengthRule:
    max_length: int

    def check(self, item: DefaultMaskingRuleEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultMaskingRuleEntryPartitionLengthRule:
    max_length: int

    def check(self, item: DefaultMaskingRuleEntry) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultMaskingRuleEntryValidator:
    """Runs every rule of a default masking rule entry."""

    rules: list[DefaultMaskingRuleEntryRule]

    def validate(self, item: DefaultMaskingRuleEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultMaskingRuleEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultMaskingRuleEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_masking_rule_entry_validator() -> DefaultMaskingRuleEntryValidator:
    return DefaultMaskingRuleEntryValidator(
        rules=[DefaultMaskingRuleEntryRequiredCodeRule(message="default masking rule entry needs an entry"), DefaultMaskingRuleEntryRowCountRangeRule(min=80, max=1000), DefaultMaskingRuleEntryLocaleLengthRule(max_length=86400), DefaultMaskingRuleEntryCodePrefixRule(prefix="ACM"), DefaultMaskingRuleEntryTitleLengthRule(max_length=3600), DefaultMaskingRuleEntryPartitionLengthRule(max_length=32)],
    )


class DefaultMaskingRuleEntryStore(Protocol):
    """Keeps default masking rule entries by code."""

    def find(self, code: str) -> DefaultMaskingRuleEntry | None: ...

    def save(self, item: DefaultMaskingRuleEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultMaskingRuleEntry]: ...


@dataclass
class MemoryDefaultMaskingRuleEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultMaskingRuleEntry]
    order: list[str]

    def find(self, code: str) -> DefaultMaskingRuleEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultMaskingRuleEntry) -> None:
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

    def list(self) -> list[DefaultMaskingRuleEntry]:
        out: list[DefaultMaskingRuleEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_masking_rule_entry_store() -> DefaultMaskingRuleEntryStore:
    return MemoryDefaultMaskingRuleEntryStore(items={}, order=[])


@dataclass
class CachedDefaultMaskingRuleEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultMaskingRuleEntryStore
    entries: dict[str, DefaultMaskingRuleEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultMaskingRuleEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultMaskingRuleEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultMaskingRuleEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultMaskingRuleEntry]:
        return self.inner.list()


def new_cached_default_masking_rule_entry_store(
    inner: MemoryDefaultMaskingRuleEntryStore,
    ttl: int,
    clock: Clock,
) -> DefaultMaskingRuleEntryStore:
    return CachedDefaultMaskingRuleEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultMaskingRuleEntryQuery:
    """Selects default masking rule entries. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultMaskingRuleEntry) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultMaskingRuleEntry]) -> list[DefaultMaskingRuleEntry]:
        matched: list[DefaultMaskingRuleEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_masking_rule_entries(
    store: DefaultMaskingRuleEntryStore,
    query: DefaultMaskingRuleEntryQuery,
) -> list[DefaultMaskingRuleEntry]:
    return query.apply(store.list())


class DefaultMaskingRuleEntryAdjuster(Protocol):
    """One step of the default masking rule entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultMaskingRuleEntry, value: float) -> float: ...


@dataclass
class PercentDefaultMaskingRuleEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultMaskingRuleEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultMaskingRuleEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultMaskingRuleEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocaleDefaultMaskingRuleEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: DefaultMaskingRuleEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultMaskingRuleEntryEngine:
    """Runs the default masking rule entry steps in order and keeps a trace of each."""

    steps: list[DefaultMaskingRuleEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultMaskingRuleEntry) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultMaskingRuleEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_masking_rule_entry_engine() -> DefaultMaskingRuleEntryEngine:
    return DefaultMaskingRuleEntryEngine(
        steps=[PercentDefaultMaskingRuleEntryAdjuster(percent=-24.4), TieredDefaultMaskingRuleEntryAdjuster(bounds=[2301.0, 2790.0, 4647.0, 8971.0], rates=[1.15, 0.88, 0.98, 0.91]), LocaleDefaultMaskingRuleEntryAdjuster(factors={"retail": 1.01, "online": 0.76})],
        trace=[],
        floor=2.4,
        ceiling=87924.5,
    )


@dataclass
class DefaultMaskingRuleEntryView:
    """How screens and exports show a default masking rule entry."""

    code_text: str
    title_text: str
    locale: str
    threshold_text: str
    bytes_scanned: str
    revision: str
    partition: str
    row_count_text: str
    ends_at: str
    status_label: str


def to_default_masking_rule_entry_view(item: DefaultMaskingRuleEntry) -> DefaultMaskingRuleEntryView:
    return DefaultMaskingRuleEntryView(
        code_text=item.code,
        title_text=truncate(item.title, 40),
        locale=truncate(item.locale, 64),
        threshold_text=format(item.threshold, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        revision=str(item.revision),
        partition=item.partition,
        row_count_text=str(item.row_count),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_default_masking_rule_entry_views(items: list[DefaultMaskingRuleEntry]) -> list[DefaultMaskingRuleEntryView]:
    views: list[DefaultMaskingRuleEntryView] = []
    for item in items:
        views.append(to_default_masking_rule_entry_view(item))
    return views


def sum_default_masking_rule_entry_view(view: DefaultMaskingRuleEntryView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_revision = int(view.revision)
    return parsed_threshold + float(parsed_bytes_scanned) + float(parsed_revision)


@dataclass
class DefaultMaskingRuleEntryReport:
    """Totals of default masking rule entries by locale."""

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


def build_default_masking_rule_entry_report(
    title: str,
    items: list[DefaultMaskingRuleEntry],
    clock: Clock,
) -> DefaultMaskingRuleEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultMaskingRuleEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultMaskingRuleEntryManager:
    """Moves default masking rule entries through their life cycle and keeps a journal of what it did."""

    store: DefaultMaskingRuleEntryStore
    validator: DefaultMaskingRuleEntryValidator
    clock: Clock
    journal: list[str]
    engine: DefaultMaskingRuleEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default masking rule entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultMaskingRuleEntryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default masking rule entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultMaskingRuleEntryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default masking rule entry {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_masking_rule_entry_manager(
    store: DefaultMaskingRuleEntryStore,
    clock: Clock,
) -> DefaultMaskingRuleEntryManager:
    return DefaultMaskingRuleEntryManager(
        store=store,
        validator=default_default_masking_rule_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_default_masking_rule_entry_engine(),
    )


def classify_default_masking_rule_entry(score: float) -> str:
    """Names the band a default masking rule entry score falls in."""
    if score < 20.1:
        return "elevated"
    if score < 51.4:
        return "ok"
    if score < 62.5:
        return "high"
    if score < 72.3:
        return "low"
    return "minimal"


def default_masking_rule_entry_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def default_masking_rule_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 303.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 303.0:
            break
        spent += amount
        accepted += 1
    return accepted
