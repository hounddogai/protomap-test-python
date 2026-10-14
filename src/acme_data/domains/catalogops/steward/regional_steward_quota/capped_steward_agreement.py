"""Capped steward agreements: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.strict_certification_batch.primary_certification_threshold import (
    primary_certification_threshold_weight,
)
from acme_data.domains.catalogops.certification.strict_certification_batch.scheduled_certification_ledger import (
    ScheduledCertificationLedger,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedStewardAgreementStatus(StrEnum):
    """Where a capped steward agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedStewardAgreement:
    """A capped steward agreement as the steward team keeps it."""

    code: str
    name: str
    threshold: float
    attributes: dict[str, str]
    owner_id: str
    locale: str
    contact_email: str
    maximum: float
    capacity: int
    status: CappedStewardAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedStewardAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedStewardAgreementStatus) -> bool:
        match self.status:
            case CappedStewardAgreementStatus.OPEN:
                match next_:
                    case CappedStewardAgreementStatus.IN_REVIEW:
                        return True
                return False
            case CappedStewardAgreementStatus.IN_REVIEW:
                match next_:
                    case CappedStewardAgreementStatus.REOPENED:
                        return True
                return False
            case CappedStewardAgreementStatus.RESOLVED:
                match next_:
                    case CappedStewardAgreementStatus.REOPENED:
                        return True
                return False
            case CappedStewardAgreementStatus.REOPENED:
                return next_ == CappedStewardAgreementStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedStewardAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped steward agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(self.threshold - self.maximum, 2)

    def copy(self) -> CappedStewardAgreement:
        return CappedStewardAgreement(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            attributes=self.attributes,
            owner_id=self.owner_id,
            locale=self.locale,
            contact_email=self.contact_email,
            maximum=self.maximum,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_steward_agreement(code: str, name: str) -> CappedStewardAgreement:
    """Starts a capped steward agreement in status open."""
    return CappedStewardAgreement(
        code=code,
        name=name,
        threshold=0.0,
        attributes={},
        owner_id="",
        locale="",
        contact_email="",
        maximum=0.0,
        capacity=0,
        status=CappedStewardAgreementStatus.OPEN,
    )


class CappedStewardAgreementRule(Protocol):
    """A rule a capped steward agreement must pass. Check returns its problems, or none."""

    def check(self, item: CappedStewardAgreement) -> list[str]: ...


@dataclass
class CappedStewardAgreementCodeLengthRule:
    max_length: int

    def check(self, item: CappedStewardAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedStewardAgreementRequiredLocaleRule:
    message: str

    def check(self, item: CappedStewardAgreement) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedStewardAgreementMaximumRangeRule:
    min: float
    max: float

    def check(self, item: CappedStewardAgreement) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class CappedStewardAgreementCapacityRangeRule:
    min: int
    max: int

    def check(self, item: CappedStewardAgreement) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class CappedStewardAgreementValidator:
    """Runs every rule of a capped steward agreement."""

    rules: list[CappedStewardAgreementRule]

    def validate(self, item: CappedStewardAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedStewardAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedStewardAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_steward_agreement_validator() -> CappedStewardAgreementValidator:
    return CappedStewardAgreementValidator(
        rules=[CappedStewardAgreementCodeLengthRule(max_length=86400), CappedStewardAgreementRequiredLocaleRule(message="capped steward agreement needs a value"), CappedStewardAgreementMaximumRangeRule(min=7.1, max=2789.1), CappedStewardAgreementCapacityRangeRule(min=16, max=1000)],
    )


class CappedStewardAgreementStore(Protocol):
    """Keeps capped steward agreements by code."""

    def find(self, code: str) -> CappedStewardAgreement | None: ...

    def save(self, item: CappedStewardAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedStewardAgreement]: ...


@dataclass
class MemoryCappedStewardAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedStewardAgreement]
    order: list[str]

    def find(self, code: str) -> CappedStewardAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedStewardAgreement) -> None:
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

    def list(self) -> list[CappedStewardAgreement]:
        out: list[CappedStewardAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_steward_agreement_store() -> CappedStewardAgreementStore:
    return MemoryCappedStewardAgreementStore(items={}, order=[])


@dataclass
class CachedCappedStewardAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedStewardAgreementStore
    entries: dict[str, CappedStewardAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedStewardAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedStewardAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedStewardAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedStewardAgreement]:
        return self.inner.list()


def new_cached_capped_steward_agreement_store(
    inner: MemoryCappedStewardAgreementStore,
    ttl: int,
    clock: Clock,
) -> CappedStewardAgreementStore:
    return CachedCappedStewardAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedStewardAgreementQuery:
    """Selects capped steward agreements. Empty fields match all."""

    locale: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedStewardAgreement) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedStewardAgreement]) -> list[CappedStewardAgreement]:
        matched: list[CappedStewardAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_steward_agreements(
    store: CappedStewardAgreementStore,
    query: CappedStewardAgreementQuery,
) -> list[CappedStewardAgreement]:
    return query.apply(store.list())


class CappedStewardAgreementFactor(Protocol):
    """One step of the capped steward agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedStewardAgreement, value: float) -> float: ...


@dataclass
class CappedStewardAgreementCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: CappedStewardAgreement, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class TieredCappedStewardAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedStewardAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocaleCappedStewardAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: CappedStewardAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedStewardAgreementEngine:
    """Runs the capped steward agreement steps in order and keeps a trace of each."""

    steps: list[CappedStewardAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedStewardAgreement) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[CappedStewardAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_steward_agreement_engine() -> CappedStewardAgreementEngine:
    return CappedStewardAgreementEngine(
        steps=[CappedStewardAgreementCapacityOffsetAdjuster(weight=0.27), TieredCappedStewardAgreementAdjuster(bounds=[2783.0, 4259.0, 8945.0], rates=[0.9, 0.9, 0.82]), LocaleCappedStewardAgreementAdjuster(factors={"south": 1.21})],
        trace=[],
        floor=3.1,
        ceiling=35283.9,
    )


@dataclass
class CappedStewardAgreementReport:
    """Totals of capped steward agreements by locale."""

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


def build_capped_steward_agreement_report(
    title: str,
    items: list[CappedStewardAgreement],
    clock: Clock,
) -> CappedStewardAgreementReport:
    groups: dict[str, list[CappedStewardAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedStewardAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return CappedStewardAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedStewardAgreementDesk:
    """Moves capped steward agreements through their life cycle and keeps a journal of what it did."""

    store: CappedStewardAgreementStore
    validator: CappedStewardAgreementValidator
    clock: Clock
    journal: list[str]
    engine: CappedStewardAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped steward agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedStewardAgreementStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped steward agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedStewardAgreementStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped steward agreement {code} not found")
        result = self.engine.compute(item)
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


def new_capped_steward_agreement_desk(
    store: CappedStewardAgreementStore,
    clock: Clock,
) -> CappedStewardAgreementDesk:
    return CappedStewardAgreementDesk(
        store=store,
        validator=default_capped_steward_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_steward_agreement_engine(),
    )


def capped_steward_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_capped_steward_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-steward-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_steward_agreement_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_scheduled_certification_ledgers_for_agreement(
    items: list[ScheduledCertificationLedger],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_capped_steward_agreements_from_ledger(
    items: list[ScheduledCertificationLedger],
) -> list[CappedStewardAgreement]:
    out: list[CappedStewardAgreement] = []
    for item in items:
        derived = new_capped_steward_agreement(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def derive_capped_steward_agreement(item: CappedStewardAgreement) -> float:
    return primary_certification_threshold_weight(1, True)
