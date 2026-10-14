"""Classification proposals: the record, its validation rules, stores, calculation, views, reports, workflow, and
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
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ClassificationProposalStatus(StrEnum):
    """Where a classification proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ClassificationProposal:
    """One classification proposal, with what the planners need to act on it."""

    code: str
    name: str
    window_days: int
    contact_email: str
    watermark: int
    title: str
    created_at: int
    expires_at: int
    segment: str
    quantity: int
    minimum: float
    status: ClassificationProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ClassificationProposalStatus) -> bool:
        match self.status:
            case ClassificationProposalStatus.NEW:
                match next_:
                    case ClassificationProposalStatus.QUEUED | ClassificationProposalStatus.FAILED:
                        return True
                return False
            case ClassificationProposalStatus.QUEUED:
                return next_ == ClassificationProposalStatus.FAILED
            case ClassificationProposalStatus.RUNNING:
                return next_ == ClassificationProposalStatus.FAILED
            case ClassificationProposalStatus.DONE:
                match next_:
                    case ClassificationProposalStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_volume(self) -> float:
        return round(float(self.expires_at) * float(self.quantity), 2)

    def copy(self) -> ClassificationProposal:
        return ClassificationProposal(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            contact_email=self.contact_email,
            watermark=self.watermark,
            title=self.title,
            created_at=self.created_at,
            expires_at=self.expires_at,
            segment=self.segment,
            quantity=self.quantity,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_classification_proposal(code: str, name: str) -> ClassificationProposal:
    """Starts a classification proposal in status new."""
    return ClassificationProposal(
        code=code,
        name=name,
        window_days=0,
        contact_email="",
        watermark=0,
        title="",
        created_at=0,
        expires_at=0,
        segment="",
        quantity=0,
        minimum=0.0,
        status=ClassificationProposalStatus.NEW,
    )


class ClassificationProposalRule(Protocol):
    """A rule a classification proposal must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationProposal) -> list[str]: ...


@dataclass
class ClassificationProposalNameLengthRule:
    max_length: int

    def check(self, item: ClassificationProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationProposalExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationProposal) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class ClassificationProposalRequiredContactEmailRule:
    message: str

    def check(self, item: ClassificationProposal) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationProposalRequiredNameRule:
    message: str

    def check(self, item: ClassificationProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationProposalRequiredCodeRule:
    message: str

    def check(self, item: ClassificationProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationProposalValidator:
    """Runs every rule of a classification proposal."""

    rules: list[ClassificationProposalRule]

    def validate(self, item: ClassificationProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_proposal_validator() -> ClassificationProposalValidator:
    return ClassificationProposalValidator(
        rules=[ClassificationProposalNameLengthRule(max_length=120), ClassificationProposalExpiresAtRangeRule(min=86400, max=86400), ClassificationProposalRequiredContactEmailRule(message="classification proposal needs this field"), ClassificationProposalRequiredNameRule(message="classification proposal needs this field"), ClassificationProposalRequiredCodeRule(message="classification proposal needs an entry")],
    )


class ClassificationProposalStore(Protocol):
    """Keeps classification proposals by code."""

    def find(self, code: str) -> ClassificationProposal | None: ...

    def save(self, item: ClassificationProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationProposal]: ...


@dataclass
class MemoryClassificationProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationProposal]
    order: list[str]

    def find(self, code: str) -> ClassificationProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationProposal) -> None:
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

    def list(self) -> list[ClassificationProposal]:
        out: list[ClassificationProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_proposal_store() -> ClassificationProposalStore:
    return MemoryClassificationProposalStore(items={}, order=[])


@dataclass
class CachedClassificationProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationProposalStore
    entries: dict[str, ClassificationProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationProposal]:
        return self.inner.list()


def new_cached_classification_proposal_store(
    inner: MemoryClassificationProposalStore,
    ttl: int,
    clock: Clock,
) -> ClassificationProposalStore:
    return CachedClassificationProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationProposalQuery:
    """Selects classification proposals. Empty fields match all."""

    segment: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationProposal) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationProposal]) -> list[ClassificationProposal]:
        matched: list[ClassificationProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_proposals(
    store: ClassificationProposalStore,
    query: ClassificationProposalQuery,
) -> list[ClassificationProposal]:
    return query.apply(store.list())


class ClassificationProposalFactor(Protocol):
    """One step of the classification proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationProposal, value: float) -> float: ...


