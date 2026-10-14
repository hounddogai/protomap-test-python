"""Capped access request agreements: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedAccessRequestAgreementStatus(StrEnum):
    """Where a capped access request agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedAccessRequestAgreement:
    """One capped access request agreement, with what the planners need to act on it."""

    code: str
    label: str
    rate: float
    pinned: bool
    job_id: str
    batch_size: int
    status: CappedAccessRequestAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAccessRequestAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedAccessRequestAgreementStatus) -> bool:
        match self.status:
            case CappedAccessRequestAgreementStatus.DRAFT:
                return next_ == CappedAccessRequestAgreementStatus.ACTIVE or next_ == CappedAccessRequestAgreementStatus.SUSPENDED
            case CappedAccessRequestAgreementStatus.PENDING:
                match next_:
                    case CappedAccessRequestAgreementStatus.SUSPENDED | CappedAccessRequestAgreementStatus.CLOSED:
                        return True
                return False
            case CappedAccessRequestAgreementStatus.ACTIVE:
                match next_:
                    case CappedAccessRequestAgreementStatus.CLOSED:
                        return True
                return False
            case CappedAccessRequestAgreementStatus.SUSPENDED:
                return next_ == CappedAccessRequestAgreementStatus.CLOSED
        return False

    def move_to(self, next_: CappedAccessRequestAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped access request agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_volume(self) -> float:
        return round(float(self.batch_size) - self.rate, 2)

    def copy(self) -> CappedAccessRequestAgreement:
        return CappedAccessRequestAgreement(
            code=self.code,
            label=self.label,
            rate=self.rate,
            pinned=self.pinned,
            job_id=self.job_id,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_access_request_agreement(code: str, label: str) -> CappedAccessRequestAgreement:
    """Starts a capped access request agreement in status draft."""
    return CappedAccessRequestAgreement(
        code=code,
        label=label,
        rate=0.0,
        pinned=False,
        job_id="",
        batch_size=0,
        status=CappedAccessRequestAgreementStatus.DRAFT,
    )


class CappedAccessRequestAgreementRule(Protocol):
    """A rule a capped access request agreement must pass. Check returns its problems, or none."""

    def check(self, item: CappedAccessRequestAgreement) -> list[str]: ...


@dataclass
class CappedAccessRequestAgreementRequiredCodeRule:
    message: str

    def check(self, item: CappedAccessRequestAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedAccessRequestAgreementRequiredLabelRule:
    message: str

    def check(self, item: CappedAccessRequestAgreement) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedAccessRequestAgreementAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: CappedAccessRequestAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is too long"]
        return []


@dataclass
class CappedAccessRequestAgreementCodeLengthRule:
    max_length: int

    def check(self, item: CappedAccessRequestAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedAccessRequestAgreementBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: CappedAccessRequestAgreement) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedAccessRequestAgreementPinnedGuardRule:
    limit: float

    def check(self, item: CappedAccessRequestAgreement) -> list[str]:
        if item.pinned and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while pinned"]
        return []


@dataclass
class CappedAccessRequestAgreementValidator:
    """Runs every rule of a capped access request agreement."""

    rules: list[CappedAccessRequestAgreementRule]

    def validate(self, item: CappedAccessRequestAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedAccessRequestAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedAccessRequestAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_access_request_agreement_validator() -> CappedAccessRequestAgreementValidator:
    return CappedAccessRequestAgreementValidator(
        rules=[CappedAccessRequestAgreementRequiredCodeRule(message="capped access request agreement needs an entry"), CappedAccessRequestAgreementRequiredLabelRule(message="capped access request agreement needs an entry"), CappedAccessRequestAgreementAllowedJobIdRule(allowed=[]), CappedAccessRequestAgreementCodeLengthRule(max_length=80), CappedAccessRequestAgreementBatchSizeRangeRule(min=120, max=1000), CappedAccessRequestAgreementPinnedGuardRule(limit=1.6)],
    )


class CappedAccessRequestAgreementStore(Protocol):
    """Keeps capped access request agreements by code."""

    def find(self, code: str) -> CappedAccessRequestAgreement | None: ...

    def save(self, item: CappedAccessRequestAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedAccessRequestAgreement]: ...


@dataclass
class MemoryCappedAccessRequestAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedAccessRequestAgreement]
    order: list[str]

    def find(self, code: str) -> CappedAccessRequestAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedAccessRequestAgreement) -> None:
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

    def list(self) -> list[CappedAccessRequestAgreement]:
        out: list[CappedAccessRequestAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_access_request_agreement_store() -> CappedAccessRequestAgreementStore:
    return MemoryCappedAccessRequestAgreementStore(items={}, order=[])


@dataclass
class CachedCappedAccessRequestAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedAccessRequestAgreementStore
    entries: dict[str, CappedAccessRequestAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedAccessRequestAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedAccessRequestAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedAccessRequestAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedAccessRequestAgreement]:
        return self.inner.list()


def new_cached_capped_access_request_agreement_store(
    inner: MemoryCappedAccessRequestAgreementStore,
    ttl: int,
    clock: Clock,
) -> CappedAccessRequestAgreementStore:
    return CachedCappedAccessRequestAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedAccessRequestAgreementQuery:
    """Selects capped access request agreements. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedAccessRequestAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedAccessRequestAgreement]) -> list[CappedAccessRequestAgreement]:
        matched: list[CappedAccessRequestAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_access_request_agreements(
    store: CappedAccessRequestAgreementStore,
    query: CappedAccessRequestAgreementQuery,
) -> list[CappedAccessRequestAgreement]:
    return query.apply(store.list())


class CappedAccessRequestAgreementModifier(Protocol):
    """One step of the capped access request agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedAccessRequestAgreement, value: float) -> float: ...


@dataclass
class TieredCappedAccessRequestAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedAccessRequestAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCappedAccessRequestAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedAccessRequestAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCappedAccessRequestAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedAccessRequestAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCappedAccessRequestAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedAccessRequestAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedAccessRequestAgreementEngine:
    """Runs the capped access request agreement steps in order and keeps a trace of each."""

    steps: list[CappedAccessRequestAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedAccessRequestAgreement) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedAccessRequestAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_access_request_agreement_engine() -> CappedAccessRequestAgreementEngine:
    return CappedAccessRequestAgreementEngine(
        steps=[TieredCappedAccessRequestAgreementAdjuster(bounds=[2905.0, 7603.0, 7791.0, 8480.0], rates=[1.14, 0.85, 0.83, 1.09]), MinimumCappedAccessRequestAgreementAdjuster(minimum=41.2), CapCappedAccessRequestAgreementAdjuster(cap=9246.0), PercentCappedAccessRequestAgreementAdjuster(percent=-10.5)],
        trace=[],
        floor=3.2,
        ceiling=6608.1,
    )


@dataclass
class CappedAccessRequestAgreementReport:
    """Totals of capped access request agreements by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_capped_access_request_agreement_report(
    title: str,
    items: list[CappedAccessRequestAgreement],
    clock: Clock,
) -> CappedAccessRequestAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return CappedAccessRequestAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedAccessRequestAgreementDesk:
    """Moves capped access request agreements through their life cycle and keeps a journal of what it did."""

    store: CappedAccessRequestAgreementStore
    validator: CappedAccessRequestAgreementValidator
    clock: Clock
    journal: list[str]
    engine: CappedAccessRequestAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped access request agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedAccessRequestAgreementStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped access request agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedAccessRequestAgreementStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped access request agreement {code} not found")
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


def new_capped_access_request_agreement_desk(
    store: CappedAccessRequestAgreementStore,
    clock: Clock,
) -> CappedAccessRequestAgreementDesk:
    return CappedAccessRequestAgreementDesk(
        store=store,
        validator=default_capped_access_request_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_access_request_agreement_engine(),
    )


def capped_access_request_agreement_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_capped_access_request_agreement(score: float) -> str:
    """Names the band a capped access request agreement score falls in."""
    if score < 36.0:
        return "watch"
    if score < 85.7:
        return "elevated"
    return "ok"


def capped_access_request_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
