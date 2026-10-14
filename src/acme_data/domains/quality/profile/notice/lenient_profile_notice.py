"""Lenient profile notices: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientProfileNoticeStatus(StrEnum):
    """Where a lenient profile notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientProfileNotice:
    """One lenient profile notice, with what the planners need to act on it."""

    code: str
    label: str
    unit: str
    attributes: dict[str, str]
    limit: int
    notes: str
    dataset_id: str
    title: str
    active: bool
    country: str
    status: LenientProfileNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientProfileNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientProfileNoticeStatus) -> bool:
        match self.status:
            case LenientProfileNoticeStatus.PROPOSED:
                return next_ == LenientProfileNoticeStatus.APPROVED or next_ == LenientProfileNoticeStatus.WITHDRAWN
            case LenientProfileNoticeStatus.APPROVED:
                return next_ == LenientProfileNoticeStatus.WITHDRAWN
            case LenientProfileNoticeStatus.REJECTED:
                match next_:
                    case LenientProfileNoticeStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientProfileNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient profile notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> LenientProfileNotice:
        return LenientProfileNotice(
            code=self.code,
            label=self.label,
            unit=self.unit,
            attributes=self.attributes,
            limit=self.limit,
            notes=self.notes,
            dataset_id=self.dataset_id,
            title=self.title,
            active=self.active,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_lenient_profile_notice(code: str, label: str) -> LenientProfileNotice:
    """Starts a lenient profile notice in status proposed."""
    return LenientProfileNotice(
        code=code,
        label=label,
        unit="",
        attributes={},
        limit=0,
        notes="",
        dataset_id="",
        title="",
        active=False,
        country="",
        status=LenientProfileNoticeStatus.PROPOSED,
    )


class LenientProfileNoticeRule(Protocol):
    """A rule a lenient profile notice must pass. Check returns its problems, or none."""

    def check(self, item: LenientProfileNotice) -> list[str]: ...


@dataclass
class LenientProfileNoticeLimitRangeRule:
    min: int
    max: int

    def check(self, item: LenientProfileNotice) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientProfileNoticeCodePrefixRule:
    prefix: str

    def check(self, item: LenientProfileNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientProfileNoticeRequiredNotesRule:
    message: str

    def check(self, item: LenientProfileNotice) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientProfileNoticeActiveGuardRule:
    limit: int

    def check(self, item: LenientProfileNotice) -> list[str]:
        if item.active and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while active"]
        return []


@dataclass
class LenientProfileNoticeValidator:
    """Runs every rule of a lenient profile notice."""

    rules: list[LenientProfileNoticeRule]

    def validate(self, item: LenientProfileNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientProfileNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientProfileNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_profile_notice_validator() -> LenientProfileNoticeValidator:
    return LenientProfileNoticeValidator(
        rules=[LenientProfileNoticeLimitRangeRule(min=32, max=120), LenientProfileNoticeCodePrefixRule(prefix="X"), LenientProfileNoticeRequiredNotesRule(message="lenient profile notice needs a value"), LenientProfileNoticeActiveGuardRule(limit=32)],
    )


class LenientProfileNoticeStore(Protocol):
    """Keeps lenient profile notices by code."""

    def find(self, code: str) -> LenientProfileNotice | None: ...

    def save(self, item: LenientProfileNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientProfileNotice]: ...


@dataclass
class MemoryLenientProfileNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientProfileNotice]
    order: list[str]

    def find(self, code: str) -> LenientProfileNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientProfileNotice) -> None:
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

    def list(self) -> list[LenientProfileNotice]:
        out: list[LenientProfileNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_profile_notice_store() -> LenientProfileNoticeStore:
    return MemoryLenientProfileNoticeStore(items={}, order=[])


@dataclass
class CachedLenientProfileNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientProfileNoticeStore
    entries: dict[str, LenientProfileNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientProfileNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientProfileNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientProfileNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientProfileNotice]:
        return self.inner.list()


def new_cached_lenient_profile_notice_store(
    inner: MemoryLenientProfileNoticeStore,
    ttl: int,
    clock: Clock,
) -> LenientProfileNoticeStore:
    return CachedLenientProfileNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientProfileNoticeQuery:
    """Selects lenient profile notices. Empty fields match all."""

    unit: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientProfileNotice) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientProfileNotice]) -> list[LenientProfileNotice]:
        matched: list[LenientProfileNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_profile_notices(
    store: LenientProfileNoticeStore,
    query: LenientProfileNoticeQuery,
) -> list[LenientProfileNotice]:
    return query.apply(store.list())


class LenientProfileNoticeStep(Protocol):
    """One step of the lenient profile notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientProfileNotice, value: float) -> float: ...


@dataclass
class TieredLenientProfileNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientProfileNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientProfileNoticeLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: LenientProfileNotice, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class UnitLenientProfileNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: LenientProfileNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLenientProfileNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientProfileNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientProfileNoticeEngine:
    """Runs the lenient profile notice steps in order and keeps a trace of each."""

    steps: list[LenientProfileNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientProfileNotice) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[LenientProfileNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_profile_notice_engine() -> LenientProfileNoticeEngine:
    return LenientProfileNoticeEngine(
        steps=[TieredLenientProfileNoticeAdjuster(bounds=[1823.0, 6685.0], rates=[0.91, 1.13]), LenientProfileNoticeLimitOffsetAdjuster(weight=1.87), UnitLenientProfileNoticeAdjuster(factors={"central": 0.77}), PercentLenientProfileNoticeAdjuster(percent=-3.0)],
        trace=[],
        floor=0.9,
        ceiling=57142.8,
    )


@dataclass
class LenientProfileNoticeReport:
    """Totals of lenient profile notices by unit."""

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


def build_lenient_profile_notice_report(
    title: str,
    items: list[LenientProfileNotice],
    clock: Clock,
) -> LenientProfileNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientProfileNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientProfileNoticeWorkflow:
    """Moves lenient profile notices through their life cycle and keeps a journal of what it did."""

    store: LenientProfileNoticeStore
    validator: LenientProfileNoticeValidator
    clock: Clock
    journal: list[str]
    engine: LenientProfileNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient profile notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientProfileNoticeStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient profile notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientProfileNoticeStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient profile notice {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_lenient_profile_notice_workflow(
    store: LenientProfileNoticeStore,
    clock: Clock,
) -> LenientProfileNoticeWorkflow:
    return LenientProfileNoticeWorkflow(
        store=store,
        validator=default_lenient_profile_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_profile_notice_engine(),
    )


def merge_lenient_profile_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_profile_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53950.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53950.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_lenient_profile_notice(score: float) -> str:
    """Names the band a lenient profile notice score falls in."""
    if score < 1.2:
        return "minimal"
    if score < 35.8:
        return "high"
    return "watch"


def normalize_lenient_profile_notice_code(code: str) -> str:
    """Puts a lenient profile notice code in its canonical LPN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LPN-"):
        return clean
    return f"LPN-{clean.replace(' ', '-')}"
