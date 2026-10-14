"""Fallback domain groups: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackDomainGroupStatus(StrEnum):
    """Where a fallback domain group is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackDomainGroup:
    """The record of a fallback domain group and its current status."""

    code: str
    title: str
    budget: float
    feature_name: str
    weight: float
    bytes_scanned: int
    description: str
    grace_days: int
    column: str
    status: FallbackDomainGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDomainGroupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackDomainGroupStatus) -> bool:
        match self.status:
            case FallbackDomainGroupStatus.CREATED:
                match next_:
                    case FallbackDomainGroupStatus.RETIRED:
                        return True
                return False
            case FallbackDomainGroupStatus.VALIDATED:
                match next_:
                    case FallbackDomainGroupStatus.PUBLISHED | FallbackDomainGroupStatus.RETIRED:
                        return True
                return False
            case FallbackDomainGroupStatus.PUBLISHED:
                match next_:
                    case FallbackDomainGroupStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackDomainGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback domain group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_exposure(self) -> float:
        return round(float(self.bytes_scanned) * self.budget, 2)

    def copy(self) -> FallbackDomainGroup:
        return FallbackDomainGroup(
            code=self.code,
            title=self.title,
            budget=self.budget,
            feature_name=self.feature_name,
            weight=self.weight,
            bytes_scanned=self.bytes_scanned,
            description=self.description,
            grace_days=self.grace_days,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_domain_group(code: str, title: str) -> FallbackDomainGroup:
    """Starts a fallback domain group in status created."""
    return FallbackDomainGroup(
        code=code,
        title=title,
        budget=0.0,
        feature_name="",
        weight=0.0,
        bytes_scanned=0,
        description="",
        grace_days=0,
        column="",
        status=FallbackDomainGroupStatus.CREATED,
    )


class FallbackDomainGroupRule(Protocol):
    """A rule a fallback domain group must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDomainGroup) -> list[str]: ...


@dataclass
class FallbackDomainGroupCodePrefixRule:
    prefix: str

    def check(self, item: FallbackDomainGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackDomainGroupRequiredCodeRule:
    message: str

    def check(self, item: FallbackDomainGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDomainGroupDescriptionLengthRule:
    max_length: int

    def check(self, item: FallbackDomainGroup) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDomainGroupCodeLengthRule:
    max_length: int

    def check(self, item: FallbackDomainGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDomainGroupBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: FallbackDomainGroup) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class FallbackDomainGroupValidator:
    """Runs every rule of a fallback domain group."""

    rules: list[FallbackDomainGroupRule]

    def validate(self, item: FallbackDomainGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackDomainGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDomainGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_domain_group_validator() -> FallbackDomainGroupValidator:
    return FallbackDomainGroupValidator(
        rules=[FallbackDomainGroupCodePrefixRule(prefix="REF"), FallbackDomainGroupRequiredCodeRule(message="fallback domain group needs this field"), FallbackDomainGroupDescriptionLengthRule(max_length=1000), FallbackDomainGroupCodeLengthRule(max_length=32), FallbackDomainGroupBytesScannedRangeRule(min=120, max=255)],
    )


class FallbackDomainGroupStore(Protocol):
    """Keeps fallback domain groups by code."""

    def find(self, code: str) -> FallbackDomainGroup | None: ...

    def save(self, item: FallbackDomainGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackDomainGroup]: ...


@dataclass
class MemoryFallbackDomainGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackDomainGroup]
    order: list[str]

    def find(self, code: str) -> FallbackDomainGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackDomainGroup) -> None:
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

    def list(self) -> list[FallbackDomainGroup]:
        out: list[FallbackDomainGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_domain_group_store() -> FallbackDomainGroupStore:
    return MemoryFallbackDomainGroupStore(items={}, order=[])


@dataclass
class CachedFallbackDomainGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackDomainGroupStore
    entries: dict[str, FallbackDomainGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackDomainGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackDomainGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackDomainGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackDomainGroup]:
        return self.inner.list()


def new_cached_fallback_domain_group_store(
    inner: MemoryFallbackDomainGroupStore,
    ttl: int,
    clock: Clock,
) -> FallbackDomainGroupStore:
    return CachedFallbackDomainGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackDomainGroupQuery:
    """Selects fallback domain groups. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackDomainGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackDomainGroup]) -> list[FallbackDomainGroup]:
        matched: list[FallbackDomainGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_domain_groups(
    store: FallbackDomainGroupStore,
    query: FallbackDomainGroupQuery,
) -> list[FallbackDomainGroup]:
    return query.apply(store.list())


class FallbackDomainGroupModifier(Protocol):
    """One step of the fallback domain group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackDomainGroup, value: float) -> float: ...


@dataclass
class PercentFallbackDomainGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackDomainGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackDomainGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackDomainGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleFallbackDomainGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackDomainGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedFallbackDomainGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackDomainGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackDomainGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackDomainGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackDomainGroupEngine:
    """Runs the fallback domain group steps in order and keeps a trace of each."""

    steps: list[FallbackDomainGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackDomainGroup) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackDomainGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_domain_group_engine(flags: Registry) -> FallbackDomainGroupEngine:
    return FallbackDomainGroupEngine(
        steps=[PercentFallbackDomainGroupAdjuster(percent=1.1), MinimumFallbackDomainGroupAdjuster(minimum=6.2), TitleFallbackDomainGroupAdjuster(factors={"online": 1.06}), FlaggedFallbackDomainGroupAdjuster(flags=flags, flag="fallback-domain-group-regional", percent=-5.1), CapFallbackDomainGroupAdjuster(cap=25494.0)],
        trace=[],
        floor=1.7,
        ceiling=22433.4,
    )


@dataclass
class FallbackDomainGroupView:
    """How screens and exports show a fallback domain group."""

    code_text: str
    title: str
    budget: str
    feature_name: str
    weight: str
    bytes_scanned_text: str
    description: str
    grace_days: str
    column_text: str
    status_label: str


def to_fallback_domain_group_view(item: FallbackDomainGroup) -> FallbackDomainGroupView:
    return FallbackDomainGroupView(
        code_text=item.code,
        title=item.title,
        budget=format(item.budget, ".2f"),
        feature_name=item.feature_name,
        weight=format(item.weight, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        description=truncate(item.description, 80),
        grace_days=str(item.grace_days),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_domain_group_views(items: list[FallbackDomainGroup]) -> list[FallbackDomainGroupView]:
    views: list[FallbackDomainGroupView] = []
    for item in items:
        views.append(to_fallback_domain_group_view(item))
    return views


def sum_fallback_domain_group_view(view: FallbackDomainGroupView) -> float:
    parsed_budget = float(view.budget)
    parsed_weight = float(view.weight)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_budget + parsed_weight + float(parsed_bytes_scanned)


@dataclass
class FallbackDomainGroupReport:
    """Totals of fallback domain groups by title."""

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


def build_fallback_domain_group_report(
    title: str,
    items: list[FallbackDomainGroup],
    clock: Clock,
) -> FallbackDomainGroupReport:
    groups: dict[str, list[FallbackDomainGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackDomainGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return FallbackDomainGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_domain_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_fallback_domain_group_code(code: str) -> str:
    """Puts a fallback domain group code in its canonical FDG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FDG-"):
        return clean
    return f"FDG-{clean.replace(' ', '-')}"


def probe_fallback_domain_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-domain-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
