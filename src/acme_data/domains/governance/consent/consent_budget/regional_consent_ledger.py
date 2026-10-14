"""Regional consent ledgers: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalConsentLedgerStatus(StrEnum):
    """Where a regional consent ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalConsentLedger:
    """A regional consent ledger. Its code is unique within a tenant."""

    code: str
    title: str
    window_days: int
    ratio: float
    updated_at: int
    status: RegionalConsentLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalConsentLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalConsentLedgerStatus) -> bool:
        match self.status:
            case RegionalConsentLedgerStatus.CREATED:
                return next_ == RegionalConsentLedgerStatus.RETIRED
            case RegionalConsentLedgerStatus.VALIDATED:
                match next_:
                    case RegionalConsentLedgerStatus.PUBLISHED | RegionalConsentLedgerStatus.RETIRED:
                        return True
                return False
            case RegionalConsentLedgerStatus.PUBLISHED:
                match next_:
                    case RegionalConsentLedgerStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalConsentLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional consent ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'regional consent ledger'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.window_days) * float(self.updated_at), 2)

    def copy(self) -> RegionalConsentLedger:
        return RegionalConsentLedger(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            ratio=self.ratio,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_consent_ledger(code: str, title: str) -> RegionalConsentLedger:
    """Starts a regional consent ledger in status created."""
    return RegionalConsentLedger(
        code=code,
        title=title,
        window_days=0,
        ratio=0.0,
        updated_at=0,
        status=RegionalConsentLedgerStatus.CREATED,
    )


class RegionalConsentLedgerRule(Protocol):
    """A rule a regional consent ledger must pass. Check returns its problems, or none."""

    def check(self, item: RegionalConsentLedger) -> list[str]: ...


@dataclass
class RegionalConsentLedgerRequiredCodeRule:
    message: str

    def check(self, item: RegionalConsentLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalConsentLedgerRatioRangeRule:
    min: float
    max: float

    def check(self, item: RegionalConsentLedger) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalConsentLedgerCodePrefixRule:
    prefix: str

    def check(self, item: RegionalConsentLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalConsentLedgerRequiredTitleRule:
    message: str

    def check(self, item: RegionalConsentLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalConsentLedgerAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RegionalConsentLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class RegionalConsentLedgerUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalConsentLedger) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalConsentLedgerValidator:
    """Runs every rule of a regional consent ledger."""

    rules: list[RegionalConsentLedgerRule]

    def validate(self, item: RegionalConsentLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalConsentLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalConsentLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_consent_ledger_validator() -> RegionalConsentLedgerValidator:
    return RegionalConsentLedgerValidator(
        rules=[RegionalConsentLedgerRequiredCodeRule(message="regional consent ledger needs a value"), RegionalConsentLedgerRatioRangeRule(min=1.4, max=3555.6), RegionalConsentLedgerCodePrefixRule(prefix="REF"), RegionalConsentLedgerRequiredTitleRule(message="regional consent ledger needs this field"), RegionalConsentLedgerAllowedTitleRule(allowed=["manual", "scheduled"]), RegionalConsentLedgerUpdatedAtRangeRule(min=64, max=255)],
    )


class RegionalConsentLedgerStore(Protocol):
    """Keeps regional consent ledgers by code."""

    def find(self, code: str) -> RegionalConsentLedger | None: ...

    def save(self, item: RegionalConsentLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalConsentLedger]: ...


@dataclass
class MemoryRegionalConsentLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalConsentLedger]
    order: list[str]

    def find(self, code: str) -> RegionalConsentLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalConsentLedger) -> None:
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

    def list(self) -> list[RegionalConsentLedger]:
        out: list[RegionalConsentLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_consent_ledger_store() -> RegionalConsentLedgerStore:
    return MemoryRegionalConsentLedgerStore(items={}, order=[])


@dataclass
class CachedRegionalConsentLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalConsentLedgerStore
    entries: dict[str, RegionalConsentLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalConsentLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalConsentLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalConsentLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalConsentLedger]:
        return self.inner.list()


def new_cached_regional_consent_ledger_store(
    inner: MemoryRegionalConsentLedgerStore,
    ttl: int,
    clock: Clock,
) -> RegionalConsentLedgerStore:
    return CachedRegionalConsentLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalConsentLedgerQuery:
    """Selects regional consent ledgers. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalConsentLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalConsentLedger]) -> list[RegionalConsentLedger]:
        matched: list[RegionalConsentLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_consent_ledgers(
    store: RegionalConsentLedgerStore,
    query: RegionalConsentLedgerQuery,
) -> list[RegionalConsentLedger]:
    return query.apply(store.list())


class RegionalConsentLedgerAdjuster(Protocol):
    """One step of the regional consent ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalConsentLedger, value: float) -> float: ...


@dataclass
class FlaggedRegionalConsentLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalConsentLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalConsentLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalConsentLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRegionalConsentLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalConsentLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalConsentLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalConsentLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRegionalConsentLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalConsentLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalConsentLedgerEngine:
    """Runs the regional consent ledger steps in order and keeps a trace of each."""

    steps: list[RegionalConsentLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalConsentLedger) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalConsentLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_consent_ledger_engine(flags: Registry) -> RegionalConsentLedgerEngine:
    return RegionalConsentLedgerEngine(
        steps=[FlaggedRegionalConsentLedgerAdjuster(flags=flags, flag="regional-consent-ledger-seasonal", percent=-5.2), MinimumRegionalConsentLedgerAdjuster(minimum=15.4), TieredRegionalConsentLedgerAdjuster(bounds=[2786.0, 7763.0, 8751.0], rates=[0.81, 1.07, 1.12]), RoundingRegionalConsentLedgerAdjuster(step=0.05), CapRegionalConsentLedgerAdjuster(cap=45654.0)],
        trace=[],
        floor=3.3,
        ceiling=10805.4,
    )


@dataclass
class RegionalConsentLedgerView:
    """How screens and exports show a regional consent ledger."""

    code: str
    title_text: str
    window_days: str
    ratio: str
    updated_at_text: str
    status_label: str


def to_regional_consent_ledger_view(item: RegionalConsentLedger) -> RegionalConsentLedgerView:
    return RegionalConsentLedgerView(
        code=item.code,
        title_text=item.title,
        window_days=str(item.window_days),
        ratio=format(item.ratio, ".2f"),
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_regional_consent_ledger_views(items: list[RegionalConsentLedger]) -> list[RegionalConsentLedgerView]:
    views: list[RegionalConsentLedgerView] = []
    for item in items:
        views.append(to_regional_consent_ledger_view(item))
    return views


def sum_regional_consent_ledger_view(view: RegionalConsentLedgerView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_ratio = float(view.ratio)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_window_days) + parsed_ratio + float(parsed_updated_at)


@dataclass
class RegionalConsentLedgerReport:
    """Totals of regional consent ledgers by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_regional_consent_ledger_report(
    title: str,
    items: list[RegionalConsentLedger],
    clock: Clock,
) -> RegionalConsentLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return RegionalConsentLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalConsentLedgerCoordinator:
    """Moves regional consent ledgers through their life cycle and keeps a journal of what it did."""

    store: RegionalConsentLedgerStore
    validator: RegionalConsentLedgerValidator
    clock: Clock
    journal: list[str]
    engine: RegionalConsentLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consent ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalConsentLedgerStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consent ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalConsentLedgerStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consent ledger {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_consent_ledger_coordinator(
    store: RegionalConsentLedgerStore,
    clock: Clock,
    flags: Registry,
) -> RegionalConsentLedgerCoordinator:
    return RegionalConsentLedgerCoordinator(
        store=store,
        validator=default_regional_consent_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_consent_ledger_engine(flags),
    )


def regional_consent_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50983.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50983.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_consent_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-consent-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_regional_consent_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_consent_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
