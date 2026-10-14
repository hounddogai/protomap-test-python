"""Manual purpose tiers: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualPurposeTierStatus(StrEnum):
    """Where a manual purpose tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualPurposeTier:
    """The record of a manual purpose tier and its current status."""

    code: str
    name: str
    expires_at: int
    minimum: float
    phone: str
    rate: float
    watermark: int
    attributes: dict[str, str]
    visible: bool
    dataset_id: str
    status: ManualPurposeTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualPurposeTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualPurposeTierStatus) -> bool:
        match self.status:
            case ManualPurposeTierStatus.CREATED:
                match next_:
                    case ManualPurposeTierStatus.PUBLISHED:
                        return True
                return False
            case ManualPurposeTierStatus.VALIDATED:
                return next_ == ManualPurposeTierStatus.PUBLISHED or next_ == ManualPurposeTierStatus.RETIRED
            case ManualPurposeTierStatus.PUBLISHED:
                return next_ == ManualPurposeTierStatus.RETIRED
        return False

    def move_to(self, next_: ManualPurposeTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual purpose tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(self.rate - float(self.expires_at), 2)

    def copy(self) -> ManualPurposeTier:
        return ManualPurposeTier(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            minimum=self.minimum,
            phone=self.phone,
            rate=self.rate,
            watermark=self.watermark,
            attributes=self.attributes,
            visible=self.visible,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_purpose_tier(code: str, name: str) -> ManualPurposeTier:
    """Starts a manual purpose tier in status created."""
    return ManualPurposeTier(
        code=code,
        name=name,
        expires_at=0,
        minimum=0.0,
        phone="",
        rate=0.0,
        watermark=0,
        attributes={},
        visible=False,
        dataset_id="",
        status=ManualPurposeTierStatus.CREATED,
    )


class ManualPurposeTierRule(Protocol):
    """A rule a manual purpose tier must pass. Check returns its problems, or none."""

    def check(self, item: ManualPurposeTier) -> list[str]: ...


@dataclass
class ManualPurposeTierExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualPurposeTier) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualPurposeTierDatasetIdLengthRule:
    max_length: int

    def check(self, item: ManualPurposeTier) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualPurposeTierCodePrefixRule:
    prefix: str

    def check(self, item: ManualPurposeTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualPurposeTierMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ManualPurposeTier) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class ManualPurposeTierValidator:
    """Runs every rule of a manual purpose tier."""

    rules: list[ManualPurposeTierRule]

    def validate(self, item: ManualPurposeTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualPurposeTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualPurposeTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_purpose_tier_validator() -> ManualPurposeTierValidator:
    return ManualPurposeTierValidator(
        rules=[ManualPurposeTierExpiresAtRangeRule(min=120, max=86400), ManualPurposeTierDatasetIdLengthRule(max_length=255), ManualPurposeTierCodePrefixRule(prefix="ACM"), ManualPurposeTierMinimumRangeRule(min=6.0, max=4841.9)],
    )


class ManualPurposeTierStore(Protocol):
    """Keeps manual purpose tiers by code."""

    def find(self, code: str) -> ManualPurposeTier | None: ...

    def save(self, item: ManualPurposeTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualPurposeTier]: ...


@dataclass
class MemoryManualPurposeTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualPurposeTier]
    order: list[str]

    def find(self, code: str) -> ManualPurposeTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualPurposeTier) -> None:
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

    def list(self) -> list[ManualPurposeTier]:
        out: list[ManualPurposeTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_purpose_tier_store() -> ManualPurposeTierStore:
    return MemoryManualPurposeTierStore(items={}, order=[])


@dataclass
class CachedManualPurposeTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualPurposeTierStore
    entries: dict[str, ManualPurposeTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualPurposeTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualPurposeTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualPurposeTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualPurposeTier]:
        return self.inner.list()


def new_cached_manual_purpose_tier_store(
    inner: MemoryManualPurposeTierStore,
    ttl: int,
    clock: Clock,
) -> ManualPurposeTierStore:
    return CachedManualPurposeTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ManualPurposeTierQuery:
    """Selects manual purpose tiers. Empty fields match all."""

    name: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualPurposeTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualPurposeTier]) -> list[ManualPurposeTier]:
        matched: list[ManualPurposeTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_purpose_tiers(
    store: ManualPurposeTierStore,
    query: ManualPurposeTierQuery,
) -> list[ManualPurposeTier]:
    return query.apply(store.list())


class ManualPurposeTierFactor(Protocol):
    """One step of the manual purpose tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualPurposeTier, value: float) -> float: ...


@dataclass
class RoundingManualPurposeTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualPurposeTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualPurposeTierMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: ManualPurposeTier, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class CapManualPurposeTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualPurposeTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumManualPurposeTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualPurposeTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameManualPurposeTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualPurposeTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualPurposeTierEngine:
    """Runs the manual purpose tier steps in order and keeps a trace of each."""

    steps: list[ManualPurposeTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualPurposeTier) -> float:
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

    def evaluate_all(self, items: list[ManualPurposeTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_purpose_tier_engine() -> ManualPurposeTierEngine:
    return ManualPurposeTierEngine(
        steps=[RoundingManualPurposeTierAdjuster(step=0.5), ManualPurposeTierMinimumOffsetAdjuster(weight=1.18), CapManualPurposeTierAdjuster(cap=18710.0), MinimumManualPurposeTierAdjuster(minimum=38.1), NameManualPurposeTierAdjuster(factors={"south": 0.95, "north": 1.39})],
        trace=[],
        floor=4.3,
        ceiling=91214.9,
    )


@dataclass
class ManualPurposeTierView:
    """How screens and exports show a manual purpose tier."""

    code_text: str
    name: str
    expires_at: str
    minimum_text: str
    phone: str
    rate_text: str
    watermark_text: str
    visible: str
    dataset_id_text: str
    status_label: str


def to_manual_purpose_tier_view(item: ManualPurposeTier) -> ManualPurposeTierView:
    return ManualPurposeTierView(
        code_text=truncate(item.code, 64),
        name=item.name,
        expires_at=str(item.expires_at),
        minimum_text=format(item.minimum, ".2f"),
        phone=item.phone,
        rate_text=format(item.rate, ".2f"),
        watermark_text=str(item.watermark),
        visible=f"{item.visible}",
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_manual_purpose_tier_views(items: list[ManualPurposeTier]) -> list[ManualPurposeTierView]:
    views: list[ManualPurposeTierView] = []
    for item in items:
        views.append(to_manual_purpose_tier_view(item))
    return views


def sum_manual_purpose_tier_view(view: ManualPurposeTierView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_minimum = float(view.minimum_text)
    parsed_rate = float(view.rate_text)
    return float(parsed_expires_at) + parsed_minimum + parsed_rate


@dataclass
class ManualPurposeTierReport:
    """Totals of manual purpose tiers by name."""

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


def build_manual_purpose_tier_report(
    title: str,
    items: list[ManualPurposeTier],
    clock: Clock,
) -> ManualPurposeTierReport:
    groups: dict[str, list[ManualPurposeTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualPurposeTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return ManualPurposeTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualPurposeTierWorkflow:
    """Moves manual purpose tiers through their life cycle and keeps a journal of what it did."""

    store: ManualPurposeTierStore
    validator: ManualPurposeTierValidator
    clock: Clock
    journal: list[str]
    engine: ManualPurposeTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual purpose tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualPurposeTierStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual purpose tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualPurposeTierStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual purpose tier {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_manual_purpose_tier_workflow(store: ManualPurposeTierStore, clock: Clock) -> ManualPurposeTierWorkflow:
    return ManualPurposeTierWorkflow(
        store=store,
        validator=default_manual_purpose_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_purpose_tier_engine(),
    )


def manual_purpose_tier_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def manual_purpose_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_manual_purpose_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-purpose-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_purpose_tier_code(code: str) -> str:
    """Puts a manual purpose tier code in its canonical MPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MPT-"):
        return clean
    return f"MPT-{clean.replace(' ', '-')}"
