"""Steward quotas: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StewardQuotaStatus(StrEnum):
    """Where a steward quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StewardQuota:
    """The record of a steward quota and its current status."""

    code: str
    label: str
    currency: str
    column: str
    minimum: float
    status: StewardQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StewardQuotaStatus) -> bool:
        match self.status:
            case StewardQuotaStatus.PROPOSED:
                return next_ == StewardQuotaStatus.REJECTED or next_ == StewardQuotaStatus.WITHDRAWN
            case StewardQuotaStatus.APPROVED:
                return next_ == StewardQuotaStatus.REJECTED or next_ == StewardQuotaStatus.WITHDRAWN
            case StewardQuotaStatus.REJECTED:
                return next_ == StewardQuotaStatus.WITHDRAWN
        return False

    def move_to(self, next_: StewardQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.minimum

    def copy(self) -> StewardQuota:
        return StewardQuota(
            code=self.code,
            label=self.label,
            currency=self.currency,
            column=self.column,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_steward_quota(code: str, label: str) -> StewardQuota:
    """Starts a steward quota in status proposed."""
    return StewardQuota(
        code=code,
        label=label,
        currency="",
        column="",
        minimum=0.0,
        status=StewardQuotaStatus.PROPOSED,
    )


class StewardQuotaRule(Protocol):
    """A rule a steward quota must pass. Check returns its problems, or none."""

    def check(self, item: StewardQuota) -> list[str]: ...


@dataclass
class StewardQuotaRequiredCodeRule:
    message: str

    def check(self, item: StewardQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardQuotaRequiredColumnRule:
    message: str

    def check(self, item: StewardQuota) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardQuotaLabelLengthRule:
    max_length: int

    def check(self, item: StewardQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardQuotaAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: StewardQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is inconsistent"]
        return []


@dataclass
class StewardQuotaMinimumRangeRule:
    min: float
    max: float

    def check(self, item: StewardQuota) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class StewardQuotaColumnLengthRule:
    max_length: int

    def check(self, item: StewardQuota) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardQuotaValidator:
    """Runs every rule of a steward quota."""

    rules: list[StewardQuotaRule]

    def validate(self, item: StewardQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_quota_validator() -> StewardQuotaValidator:
    return StewardQuotaValidator(
        rules=[StewardQuotaRequiredCodeRule(message="steward quota needs an entry"), StewardQuotaRequiredColumnRule(message="steward quota needs this field"), StewardQuotaLabelLengthRule(max_length=64), StewardQuotaAllowedCurrencyRule(allowed=["seasonal", "default"]), StewardQuotaMinimumRangeRule(min=0.7, max=2721.8), StewardQuotaColumnLengthRule(max_length=80)],
    )


class StewardQuotaStore(Protocol):
    """Keeps steward quotas by code."""

    def find(self, code: str) -> StewardQuota | None: ...

    def save(self, item: StewardQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardQuota]: ...


@dataclass
class MemoryStewardQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardQuota]
    order: list[str]

    def find(self, code: str) -> StewardQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardQuota) -> None:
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

    def list(self) -> list[StewardQuota]:
        out: list[StewardQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_quota_store() -> StewardQuotaStore:
    return MemoryStewardQuotaStore(items={}, order=[])


@dataclass
class CachedStewardQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardQuotaStore
    entries: dict[str, StewardQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardQuota]:
        return self.inner.list()


def new_cached_steward_quota_store(inner: MemoryStewardQuotaStore, ttl: int, clock: Clock) -> StewardQuotaStore:
    return CachedStewardQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardQuotaQuery:
    """Selects steward quotas. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardQuota]) -> list[StewardQuota]:
        matched: list[StewardQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_quotas(store: StewardQuotaStore, query: StewardQuotaQuery) -> list[StewardQuota]:
    return query.apply(store.list())


class StewardQuotaAdjuster(Protocol):
    """One step of the steward quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardQuota, value: float) -> float: ...


@dataclass
class MinimumStewardQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapStewardQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StewardQuotaMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: StewardQuota, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class StewardQuotaEngine:
    """Runs the steward quota steps in order and keeps a trace of each."""

    steps: list[StewardQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StewardQuota) -> float:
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

    def evaluate_all(self, items: list[StewardQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_steward_quota_engine() -> StewardQuotaEngine:
    return StewardQuotaEngine(
        steps=[MinimumStewardQuotaAdjuster(minimum=31.9), CapStewardQuotaAdjuster(cap=19961.0), StewardQuotaMinimumOffsetAdjuster(weight=1.28)],
        trace=[],
        floor=1.6,
        ceiling=28157.7,
    )


@dataclass
class StewardQuotaView:
    """How screens and exports show a steward quota."""

    code_text: str
    label: str
    currency_text: str
    column_text: str
    minimum_text: str
    status_label: str


def to_steward_quota_view(item: StewardQuota) -> StewardQuotaView:
    return StewardQuotaView(
        code_text=item.code,
        label=item.label,
        currency_text=item.currency,
        column_text=item.column,
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_steward_quota_views(items: list[StewardQuota]) -> list[StewardQuotaView]:
    views: list[StewardQuotaView] = []
    for item in items:
        views.append(to_steward_quota_view(item))
    return views


def sum_steward_quota_view(view: StewardQuotaView) -> float:
    parsed_minimum = float(view.minimum_text)
    return parsed_minimum


@dataclass
class StewardQuotaReport:
    """Totals of steward quotas by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_steward_quota_report(title: str, items: list[StewardQuota], clock: Clock) -> StewardQuotaReport:
    groups: dict[str, list[StewardQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StewardQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return StewardQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StewardQuotaService:
    """Moves steward quotas through their life cycle and keeps a journal of what it did."""

    store: StewardQuotaStore
    validator: StewardQuotaValidator
    clock: Clock
    journal: list[str]
    engine: StewardQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardQuotaStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardQuotaStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward quota {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_steward_quota_service(store: StewardQuotaStore, clock: Clock) -> StewardQuotaService:
    return StewardQuotaService(
        store=store,
        validator=default_steward_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_quota_engine(),
    )


def steward_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_steward_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("steward-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def steward_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 58799.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 58799.0:
            break
        spent += amount
        accepted += 1
    return accepted
