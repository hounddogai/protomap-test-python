"""Scheduled idle cluster agreements: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledIdleClusterAgreementStatus(StrEnum):
    """Where a scheduled idle cluster agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledIdleClusterAgreement:
    """One scheduled idle cluster agreement, with what the planners need to act on it."""

    code: str
    title: str
    quantity: int
    ceiling: float
    margin: float
    segment: str
    minimum: float
    visible: bool
    owner_team: str
    country: str
    status: ScheduledIdleClusterAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledIdleClusterAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledIdleClusterAgreementStatus) -> bool:
        match self.status:
            case ScheduledIdleClusterAgreementStatus.NEW:
                match next_:
                    case ScheduledIdleClusterAgreementStatus.FAILED:
                        return True
                return False
            case ScheduledIdleClusterAgreementStatus.QUEUED:
                return next_ == ScheduledIdleClusterAgreementStatus.RUNNING
            case ScheduledIdleClusterAgreementStatus.RUNNING:
                return next_ == ScheduledIdleClusterAgreementStatus.DONE
            case ScheduledIdleClusterAgreementStatus.DONE:
                match next_:
                    case ScheduledIdleClusterAgreementStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledIdleClusterAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled idle cluster agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_volume(self) -> float:
        return round(self.margin + float(self.quantity), 2)

    def copy(self) -> ScheduledIdleClusterAgreement:
        return ScheduledIdleClusterAgreement(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            ceiling=self.ceiling,
            margin=self.margin,
            segment=self.segment,
            minimum=self.minimum,
            visible=self.visible,
            owner_team=self.owner_team,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_idle_cluster_agreement(code: str, title: str) -> ScheduledIdleClusterAgreement:
    """Starts a scheduled idle cluster agreement in status new."""
    return ScheduledIdleClusterAgreement(
        code=code,
        title=title,
        quantity=0,
        ceiling=0.0,
        margin=0.0,
        segment="",
        minimum=0.0,
        visible=False,
        owner_team="",
        country="",
        status=ScheduledIdleClusterAgreementStatus.NEW,
    )


class ScheduledIdleClusterAgreementRule(Protocol):
    """A rule a scheduled idle cluster agreement must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledIdleClusterAgreement) -> list[str]: ...


@dataclass
class ScheduledIdleClusterAgreementCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledIdleClusterAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledIdleClusterAgreementSegmentLengthRule:
    max_length: int

    def check(self, item: ScheduledIdleClusterAgreement) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledIdleClusterAgreementVisibleGuardRule:
    limit: int

    def check(self, item: ScheduledIdleClusterAgreement) -> list[str]:
        if item.visible and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while visible"]
        return []


@dataclass
class ScheduledIdleClusterAgreementValidator:
    """Runs every rule of a scheduled idle cluster agreement."""

    rules: list[ScheduledIdleClusterAgreementRule]

    def validate(self, item: ScheduledIdleClusterAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledIdleClusterAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledIdleClusterAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_idle_cluster_agreement_validator() -> ScheduledIdleClusterAgreementValidator:
    return ScheduledIdleClusterAgreementValidator(
        rules=[ScheduledIdleClusterAgreementCodeLengthRule(max_length=86400), ScheduledIdleClusterAgreementSegmentLengthRule(max_length=255), ScheduledIdleClusterAgreementVisibleGuardRule(limit=80)],
    )


class ScheduledIdleClusterAgreementStore(Protocol):
    """Keeps scheduled idle cluster agreements by code."""

    def find(self, code: str) -> ScheduledIdleClusterAgreement | None: ...

    def save(self, item: ScheduledIdleClusterAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledIdleClusterAgreement]: ...


@dataclass
class MemoryScheduledIdleClusterAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledIdleClusterAgreement]
    order: list[str]

    def find(self, code: str) -> ScheduledIdleClusterAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledIdleClusterAgreement) -> None:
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

    def list(self) -> list[ScheduledIdleClusterAgreement]:
        out: list[ScheduledIdleClusterAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_idle_cluster_agreement_store() -> ScheduledIdleClusterAgreementStore:
    return MemoryScheduledIdleClusterAgreementStore(items={}, order=[])


@dataclass
class CachedScheduledIdleClusterAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledIdleClusterAgreementStore
    entries: dict[str, ScheduledIdleClusterAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledIdleClusterAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledIdleClusterAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledIdleClusterAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledIdleClusterAgreement]:
        return self.inner.list()


def new_cached_scheduled_idle_cluster_agreement_store(
    inner: MemoryScheduledIdleClusterAgreementStore,
    ttl: int,
    clock: Clock,
) -> ScheduledIdleClusterAgreementStore:
    return CachedScheduledIdleClusterAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledIdleClusterAgreementQuery:
    """Selects scheduled idle cluster agreements. Empty fields match all."""

    segment: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledIdleClusterAgreement) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledIdleClusterAgreement]) -> list[ScheduledIdleClusterAgreement]:
        matched: list[ScheduledIdleClusterAgreement] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_idle_cluster_agreements(
    store: ScheduledIdleClusterAgreementStore,
    query: ScheduledIdleClusterAgreementQuery,
) -> list[ScheduledIdleClusterAgreement]:
    return query.apply(store.list())


class ScheduledIdleClusterAgreementStep(Protocol):
    """One step of the scheduled idle cluster agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledIdleClusterAgreement, value: float) -> float: ...


