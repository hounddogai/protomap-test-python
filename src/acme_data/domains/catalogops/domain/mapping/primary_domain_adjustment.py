"""Primary domain adjustments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryDomainAdjustmentStatus(StrEnum):
    """Where a primary domain adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryDomainAdjustment:
    """A primary domain adjustment as the domain team keeps it."""

    code: str
    title: str
    dataset_id: str
    external_ref: str
    attributes: dict[str, str]
    limit: int
    status: PrimaryDomainAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDomainAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDomainAdjustmentStatus) -> bool:
        match self.status:
            case PrimaryDomainAdjustmentStatus.REQUESTED:
                return next_ == PrimaryDomainAdjustmentStatus.EXPIRED
            case PrimaryDomainAdjustmentStatus.GRANTED:
                return next_ == PrimaryDomainAdjustmentStatus.EXPIRED
            case PrimaryDomainAdjustmentStatus.REVOKED:
                return next_ == PrimaryDomainAdjustmentStatus.EXPIRED
        return False

    def move_to(self, next_: PrimaryDomainAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary domain adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> PrimaryDomainAdjustment:
        return PrimaryDomainAdjustment(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            external_ref=self.external_ref,
            attributes=self.attributes,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_domain_adjustment(code: str, title: str) -> PrimaryDomainAdjustment:
    """Starts a primary domain adjustment in status requested."""
    return PrimaryDomainAdjustment(
        code=code,
        title=title,
        dataset_id="",
        external_ref="",
        attributes={},
        limit=0,
        status=PrimaryDomainAdjustmentStatus.REQUESTED,
    )


class PrimaryDomainAdjustmentRule(Protocol):
    """A rule a primary domain adjustment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryDomainAdjustment) -> list[str]: ...


@dataclass
class PrimaryDomainAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryDomainAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDomainAdjustmentRequiredDatasetIdRule:
    message: str

    def check(self, item: PrimaryDomainAdjustment) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDomainAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: PrimaryDomainAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDomainAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryDomainAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDomainAdjustmentValidator:
    """Runs every rule of a primary domain adjustment."""

    rules: list[PrimaryDomainAdjustmentRule]

    def validate(self, item: PrimaryDomainAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryDomainAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryDomainAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_domain_adjustment_validator() -> PrimaryDomainAdjustmentValidator:
    return PrimaryDomainAdjustmentValidator(
        rules=[PrimaryDomainAdjustmentTitleLengthRule(max_length=64), PrimaryDomainAdjustmentRequiredDatasetIdRule(message="primary domain adjustment needs an entry"), PrimaryDomainAdjustmentRequiredCodeRule(message="primary domain adjustment needs this field"), PrimaryDomainAdjustmentCodeLengthRule(max_length=16)],
    )


class PrimaryDomainAdjustmentStore(Protocol):
    """Keeps primary domain adjustments by code."""

    def find(self, code: str) -> PrimaryDomainAdjustment | None: ...

    def save(self, item: PrimaryDomainAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryDomainAdjustment]: ...


@dataclass
class MemoryPrimaryDomainAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryDomainAdjustment]
    order: list[str]

    def find(self, code: str) -> PrimaryDomainAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryDomainAdjustment) -> None:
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

    def list(self) -> list[PrimaryDomainAdjustment]:
        out: list[PrimaryDomainAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_domain_adjustment_store() -> PrimaryDomainAdjustmentStore:
    return MemoryPrimaryDomainAdjustmentStore(items={}, order=[])


@dataclass
class CachedPrimaryDomainAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryDomainAdjustmentStore
    entries: dict[str, PrimaryDomainAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryDomainAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryDomainAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryDomainAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryDomainAdjustment]:
        return self.inner.list()


def new_cached_primary_domain_adjustment_store(
    inner: MemoryPrimaryDomainAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> PrimaryDomainAdjustmentStore:
    return CachedPrimaryDomainAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryDomainAdjustmentQuery:
    """Selects primary domain adjustments. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryDomainAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryDomainAdjustment]) -> list[PrimaryDomainAdjustment]:
        matched: list[PrimaryDomainAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_domain_adjustments(
    store: PrimaryDomainAdjustmentStore,
    query: PrimaryDomainAdjustmentQuery,
) -> list[PrimaryDomainAdjustment]:
    return query.apply(store.list())


class PrimaryDomainAdjustmentAdjuster(Protocol):
    """One step of the primary domain adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryDomainAdjustment, value: float) -> float: ...


@dataclass
class FlaggedPrimaryDomainAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryDomainAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryDomainAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryDomainAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitlePrimaryDomainAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PrimaryDomainAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPrimaryDomainAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryDomainAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryDomainAdjustmentLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: PrimaryDomainAdjustment, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class PrimaryDomainAdjustmentEngine:
    """Runs the primary domain adjustment steps in order and keeps a trace of each."""

    steps: list[PrimaryDomainAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryDomainAdjustment) -> float:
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

    def evaluate_all(self, items: list[PrimaryDomainAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_domain_adjustment_engine(flags: Registry) -> PrimaryDomainAdjustmentEngine:
    return PrimaryDomainAdjustmentEngine(
        steps=[FlaggedPrimaryDomainAdjustmentAdjuster(flags=flags, flag="primary-domain-adjustment-capped", percent=-8.1), TieredPrimaryDomainAdjustmentAdjuster(bounds=[1700.0, 2887.0], rates=[0.87, 1.19]), TitlePrimaryDomainAdjustmentAdjuster(factors={"retail": 1.14}), PercentPrimaryDomainAdjustmentAdjuster(percent=24.4), PrimaryDomainAdjustmentLimitOffsetAdjuster(weight=0.21)],
        trace=[],
        floor=3.2,
        ceiling=91929.5,
    )


@dataclass
class PrimaryDomainAdjustmentView:
    """How screens and exports show a primary domain adjustment."""

    code: str
    title: str
    dataset_id: str
    external_ref: str
    limit: str
    status_label: str


def to_primary_domain_adjustment_view(item: PrimaryDomainAdjustment) -> PrimaryDomainAdjustmentView:
    return PrimaryDomainAdjustmentView(
        code=item.code,
        title=item.title,
        dataset_id=item.dataset_id,
        external_ref=item.external_ref,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_primary_domain_adjustment_views(items: list[PrimaryDomainAdjustment]) -> list[PrimaryDomainAdjustmentView]:
    views: list[PrimaryDomainAdjustmentView] = []
    for item in items:
        views.append(to_primary_domain_adjustment_view(item))
    return views


def sum_primary_domain_adjustment_view(view: PrimaryDomainAdjustmentView) -> float:
    parsed_limit = int(view.limit)
    return float(parsed_limit)


@dataclass
class PrimaryDomainAdjustmentReport:
    """Totals of primary domain adjustments by title."""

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


def build_primary_domain_adjustment_report(
    title: str,
    items: list[PrimaryDomainAdjustment],
    clock: Clock,
) -> PrimaryDomainAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryDomainAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryDomainAdjustmentCoordinator:
    """Moves primary domain adjustments through their life cycle and keeps a journal of what it did."""

    store: PrimaryDomainAdjustmentStore
    validator: PrimaryDomainAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryDomainAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary domain adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryDomainAdjustmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary domain adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryDomainAdjustmentStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary domain adjustment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_primary_domain_adjustment_coordinator(
    store: PrimaryDomainAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryDomainAdjustmentCoordinator:
    return PrimaryDomainAdjustmentCoordinator(
        store=store,
        validator=default_primary_domain_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_domain_adjustment_engine(flags),
    )


def probe_primary_domain_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-domain-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_domain_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def primary_domain_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_primary_domain_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
