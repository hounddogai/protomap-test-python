"""Manual query cost groups: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualQueryCostGroupStatus(StrEnum):
    """Where a manual query cost group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualQueryCostGroup:
    """One manual query cost group, with what the planners need to act on it."""

    code: str
    label: str
    country: str
    sequence: int
    margin: float
    status: ManualQueryCostGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualQueryCostGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualQueryCostGroupStatus) -> bool:
        match self.status:
            case ManualQueryCostGroupStatus.NEW:
                return next_ == ManualQueryCostGroupStatus.FAILED
            case ManualQueryCostGroupStatus.QUEUED:
                match next_:
                    case ManualQueryCostGroupStatus.RUNNING | ManualQueryCostGroupStatus.FAILED:
                        return True
                return False
            case ManualQueryCostGroupStatus.RUNNING:
                return next_ == ManualQueryCostGroupStatus.DONE or next_ == ManualQueryCostGroupStatus.FAILED
            case ManualQueryCostGroupStatus.DONE:
                match next_:
                    case ManualQueryCostGroupStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualQueryCostGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual query cost group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual query cost group'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.sequence) + self.margin, 2)

    def copy(self) -> ManualQueryCostGroup:
        return ManualQueryCostGroup(
            code=self.code,
            label=self.label,
            country=self.country,
            sequence=self.sequence,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_manual_query_cost_group(code: str, label: str) -> ManualQueryCostGroup:
    """Starts a manual query cost group in status new."""
    return ManualQueryCostGroup(
        code=code,
        label=label,
        country="",
        sequence=0,
        margin=0.0,
        status=ManualQueryCostGroupStatus.NEW,
    )


class ManualQueryCostGroupRule(Protocol):
    """A rule a manual query cost group must pass. Check returns its problems, or none."""

    def check(self, item: ManualQueryCostGroup) -> list[str]: ...


@dataclass
class ManualQueryCostGroupCodeLengthRule:
    max_length: int

    def check(self, item: ManualQueryCostGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQueryCostGroupRequiredCountryRule:
    message: str

    def check(self, item: ManualQueryCostGroup) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQueryCostGroupCountryLengthRule:
    max_length: int

    def check(self, item: ManualQueryCostGroup) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQueryCostGroupMarginRangeRule:
    min: float
    max: float

    def check(self, item: ManualQueryCostGroup) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class ManualQueryCostGroupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualQueryCostGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class ManualQueryCostGroupValidator:
    """Runs every rule of a manual query cost group."""

    rules: list[ManualQueryCostGroupRule]

    def validate(self, item: ManualQueryCostGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualQueryCostGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualQueryCostGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_query_cost_group_validator() -> ManualQueryCostGroupValidator:
    return ManualQueryCostGroupValidator(
        rules=[ManualQueryCostGroupCodeLengthRule(max_length=32), ManualQueryCostGroupRequiredCountryRule(message="manual query cost group needs this field"), ManualQueryCostGroupCountryLengthRule(max_length=120), ManualQueryCostGroupMarginRangeRule(min=9.2, max=4522.3), ManualQueryCostGroupAllowedCodeRule(allowed=["scheduled"])],
    )


class ManualQueryCostGroupStore(Protocol):
    """Keeps manual query cost groups by code."""

    def find(self, code: str) -> ManualQueryCostGroup | None: ...

    def save(self, item: ManualQueryCostGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualQueryCostGroup]: ...


@dataclass
class MemoryManualQueryCostGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualQueryCostGroup]
    order: list[str]

    def find(self, code: str) -> ManualQueryCostGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualQueryCostGroup) -> None:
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

    def list(self) -> list[ManualQueryCostGroup]:
        out: list[ManualQueryCostGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_query_cost_group_store() -> ManualQueryCostGroupStore:
    return MemoryManualQueryCostGroupStore(items={}, order=[])


@dataclass
class CachedManualQueryCostGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualQueryCostGroupStore
    entries: dict[str, ManualQueryCostGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualQueryCostGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualQueryCostGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualQueryCostGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualQueryCostGroup]:
        return self.inner.list()


def new_cached_manual_query_cost_group_store(
    inner: MemoryManualQueryCostGroupStore,
    ttl: int,
    clock: Clock,
) -> ManualQueryCostGroupStore:
    return CachedManualQueryCostGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualQueryCostGroupQuery:
    """Selects manual query cost groups. Empty fields match all."""

    country: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualQueryCostGroup) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualQueryCostGroup]) -> list[ManualQueryCostGroup]:
        matched: list[ManualQueryCostGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_query_cost_groups(
    store: ManualQueryCostGroupStore,
    query: ManualQueryCostGroupQuery,
) -> list[ManualQueryCostGroup]:
    return query.apply(store.list())


class ManualQueryCostGroupModifier(Protocol):
    """One step of the manual query cost group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualQueryCostGroup, value: float) -> float: ...


@dataclass
class MinimumManualQueryCostGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualQueryCostGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredManualQueryCostGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualQueryCostGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryManualQueryCostGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ManualQueryCostGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualQueryCostGroupEngine:
    """Runs the manual query cost group steps in order and keeps a trace of each."""

    steps: list[ManualQueryCostGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualQueryCostGroup) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[ManualQueryCostGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_query_cost_group_engine() -> ManualQueryCostGroupEngine:
    return ManualQueryCostGroupEngine(
        steps=[MinimumManualQueryCostGroupAdjuster(minimum=28.1), TieredManualQueryCostGroupAdjuster(bounds=[4817.0, 6596.0], rates=[1.01, 1.17]), CountryManualQueryCostGroupAdjuster(factors={"retail": 1.22, "north": 0.97, "south": 1.29})],
        trace=[],
        floor=3.6,
        ceiling=61230.7,
    )


@dataclass
class ManualQueryCostGroupView:
    """How screens and exports show a manual query cost group."""

    code_text: str
    label: str
    country: str
    sequence: str
    margin: str
    status_label: str


def to_manual_query_cost_group_view(item: ManualQueryCostGroup) -> ManualQueryCostGroupView:
    return ManualQueryCostGroupView(
        code_text=item.code,
        label=truncate(item.label, 64),
        country=truncate(item.country, 80),
        sequence=str(item.sequence),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_query_cost_group_views(items: list[ManualQueryCostGroup]) -> list[ManualQueryCostGroupView]:
    views: list[ManualQueryCostGroupView] = []
    for item in items:
        views.append(to_manual_query_cost_group_view(item))
    return views


def sum_manual_query_cost_group_view(view: ManualQueryCostGroupView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_margin = float(view.margin)
    return float(parsed_sequence) + parsed_margin


@dataclass
class ManualQueryCostGroupReport:
    """Totals of manual query cost groups by country."""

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


def build_manual_query_cost_group_report(
    title: str,
    items: list[ManualQueryCostGroup],
    clock: Clock,
) -> ManualQueryCostGroupReport:
    groups: dict[str, list[ManualQueryCostGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualQueryCostGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return ManualQueryCostGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_manual_query_cost_group(score: float) -> str:
    """Names the band a manual query cost group score falls in."""
    if score < 42.6:
        return "medium"
    if score < 84.5:
        return "low"
    return "elevated"


def manual_query_cost_group_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_manual_query_cost_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-query-cost-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_manual_query_cost_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
