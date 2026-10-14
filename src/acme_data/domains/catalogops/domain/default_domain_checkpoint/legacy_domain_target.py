"""Legacy domain targets: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyDomainTargetStatus(StrEnum):
    """Where a legacy domain target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyDomainTarget:
    """The record of a legacy domain target and its current status."""

    code: str
    label: str
    country: str
    drift: float
    capacity: int
    status: LegacyDomainTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDomainTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyDomainTargetStatus) -> bool:
        match self.status:
            case LegacyDomainTargetStatus.NEW:
                return next_ == LegacyDomainTargetStatus.RUNNING
            case LegacyDomainTargetStatus.QUEUED:
                match next_:
                    case LegacyDomainTargetStatus.RUNNING | LegacyDomainTargetStatus.DONE:
                        return True
                return False
            case LegacyDomainTargetStatus.RUNNING:
                return next_ == LegacyDomainTargetStatus.DONE
            case LegacyDomainTargetStatus.DONE:
                return next_ == LegacyDomainTargetStatus.FAILED
        return False

    def move_to(self, next_: LegacyDomainTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy domain target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy domain target'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.capacity) - self.drift, 2)

    def copy(self) -> LegacyDomainTarget:
        return LegacyDomainTarget(
            code=self.code,
            label=self.label,
            country=self.country,
            drift=self.drift,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_legacy_domain_target(code: str, label: str) -> LegacyDomainTarget:
    """Starts a legacy domain target in status new."""
    return LegacyDomainTarget(
        code=code,
        label=label,
        country="",
        drift=0.0,
        capacity=0,
        status=LegacyDomainTargetStatus.NEW,
    )


class LegacyDomainTargetRule(Protocol):
    """A rule a legacy domain target must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDomainTarget) -> list[str]: ...


@dataclass
class LegacyDomainTargetRequiredCountryRule:
    message: str

    def check(self, item: LegacyDomainTarget) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDomainTargetLabelLengthRule:
    max_length: int

    def check(self, item: LegacyDomainTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDomainTargetRequiredCodeRule:
    message: str

    def check(self, item: LegacyDomainTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDomainTargetRequiredLabelRule:
    message: str

    def check(self, item: LegacyDomainTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDomainTargetValidator:
    """Runs every rule of a legacy domain target."""

    rules: list[LegacyDomainTargetRule]

    def validate(self, item: LegacyDomainTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyDomainTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDomainTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_domain_target_validator() -> LegacyDomainTargetValidator:
    return LegacyDomainTargetValidator(
        rules=[LegacyDomainTargetRequiredCountryRule(message="legacy domain target needs a value"), LegacyDomainTargetLabelLengthRule(max_length=64), LegacyDomainTargetRequiredCodeRule(message="legacy domain target needs an entry"), LegacyDomainTargetRequiredLabelRule(message="legacy domain target needs this field")],
    )


class LegacyDomainTargetStore(Protocol):
    """Keeps legacy domain targets by code."""

    def find(self, code: str) -> LegacyDomainTarget | None: ...

    def save(self, item: LegacyDomainTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDomainTarget]: ...


@dataclass
class MemoryLegacyDomainTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDomainTarget]
    order: list[str]

    def find(self, code: str) -> LegacyDomainTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDomainTarget) -> None:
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

    def list(self) -> list[LegacyDomainTarget]:
        out: list[LegacyDomainTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_domain_target_store() -> LegacyDomainTargetStore:
    return MemoryLegacyDomainTargetStore(items={}, order=[])


@dataclass
class CachedLegacyDomainTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDomainTargetStore
    entries: dict[str, LegacyDomainTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDomainTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDomainTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDomainTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDomainTarget]:
        return self.inner.list()


def new_cached_legacy_domain_target_store(
    inner: MemoryLegacyDomainTargetStore,
    ttl: int,
    clock: Clock,
) -> LegacyDomainTargetStore:
    return CachedLegacyDomainTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDomainTargetQuery:
    """Selects legacy domain targets. Empty fields match all."""

    country: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDomainTarget) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDomainTarget]) -> list[LegacyDomainTarget]:
        matched: list[LegacyDomainTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_domain_targets(
    store: LegacyDomainTargetStore,
    query: LegacyDomainTargetQuery,
) -> list[LegacyDomainTarget]:
    return query.apply(store.list())


@dataclass
class LegacyDomainTargetView:
    """How screens and exports show a legacy domain target."""

    code: str
    label: str
    country_text: str
    drift_text: str
    capacity_text: str
    status_label: str


def to_legacy_domain_target_view(item: LegacyDomainTarget) -> LegacyDomainTargetView:
    return LegacyDomainTargetView(
        code=item.code,
        label=truncate(item.label, 40),
        country_text=item.country,
        drift_text=format(item.drift, ".2f"),
        capacity_text=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_domain_target_views(items: list[LegacyDomainTarget]) -> list[LegacyDomainTargetView]:
    views: list[LegacyDomainTargetView] = []
    for item in items:
        views.append(to_legacy_domain_target_view(item))
    return views


def sum_legacy_domain_target_view(view: LegacyDomainTargetView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_capacity = int(view.capacity_text)
    return parsed_drift + float(parsed_capacity)


@dataclass
class LegacyDomainTargetReport:
    """Totals of legacy domain targets by country."""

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


def build_legacy_domain_target_report(
    title: str,
    items: list[LegacyDomainTarget],
    clock: Clock,
) -> LegacyDomainTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return LegacyDomainTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyDomainTargetService:
    """Moves legacy domain targets through their life cycle and keeps a journal of what it did."""

    store: LegacyDomainTargetStore
    validator: LegacyDomainTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy domain target {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyDomainTargetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy domain target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyDomainTargetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_legacy_domain_target_service(store: LegacyDomainTargetStore, clock: Clock) -> LegacyDomainTargetService:
    return LegacyDomainTargetService(
        store=store,
        validator=default_legacy_domain_target_validator(),
        clock=clock,
        journal=[],
    )


def legacy_domain_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def legacy_domain_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23051.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23051.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_legacy_domain_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_legacy_domain_target(score: float) -> str:
    """Names the band a legacy domain target score falls in."""
    if score < 54.8:
        return "minimal"
    if score < 58.5:
        return "ok"
    if score < 97.2:
        return "watch"
    if score < 99.4:
        return "high"
    return "medium"
