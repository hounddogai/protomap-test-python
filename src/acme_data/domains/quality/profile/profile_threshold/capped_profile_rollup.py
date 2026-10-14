"""Capped profile rollups: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedProfileRollupStatus(StrEnum):
    """Where a capped profile rollup is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedProfileRollup:
    """One capped profile rollup, with what the planners need to act on it."""

    code: str
    title: str
    sequence: int
    active: bool
    budget: float
    unit: str
    status: CappedProfileRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedProfileRollupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedProfileRollupStatus) -> bool:
        match self.status:
            case CappedProfileRollupStatus.NEW:
                match next_:
                    case CappedProfileRollupStatus.RUNNING | CappedProfileRollupStatus.FAILED:
                        return True
                return False
            case CappedProfileRollupStatus.QUEUED:
                return next_ == CappedProfileRollupStatus.RUNNING or next_ == CappedProfileRollupStatus.DONE
            case CappedProfileRollupStatus.RUNNING:
                return next_ == CappedProfileRollupStatus.DONE or next_ == CappedProfileRollupStatus.FAILED
            case CappedProfileRollupStatus.DONE:
                return next_ == CappedProfileRollupStatus.FAILED
        return False

    def move_to(self, next_: CappedProfileRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped profile rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped profile rollup'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.budget + float(self.sequence), 2)

    def copy(self) -> CappedProfileRollup:
        return CappedProfileRollup(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            active=self.active,
            budget=self.budget,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_profile_rollup(code: str, title: str) -> CappedProfileRollup:
    """Starts a capped profile rollup in status new."""
    return CappedProfileRollup(
        code=code,
        title=title,
        sequence=0,
        active=False,
        budget=0.0,
        unit="",
        status=CappedProfileRollupStatus.NEW,
    )


class CappedProfileRollupRule(Protocol):
    """A rule a capped profile rollup must pass. Check returns its problems, or none."""

    def check(self, item: CappedProfileRollup) -> list[str]: ...


@dataclass
class CappedProfileRollupCodePrefixRule:
    prefix: str

    def check(self, item: CappedProfileRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedProfileRollupRequiredCodeRule:
    message: str

    def check(self, item: CappedProfileRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedProfileRollupBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CappedProfileRollup) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedProfileRollupCodeLengthRule:
    max_length: int

    def check(self, item: CappedProfileRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedProfileRollupAllowedTitleRule:
    allowed: list[str]

    def check(self, item: CappedProfileRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class CappedProfileRollupRequiredUnitRule:
    message: str

    def check(self, item: CappedProfileRollup) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedProfileRollupValidator:
    """Runs every rule of a capped profile rollup."""

    rules: list[CappedProfileRollupRule]

    def validate(self, item: CappedProfileRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedProfileRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedProfileRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_profile_rollup_validator() -> CappedProfileRollupValidator:
    return CappedProfileRollupValidator(
        rules=[CappedProfileRollupCodePrefixRule(prefix="OPS"), CappedProfileRollupRequiredCodeRule(message="capped profile rollup needs this field"), CappedProfileRollupBudgetRangeRule(min=3.0, max=3980.9), CappedProfileRollupCodeLengthRule(max_length=3600), CappedProfileRollupAllowedTitleRule(allowed=["weighted"]), CappedProfileRollupRequiredUnitRule(message="capped profile rollup needs this field")],
    )


class CappedProfileRollupStore(Protocol):
    """Keeps capped profile rollups by code."""

    def find(self, code: str) -> CappedProfileRollup | None: ...

    def save(self, item: CappedProfileRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedProfileRollup]: ...


@dataclass
class MemoryCappedProfileRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedProfileRollup]
    order: list[str]

    def find(self, code: str) -> CappedProfileRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedProfileRollup) -> None:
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

    def list(self) -> list[CappedProfileRollup]:
        out: list[CappedProfileRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_profile_rollup_store() -> CappedProfileRollupStore:
    return MemoryCappedProfileRollupStore(items={}, order=[])


@dataclass
class CachedCappedProfileRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedProfileRollupStore
    entries: dict[str, CappedProfileRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedProfileRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedProfileRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedProfileRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedProfileRollup]:
        return self.inner.list()


def new_cached_capped_profile_rollup_store(
    inner: MemoryCappedProfileRollupStore,
    ttl: int,
    clock: Clock,
) -> CappedProfileRollupStore:
    return CachedCappedProfileRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedProfileRollupQuery:
    """Selects capped profile rollups. Empty fields match all."""

    unit: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedProfileRollup) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedProfileRollup]) -> list[CappedProfileRollup]:
        matched: list[CappedProfileRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_profile_rollups(
    store: CappedProfileRollupStore,
    query: CappedProfileRollupQuery,
) -> list[CappedProfileRollup]:
    return query.apply(store.list())


@dataclass
class CappedProfileRollupView:
    """How screens and exports show a capped profile rollup."""

    code_text: str
    title: str
    sequence_text: str
    active_text: str
    budget_text: str
    unit: str
    status_label: str


def to_capped_profile_rollup_view(item: CappedProfileRollup) -> CappedProfileRollupView:
    return CappedProfileRollupView(
        code_text=item.code,
        title=item.title,
        sequence_text=str(item.sequence),
        active_text=f"{item.active}",
        budget_text=format(item.budget, ".2f"),
        unit=truncate(item.unit, 120),
        status_label=f"{item.status}".upper(),
    )


def to_capped_profile_rollup_views(items: list[CappedProfileRollup]) -> list[CappedProfileRollupView]:
    views: list[CappedProfileRollupView] = []
    for item in items:
        views.append(to_capped_profile_rollup_view(item))
    return views


def sum_capped_profile_rollup_view(view: CappedProfileRollupView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_budget = float(view.budget_text)
    return float(parsed_sequence) + parsed_budget


@dataclass
class CappedProfileRollupReport:
    """Totals of capped profile rollups by unit."""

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


def build_capped_profile_rollup_report(
    title: str,
    items: list[CappedProfileRollup],
    clock: Clock,
) -> CappedProfileRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return CappedProfileRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_capped_profile_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_profile_rollup_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