@dataclass
class ScheduledIdleClusterAgreementMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: ScheduledIdleClusterAgreement, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class FlaggedScheduledIdleClusterAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledIdleClusterAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentScheduledIdleClusterAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledIdleClusterAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentScheduledIdleClusterAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ScheduledIdleClusterAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapScheduledIdleClusterAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledIdleClusterAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledIdleClusterAgreementEngine:
    """Runs the scheduled idle cluster agreement steps in order and keeps a trace of each."""

    steps: list[ScheduledIdleClusterAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledIdleClusterAgreement) -> float:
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

    def evaluate_all(self, items: list[ScheduledIdleClusterAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_idle_cluster_agreement_engine(flags: Registry) -> ScheduledIdleClusterAgreementEngine:
    return ScheduledIdleClusterAgreementEngine(
        steps=[ScheduledIdleClusterAgreementMarginOffsetAdjuster(weight=1.07), FlaggedScheduledIdleClusterAgreementAdjuster(flags=flags, flag="scheduled-idle-cluster-agreement-rolling", percent=-7.0), PercentScheduledIdleClusterAgreementAdjuster(percent=-11.6), SegmentScheduledIdleClusterAgreementAdjuster(factors={"central": 0.96, "retail": 1.0, "west": 1.26}), CapScheduledIdleClusterAgreementAdjuster(cap=3182.0)],
        trace=[],
        floor=1.1,
        ceiling=21326.2,
    )


@dataclass
class ScheduledIdleClusterAgreementView:
    """How screens and exports show a scheduled idle cluster agreement."""

    code: str
    title: str
    quantity: str
    ceiling_text: str
    margin: str
    segment: str
    minimum_text: str
    visible: str
    owner_team: str
    country: str
    status_label: str


def to_scheduled_idle_cluster_agreement_view(
    item: ScheduledIdleClusterAgreement,
) -> ScheduledIdleClusterAgreementView:
    return ScheduledIdleClusterAgreementView(
        code=item.code,
        title=truncate(item.title, 40),
        quantity=str(item.quantity),
        ceiling_text=format(item.ceiling, ".2f"),
        margin=format(item.margin, ".2f"),
        segment=item.segment,
        minimum_text=format(item.minimum, ".2f"),
        visible=f"{item.visible}",
        owner_team=item.owner_team,
        country=truncate(item.country, 40),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_idle_cluster_agreement_views(
    items: list[ScheduledIdleClusterAgreement],
) -> list[ScheduledIdleClusterAgreementView]:
    views: list[ScheduledIdleClusterAgreementView] = []
    for item in items:
        views.append(to_scheduled_idle_cluster_agreement_view(item))
    return views


def sum_scheduled_idle_cluster_agreement_view(view: ScheduledIdleClusterAgreementView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_ceiling = float(view.ceiling_text)
    parsed_margin = float(view.margin)
    return float(parsed_quantity) + parsed_ceiling + parsed_margin


@dataclass
class ScheduledIdleClusterAgreementWorkflow:
    """Moves scheduled idle cluster agreements through their life cycle and keeps a journal of what it did."""

    store: ScheduledIdleClusterAgreementStore
    validator: ScheduledIdleClusterAgreementValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledIdleClusterAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled idle cluster agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledIdleClusterAgreementStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled idle cluster agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledIdleClusterAgreementStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled idle cluster agreement {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_scheduled_idle_cluster_agreement_workflow(
    store: ScheduledIdleClusterAgreementStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledIdleClusterAgreementWorkflow:
    return ScheduledIdleClusterAgreementWorkflow(
        store=store,
        validator=default_scheduled_idle_cluster_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_idle_cluster_agreement_engine(flags),
    )


def scheduled_idle_cluster_agreement_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_scheduled_idle_cluster_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
