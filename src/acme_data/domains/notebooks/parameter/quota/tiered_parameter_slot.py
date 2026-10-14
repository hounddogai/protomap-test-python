"""Tiered parameter slots: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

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


class TieredParameterSlotStatus(StrEnum):
    """Where a tiered parameter slot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredParameterSlot:
    """A tiered parameter slot. Its code is unique within a tenant."""

    code: str
    title: str
    accuracy: float
    archived: bool
    label: str
    checksum: str
    currency: str
    tags: list[str]
    phone: str
    locale: str
    budget: float
    status: TieredParameterSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredParameterSlotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredParameterSlotStatus) -> bool:
        match self.status:
            case TieredParameterSlotStatus.CREATED:
                match next_:
                    case TieredParameterSlotStatus.VALIDATED:
                        return True
                return False
            case TieredParameterSlotStatus.VALIDATED:
                match next_:
                    case TieredParameterSlotStatus.RETIRED:
                        return True
                return False
            case TieredParameterSlotStatus.PUBLISHED:
                match next_:
                    case TieredParameterSlotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredParameterSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered parameter slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(self.budget * self.accuracy, 2)

    def copy(self) -> TieredParameterSlot:
        return TieredParameterSlot(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            archived=self.archived,
            label=self.label,
            checksum=self.checksum,
            currency=self.currency,
            tags=self.tags,
            phone=self.phone,
            locale=self.locale,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_parameter_slot(code: str, title: str) -> TieredParameterSlot:
    """Starts a tiered parameter slot in status created."""
    return TieredParameterSlot(
        code=code,
        title=title,
        accuracy=0.0,
        archived=False,
        label="",
        checksum="",
        currency="",
        tags=[],
        phone="",
        locale="",
        budget=0.0,
        status=TieredParameterSlotStatus.CREATED,
    )


class TieredParameterSlotRule(Protocol):
    """A rule a tiered parameter slot must pass. Check returns its problems, or none."""

    def check(self, item: TieredParameterSlot) -> list[str]: ...


@dataclass
class TieredParameterSlotChecksumLengthRule:
    max_length: int

    def check(self, item: TieredParameterSlot) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredParameterSlotArchivedGuardRule:
    limit: float

    def check(self, item: TieredParameterSlot) -> list[str]:
        if item.archived and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while archived"]
        return []


@dataclass
class TieredParameterSlotRequiredLabelRule:
    message: str

    def check(self, item: TieredParameterSlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredParameterSlotRequiredChecksumRule:
    message: str

    def check(self, item: TieredParameterSlot) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredParameterSlotValidator:
    """Runs every rule of a tiered parameter slot."""

    rules: list[TieredParameterSlotRule]

    def validate(self, item: TieredParameterSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredParameterSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredParameterSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_parameter_slot_validator() -> TieredParameterSlotValidator:
    return TieredParameterSlotValidator(
        rules=[TieredParameterSlotChecksumLengthRule(max_length=1000), TieredParameterSlotArchivedGuardRule(limit=7.1), TieredParameterSlotRequiredLabelRule(message="tiered parameter slot needs an entry"), TieredParameterSlotRequiredChecksumRule(message="tiered parameter slot needs this field")],
    )


class TieredParameterSlotStore(Protocol):
    """Keeps tiered parameter slots by code."""

    def find(self, code: str) -> TieredParameterSlot | None: ...

    def save(self, item: TieredParameterSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredParameterSlot]: ...


@dataclass
class MemoryTieredParameterSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredParameterSlot]
    order: list[str]

    def find(self, code: str) -> TieredParameterSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredParameterSlot) -> None:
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

    def list(self) -> list[TieredParameterSlot]:
        out: list[TieredParameterSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_parameter_slot_store() -> TieredParameterSlotStore:
    return MemoryTieredParameterSlotStore(items={}, order=[])


@dataclass
class CachedTieredParameterSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredParameterSlotStore
    entries: dict[str, TieredParameterSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredParameterSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredParameterSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredParameterSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredParameterSlot]:
        return self.inner.list()


def new_cached_tiered_parameter_slot_store(
    inner: MemoryTieredParameterSlotStore,
    ttl: int,
    clock: Clock,
) -> TieredParameterSlotStore:
    return CachedTieredParameterSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredParameterSlotQuery:
    """Selects tiered parameter slots. Empty fields match all."""

    locale: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredParameterSlot) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredParameterSlot]) -> list[TieredParameterSlot]:
        matched: list[TieredParameterSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_parameter_slots(
    store: TieredParameterSlotStore,
    query: TieredParameterSlotQuery,
) -> list[TieredParameterSlot]:
    return query.apply(store.list())


class TieredParameterSlotAdjuster(Protocol):
    """One step of the tiered parameter slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredParameterSlot, value: float) -> float: ...


@dataclass
class RoundingTieredParameterSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredParameterSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTieredParameterSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredParameterSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTieredParameterSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredParameterSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumTieredParameterSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredParameterSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleTieredParameterSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: TieredParameterSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTieredParameterSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredParameterSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredParameterSlotEngine:
    """Runs the tiered parameter slot steps in order and keeps a trace of each."""

    steps: list[TieredParameterSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredParameterSlot) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[TieredParameterSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_parameter_slot_engine() -> TieredParameterSlotEngine:
    return TieredParameterSlotEngine(
        steps=[RoundingTieredParameterSlotAdjuster(step=0.05), CapTieredParameterSlotAdjuster(cap=35726.0), TieredTieredParameterSlotAdjuster(bounds=[1697.0, 7995.0], rates=[1.01, 0.96]), MinimumTieredParameterSlotAdjuster(minimum=39.9), LocaleTieredParameterSlotAdjuster(factors={"central": 0.96, "south": 0.88, "retail": 0.81}), PercentTieredParameterSlotAdjuster(percent=19.1)],
        trace=[],
        floor=1.6,
        ceiling=10524.2,
    )


@dataclass
class TieredParameterSlotView:
    """How screens and exports show a tiered parameter slot."""

    code: str
    title: str
    accuracy_text: str
    archived_text: str
    label_text: str
    checksum: str
    currency: str
    phone_text: str
    locale: str
    budget_text: str
    status_label: str


def to_tiered_parameter_slot_view(item: TieredParameterSlot) -> TieredParameterSlotView:
    return TieredParameterSlotView(
        code=item.code,
        title=truncate(item.title, 80),
        accuracy_text=format(item.accuracy, ".2f"),
        archived_text=f"{item.archived}",
        label_text=item.label,
        checksum=item.checksum,
        currency=item.currency,
        phone_text=truncate(item.phone, 40),
        locale=truncate(item.locale, 80),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_parameter_slot_views(items: list[TieredParameterSlot]) -> list[TieredParameterSlotView]:
    views: list[TieredParameterSlotView] = []
    for item in items:
        views.append(to_tiered_parameter_slot_view(item))
    return views


def sum_tiered_parameter_slot_view(view: TieredParameterSlotView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_budget = float(view.budget_text)
    return parsed_accuracy + parsed_budget


@dataclass
class TieredParameterSlotReport:
    """Totals of tiered parameter slots by locale."""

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


def build_tiered_parameter_slot_report(
    title: str,
    items: list[TieredParameterSlot],
    clock: Clock,
) -> TieredParameterSlotReport:
    groups: dict[str, list[TieredParameterSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredParameterSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return TieredParameterSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredParameterSlotWorkflow:
    """Moves tiered parameter slots through their life cycle and keeps a journal of what it did."""

    store: TieredParameterSlotStore
    validator: TieredParameterSlotValidator
    clock: Clock
    journal: list[str]
    engine: TieredParameterSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered parameter slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredParameterSlotStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered parameter slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredParameterSlotStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered parameter slot {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_tiered_parameter_slot_workflow(
    store: TieredParameterSlotStore,
    clock: Clock,
) -> TieredParameterSlotWorkflow:
    return TieredParameterSlotWorkflow(
        store=store,
        validator=default_tiered_parameter_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_parameter_slot_engine(),
    )


def classify_tiered_parameter_slot(score: float) -> str:
    """Names the band a tiered parameter slot score falls in."""
    if score < 5.8:
        return "elevated"
    if score < 38.5:
        return "minimal"
    if score < 86.7:
        return "critical"
    return "watch"


def probe_tiered_parameter_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-parameter-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_parameter_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45042.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45042.0:
            break
        spent += amount
        accepted += 1
    return accepted
