"""Certification assignments: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class CertificationAssignmentStatus(StrEnum):
    """Where a certification assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CertificationAssignment:
    """A certification assignment. Its code is unique within a tenant."""

    code: str
    title: str
    amount: float
    visible: bool
    job_id: str
    ratio: float
    status: CertificationAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CertificationAssignmentStatus) -> bool:
        match self.status:
            case CertificationAssignmentStatus.NEW:
                return next_ == CertificationAssignmentStatus.DONE or next_ == CertificationAssignmentStatus.FAILED
            case CertificationAssignmentStatus.QUEUED:
                match next_:
                    case CertificationAssignmentStatus.RUNNING | CertificationAssignmentStatus.FAILED:
                        return True
                return False
            case CertificationAssignmentStatus.RUNNING:
                match next_:
                    case CertificationAssignmentStatus.FAILED:
                        return True
                return False
            case CertificationAssignmentStatus.DONE:
                return next_ == CertificationAssignmentStatus.FAILED
        return False

    def move_to(self, next_: CertificationAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'certification assignment'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.ratio * self.amount, 2)

    def copy(self) -> CertificationAssignment:
        return CertificationAssignment(
            code=self.code,
            title=self.title,
            amount=self.amount,
            visible=self.visible,
            job_id=self.job_id,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_certification_assignment(code: str, title: str) -> CertificationAssignment:
    """Starts a certification assignment in status new."""
    return CertificationAssignment(
        code=code,
        title=title,
        amount=0.0,
        visible=False,
        job_id="",
        ratio=0.0,
        status=CertificationAssignmentStatus.NEW,
    )


class CertificationAssignmentRule(Protocol):
    """A rule a certification assignment must pass. Check returns its problems, or none."""

    def check(self, item: CertificationAssignment) -> list[str]: ...


@dataclass
class CertificationAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: CertificationAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationAssignmentRequiredTitleRule:
    message: str

    def check(self, item: CertificationAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationAssignmentRequiredJobIdRule:
    message: str

    def check(self, item: CertificationAssignment) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationAssignmentVisibleGuardRule:
    limit: float

    def check(self, item: CertificationAssignment) -> list[str]:
        if item.visible and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while visible"]
        return []


@dataclass
class CertificationAssignmentAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: CertificationAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is below minimum"]
        return []


@dataclass
class CertificationAssignmentValidator:
    """Runs every rule of a certification assignment."""

    rules: list[CertificationAssignmentRule]

    def validate(self, item: CertificationAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_assignment_validator() -> CertificationAssignmentValidator:
    return CertificationAssignmentValidator(
        rules=[CertificationAssignmentCodePrefixRule(prefix="X"), CertificationAssignmentRequiredTitleRule(message="certification assignment needs an entry"), CertificationAssignmentRequiredJobIdRule(message="certification assignment needs this field"), CertificationAssignmentVisibleGuardRule(limit=2.5), CertificationAssignmentAllowedJobIdRule(allowed=[])],
    )


class CertificationAssignmentStore(Protocol):
    """Keeps certification assignments by code."""

    def find(self, code: str) -> CertificationAssignment | None: ...

    def save(self, item: CertificationAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationAssignment]: ...


@dataclass
class MemoryCertificationAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationAssignment]
    order: list[str]

    def find(self, code: str) -> CertificationAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationAssignment) -> None:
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

    def list(self) -> list[CertificationAssignment]:
        out: list[CertificationAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_assignment_store() -> CertificationAssignmentStore:
    return MemoryCertificationAssignmentStore(items={}, order=[])


@dataclass
class CachedCertificationAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationAssignmentStore
    entries: dict[str, CertificationAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationAssignment]:
        return self.inner.list()


def new_cached_certification_assignment_store(
    inner: MemoryCertificationAssignmentStore,
    ttl: int,
    clock: Clock,
) -> CertificationAssignmentStore:
    return CachedCertificationAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationAssignmentQuery:
    """Selects certification assignments. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationAssignment]) -> list[CertificationAssignment]:
        matched: list[CertificationAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_assignments(
    store: CertificationAssignmentStore,
    query: CertificationAssignmentQuery,
) -> list[CertificationAssignment]:
    return query.apply(store.list())


class CertificationAssignmentAdjuster(Protocol):
    """One step of the certification assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationAssignment, value: float) -> float: ...


@dataclass
class TieredCertificationAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CertificationAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedCertificationAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCertificationAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CertificationAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCertificationAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CertificationAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCertificationAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CertificationAssignmentEngine:
    """Runs the certification assignment steps in order and keeps a trace of each."""

    steps: list[CertificationAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CertificationAssignment) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_certification_assignment_engine(flags: Registry) -> CertificationAssignmentEngine:
    return CertificationAssignmentEngine(
        steps=[TieredCertificationAssignmentAdjuster(bounds=[3951.0, 6090.0, 6427.0, 6492.0], rates=[0.9, 1.15, 1.05, 0.85]), FlaggedCertificationAssignmentAdjuster(flags=flags, flag="certification-assignment-default", percent=-0.5), MinimumCertificationAssignmentAdjuster(minimum=38.1), PercentCertificationAssignmentAdjuster(percent=4.3), RoundingCertificationAssignmentAdjuster(step=0.5)],
        trace=[],
        floor=1.8,
        ceiling=69233.0,
    )


@dataclass
class CertificationAssignmentView:
    """How screens and exports show a certification assignment."""

    code_text: str
    title: str
    amount_text: str
    visible: str
    job_id_text: str
    ratio_text: str
    status_label: str


def to_certification_assignment_view(item: CertificationAssignment) -> CertificationAssignmentView:
    return CertificationAssignmentView(
        code_text=truncate(item.code, 64),
        title=truncate(item.title, 120),
        amount_text=format(item.amount, ".2f"),
        visible=f"{item.visible}",
        job_id_text=item.job_id,
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_certification_assignment_views(items: list[CertificationAssignment]) -> list[CertificationAssignmentView]:
    views: list[CertificationAssignmentView] = []
    for item in items:
        views.append(to_certification_assignment_view(item))
    return views


def sum_certification_assignment_view(view: CertificationAssignmentView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_ratio = float(view.ratio_text)
    return parsed_amount + parsed_ratio


@dataclass
class CertificationAssignmentService:
    """Moves certification assignments through their life cycle and keeps a journal of what it did."""

    store: CertificationAssignmentStore
    validator: CertificationAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: CertificationAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationAssignmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationAssignmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification assignment {code} not found")
        result = self.engine.evaluate(item)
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


def new_certification_assignment_service(
    store: CertificationAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> CertificationAssignmentService:
    return CertificationAssignmentService(
        store=store,
        validator=default_certification_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_certification_assignment_engine(flags),
    )


def normalize_certification_assignment_code(code: str) -> str:
    """Puts a certification assignment code in its canonical CA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CA-"):
        return clean
    return f"CA-{clean.replace(' ', '-')}"


def classify_certification_assignment(score: float) -> str:
    """Names the band a certification assignment score falls in."""
    if score < 51.7:
        return "elevated"
    if score < 53.5:
        return "high"
    if score < 65.8:
        return "medium"
    return "low"
