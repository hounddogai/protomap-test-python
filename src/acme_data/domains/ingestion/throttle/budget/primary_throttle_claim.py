"""Primary throttle claims: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryThrottleClaimStatus(StrEnum):
    """Where a primary throttle claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryThrottleClaim:
    """One primary throttle claim, with what the planners need to act on it."""

    code: str
    title: str
    bytes_scanned: int
    segment: str
    unit: str
    drift: float
    region: str
    feature_name: str
    window_days: int
    notes: str
    status: PrimaryThrottleClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryThrottleClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryThrottleClaimStatus) -> bool:
        match self.status:
            case PrimaryThrottleClaimStatus.OPEN:
                return next_ == PrimaryThrottleClaimStatus.IN_REVIEW or next_ == PrimaryThrottleClaimStatus.ARCHIVED
            case PrimaryThrottleClaimStatus.IN_REVIEW:
                match next_:
                    case PrimaryThrottleClaimStatus.REOPENED | PrimaryThrottleClaimStatus.ARCHIVED:
                        return True
                return False
            case PrimaryThrottleClaimStatus.RESOLVED:
                match next_:
                    case PrimaryThrottleClaimStatus.REOPENED | PrimaryThrottleClaimStatus.ARCHIVED:
                        return True
                return False
            case PrimaryThrottleClaimStatus.REOPENED:
                return next_ == PrimaryThrottleClaimStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryThrottleClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary throttle claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary throttle claim'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.bytes_scanned) - float(self.window_days), 2)

    def copy(self) -> PrimaryThrottleClaim:
        return PrimaryThrottleClaim(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            segment=self.segment,
            unit=self.unit,
            drift=self.drift,
            region=self.region,
            feature_name=self.feature_name,
            window_days=self.window_days,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_throttle_claim(code: str, title: str) -> PrimaryThrottleClaim:
    """Starts a primary throttle claim in status open."""
    return PrimaryThrottleClaim(
        code=code,
        title=title,
        bytes_scanned=0,
        segment="",
        unit="",
        drift=0.0,
        region="",
        feature_name="",
        window_days=0,
        notes="",
        status=PrimaryThrottleClaimStatus.OPEN,
    )


class PrimaryThrottleClaimRule(Protocol):
    """A rule a primary throttle claim must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryThrottleClaim) -> list[str]: ...


@dataclass
class PrimaryThrottleClaimRequiredTitleRule:
    message: str

    def check(self, item: PrimaryThrottleClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryThrottleClaimBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryThrottleClaim) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class PrimaryThrottleClaimCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryThrottleClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryThrottleClaimValidator:
    """Runs every rule of a primary throttle claim."""

    rules: list[PrimaryThrottleClaimRule]

    def validate(self, item: PrimaryThrottleClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryThrottleClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryThrottleClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_throttle_claim_validator() -> PrimaryThrottleClaimValidator:
    return PrimaryThrottleClaimValidator(
        rules=[PrimaryThrottleClaimRequiredTitleRule(message="primary throttle claim needs an entry"), PrimaryThrottleClaimBytesScannedRangeRule(min=3600, max=3600), PrimaryThrottleClaimCodePrefixRule(prefix="ACM")],
    )


class PrimaryThrottleClaimStore(Protocol):
    """Keeps primary throttle claims by code."""

    def find(self, code: str) -> PrimaryThrottleClaim | None: ...

    def save(self, item: PrimaryThrottleClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryThrottleClaim]: ...


@dataclass
class MemoryPrimaryThrottleClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryThrottleClaim]
    order: list[str]

    def find(self, code: str) -> PrimaryThrottleClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryThrottleClaim) -> None:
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

    def list(self) -> list[PrimaryThrottleClaim]:
        out: list[PrimaryThrottleClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_throttle_claim_store() -> PrimaryThrottleClaimStore:
    return MemoryPrimaryThrottleClaimStore(items={}, order=[])


@dataclass
class CachedPrimaryThrottleClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryThrottleClaimStore
    entries: dict[str, PrimaryThrottleClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryThrottleClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryThrottleClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryThrottleClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryThrottleClaim]:
        return self.inner.list()


def new_cached_primary_throttle_claim_store(
    inner: MemoryPrimaryThrottleClaimStore,
    ttl: int,
    clock: Clock,
) -> PrimaryThrottleClaimStore:
    return CachedPrimaryThrottleClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryThrottleClaimQuery:
    """Selects primary throttle claims. Empty fields match all."""

    segment: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryThrottleClaim) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryThrottleClaim]) -> list[PrimaryThrottleClaim]:
        matched: list[PrimaryThrottleClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_throttle_claims(
    store: PrimaryThrottleClaimStore,
    query: PrimaryThrottleClaimQuery,
) -> list[PrimaryThrottleClaim]:
    return query.apply(store.list())


class PrimaryThrottleClaimAdjuster(Protocol):
    """One step of the primary throttle claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryThrottleClaim, value: float) -> float: ...


@dataclass
class TieredPrimaryThrottleClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryThrottleClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPrimaryThrottleClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryThrottleClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryThrottleClaimBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: PrimaryThrottleClaim, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class PrimaryThrottleClaimEngine:
    """Runs the primary throttle claim steps in order and keeps a trace of each."""

    steps: list[PrimaryThrottleClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryThrottleClaim) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[PrimaryThrottleClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_throttle_claim_engine() -> PrimaryThrottleClaimEngine:
    return PrimaryThrottleClaimEngine(
        steps=[TieredPrimaryThrottleClaimAdjuster(bounds=[2974.0, 4607.0], rates=[0.97, 0.93]), CapPrimaryThrottleClaimAdjuster(cap=31518.0), PrimaryThrottleClaimBytesScannedOffsetAdjuster(weight=1.69)],
        trace=[],
        floor=4.3,
        ceiling=1006.0,
    )


@dataclass
class PrimaryThrottleClaimReport:
    """Totals of primary throttle claims by segment."""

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


def build_primary_throttle_claim_report(
    title: str,
    items: list[PrimaryThrottleClaim],
    clock: Clock,
) -> PrimaryThrottleClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryThrottleClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryThrottleClaimDesk:
    """Moves primary throttle claims through their life cycle and keeps a journal of what it did."""

    store: PrimaryThrottleClaimStore
    validator: PrimaryThrottleClaimValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryThrottleClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary throttle claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryThrottleClaimStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary throttle claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryThrottleClaimStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary throttle claim {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_primary_throttle_claim_desk(store: PrimaryThrottleClaimStore, clock: Clock) -> PrimaryThrottleClaimDesk:
    return PrimaryThrottleClaimDesk(
        store=store,
        validator=default_primary_throttle_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_throttle_claim_engine(),
    )


def probe_primary_throttle_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-throttle-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_throttle_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
