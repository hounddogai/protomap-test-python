"""Fallback audit batches: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackAuditBatchStatus(StrEnum):
    """Where a fallback audit batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackAuditBatch:
    """One fallback audit batch, with what the planners need to act on it."""

    code: str
    title: str
    feature_name: str
    freshness_hours: int
    active: bool
    owner_id: str
    status: FallbackAuditBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAuditBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackAuditBatchStatus) -> bool:
        match self.status:
            case FallbackAuditBatchStatus.PROPOSED:
                return next_ == FallbackAuditBatchStatus.APPROVED or next_ == FallbackAuditBatchStatus.REJECTED
            case FallbackAuditBatchStatus.APPROVED:
                match next_:
                    case FallbackAuditBatchStatus.REJECTED | FallbackAuditBatchStatus.WITHDRAWN:
                        return True
                return False
            case FallbackAuditBatchStatus.REJECTED:
                match next_:
                    case FallbackAuditBatchStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackAuditBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback audit batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.freshness_hours)

    def copy(self) -> FallbackAuditBatch:
        return FallbackAuditBatch(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            freshness_hours=self.freshness_hours,
            active=self.active,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_audit_batch(code: str, title: str) -> FallbackAuditBatch:
    """Starts a fallback audit batch in status proposed."""
    return FallbackAuditBatch(
        code=code,
        title=title,
        feature_name="",
        freshness_hours=0,
        active=False,
        owner_id="",
        status=FallbackAuditBatchStatus.PROPOSED,
    )


class FallbackAuditBatchRule(Protocol):
    """A rule a fallback audit batch must pass. Check returns its problems, or none."""

    def check(self, item: FallbackAuditBatch) -> list[str]: ...


@dataclass
class FallbackAuditBatchOwnerIdLengthRule:
    max_length: int

    def check(self, item: FallbackAuditBatch) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAuditBatchRequiredFeatureNameRule:
    message: str

    def check(self, item: FallbackAuditBatch) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAuditBatchTitleLengthRule:
    max_length: int

    def check(self, item: FallbackAuditBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAuditBatchCodePrefixRule:
    prefix: str

    def check(self, item: FallbackAuditBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackAuditBatchRequiredOwnerIdRule:
    message: str

    def check(self, item: FallbackAuditBatch) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAuditBatchAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: FallbackAuditBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is inconsistent"]
        return []


@dataclass
class FallbackAuditBatchValidator:
    """Runs every rule of a fallback audit batch."""

    rules: list[FallbackAuditBatchRule]

    def validate(self, item: FallbackAuditBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackAuditBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackAuditBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_audit_batch_validator() -> FallbackAuditBatchValidator:
    return FallbackAuditBatchValidator(
        rules=[FallbackAuditBatchOwnerIdLengthRule(max_length=3600), FallbackAuditBatchRequiredFeatureNameRule(message="fallback audit batch needs a value"), FallbackAuditBatchTitleLengthRule(max_length=255), FallbackAuditBatchCodePrefixRule(prefix="OPS"), FallbackAuditBatchRequiredOwnerIdRule(message="fallback audit batch needs a value"), FallbackAuditBatchAllowedFeatureNameRule(allowed=["seasonal", "batched", "primary"])],
    )


class FallbackAuditBatchStore(Protocol):
    """Keeps fallback audit batches by code."""

    def find(self, code: str) -> FallbackAuditBatch | None: ...

    def save(self, item: FallbackAuditBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackAuditBatch]: ...


@dataclass
class MemoryFallbackAuditBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackAuditBatch]
    order: list[str]

    def find(self, code: str) -> FallbackAuditBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackAuditBatch) -> None:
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

    def list(self) -> list[FallbackAuditBatch]:
        out: list[FallbackAuditBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_audit_batch_store() -> FallbackAuditBatchStore:
    return MemoryFallbackAuditBatchStore(items={}, order=[])


@dataclass
class CachedFallbackAuditBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackAuditBatchStore
    entries: dict[str, FallbackAuditBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackAuditBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackAuditBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackAuditBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackAuditBatch]:
        return self.inner.list()


def new_cached_fallback_audit_batch_store(
    inner: MemoryFallbackAuditBatchStore,
    ttl: int,
    clock: Clock,
) -> FallbackAuditBatchStore:
    return CachedFallbackAuditBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackAuditBatchQuery:
    """Selects fallback audit batches. Empty fields match all."""

    title: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackAuditBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackAuditBatch]) -> list[FallbackAuditBatch]:
        matched: list[FallbackAuditBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_audit_batches(
    store: FallbackAuditBatchStore,
    query: FallbackAuditBatchQuery,
) -> list[FallbackAuditBatch]:
    return query.apply(store.list())


class FallbackAuditBatchFactor(Protocol):
    """One step of the fallback audit batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackAuditBatch, value: float) -> float: ...


@dataclass
class TieredFallbackAuditBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackAuditBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackAuditBatchFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: FallbackAuditBatch, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TitleFallbackAuditBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackAuditBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingFallbackAuditBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackAuditBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackAuditBatchEngine:
    """Runs the fallback audit batch steps in order and keeps a trace of each."""

    steps: list[FallbackAuditBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackAuditBatch) -> float:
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

    def evaluate_all(self, items: list[FallbackAuditBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_audit_batch_engine() -> FallbackAuditBatchEngine:
    return FallbackAuditBatchEngine(
        steps=[TieredFallbackAuditBatchAdjuster(bounds=[891.0, 3591.0, 3647.0, 4449.0], rates=[0.99, 0.97, 1.17, 0.91]), FallbackAuditBatchFreshnessHoursOffsetAdjuster(weight=1.9), TitleFallbackAuditBatchAdjuster(factors={"west": 0.76, "central": 1.11}), RoundingFallbackAuditBatchAdjuster(step=0.5)],
        trace=[],
        floor=3.2,
        ceiling=26197.8,
    )


@dataclass
class FallbackAuditBatchView:
    """How screens and exports show a fallback audit batch."""

    code: str
    title: str
    feature_name: str
    freshness_hours_text: str
    active: str
    owner_id: str
    status_label: str


def to_fallback_audit_batch_view(item: FallbackAuditBatch) -> FallbackAuditBatchView:
    return FallbackAuditBatchView(
        code=item.code,
        title=item.title,
        feature_name=item.feature_name,
        freshness_hours_text=str(item.freshness_hours),
        active=f"{item.active}",
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_audit_batch_views(items: list[FallbackAuditBatch]) -> list[FallbackAuditBatchView]:
    views: list[FallbackAuditBatchView] = []
    for item in items:
        views.append(to_fallback_audit_batch_view(item))
    return views


def sum_fallback_audit_batch_view(view: FallbackAuditBatchView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_freshness_hours)


@dataclass
class FallbackAuditBatchReport:
    """Totals of fallback audit batches by title."""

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


def build_fallback_audit_batch_report(
    title: str,
    items: list[FallbackAuditBatch],
    clock: Clock,
) -> FallbackAuditBatchReport:
    groups: dict[str, list[FallbackAuditBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackAuditBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return FallbackAuditBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackAuditBatchDesk:
    """Moves fallback audit batches through their life cycle and keeps a journal of what it did."""

    store: FallbackAuditBatchStore
    validator: FallbackAuditBatchValidator
    clock: Clock
    journal: list[str]
    engine: FallbackAuditBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback audit batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackAuditBatchStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback audit batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackAuditBatchStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback audit batch {code} not found")
        result = self.engine.price(item)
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


def new_fallback_audit_batch_desk(store: FallbackAuditBatchStore, clock: Clock) -> FallbackAuditBatchDesk:
    return FallbackAuditBatchDesk(
        store=store,
        validator=default_fallback_audit_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_audit_batch_engine(),
    )


def fallback_audit_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67613.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67613.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_fallback_audit_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_fallback_audit_batch_code(code: str) -> str:
    """Puts a fallback audit batch code in its canonical FAB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FAB-"):
        return clean
    return f"FAB-{clean.replace(' ', '-')}"
