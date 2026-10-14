"""Default shadow adjustments: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultShadowAdjustmentStatus(StrEnum):
    """Where a default shadow adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultShadowAdjustment:
    """The record of a default shadow adjustment and its current status."""

    code: str
    name: str
    dataset_id: str
    cost: float
    threshold: float
    status: DefaultShadowAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultShadowAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultShadowAdjustmentStatus) -> bool:
        match self.status:
            case DefaultShadowAdjustmentStatus.REQUESTED:
                match next_:
                    case DefaultShadowAdjustmentStatus.REVOKED:
                        return True
                return False
            case DefaultShadowAdjustmentStatus.GRANTED:
                return next_ == DefaultShadowAdjustmentStatus.REVOKED or next_ == DefaultShadowAdjustmentStatus.EXPIRED
            case DefaultShadowAdjustmentStatus.REVOKED:
                match next_:
                    case DefaultShadowAdjustmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultShadowAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default shadow adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(self.cost * self.threshold, 2)

    def copy(self) -> DefaultShadowAdjustment:
        return DefaultShadowAdjustment(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            cost=self.cost,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_shadow_adjustment(code: str, name: str) -> DefaultShadowAdjustment:
    """Starts a default shadow adjustment in status requested."""
    return DefaultShadowAdjustment(
        code=code,
        name=name,
        dataset_id="",
        cost=0.0,
        threshold=0.0,
        status=DefaultShadowAdjustmentStatus.REQUESTED,
    )


class DefaultShadowAdjustmentRule(Protocol):
    """A rule a default shadow adjustment must pass. Check returns its problems, or none."""

    def check(self, item: DefaultShadowAdjustment) -> list[str]: ...


@dataclass
class DefaultShadowAdjustmentDatasetIdLengthRule:
    max_length: int

    def check(self, item: DefaultShadowAdjustment) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultShadowAdjustmentCostRangeRule:
    min: float
    max: float

    def check(self, item: DefaultShadowAdjustment) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultShadowAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: DefaultShadowAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultShadowAdjustmentValidator:
    """Runs every rule of a default shadow adjustment."""

    rules: list[DefaultShadowAdjustmentRule]

    def validate(self, item: DefaultShadowAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultShadowAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultShadowAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_shadow_adjustment_validator() -> DefaultShadowAdjustmentValidator:
    return DefaultShadowAdjustmentValidator(
        rules=[DefaultShadowAdjustmentDatasetIdLengthRule(max_length=255), DefaultShadowAdjustmentCostRangeRule(min=0.7, max=3468.0), DefaultShadowAdjustmentCodeLengthRule(max_length=1000)],
    )


class DefaultShadowAdjustmentStore(Protocol):
    """Keeps default shadow adjustments by code."""

    def find(self, code: str) -> DefaultShadowAdjustment | None: ...

    def save(self, item: DefaultShadowAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultShadowAdjustment]: ...


@dataclass
class MemoryDefaultShadowAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultShadowAdjustment]
    order: list[str]

    def find(self, code: str) -> DefaultShadowAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultShadowAdjustment) -> None:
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

    def list(self) -> list[DefaultShadowAdjustment]:
        out: list[DefaultShadowAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_shadow_adjustment_store() -> DefaultShadowAdjustmentStore:
    return MemoryDefaultShadowAdjustmentStore(items={}, order=[])


@dataclass
class CachedDefaultShadowAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultShadowAdjustmentStore
    entries: dict[str, DefaultShadowAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultShadowAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultShadowAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultShadowAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultShadowAdjustment]:
        return self.inner.list()


def new_cached_default_shadow_adjustment_store(
    inner: MemoryDefaultShadowAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> DefaultShadowAdjustmentStore:
    return CachedDefaultShadowAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultShadowAdjustmentQuery:
    """Selects default shadow adjustments. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultShadowAdjustment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultShadowAdjustment]) -> list[DefaultShadowAdjustment]:
        matched: list[DefaultShadowAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_shadow_adjustments(
    store: DefaultShadowAdjustmentStore,
    query: DefaultShadowAdjustmentQuery,
) -> list[DefaultShadowAdjustment]:
    return query.apply(store.list())


@dataclass
class DefaultShadowAdjustmentView:
    """How screens and exports show a default shadow adjustment."""

    code: str
    name_text: str
    dataset_id: str
    cost: str
    threshold: str
    status_label: str


def to_default_shadow_adjustment_view(item: DefaultShadowAdjustment) -> DefaultShadowAdjustmentView:
    return DefaultShadowAdjustmentView(
        code=truncate(item.code, 40),
        name_text=item.name,
        dataset_id=item.dataset_id,
        cost=format(item.cost, ".2f"),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_shadow_adjustment_views(items: list[DefaultShadowAdjustment]) -> list[DefaultShadowAdjustmentView]:
    views: list[DefaultShadowAdjustmentView] = []
    for item in items:
        views.append(to_default_shadow_adjustment_view(item))
    return views


def sum_default_shadow_adjustment_view(view: DefaultShadowAdjustmentView) -> float:
    parsed_cost = float(view.cost)
    parsed_threshold = float(view.threshold)
    return parsed_cost + parsed_threshold


@dataclass
class DefaultShadowAdjustmentReport:
    """Totals of default shadow adjustments by name."""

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


def build_default_shadow_adjustment_report(
    title: str,
    items: list[DefaultShadowAdjustment],
    clock: Clock,
) -> DefaultShadowAdjustmentReport:
    groups: dict[str, list[DefaultShadowAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultShadowAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return DefaultShadowAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_shadow_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_default_shadow_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-shadow-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def default_shadow_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
