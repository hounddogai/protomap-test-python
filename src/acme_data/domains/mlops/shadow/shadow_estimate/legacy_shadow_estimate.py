"""Legacy shadow estimates: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyShadowEstimateStatus(StrEnum):
    """Where a legacy shadow estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyShadowEstimate:
    """A legacy shadow estimate as the shadow team keeps it."""

    code: str
    name: str
    retries: int
    timezone: str
    amount: float
    status: LegacyShadowEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyShadowEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyShadowEstimateStatus) -> bool:
        match self.status:
            case LegacyShadowEstimateStatus.OPEN:
                match next_:
                    case LegacyShadowEstimateStatus.IN_REVIEW:
                        return True
                return False
            case LegacyShadowEstimateStatus.IN_REVIEW:
                return next_ == LegacyShadowEstimateStatus.RESOLVED
            case LegacyShadowEstimateStatus.RESOLVED:
                match next_:
                    case LegacyShadowEstimateStatus.REOPENED | LegacyShadowEstimateStatus.ARCHIVED:
                        return True
                return False
            case LegacyShadowEstimateStatus.REOPENED:
                match next_:
                    case LegacyShadowEstimateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyShadowEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy shadow estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy shadow estimate'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.retries) * self.amount, 2)

    def copy(self) -> LegacyShadowEstimate:
        return LegacyShadowEstimate(
            code=self.code,
            name=self.name,
            retries=self.retries,
            timezone=self.timezone,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_shadow_estimate(code: str, name: str) -> LegacyShadowEstimate:
    """Starts a legacy shadow estimate in status open."""
    return LegacyShadowEstimate(
        code=code,
        name=name,
        retries=0,
        timezone="",
        amount=0.0,
        status=LegacyShadowEstimateStatus.OPEN,
    )


class LegacyShadowEstimateRule(Protocol):
    """A rule a legacy shadow estimate must pass. Check returns its problems, or none."""

    def check(self, item: LegacyShadowEstimate) -> list[str]: ...


@dataclass
class LegacyShadowEstimateTimezoneLengthRule:
    max_length: int

    def check(self, item: LegacyShadowEstimate) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyShadowEstimateAmountRangeRule:
    min: float
    max: float

    def check(self, item: LegacyShadowEstimate) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class LegacyShadowEstimateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyShadowEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class LegacyShadowEstimateRequiredCodeRule:
    message: str

    def check(self, item: LegacyShadowEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyShadowEstimateValidator:
    """Runs every rule of a legacy shadow estimate."""

    rules: list[LegacyShadowEstimateRule]

    def validate(self, item: LegacyShadowEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyShadowEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyShadowEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_shadow_estimate_validator() -> LegacyShadowEstimateValidator:
    return LegacyShadowEstimateValidator(
        rules=[LegacyShadowEstimateTimezoneLengthRule(max_length=16), LegacyShadowEstimateAmountRangeRule(min=5.6, max=4323.4), LegacyShadowEstimateAllowedCodeRule(allowed=["weighted"]), LegacyShadowEstimateRequiredCodeRule(message="legacy shadow estimate needs a value")],
    )


class LegacyShadowEstimateStore(Protocol):
    """Keeps legacy shadow estimates by code."""

    def find(self, code: str) -> LegacyShadowEstimate | None: ...

    def save(self, item: LegacyShadowEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyShadowEstimate]: ...


@dataclass
class MemoryLegacyShadowEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyShadowEstimate]
    order: list[str]

    def find(self, code: str) -> LegacyShadowEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyShadowEstimate) -> None:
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

    def list(self) -> list[LegacyShadowEstimate]:
        out: list[LegacyShadowEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_shadow_estimate_store() -> LegacyShadowEstimateStore:
    return MemoryLegacyShadowEstimateStore(items={}, order=[])


@dataclass
class CachedLegacyShadowEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyShadowEstimateStore
    entries: dict[str, LegacyShadowEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyShadowEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyShadowEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyShadowEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyShadowEstimate]:
        return self.inner.list()


def new_cached_legacy_shadow_estimate_store(
    inner: MemoryLegacyShadowEstimateStore,
    ttl: int,
    clock: Clock,
) -> LegacyShadowEstimateStore:
    return CachedLegacyShadowEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyShadowEstimateQuery:
    """Selects legacy shadow estimates. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyShadowEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyShadowEstimate]) -> list[LegacyShadowEstimate]:
        matched: list[LegacyShadowEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_shadow_estimates(
    store: LegacyShadowEstimateStore,
    query: LegacyShadowEstimateQuery,
) -> list[LegacyShadowEstimate]:
    return query.apply(store.list())


@dataclass
class LegacyShadowEstimateView:
    """How screens and exports show a legacy shadow estimate."""

    code: str
    name: str
    retries: str
    timezone: str
    amount: str
    status_label: str


def to_legacy_shadow_estimate_view(item: LegacyShadowEstimate) -> LegacyShadowEstimateView:
    return LegacyShadowEstimateView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 80),
        retries=str(item.retries),
        timezone=item.timezone,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_shadow_estimate_views(items: list[LegacyShadowEstimate]) -> list[LegacyShadowEstimateView]:
    views: list[LegacyShadowEstimateView] = []
    for item in items:
        views.append(to_legacy_shadow_estimate_view(item))
    return views


def sum_legacy_shadow_estimate_view(view: LegacyShadowEstimateView) -> float:
    parsed_retries = int(view.retries)
    parsed_amount = float(view.amount)
    return float(parsed_retries) + parsed_amount


@dataclass
class LegacyShadowEstimateReport:
    """Totals of legacy shadow estimates by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_legacy_shadow_estimate_report(
    title: str,
    items: list[LegacyShadowEstimate],
    clock: Clock,
) -> LegacyShadowEstimateReport:
    groups: dict[str, list[LegacyShadowEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyShadowEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return LegacyShadowEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyShadowEstimateDesk:
    """Moves legacy shadow estimates through their life cycle and keeps a journal of what it did."""

    store: LegacyShadowEstimateStore
    validator: LegacyShadowEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy shadow estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyShadowEstimateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy shadow estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyShadowEstimateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_legacy_shadow_estimate_desk(store: LegacyShadowEstimateStore, clock: Clock) -> LegacyShadowEstimateDesk:
    return LegacyShadowEstimateDesk(
        store=store,
        validator=default_legacy_shadow_estimate_validator(),
        clock=clock,
        journal=[],
    )


def merge_legacy_shadow_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_shadow_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_shadow_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30100.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30100.0:
            break
        spent += amount
        accepted += 1
    return accepted
