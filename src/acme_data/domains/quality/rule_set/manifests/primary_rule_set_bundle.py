"""Primary rule set bundles: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryRuleSetBundleStatus(StrEnum):
    """Where a primary rule set bundle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryRuleSetBundle:
    """One primary rule set bundle, with what the planners need to act on it."""

    code: str
    name: str
    partition: str
    unit: str
    retries: int
    column: str
    owner_team: str
    drift: float
    model_id: str
    status: PrimaryRuleSetBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRuleSetBundleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryRuleSetBundleStatus) -> bool:
        match self.status:
            case PrimaryRuleSetBundleStatus.PLANNED:
                return next_ == PrimaryRuleSetBundleStatus.COMPLETED or next_ == PrimaryRuleSetBundleStatus.CANCELLED
            case PrimaryRuleSetBundleStatus.SCHEDULED:
                match next_:
                    case PrimaryRuleSetBundleStatus.IN_PROGRESS | PrimaryRuleSetBundleStatus.CANCELLED:
                        return True
                return False
            case PrimaryRuleSetBundleStatus.IN_PROGRESS:
                match next_:
                    case PrimaryRuleSetBundleStatus.COMPLETED | PrimaryRuleSetBundleStatus.CANCELLED:
                        return True
                return False
            case PrimaryRuleSetBundleStatus.COMPLETED:
                match next_:
                    case PrimaryRuleSetBundleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryRuleSetBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary rule set bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_load(self) -> float:
        return round(float(self.retries) + self.drift, 2)

    def copy(self) -> PrimaryRuleSetBundle:
        return PrimaryRuleSetBundle(
            code=self.code,
            name=self.name,
            partition=self.partition,
            unit=self.unit,
            retries=self.retries,
            column=self.column,
            owner_team=self.owner_team,
            drift=self.drift,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_rule_set_bundle(code: str, name: str) -> PrimaryRuleSetBundle:
    """Starts a primary rule set bundle in status planned."""
    return PrimaryRuleSetBundle(
        code=code,
        name=name,
        partition="",
        unit="",
        retries=0,
        column="",
        owner_team="",
        drift=0.0,
        model_id="",
        status=PrimaryRuleSetBundleStatus.PLANNED,
    )


class PrimaryRuleSetBundleRule(Protocol):
    """A rule a primary rule set bundle must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryRuleSetBundle) -> list[str]: ...


@dataclass
class PrimaryRuleSetBundlePartitionLengthRule:
    max_length: int

    def check(self, item: PrimaryRuleSetBundle) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRuleSetBundleDriftRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryRuleSetBundle) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class PrimaryRuleSetBundleCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryRuleSetBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRuleSetBundleCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryRuleSetBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryRuleSetBundleValidator:
    """Runs every rule of a primary rule set bundle."""

    rules: list[PrimaryRuleSetBundleRule]

    def validate(self, item: PrimaryRuleSetBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryRuleSetBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryRuleSetBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_rule_set_bundle_validator() -> PrimaryRuleSetBundleValidator:
    return PrimaryRuleSetBundleValidator(
        rules=[PrimaryRuleSetBundlePartitionLengthRule(max_length=3600), PrimaryRuleSetBundleDriftRangeRule(min=6.7, max=2743.4), PrimaryRuleSetBundleCodeLengthRule(max_length=1000), PrimaryRuleSetBundleCodePrefixRule(prefix="Q")],
    )


class PrimaryRuleSetBundleStore(Protocol):
    """Keeps primary rule set bundles by code."""

    def find(self, code: str) -> PrimaryRuleSetBundle | None: ...

    def save(self, item: PrimaryRuleSetBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryRuleSetBundle]: ...


@dataclass
class MemoryPrimaryRuleSetBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryRuleSetBundle]
    order: list[str]

    def find(self, code: str) -> PrimaryRuleSetBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryRuleSetBundle) -> None:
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

    def list(self) -> list[PrimaryRuleSetBundle]:
        out: list[PrimaryRuleSetBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_rule_set_bundle_store() -> PrimaryRuleSetBundleStore:
    return MemoryPrimaryRuleSetBundleStore(items={}, order=[])


@dataclass
class CachedPrimaryRuleSetBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryRuleSetBundleStore
    entries: dict[str, PrimaryRuleSetBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryRuleSetBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryRuleSetBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryRuleSetBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryRuleSetBundle]:
        return self.inner.list()


def new_cached_primary_rule_set_bundle_store(
    inner: MemoryPrimaryRuleSetBundleStore,
    ttl: int,
    clock: Clock,
) -> PrimaryRuleSetBundleStore:
    return CachedPrimaryRuleSetBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryRuleSetBundleQuery:
    """Selects primary rule set bundles. Empty fields match all."""

    unit: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryRuleSetBundle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryRuleSetBundle]) -> list[PrimaryRuleSetBundle]:
        matched: list[PrimaryRuleSetBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_rule_set_bundles(
    store: PrimaryRuleSetBundleStore,
    query: PrimaryRuleSetBundleQuery,
) -> list[PrimaryRuleSetBundle]:
    return query.apply(store.list())


@dataclass
class PrimaryRuleSetBundleReport:
    """Totals of primary rule set bundles by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_primary_rule_set_bundle_report(
    title: str,
    items: list[PrimaryRuleSetBundle],
    clock: Clock,
) -> PrimaryRuleSetBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryRuleSetBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryRuleSetBundleDesk:
    """Moves primary rule set bundles through their life cycle and keeps a journal of what it did."""

    store: PrimaryRuleSetBundleStore
    validator: PrimaryRuleSetBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary rule set bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryRuleSetBundleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary rule set bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryRuleSetBundleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_primary_rule_set_bundle_desk(store: PrimaryRuleSetBundleStore, clock: Clock) -> PrimaryRuleSetBundleDesk:
    return PrimaryRuleSetBundleDesk(
        store=store,
        validator=default_primary_rule_set_bundle_validator(),
        clock=clock,
        journal=[],
    )


def normalize_primary_rule_set_bundle_code(code: str) -> str:
    """Puts a primary rule set bundle code in its canonical PRSB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRSB-"):
        return clean
    return f"PRSB-{clean.replace(' ', '-')}"


def merge_primary_rule_set_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_primary_rule_set_bundle(score: float) -> str:
    """Names the band a primary rule set bundle score falls in."""
    if score < 11.6:
        return "low"
    if score < 15.5:
        return "high"
    return "elevated"


def primary_rule_set_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94130.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94130.0:
            break
        spent += amount
        accepted += 1
    return accepted
