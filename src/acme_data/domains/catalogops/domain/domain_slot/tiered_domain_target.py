"""Tiered domain targets: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredDomainTargetStatus(StrEnum):
    """Where a tiered domain target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredDomainTarget:
    """A tiered domain target as the domain team keeps it."""

    code: str
    label: str
    category: str
    amount: float
    drift: float
    limit: int
    budget: float
    watermark: int
    status: TieredDomainTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredDomainTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredDomainTargetStatus) -> bool:
        match self.status:
            case TieredDomainTargetStatus.CREATED:
                return next_ == TieredDomainTargetStatus.PUBLISHED or next_ == TieredDomainTargetStatus.RETIRED
            case TieredDomainTargetStatus.VALIDATED:
                match next_:
                    case TieredDomainTargetStatus.PUBLISHED | TieredDomainTargetStatus.RETIRED:
                        return True
                return False
            case TieredDomainTargetStatus.PUBLISHED:
                match next_:
                    case TieredDomainTargetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredDomainTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered domain target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tiered domain target'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.budget - self.drift, 2)

    def copy(self) -> TieredDomainTarget:
        return TieredDomainTarget(
            code=self.code,
            label=self.label,
            category=self.category,
            amount=self.amount,
            drift=self.drift,
            limit=self.limit,
            budget=self.budget,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_domain_target(code: str, label: str) -> TieredDomainTarget:
    """Starts a tiered domain target in status created."""
    return TieredDomainTarget(
        code=code,
        label=label,
        category="",
        amount=0.0,
        drift=0.0,
        limit=0,
        budget=0.0,
        watermark=0,
        status=TieredDomainTargetStatus.CREATED,
    )


class TieredDomainTargetRule(Protocol):
    """A rule a tiered domain target must pass. Check returns its problems, or none."""

    def check(self, item: TieredDomainTarget) -> list[str]: ...


@dataclass
class TieredDomainTargetAmountRangeRule:
    min: float
    max: float

    def check(self, item: TieredDomainTarget) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredDomainTargetRequiredCodeRule:
    message: str

    def check(self, item: TieredDomainTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredDomainTargetCodePrefixRule:
    prefix: str

    def check(self, item: TieredDomainTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredDomainTargetLimitRangeRule:
    min: int
    max: int

    def check(self, item: TieredDomainTarget) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredDomainTargetRequiredCategoryRule:
    message: str

    def check(self, item: TieredDomainTarget) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredDomainTargetCodeLengthRule:
    max_length: int

    def check(self, item: TieredDomainTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDomainTargetValidator:
    """Runs every rule of a tiered domain target."""

    rules: list[TieredDomainTargetRule]

    def validate(self, item: TieredDomainTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredDomainTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredDomainTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_domain_target_validator() -> TieredDomainTargetValidator:
    return TieredDomainTargetValidator(
        rules=[TieredDomainTargetAmountRangeRule(min=6.5, max=351.0), TieredDomainTargetRequiredCodeRule(message="tiered domain target needs an entry"), TieredDomainTargetCodePrefixRule(prefix="Q"), TieredDomainTargetLimitRangeRule(min=64, max=86400), TieredDomainTargetRequiredCategoryRule(message="tiered domain target needs this field"), TieredDomainTargetCodeLengthRule(max_length=120)],
    )


class TieredDomainTargetStore(Protocol):
    """Keeps tiered domain targets by code."""

    def find(self, code: str) -> TieredDomainTarget | None: ...

    def save(self, item: TieredDomainTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredDomainTarget]: ...


@dataclass
class MemoryTieredDomainTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredDomainTarget]
    order: list[str]

    def find(self, code: str) -> TieredDomainTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredDomainTarget) -> None:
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

    def list(self) -> list[TieredDomainTarget]:
        out: list[TieredDomainTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_domain_target_store() -> TieredDomainTargetStore:
    return MemoryTieredDomainTargetStore(items={}, order=[])


@dataclass
class CachedTieredDomainTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredDomainTargetStore
    entries: dict[str, TieredDomainTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredDomainTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredDomainTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredDomainTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredDomainTarget]:
        return self.inner.list()


def new_cached_tiered_domain_target_store(
    inner: MemoryTieredDomainTargetStore,
    ttl: int,
    clock: Clock,
) -> TieredDomainTargetStore:
    return CachedTieredDomainTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredDomainTargetQuery:
    """Selects tiered domain targets. Empty fields match all."""

    category: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredDomainTarget) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredDomainTarget]) -> list[TieredDomainTarget]:
        matched: list[TieredDomainTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_domain_targets(
    store: TieredDomainTargetStore,
    query: TieredDomainTargetQuery,
) -> list[TieredDomainTarget]:
    return query.apply(store.list())


@dataclass
class TieredDomainTargetView:
    """How screens and exports show a tiered domain target."""

    code: str
    label: str
    category: str
    amount: str
    drift_text: str
    limit_text: str
    budget: str
    watermark: str
    status_label: str


def to_tiered_domain_target_view(item: TieredDomainTarget) -> TieredDomainTargetView:
    return TieredDomainTargetView(
        code=truncate(item.code, 64),
        label=item.label,
        category=item.category,
        amount=format(item.amount, ".2f"),
        drift_text=format(item.drift, ".2f"),
        limit_text=str(item.limit),
        budget=format(item.budget, ".2f"),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_domain_target_views(items: list[TieredDomainTarget]) -> list[TieredDomainTargetView]:
    views: list[TieredDomainTargetView] = []
    for item in items:
        views.append(to_tiered_domain_target_view(item))
    return views


def sum_tiered_domain_target_view(view: TieredDomainTargetView) -> float:
    parsed_amount = float(view.amount)
    parsed_drift = float(view.drift_text)
    parsed_limit = int(view.limit_text)
    return parsed_amount + parsed_drift + float(parsed_limit)


@dataclass
class TieredDomainTargetReport:
    """Totals of tiered domain targets by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_tiered_domain_target_report(
    title: str,
    items: list[TieredDomainTarget],
    clock: Clock,
) -> TieredDomainTargetReport:
    groups: dict[str, list[TieredDomainTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredDomainTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return TieredDomainTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredDomainTargetCoordinator:
    """Moves tiered domain targets through their life cycle and keeps a journal of what it did."""

    store: TieredDomainTargetStore
    validator: TieredDomainTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered domain target {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredDomainTargetStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered domain target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredDomainTargetStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_tiered_domain_target_coordinator(
    store: TieredDomainTargetStore,
    clock: Clock,
) -> TieredDomainTargetCoordinator:
    return TieredDomainTargetCoordinator(
        store=store,
        validator=default_tiered_domain_target_validator(),
        clock=clock,
        journal=[],
    )


def merge_tiered_domain_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_domain_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def tiered_domain_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67622.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67622.0:
            break
        spent += amount
        accepted += 1
    return accepted
