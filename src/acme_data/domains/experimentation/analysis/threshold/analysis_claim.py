"""Analysis claims: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AnalysisClaimStatus(StrEnum):
    """Where a analysis claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AnalysisClaim:
    """A analysis claim. Its code is unique within a tenant."""

    code: str
    title: str
    pinned: bool
    weight: float
    summary: str
    status: AnalysisClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AnalysisClaimStatus) -> bool:
        match self.status:
            case AnalysisClaimStatus.REQUESTED:
                return next_ == AnalysisClaimStatus.GRANTED or next_ == AnalysisClaimStatus.REVOKED
            case AnalysisClaimStatus.GRANTED:
                match next_:
                    case AnalysisClaimStatus.REVOKED | AnalysisClaimStatus.EXPIRED:
                        return True
                return False
            case AnalysisClaimStatus.REVOKED:
                match next_:
                    case AnalysisClaimStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> AnalysisClaim:
        return AnalysisClaim(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            weight=self.weight,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_analysis_claim(code: str, title: str) -> AnalysisClaim:
    """Starts a analysis claim in status requested."""
    return AnalysisClaim(
        code=code,
        title=title,
        pinned=False,
        weight=0.0,
        summary="",
        status=AnalysisClaimStatus.REQUESTED,
    )


class AnalysisClaimRule(Protocol):
    """A rule a analysis claim must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisClaim) -> list[str]: ...


@dataclass
class AnalysisClaimPinnedGuardRule:
    limit: float

    def check(self, item: AnalysisClaim) -> list[str]:
        if item.pinned and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while pinned"]
        return []


@dataclass
class AnalysisClaimWeightRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisClaim) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class AnalysisClaimRequiredSummaryRule:
    message: str

    def check(self, item: AnalysisClaim) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisClaimRequiredCodeRule:
    message: str

    def check(self, item: AnalysisClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisClaimCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisClaimValidator:
    """Runs every rule of a analysis claim."""

    rules: list[AnalysisClaimRule]

    def validate(self, item: AnalysisClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_claim_validator() -> AnalysisClaimValidator:
    return AnalysisClaimValidator(
        rules=[AnalysisClaimPinnedGuardRule(limit=4.3), AnalysisClaimWeightRangeRule(min=9.7, max=4777.4), AnalysisClaimRequiredSummaryRule(message="analysis claim needs a value"), AnalysisClaimRequiredCodeRule(message="analysis claim needs an entry"), AnalysisClaimCodeLengthRule(max_length=255)],
    )


class AnalysisClaimStore(Protocol):
    """Keeps analysis claims by code."""

    def find(self, code: str) -> AnalysisClaim | None: ...

    def save(self, item: AnalysisClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisClaim]: ...


@dataclass
class MemoryAnalysisClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisClaim]
    order: list[str]

    def find(self, code: str) -> AnalysisClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisClaim) -> None:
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

    def list(self) -> list[AnalysisClaim]:
        out: list[AnalysisClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_claim_store() -> AnalysisClaimStore:
    return MemoryAnalysisClaimStore(items={}, order=[])


@dataclass
class CachedAnalysisClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisClaimStore
    entries: dict[str, AnalysisClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisClaim]:
        return self.inner.list()


def new_cached_analysis_claim_store(inner: MemoryAnalysisClaimStore, ttl: int, clock: Clock) -> AnalysisClaimStore:
    return CachedAnalysisClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisClaimQuery:
    """Selects analysis claims. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisClaim]) -> list[AnalysisClaim]:
        matched: list[AnalysisClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_claims(store: AnalysisClaimStore, query: AnalysisClaimQuery) -> list[AnalysisClaim]:
    return query.apply(store.list())


class AnalysisClaimFactor(Protocol):
    """One step of the analysis claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisClaim, value: float) -> float: ...


@dataclass
class AnalysisClaimWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: AnalysisClaim, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class TitleAnalysisClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AnalysisClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAnalysisClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AnalysisClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAnalysisClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAnalysisClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AnalysisClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAnalysisClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AnalysisClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AnalysisClaimEngine:
    """Runs the analysis claim steps in order and keeps a trace of each."""

    steps: list[AnalysisClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AnalysisClaim) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AnalysisClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_analysis_claim_engine(flags: Registry) -> AnalysisClaimEngine:
    return AnalysisClaimEngine(
        steps=[AnalysisClaimWeightOffsetAdjuster(weight=0.14), TitleAnalysisClaimAdjuster(factors={"central": 0.9, "east": 0.85, "retail": 1.22}), CapAnalysisClaimAdjuster(cap=9305.0), PercentAnalysisClaimAdjuster(percent=-13.1), RoundingAnalysisClaimAdjuster(step=5.0), FlaggedAnalysisClaimAdjuster(flags=flags, flag="analysis-claim-pending", percent=-6.1)],
        trace=[],
        floor=2.1,
        ceiling=31018.8,
    )


@dataclass
class AnalysisClaimReport:
    """Totals of analysis claims by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_analysis_claim_report(title: str, items: list[AnalysisClaim], clock: Clock) -> AnalysisClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AnalysisClaimManager:
    """Moves analysis claims through their life cycle and keeps a journal of what it did."""

    store: AnalysisClaimStore
    validator: AnalysisClaimValidator
    clock: Clock
    journal: list[str]
    engine: AnalysisClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisClaimStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisClaimStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis claim {code} not found")
        result = self.engine.compute(item)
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


def new_analysis_claim_manager(store: AnalysisClaimStore, clock: Clock, flags: Registry) -> AnalysisClaimManager:
    return AnalysisClaimManager(
        store=store,
        validator=default_analysis_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_analysis_claim_engine(flags),
    )


def analysis_claim_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_analysis_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
