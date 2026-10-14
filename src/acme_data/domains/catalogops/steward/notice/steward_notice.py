"""Steward notices: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StewardNoticeStatus(StrEnum):
    """Where a steward notice is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StewardNotice:
    """One steward notice, with what the planners need to act on it."""

    code: str
    title: str
    summary: str
    checksum: str
    visible: bool
    rate: float
    expires_at: int
    locale: str
    column: str
    status: StewardNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardNoticeStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StewardNoticeStatus) -> bool:
        match self.status:
            case StewardNoticeStatus.PLANNED:
                match next_:
                    case StewardNoticeStatus.COMPLETED | StewardNoticeStatus.CANCELLED:
                        return True
                return False
            case StewardNoticeStatus.SCHEDULED:
                return next_ == StewardNoticeStatus.COMPLETED or next_ == StewardNoticeStatus.CANCELLED
            case StewardNoticeStatus.IN_PROGRESS:
                return next_ == StewardNoticeStatus.COMPLETED or next_ == StewardNoticeStatus.CANCELLED
            case StewardNoticeStatus.COMPLETED:
                match next_:
                    case StewardNoticeStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(float(self.expires_at) + self.rate, 2)

    def copy(self) -> StewardNotice:
        return StewardNotice(
            code=self.code,
            title=self.title,
            summary=self.summary,
            checksum=self.checksum,
            visible=self.visible,
            rate=self.rate,
            expires_at=self.expires_at,
            locale=self.locale,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_steward_notice(code: str, title: str) -> StewardNotice:
    """Starts a steward notice in status planned."""
    return StewardNotice(
        code=code,
        title=title,
        summary="",
        checksum="",
        visible=False,
        rate=0.0,
        expires_at=0,
        locale="",
        column="",
        status=StewardNoticeStatus.PLANNED,
    )


class StewardNoticeRule(Protocol):
    """A rule a steward notice must pass. Check returns its problems, or none."""

    def check(self, item: StewardNotice) -> list[str]: ...


@dataclass
class StewardNoticeCodePrefixRule:
    prefix: str

    def check(self, item: StewardNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StewardNoticeCodeLengthRule:
    max_length: int

    def check(self, item: StewardNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardNoticeVisibleGuardRule:
    limit: float

    def check(self, item: StewardNotice) -> list[str]:
        if item.visible and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while visible"]
        return []


@dataclass
class StewardNoticeTitleLengthRule:
    max_length: int

    def check(self, item: StewardNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardNoticeValidator:
    """Runs every rule of a steward notice."""

    rules: list[StewardNoticeRule]

    def validate(self, item: StewardNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_notice_validator() -> StewardNoticeValidator:
    return StewardNoticeValidator(
        rules=[StewardNoticeCodePrefixRule(prefix="Q"), StewardNoticeCodeLengthRule(max_length=120), StewardNoticeVisibleGuardRule(limit=3.5), StewardNoticeTitleLengthRule(max_length=120)],
    )


class StewardNoticeStore(Protocol):
    """Keeps steward notices by code."""

    def find(self, code: str) -> StewardNotice | None: ...

    def save(self, item: StewardNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardNotice]: ...


@dataclass
class MemoryStewardNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardNotice]
    order: list[str]

    def find(self, code: str) -> StewardNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardNotice) -> None:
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

    def list(self) -> list[StewardNotice]:
        out: list[StewardNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_notice_store() -> StewardNoticeStore:
    return MemoryStewardNoticeStore(items={}, order=[])


@dataclass
class CachedStewardNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardNoticeStore
    entries: dict[str, StewardNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardNotice]:
        return self.inner.list()


def new_cached_steward_notice_store(inner: MemoryStewardNoticeStore, ttl: int, clock: Clock) -> StewardNoticeStore:
    return CachedStewardNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardNoticeQuery:
    """Selects steward notices. Empty fields match all."""

    locale: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardNotice) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardNotice]) -> list[StewardNotice]:
        matched: list[StewardNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_notices(store: StewardNoticeStore, query: StewardNoticeQuery) -> list[StewardNotice]:
    return query.apply(store.list())


class StewardNoticeFactor(Protocol):
    """One step of the steward notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardNotice, value: float) -> float: ...


@dataclass
class LocaleStewardNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: StewardNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingStewardNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StewardNoticeRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: StewardNotice, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class TieredStewardNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StewardNoticeEngine:
    """Runs the steward notice steps in order and keeps a trace of each."""

    steps: list[StewardNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StewardNotice) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[StewardNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_steward_notice_engine() -> StewardNoticeEngine:
    return StewardNoticeEngine(
        steps=[LocaleStewardNoticeAdjuster(factors={"central": 1.13}), RoundingStewardNoticeAdjuster(step=0.05), StewardNoticeRateOffsetAdjuster(weight=1.59), TieredStewardNoticeAdjuster(bounds=[17.0, 834.0, 998.0], rates=[0.94, 0.95, 1.12])],
        trace=[],
        floor=0.4,
        ceiling=15432.6,
    )


@dataclass
class StewardNoticeReport:
    """Totals of steward notices by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_steward_notice_report(title: str, items: list[StewardNotice], clock: Clock) -> StewardNoticeReport:
    groups: dict[str, list[StewardNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StewardNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return StewardNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StewardNoticeWorkflow:
    """Moves steward notices through their life cycle and keeps a journal of what it did."""

    store: StewardNoticeStore
    validator: StewardNoticeValidator
    clock: Clock
    journal: list[str]
    engine: StewardNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardNoticeStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardNoticeStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward notice {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_steward_notice_workflow(store: StewardNoticeStore, clock: Clock) -> StewardNoticeWorkflow:
    return StewardNoticeWorkflow(
        store=store,
        validator=default_steward_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_notice_engine(),
    )


def merge_steward_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def steward_notice_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_steward_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("steward-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_steward_notice_code(code: str) -> str:
    """Puts a steward notice code in its canonical SN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SN-"):
        return clean
    return f"SN-{clean.replace(' ', '-')}"
