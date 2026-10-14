"""Certification claims: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationClaimStatus(StrEnum):
    """Where a certification claim is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CertificationClaim:
    """The record of a certification claim and its current status."""

    code: str
    title: str
    source: str
    drift: float
    score: float
    grace_days: int
    window_days: int
    status: CertificationClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationClaimStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CertificationClaimStatus) -> bool:
        match self.status:
            case CertificationClaimStatus.CREATED:
                return next_ == CertificationClaimStatus.PUBLISHED
            case CertificationClaimStatus.VALIDATED:
                match next_:
                    case CertificationClaimStatus.PUBLISHED:
                        return True
                return False
            case CertificationClaimStatus.PUBLISHED:
                return next_ == CertificationClaimStatus.RETIRED
        return False

    def move_to(self, next_: CertificationClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'certification claim'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.grace_days) * self.score, 2)

    def copy(self) -> CertificationClaim:
        return CertificationClaim(
            code=self.code,
            title=self.title,
            source=self.source,
            drift=self.drift,
            score=self.score,
            grace_days=self.grace_days,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_certification_claim(code: str, title: str) -> CertificationClaim:
    """Starts a certification claim in status created."""
    return CertificationClaim(
        code=code,
        title=title,
        source="",
        drift=0.0,
        score=0.0,
        grace_days=0,
        window_days=0,
        status=CertificationClaimStatus.CREATED,
    )


class CertificationClaimRule(Protocol):
    """A rule a certification claim must pass. Check returns its problems, or none."""

    def check(self, item: CertificationClaim) -> list[str]: ...


@dataclass
class CertificationClaimCodePrefixRule:
    prefix: str

    def check(self, item: CertificationClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationClaimGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: CertificationClaim) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationClaimCodeLengthRule:
    max_length: int

    def check(self, item: CertificationClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationClaimSourceLengthRule:
    max_length: int

    def check(self, item: CertificationClaim) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationClaimRequiredSourceRule:
    message: str

    def check(self, item: CertificationClaim) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationClaimValidator:
    """Runs every rule of a certification claim."""

    rules: list[CertificationClaimRule]

    def validate(self, item: CertificationClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_claim_validator() -> CertificationClaimValidator:
    return CertificationClaimValidator(
        rules=[CertificationClaimCodePrefixRule(prefix="ACM"), CertificationClaimGraceDaysRangeRule(min=16, max=80), CertificationClaimCodeLengthRule(max_length=80), CertificationClaimSourceLengthRule(max_length=1000), CertificationClaimRequiredSourceRule(message="certification claim needs a value")],
    )


class CertificationClaimStore(Protocol):
    """Keeps certification claims by code."""

    def find(self, code: str) -> CertificationClaim | None: ...

    def save(self, item: CertificationClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationClaim]: ...


@dataclass
class MemoryCertificationClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationClaim]
    order: list[str]

    def find(self, code: str) -> CertificationClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationClaim) -> None:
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

    def list(self) -> list[CertificationClaim]:
        out: list[CertificationClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_claim_store() -> CertificationClaimStore:
    return MemoryCertificationClaimStore(items={}, order=[])


@dataclass
class CachedCertificationClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationClaimStore
    entries: dict[str, CertificationClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationClaim]:
        return self.inner.list()


def new_cached_certification_claim_store(
    inner: MemoryCertificationClaimStore,
    ttl: int,
    clock: Clock,
) -> CertificationClaimStore:
    return CachedCertificationClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationClaimQuery:
    """Selects certification claims. Empty fields match all."""

    source: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationClaim) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationClaim]) -> list[CertificationClaim]:
        matched: list[CertificationClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_claims(
    store: CertificationClaimStore,
    query: CertificationClaimQuery,
) -> list[CertificationClaim]:
    return query.apply(store.list())


class CertificationClaimStep(Protocol):
    """One step of the certification claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationClaim, value: float) -> float: ...


@dataclass
class PercentCertificationClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CertificationClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCertificationClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CertificationClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCertificationClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CertificationClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCertificationClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationClaimScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: CertificationClaim, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class SourceCertificationClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: CertificationClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CertificationClaimEngine:
    """Runs the certification claim steps in order and keeps a trace of each."""

    steps: list[CertificationClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CertificationClaim) -> float:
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

    def evaluate_all(self, items: list[CertificationClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_certification_claim_engine(flags: Registry) -> CertificationClaimEngine:
    return CertificationClaimEngine(
        steps=[PercentCertificationClaimAdjuster(percent=16.4), TieredCertificationClaimAdjuster(bounds=[2565.0, 5499.0, 7443.0, 9292.0], rates=[0.85, 1.1, 1.0, 0.87]), MinimumCertificationClaimAdjuster(minimum=45.2), FlaggedCertificationClaimAdjuster(flags=flags, flag="certification-claim-seasonal", percent=-9.1), CertificationClaimScoreOffsetAdjuster(weight=0.7), SourceCertificationClaimAdjuster(factors={"online": 0.86})],
        trace=[],
        floor=3.1,
        ceiling=55530.9,
    )


@dataclass
class CertificationClaimReport:
    """Totals of certification claims by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_certification_claim_report(
    title: str,
    items: list[CertificationClaim],
    clock: Clock,
) -> CertificationClaimReport:
    groups: dict[str, list[CertificationClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CertificationClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return CertificationClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CertificationClaimWorkflow:
    """Moves certification claims through their life cycle and keeps a journal of what it did."""

    store: CertificationClaimStore
    validator: CertificationClaimValidator
    clock: Clock
    journal: list[str]
    engine: CertificationClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationClaimStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationClaimStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification claim {code} not found")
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


def new_certification_claim_workflow(
    store: CertificationClaimStore,
    clock: Clock,
    flags: Registry,
) -> CertificationClaimWorkflow:
    return CertificationClaimWorkflow(
        store=store,
        validator=default_certification_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_certification_claim_engine(flags),
    )


def normalize_certification_claim_code(code: str) -> str:
    """Puts a certification claim code in its canonical CC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CC-"):
        return clean
    return f"CC-{clean.replace(' ', '-')}"


def merge_certification_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def certification_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
