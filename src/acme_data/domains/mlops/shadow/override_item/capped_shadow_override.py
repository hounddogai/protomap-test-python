"""Capped shadow overrides: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedShadowOverrideStatus(StrEnum):
    """Where a capped shadow override is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedShadowOverride:
    """A capped shadow override. Its code is unique within a tenant."""

    code: str
    name: str
    ends_at: int
    revision: int
    column: str
    status: CappedShadowOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedShadowOverrideStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedShadowOverrideStatus) -> bool:
        match self.status:
            case CappedShadowOverrideStatus.CREATED:
                return next_ == CappedShadowOverrideStatus.PUBLISHED or next_ == CappedShadowOverrideStatus.RETIRED
            case CappedShadowOverrideStatus.VALIDATED:
                match next_:
                    case CappedShadowOverrideStatus.RETIRED:
                        return True
                return False
            case CappedShadowOverrideStatus.PUBLISHED:
                return next_ == CappedShadowOverrideStatus.RETIRED
        return False

    def move_to(self, next_: CappedShadowOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped shadow override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(float(self.revision) * float(self.ends_at), 2)

    def copy(self) -> CappedShadowOverride:
        return CappedShadowOverride(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            revision=self.revision,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_shadow_override(code: str, name: str) -> CappedShadowOverride:
    """Starts a capped shadow override in status created."""
    return CappedShadowOverride(
        code=code,
        name=name,
        ends_at=0,
        revision=0,
        column="",
        status=CappedShadowOverrideStatus.CREATED,
    )


class CappedShadowOverrideRule(Protocol):
    """A rule a capped shadow override must pass. Check returns its problems, or none."""

    def check(self, item: CappedShadowOverride) -> list[str]: ...


@dataclass
class CappedShadowOverrideRequiredNameRule:
    message: str

    def check(self, item: CappedShadowOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedShadowOverrideRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CappedShadowOverride) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedShadowOverrideColumnLengthRule:
    max_length: int

    def check(self, item: CappedShadowOverride) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedShadowOverrideAllowedColumnRule:
    allowed: list[str]

    def check(self, item: CappedShadowOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is below minimum"]
        return []


@dataclass
class CappedShadowOverrideRequiredCodeRule:
    message: str

    def check(self, item: CappedShadowOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedShadowOverrideCodeLengthRule:
    max_length: int

    def check(self, item: CappedShadowOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedShadowOverrideValidator:
    """Runs every rule of a capped shadow override."""

    rules: list[CappedShadowOverrideRule]

    def validate(self, item: CappedShadowOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedShadowOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedShadowOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_shadow_override_validator() -> CappedShadowOverrideValidator:
    return CappedShadowOverrideValidator(
        rules=[CappedShadowOverrideRequiredNameRule(message="capped shadow override needs a value"), CappedShadowOverrideRevisionRangeRule(min=32, max=86400), CappedShadowOverrideColumnLengthRule(max_length=255), CappedShadowOverrideAllowedColumnRule(allowed=["rolling", "strict", "global"]), CappedShadowOverrideRequiredCodeRule(message="capped shadow override needs this field"), CappedShadowOverrideCodeLengthRule(max_length=80)],
    )


class CappedShadowOverrideStore(Protocol):
    """Keeps capped shadow overrides by code."""

    def find(self, code: str) -> CappedShadowOverride | None: ...

    def save(self, item: CappedShadowOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedShadowOverride]: ...


@dataclass
class MemoryCappedShadowOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedShadowOverride]
    order: list[str]

    def find(self, code: str) -> CappedShadowOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedShadowOverride) -> None:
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

    def list(self) -> list[CappedShadowOverride]:
        out: list[CappedShadowOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_shadow_override_store() -> CappedShadowOverrideStore:
    return MemoryCappedShadowOverrideStore(items={}, order=[])


@dataclass
class CachedCappedShadowOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedShadowOverrideStore
    entries: dict[str, CappedShadowOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedShadowOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedShadowOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedShadowOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedShadowOverride]:
        return self.inner.list()


def new_cached_capped_shadow_override_store(
    inner: MemoryCappedShadowOverrideStore,
    ttl: int,
    clock: Clock,
) -> CappedShadowOverrideStore:
    return CachedCappedShadowOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedShadowOverrideQuery:
    """Selects capped shadow overrides. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedShadowOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedShadowOverride]) -> list[CappedShadowOverride]:
        matched: list[CappedShadowOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_shadow_overrides(
    store: CappedShadowOverrideStore,
    query: CappedShadowOverrideQuery,
) -> list[CappedShadowOverride]:
    return query.apply(store.list())


class CappedShadowOverrideFactor(Protocol):
    """One step of the capped shadow override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedShadowOverride, value: float) -> float: ...


@dataclass
class TieredCappedShadowOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedShadowOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedShadowOverrideEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: CappedShadowOverride, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class PercentCappedShadowOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedShadowOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCappedShadowOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedShadowOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameCappedShadowOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedShadowOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCappedShadowOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedShadowOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedShadowOverrideEngine:
    """Runs the capped shadow override steps in order and keeps a trace of each."""

    steps: list[CappedShadowOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedShadowOverride) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[CappedShadowOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_shadow_override_engine(flags: Registry) -> CappedShadowOverrideEngine:
    return CappedShadowOverrideEngine(
        steps=[TieredCappedShadowOverrideAdjuster(bounds=[4543.0, 6290.0, 6707.0], rates=[1.19, 1.15, 1.19]), CappedShadowOverrideEndsAtOffsetAdjuster(weight=0.74), PercentCappedShadowOverrideAdjuster(percent=1.8), FlaggedCappedShadowOverrideAdjuster(flags=flags, flag="capped-shadow-override-fallback", percent=-3.9), NameCappedShadowOverrideAdjuster(factors={"west": 1.28, "south": 1.35, "online": 1.37}), MinimumCappedShadowOverrideAdjuster(minimum=26.1)],
        trace=[],
        floor=3.3,
        ceiling=93028.0,
    )


@dataclass
class CappedShadowOverrideView:
    """How screens and exports show a capped shadow override."""

    code: str
    name: str
    ends_at: str
    revision: str
    column_text: str
    status_label: str


def to_capped_shadow_override_view(item: CappedShadowOverride) -> CappedShadowOverrideView:
    return CappedShadowOverrideView(
        code=item.code,
        name=item.name,
        ends_at=str(item.ends_at),
        revision=str(item.revision),
        column_text=truncate(item.column, 120),
        status_label=f"{item.status}".upper(),
    )


def to_capped_shadow_override_views(items: list[CappedShadowOverride]) -> list[CappedShadowOverrideView]:
    views: list[CappedShadowOverrideView] = []
    for item in items:
        views.append(to_capped_shadow_override_view(item))
    return views


def sum_capped_shadow_override_view(view: CappedShadowOverrideView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_revision = int(view.revision)
    return float(parsed_ends_at) + float(parsed_revision)


@dataclass
class CappedShadowOverrideReport:
    """Totals of capped shadow overrides by name."""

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


def build_capped_shadow_override_report(
    title: str,
    items: list[CappedShadowOverride],
    clock: Clock,
) -> CappedShadowOverrideReport:
    groups: dict[str, list[CappedShadowOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedShadowOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return CappedShadowOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedShadowOverrideDesk:
    """Moves capped shadow overrides through their life cycle and keeps a journal of what it did."""

    store: CappedShadowOverrideStore
    validator: CappedShadowOverrideValidator
    clock: Clock
    journal: list[str]
    engine: CappedShadowOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped shadow override {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedShadowOverrideStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped shadow override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedShadowOverrideStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped shadow override {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_shadow_override_desk(
    store: CappedShadowOverrideStore,
    clock: Clock,
    flags: Registry,
) -> CappedShadowOverrideDesk:
    return CappedShadowOverrideDesk(
        store=store,
        validator=default_capped_shadow_override_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_shadow_override_engine(flags),
    )


def merge_capped_shadow_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_shadow_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def capped_shadow_override_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def capped_shadow_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43139.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43139.0:
            break
        spent += amount
        accepted += 1
    return accepted
