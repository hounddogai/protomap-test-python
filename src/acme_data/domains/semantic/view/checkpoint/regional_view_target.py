"""Regional view targets: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalViewTargetStatus(StrEnum):
    """Where a regional view target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalViewTarget:
    """One regional view target, with what the planners need to act on it."""

    code: str
    name: str
    threshold: float
    row_count: int
    unit: str
    pinned: bool
    approved: bool
    limit: int
    sequence: int
    sample_rate: float
    feature_name: str
    status: RegionalViewTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalViewTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalViewTargetStatus) -> bool:
        match self.status:
            case RegionalViewTargetStatus.PROPOSED:
                match next_:
                    case RegionalViewTargetStatus.REJECTED | RegionalViewTargetStatus.WITHDRAWN:
                        return True
                return False
            case RegionalViewTargetStatus.APPROVED:
                match next_:
                    case RegionalViewTargetStatus.REJECTED:
                        return True
                return False
            case RegionalViewTargetStatus.REJECTED:
                match next_:
                    case RegionalViewTargetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalViewTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional view target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_value(self) -> float:
        return round(self.sample_rate + float(self.sequence), 2)

    def copy(self) -> RegionalViewTarget:
        return RegionalViewTarget(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            row_count=self.row_count,
            unit=self.unit,
            pinned=self.pinned,
            approved=self.approved,
            limit=self.limit,
            sequence=self.sequence,
            sample_rate=self.sample_rate,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_view_target(code: str, name: str) -> RegionalViewTarget:
    """Starts a regional view target in status proposed."""
    return RegionalViewTarget(
        code=code,
        name=name,
        threshold=0.0,
        row_count=0,
        unit="",
        pinned=False,
        approved=False,
        limit=0,
        sequence=0,
        sample_rate=0.0,
        feature_name="",
        status=RegionalViewTargetStatus.PROPOSED,
    )


class RegionalViewTargetRule(Protocol):
    """A rule a regional view target must pass. Check returns its problems, or none."""

    def check(self, item: RegionalViewTarget) -> list[str]: ...


@dataclass
class RegionalViewTargetNameLengthRule:
    max_length: int

    def check(self, item: RegionalViewTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalViewTargetSequenceRangeRule:
    min: int
    max: int

    def check(self, item: RegionalViewTarget) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class RegionalViewTargetUnitLengthRule:
    max_length: int

    def check(self, item: RegionalViewTarget) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalViewTargetRequiredNameRule:
    message: str

    def check(self, item: RegionalViewTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalViewTargetValidator:
    """Runs every rule of a regional view target."""

    rules: list[RegionalViewTargetRule]

    def validate(self, item: RegionalViewTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalViewTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalViewTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_view_target_validator() -> RegionalViewTargetValidator:
    return RegionalViewTargetValidator(
        rules=[RegionalViewTargetNameLengthRule(max_length=64), RegionalViewTargetSequenceRangeRule(min=80, max=255), RegionalViewTargetUnitLengthRule(max_length=255), RegionalViewTargetRequiredNameRule(message="regional view target needs a value")],
    )


class RegionalViewTargetStore(Protocol):
    """Keeps regional view targets by code."""

    def find(self, code: str) -> RegionalViewTarget | None: ...

    def save(self, item: RegionalViewTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalViewTarget]: ...


@dataclass
class MemoryRegionalViewTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalViewTarget]
    order: list[str]

    def find(self, code: str) -> RegionalViewTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalViewTarget) -> None:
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

    def list(self) -> list[RegionalViewTarget]:
        out: list[RegionalViewTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_view_target_store() -> RegionalViewTargetStore:
    return MemoryRegionalViewTargetStore(items={}, order=[])


@dataclass
class CachedRegionalViewTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalViewTargetStore
    entries: dict[str, RegionalViewTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalViewTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalViewTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalViewTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalViewTarget]:
        return self.inner.list()


def new_cached_regional_view_target_store(
    inner: MemoryRegionalViewTargetStore,
    ttl: int,
    clock: Clock,
) -> RegionalViewTargetStore:
    return CachedRegionalViewTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalViewTargetQuery:
    """Selects regional view targets. Empty fields match all."""

    unit: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalViewTarget) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalViewTarget]) -> list[RegionalViewTarget]:
        matched: list[RegionalViewTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_view_targets(
    store: RegionalViewTargetStore,
    query: RegionalViewTargetQuery,
) -> list[RegionalViewTarget]:
    return query.apply(store.list())


@dataclass
class RegionalViewTargetView:
    """How screens and exports show a regional view target."""

    code_text: str
    name: str
    threshold: str
    row_count_text: str
    unit: str
    pinned_text: str
    approved: str
    limit: str
    sequence: str
    sample_rate: str
    feature_name: str
    status_label: str


def to_regional_view_target_view(item: RegionalViewTarget) -> RegionalViewTargetView:
    return RegionalViewTargetView(
        code_text=truncate(item.code, 64),
        name=item.name,
        threshold=format(item.threshold, ".2f"),
        row_count_text=str(item.row_count),
        unit=truncate(item.unit, 64),
        pinned_text=f"{item.pinned}",
        approved=f"{item.approved}",
        limit=str(item.limit),
        sequence=str(item.sequence),
        sample_rate=format(item.sample_rate, ".2f"),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_regional_view_target_views(items: list[RegionalViewTarget]) -> list[RegionalViewTargetView]:
    views: list[RegionalViewTargetView] = []
    for item in items:
        views.append(to_regional_view_target_view(item))
    return views


def sum_regional_view_target_view(view: RegionalViewTargetView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_row_count = int(view.row_count_text)
    parsed_limit = int(view.limit)
    return parsed_threshold + float(parsed_row_count) + float(parsed_limit)


@dataclass
class RegionalViewTargetReport:
    """Totals of regional view targets by unit."""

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


def build_regional_view_target_report(
    title: str,
    items: list[RegionalViewTarget],
    clock: Clock,
) -> RegionalViewTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalViewTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalViewTargetDesk:
    """Moves regional view targets through their life cycle and keeps a journal of what it did."""

    store: RegionalViewTargetStore
    validator: RegionalViewTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional view target {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalViewTargetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional view target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalViewTargetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_regional_view_target_desk(store: RegionalViewTargetStore, clock: Clock) -> RegionalViewTargetDesk:
    return RegionalViewTargetDesk(
        store=store,
        validator=default_regional_view_target_validator(),
        clock=clock,
        journal=[],
    )


def probe_regional_view_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-view-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_view_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_regional_view_target(score: float) -> str:
    """Names the band a regional view target score falls in."""
    if score < 63.9:
        return "low"
    if score < 81.5:
        return "ok"
    return "critical"
