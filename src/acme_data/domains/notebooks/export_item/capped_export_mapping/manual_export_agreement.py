"""Manual export agreements: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualExportAgreementStatus(StrEnum):
    """Where a manual export agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualExportAgreement:
    """The record of a manual export agreement and its current status."""

    code: str
    title: str
    cost: float
    starts_at: int
    quantity: int
    rate: float
    job_id: str
    sample_rate: float
    status: ManualExportAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualExportAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualExportAgreementStatus) -> bool:
        match self.status:
            case ManualExportAgreementStatus.NEW:
                return next_ == ManualExportAgreementStatus.RUNNING
            case ManualExportAgreementStatus.QUEUED:
                return next_ == ManualExportAgreementStatus.DONE
            case ManualExportAgreementStatus.RUNNING:
                match next_:
                    case ManualExportAgreementStatus.FAILED:
                        return True
                return False
            case ManualExportAgreementStatus.DONE:
                match next_:
                    case ManualExportAgreementStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualExportAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual export agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'manual export agreement'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.cost + float(self.quantity), 2)

    def copy(self) -> ManualExportAgreement:
        return ManualExportAgreement(
            code=self.code,
            title=self.title,
            cost=self.cost,
            starts_at=self.starts_at,
            quantity=self.quantity,
            rate=self.rate,
            job_id=self.job_id,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_export_agreement(code: str, title: str) -> ManualExportAgreement:
    """Starts a manual export agreement in status new."""
    return ManualExportAgreement(
        code=code,
        title=title,
        cost=0.0,
        starts_at=0,
        quantity=0,
        rate=0.0,
        job_id="",
        sample_rate=0.0,
        status=ManualExportAgreementStatus.NEW,
    )


class ManualExportAgreementRule(Protocol):
    """A rule a manual export agreement must pass. Check returns its problems, or none."""

    def check(self, item: ManualExportAgreement) -> list[str]: ...


@dataclass
class ManualExportAgreementCodePrefixRule:
    prefix: str

    def check(self, item: ManualExportAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualExportAgreementRateRangeRule:
    min: float
    max: float

    def check(self, item: ManualExportAgreement) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualExportAgreementRequiredJobIdRule:
    message: str

    def check(self, item: ManualExportAgreement) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualExportAgreementCodeLengthRule:
    max_length: int

    def check(self, item: ManualExportAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExportAgreementValidator:
    """Runs every rule of a manual export agreement."""

    rules: list[ManualExportAgreementRule]

    def validate(self, item: ManualExportAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualExportAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualExportAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_export_agreement_validator() -> ManualExportAgreementValidator:
    return ManualExportAgreementValidator(
        rules=[ManualExportAgreementCodePrefixRule(prefix="REF"), ManualExportAgreementRateRangeRule(min=4.9, max=2066.1), ManualExportAgreementRequiredJobIdRule(message="manual export agreement needs an entry"), ManualExportAgreementCodeLengthRule(max_length=64)],
    )


class ManualExportAgreementStore(Protocol):
    """Keeps manual export agreements by code."""

    def find(self, code: str) -> ManualExportAgreement | None: ...

    def save(self, item: ManualExportAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualExportAgreement]: ...


@dataclass
class MemoryManualExportAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualExportAgreement]
    order: list[str]

    def find(self, code: str) -> ManualExportAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualExportAgreement) -> None:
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

    def list(self) -> list[ManualExportAgreement]:
        out: list[ManualExportAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_export_agreement_store() -> ManualExportAgreementStore:
    return MemoryManualExportAgreementStore(items={}, order=[])


@dataclass
class CachedManualExportAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualExportAgreementStore
    entries: dict[str, ManualExportAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualExportAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualExportAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualExportAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualExportAgreement]:
        return self.inner.list()


def new_cached_manual_export_agreement_store(
    inner: MemoryManualExportAgreementStore,
    ttl: int,
    clock: Clock,
) -> ManualExportAgreementStore:
    return CachedManualExportAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualExportAgreementQuery:
    """Selects manual export agreements. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualExportAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualExportAgreement]) -> list[ManualExportAgreement]:
        matched: list[ManualExportAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_export_agreements(
    store: ManualExportAgreementStore,
    query: ManualExportAgreementQuery,
) -> list[ManualExportAgreement]:
    return query.apply(store.list())


class ManualExportAgreementAdjuster(Protocol):
    """One step of the manual export agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualExportAgreement, value: float) -> float: ...


@dataclass
class MinimumManualExportAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualExportAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleManualExportAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualExportAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualExportAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualExportAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualExportAgreementEngine:
    """Runs the manual export agreement steps in order and keeps a trace of each."""

    steps: list[ManualExportAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualExportAgreement) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualExportAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_export_agreement_engine() -> ManualExportAgreementEngine:
    return ManualExportAgreementEngine(
        steps=[MinimumManualExportAgreementAdjuster(minimum=39.4), TitleManualExportAgreementAdjuster(factors={"retail": 1.26, "online": 1.12}), RoundingManualExportAgreementAdjuster(step=0.25)],
        trace=[],
        floor=2.0,
        ceiling=52718.9,
    )


def manual_export_agreement_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_manual_export_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_manual_export_agreement_code(code: str) -> str:
    """Puts a manual export agreement code in its canonical MEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MEA-"):
        return clean
    return f"MEA-{clean.replace(' ', '-')}"


def probe_manual_export_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-export-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