@dataclass
class PercentClassificationProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingClassificationProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredClassificationProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentClassificationProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ClassificationProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedClassificationProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapClassificationProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ClassificationProposalEngine:
    """Runs the classification proposal steps in order and keeps a trace of each."""

    steps: list[ClassificationProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ClassificationProposal) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_classification_proposal_engine(flags: Registry) -> ClassificationProposalEngine:
    return ClassificationProposalEngine(
        steps=[PercentClassificationProposalAdjuster(percent=0.3), RoundingClassificationProposalAdjuster(step=0.5), TieredClassificationProposalAdjuster(bounds=[4136.0, 6492.0, 8664.0, 9651.0], rates=[1.16, 1.05, 0.97, 0.95]), SegmentClassificationProposalAdjuster(factors={"north": 1.1, "online": 0.8}), FlaggedClassificationProposalAdjuster(flags=flags, flag="classification-proposal-adaptive", percent=6.7), CapClassificationProposalAdjuster(cap=34088.0)],
        trace=[],
        floor=4.3,
        ceiling=10017.8,
    )


@dataclass
class ClassificationProposalView:
    """How screens and exports show a classification proposal."""

    code: str
    name: str
    window_days: str
    contact_email: str
    watermark: str
    title: str
    created_at: str
    expires_at_text: str
    segment: str
    quantity: str
    minimum: str
    status_label: str


def to_classification_proposal_view(item: ClassificationProposal) -> ClassificationProposalView:
    return ClassificationProposalView(
        code=item.code,
        name=item.name,
        window_days=str(item.window_days),
        contact_email=item.contact_email,
        watermark=str(item.watermark),
        title=item.title,
        created_at=str(item.created_at),
        expires_at_text=str(item.expires_at),
        segment=truncate(item.segment, 64),
        quantity=str(item.quantity),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_classification_proposal_views(items: list[ClassificationProposal]) -> list[ClassificationProposalView]:
    views: list[ClassificationProposalView] = []
    for item in items:
        views.append(to_classification_proposal_view(item))
    return views


def sum_classification_proposal_view(view: ClassificationProposalView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_watermark = int(view.watermark)
    parsed_created_at = int(view.created_at)
    return float(parsed_window_days) + float(parsed_watermark) + float(parsed_created_at)


@dataclass
class ClassificationProposalReport:
    """Totals of classification proposals by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_classification_proposal_report(
    title: str,
    items: list[ClassificationProposal],
    clock: Clock,
) -> ClassificationProposalReport:
    groups: dict[str, list[ClassificationProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ClassificationProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return ClassificationProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ClassificationProposalCoordinator:
    """Moves classification proposals through their life cycle and keeps a journal of what it did."""

    store: ClassificationProposalStore
    validator: ClassificationProposalValidator
    clock: Clock
    journal: list[str]
    engine: ClassificationProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationProposalStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationProposalStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification proposal {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_classification_proposal_coordinator(
    store: ClassificationProposalStore,
    clock: Clock,
    flags: Registry,
) -> ClassificationProposalCoordinator:
    return ClassificationProposalCoordinator(
        store=store,
        validator=default_classification_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_classification_proposal_engine(flags),
    )


def merge_classification_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classification_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_classification_proposal_code(code: str) -> str:
    """Puts a classification proposal code in its canonical CP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CP-"):
        return clean
    return f"CP-{clean.replace(' ', '-')}"
