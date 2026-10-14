"""Seasonal access request ledgers: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalAccessRequestLedgerStatus(StrEnum):
    """Where a seasonal access request ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalAccessRequestLedger:
    """The record of a seasonal access request ledger and its current status."""

    code: str
    label: str
    region: str
    attributes: dict[str, str]
    currency: str
    tags: list[str]
    retries: int
    status: SeasonalAccessRequestLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalAccessRequestLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalAccessRequestLedgerStatus) -> bool:
        match self.status:
            case SeasonalAccessRequestLedgerStatus.DRAFT:
                return next_ == SeasonalAccessRequestLedgerStatus.PENDING or next_ == SeasonalAccessRequestLedgerStatus.ACTIVE
            case SeasonalAccessRequestLedgerStatus.PENDING:
                match next_:
                    case SeasonalAccessRequestLedgerStatus.CLOSED:
                        return True
                return False
            case SeasonalAccessRequestLedgerStatus.ACTIVE:
                return next_ == SeasonalAccessRequestLedgerStatus.CLOSED
            case SeasonalAccessRequestLedgerStatus.SUSPENDED:
                return next_ == SeasonalAccessRequestLedgerStatus.CLOSED
        return False

    def move_to(self, next_: SeasonalAccessRequestLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal access request ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'seasonal access request ledger'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> SeasonalAccessRequestLedger:
        return SeasonalAccessRequestLedger(
            code=self.code,
            label=self.label,
            region=self.region,
            attributes=self.attributes,
            currency=self.currency,
            tags=self.tags,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_access_request_ledger(code: str, label: str) -> SeasonalAccessRequestLedger:
    """Starts a seasonal access request ledger in status draft."""
    return SeasonalAccessRequestLedger(
        code=code,
        label=label,
        region="",
        attributes={},
        currency="",
        tags=[],
        retries=0,
        status=SeasonalAccessRequestLedgerStatus.DRAFT,
    )


class SeasonalAccessRequestLedgerRule(Protocol):
    """A rule a seasonal access request ledger must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalAccessRequestLedger) -> list[str]: ...


@dataclass
class SeasonalAccessRequestLedgerRequiredLabelRule:
    message: str

    def check(self, item: SeasonalAccessRequestLedger) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalAccessRequestLedgerTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: SeasonalAccessRequestLedger) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class SeasonalAccessRequestLedgerAllowedLabelRule:
    allowed: list[str]

    def check(self, item: SeasonalAccessRequestLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is too long"]
        return []


@dataclass
class SeasonalAccessRequestLedgerRegionLengthRule:
    max_length: int

    def check(self, item: SeasonalAccessRequestLedger) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAccessRequestLedgerCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalAccessRequestLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAccessRequestLedgerCurrencyLengthRule:
    max_length: int

    def check(self, item: SeasonalAccessRequestLedger) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAccessRequestLedgerValidator:
    """Runs every rule of a seasonal access request ledger."""

    rules: list[SeasonalAccessRequestLedgerRule]

    def validate(self, item: SeasonalAccessRequestLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalAccessRequestLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalAccessRequestLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_access_request_ledger_validator() -> SeasonalAccessRequestLedgerValidator:
    return SeasonalAccessRequestLedgerValidator(
        rules=[SeasonalAccessRequestLedgerRequiredLabelRule(message="seasonal access request ledger needs a value"), SeasonalAccessRequestLedgerTagsLimitRule(max_count=64, banned=["adaptive"]), SeasonalAccessRequestLedgerAllowedLabelRule(allowed=["pending", "lenient", "batched"]), SeasonalAccessRequestLedgerRegionLengthRule(max_length=16), SeasonalAccessRequestLedgerCodeLengthRule(max_length=120), SeasonalAccessRequestLedgerCurrencyLengthRule(max_length=16)],
    )


class SeasonalAccessRequestLedgerStore(Protocol):
    """Keeps seasonal access request ledgers by code."""

    def find(self, code: str) -> SeasonalAccessRequestLedger | None: ...

    def save(self, item: SeasonalAccessRequestLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalAccessRequestLedger]: ...


@dataclass
class MemorySeasonalAccessRequestLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalAccessRequestLedger]
    order: list[str]

    def find(self, code: str) -> SeasonalAccessRequestLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalAccessRequestLedger) -> None:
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

    def list(self) -> list[SeasonalAccessRequestLedger]:
        out: list[SeasonalAccessRequestLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_access_request_ledger_store() -> SeasonalAccessRequestLedgerStore:
    return MemorySeasonalAccessRequestLedgerStore(items={}, order=[])


@dataclass
class CachedSeasonalAccessRequestLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalAccessRequestLedgerStore
    entries: dict[str, SeasonalAccessRequestLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalAccessRequestLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalAccessRequestLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalAccessRequestLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalAccessRequestLedger]:
        return self.inner.list()


def new_cached_seasonal_access_request_ledger_store(
    inner: MemorySeasonalAccessRequestLedgerStore,
    ttl: int,
    clock: Clock,
) -> SeasonalAccessRequestLedgerStore:
    return CachedSeasonalAccessRequestLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalAccessRequestLedgerQuery:
    """Selects seasonal access request ledgers. Empty fields match all."""

    region: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalAccessRequestLedger) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalAccessRequestLedger]) -> list[SeasonalAccessRequestLedger]:
        matched: list[SeasonalAccessRequestLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_access_request_ledgers(
    store: SeasonalAccessRequestLedgerStore,
    query: SeasonalAccessRequestLedgerQuery,
) -> list[SeasonalAccessRequestLedger]:
    return query.apply(store.list())


class SeasonalAccessRequestLedgerModifier(Protocol):
    """One step of the seasonal access request ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalAccessRequestLedger, value: float) -> float: ...


@dataclass
class RoundingSeasonalAccessRequestLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalAccessRequestLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedSeasonalAccessRequestLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalAccessRequestLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalAccessRequestLedgerRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: SeasonalAccessRequestLedger, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class SeasonalAccessRequestLedgerEngine:
    """Runs the seasonal access request ledger steps in order and keeps a trace of each."""

    steps: list[SeasonalAccessRequestLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalAccessRequestLedger) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalAccessRequestLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_access_request_ledger_engine(flags: Registry) -> SeasonalAccessRequestLedgerEngine:
    return SeasonalAccessRequestLedgerEngine(
        steps=[RoundingSeasonalAccessRequestLedgerAdjuster(step=0.25), FlaggedSeasonalAccessRequestLedgerAdjuster(flags=flags, flag="seasonal-access-request-ledger-capped", percent=0.3), SeasonalAccessRequestLedgerRetriesOffsetAdjuster(weight=0.05)],
        trace=[],
        floor=4.6,
        ceiling=34404.0,
    )


@dataclass
class SeasonalAccessRequestLedgerView:
    """How screens and exports show a seasonal access request ledger."""

    code: str
    label_text: str
    region: str
    currency: str
    retries: str
    status_label: str


def to_seasonal_access_request_ledger_view(item: SeasonalAccessRequestLedger) -> SeasonalAccessRequestLedgerView:
    return SeasonalAccessRequestLedgerView(
        code=item.code,
        label_text=truncate(item.label, 80),
        region=item.region,
        currency=item.currency,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_access_request_ledger_views(
    items: list[SeasonalAccessRequestLedger],
) -> list[SeasonalAccessRequestLedgerView]:
    views: list[SeasonalAccessRequestLedgerView] = []
    for item in items:
        views.append(to_seasonal_access_request_ledger_view(item))
    return views


def sum_seasonal_access_request_ledger_view(view: SeasonalAccessRequestLedgerView) -> float:
    parsed_retries = int(view.retries)
    return float(parsed_retries)


@dataclass
class SeasonalAccessRequestLedgerReport:
    """Totals of seasonal access request ledgers by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_seasonal_access_request_ledger_report(
    title: str,
    items: list[SeasonalAccessRequestLedger],
    clock: Clock,
) -> SeasonalAccessRequestLedgerReport:
    groups: dict[str, list[SeasonalAccessRequestLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalAccessRequestLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SeasonalAccessRequestLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalAccessRequestLedgerService:
    """Moves seasonal access request ledgers through their life cycle and keeps a journal of what it did."""

    store: SeasonalAccessRequestLedgerStore
    validator: SeasonalAccessRequestLedgerValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalAccessRequestLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal access request ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalAccessRequestLedgerStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal access request ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalAccessRequestLedgerStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal access request ledger {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_seasonal_access_request_ledger_service(
    store: SeasonalAccessRequestLedgerStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalAccessRequestLedgerService:
    return SeasonalAccessRequestLedgerService(
        store=store,
        validator=default_seasonal_access_request_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_access_request_ledger_engine(flags),
    )


def seasonal_access_request_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_seasonal_access_request_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_seasonal_access_request_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-access-request-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_access_request_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
