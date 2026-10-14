"""Lenient dead letter overrides: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientDeadLetterOverrideStatus(StrEnum):
    """Where a lenient dead letter override is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientDeadLetterOverride:
    """A lenient dead letter override. Its code is unique within a tenant."""

    code: str
    name: str
    unit: str
    region: str
    window_days: int
    attempts: int
    discount: float
    approved: bool
    label: str
    status: LenientDeadLetterOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDeadLetterOverrideStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientDeadLetterOverrideStatus) -> bool:
        match self.status:
            case LenientDeadLetterOverrideStatus.IDLE:
                match next_:
                    case LenientDeadLetterOverrideStatus.WARMING | LenientDeadLetterOverrideStatus.READY:
                        return True
                return False
            case LenientDeadLetterOverrideStatus.WARMING:
                return next_ == LenientDeadLetterOverrideStatus.DRAINING
            case LenientDeadLetterOverrideStatus.READY:
                match next_:
                    case LenientDeadLetterOverrideStatus.DRAINING:
                        return True
                return False
            case LenientDeadLetterOverrideStatus.DRAINING:
                match next_:
                    case LenientDeadLetterOverrideStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientDeadLetterOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient dead letter override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.discount * float(self.window_days), 2)

    def copy(self) -> LenientDeadLetterOverride:
        return LenientDeadLetterOverride(
            code=self.code,
            name=self.name,
            unit=self.unit,
            region=self.region,
            window_days=self.window_days,
            attempts=self.attempts,
            discount=self.discount,
            approved=self.approved,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_lenient_dead_letter_override(code: str, name: str) -> LenientDeadLetterOverride:
    """Starts a lenient dead letter override in status idle."""
    return LenientDeadLetterOverride(
        code=code,
        name=name,
        unit="",
        region="",
        window_days=0,
        attempts=0,
        discount=0.0,
        approved=False,
        label="",
        status=LenientDeadLetterOverrideStatus.IDLE,
    )


class LenientDeadLetterOverrideRule(Protocol):
    """A rule a lenient dead letter override must pass. Check returns its problems, or none."""

    def check(self, item: LenientDeadLetterOverride) -> list[str]: ...


@dataclass
class LenientDeadLetterOverrideAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LenientDeadLetterOverride) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientDeadLetterOverrideDiscountRangeRule:
    min: float
    max: float

    def check(self, item: LenientDeadLetterOverride) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientDeadLetterOverrideRequiredRegionRule:
    message: str

    def check(self, item: LenientDeadLetterOverride) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeadLetterOverrideRequiredNameRule:
    message: str

    def check(self, item: LenientDeadLetterOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeadLetterOverrideRequiredUnitRule:
    message: str

    def check(self, item: LenientDeadLetterOverride) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeadLetterOverrideCodePrefixRule:
    prefix: str

    def check(self, item: LenientDeadLetterOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientDeadLetterOverrideValidator:
    """Runs every rule of a lenient dead letter override."""

    rules: list[LenientDeadLetterOverrideRule]

    def validate(self, item: LenientDeadLetterOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientDeadLetterOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDeadLetterOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_dead_letter_override_validator() -> LenientDeadLetterOverrideValidator:
    return LenientDeadLetterOverrideValidator(
        rules=[LenientDeadLetterOverrideAttemptsRangeRule(min=120, max=255), LenientDeadLetterOverrideDiscountRangeRule(min=5.7, max=1497.8), LenientDeadLetterOverrideRequiredRegionRule(message="lenient dead letter override needs an entry"), LenientDeadLetterOverrideRequiredNameRule(message="lenient dead letter override needs a value"), LenientDeadLetterOverrideRequiredUnitRule(message="lenient dead letter override needs a value"), LenientDeadLetterOverrideCodePrefixRule(prefix="REF")],
    )


class LenientDeadLetterOverrideStore(Protocol):
    """Keeps lenient dead letter overrides by code."""

    def find(self, code: str) -> LenientDeadLetterOverride | None: ...

    def save(self, item: LenientDeadLetterOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientDeadLetterOverride]: ...


@dataclass
class MemoryLenientDeadLetterOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientDeadLetterOverride]
    order: list[str]

    def find(self, code: str) -> LenientDeadLetterOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientDeadLetterOverride) -> None:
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

    def list(self) -> list[LenientDeadLetterOverride]:
        out: list[LenientDeadLetterOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_dead_letter_override_store() -> LenientDeadLetterOverrideStore:
    return MemoryLenientDeadLetterOverrideStore(items={}, order=[])


@dataclass
class CachedLenientDeadLetterOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientDeadLetterOverrideStore
    entries: dict[str, LenientDeadLetterOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientDeadLetterOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientDeadLetterOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientDeadLetterOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientDeadLetterOverride]:
        return self.inner.list()


def new_cached_lenient_dead_letter_override_store(
    inner: MemoryLenientDeadLetterOverrideStore,
    ttl: int,
    clock: Clock,
) -> LenientDeadLetterOverrideStore:
    return CachedLenientDeadLetterOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientDeadLetterOverrideQuery:
    """Selects lenient dead letter overrides. Empty fields match all."""

    unit: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientDeadLetterOverride) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientDeadLetterOverride]) -> list[LenientDeadLetterOverride]:
        matched: list[LenientDeadLetterOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_dead_letter_overrides(
    store: LenientDeadLetterOverrideStore,
    query: LenientDeadLetterOverrideQuery,
) -> list[LenientDeadLetterOverride]:
    return query.apply(store.list())


class LenientDeadLetterOverrideStep(Protocol):
    """One step of the lenient dead letter override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientDeadLetterOverride, value: float) -> float: ...


@dataclass
class TieredLenientDeadLetterOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientDeadLetterOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLenientDeadLetterOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientDeadLetterOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientDeadLetterOverrideDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: LenientDeadLetterOverride, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class RoundingLenientDeadLetterOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientDeadLetterOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientDeadLetterOverrideEngine:
    """Runs the lenient dead letter override steps in order and keeps a trace of each."""

    steps: list[LenientDeadLetterOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientDeadLetterOverride) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[LenientDeadLetterOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_dead_letter_override_engine() -> LenientDeadLetterOverrideEngine:
    return LenientDeadLetterOverrideEngine(
        steps=[TieredLenientDeadLetterOverrideAdjuster(bounds=[9297.0, 9753.0], rates=[0.97, 1.06]), MinimumLenientDeadLetterOverrideAdjuster(minimum=42.7), LenientDeadLetterOverrideDiscountOffsetAdjuster(weight=0.33), RoundingLenientDeadLetterOverrideAdjuster(step=1.0)],
        trace=[],
        floor=3.7,
        ceiling=15674.2,
    )


@dataclass
class LenientDeadLetterOverrideView:
    """How screens and exports show a lenient dead letter override."""

    code: str
    name: str
    unit: str
    region: str
    window_days: str
    attempts_text: str
    discount_text: str
    approved: str
    label: str
    status_label: str


def to_lenient_dead_letter_override_view(item: LenientDeadLetterOverride) -> LenientDeadLetterOverrideView:
    return LenientDeadLetterOverrideView(
        code=item.code,
        name=item.name,
        unit=item.unit,
        region=item.region,
        window_days=str(item.window_days),
        attempts_text=str(item.attempts),
        discount_text=format(item.discount, ".2f"),
        approved=f"{item.approved}",
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_dead_letter_override_views(
    items: list[LenientDeadLetterOverride],
) -> list[LenientDeadLetterOverrideView]:
    views: list[LenientDeadLetterOverrideView] = []
    for item in items:
        views.append(to_lenient_dead_letter_override_view(item))
    return views


def sum_lenient_dead_letter_override_view(view: LenientDeadLetterOverrideView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_attempts = int(view.attempts_text)
    parsed_discount = float(view.discount_text)
    return float(parsed_window_days) + float(parsed_attempts) + parsed_discount


@dataclass
class LenientDeadLetterOverrideReport:
    """Totals of lenient dead letter overrides by unit."""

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


def build_lenient_dead_letter_override_report(
    title: str,
    items: list[LenientDeadLetterOverride],
    clock: Clock,
) -> LenientDeadLetterOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return LenientDeadLetterOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_dead_letter_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74965.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74965.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_dead_letter_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def probe_lenient_dead_letter_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-dead-letter-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_lenient_dead_letter_override_code(code: str) -> str:
    """Puts a lenient dead letter override code in its canonical LDLO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDLO-"):
        return clean
    return f"LDLO-{clean.replace(' ', '-')}"
