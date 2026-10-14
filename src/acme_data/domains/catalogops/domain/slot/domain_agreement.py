"""Domain agreements: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DomainAgreementStatus(StrEnum):
    """Where a domain agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DomainAgreement:
    """A domain agreement. Its code is unique within a tenant."""

    code: str
    label: str
    drift: float
    weight: float
    watermark: int
    contact_email: str
    attempts: int
    phone: str
    batch_size: int
    status: DomainAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DomainAgreementStatus) -> bool:
        match self.status:
            case DomainAgreementStatus.NEW:
                return next_ == DomainAgreementStatus.DONE
            case DomainAgreementStatus.QUEUED:
                return next_ == DomainAgreementStatus.DONE
            case DomainAgreementStatus.RUNNING:
                match next_:
                    case DomainAgreementStatus.DONE | DomainAgreementStatus.FAILED:
                        return True
                return False
            case DomainAgreementStatus.DONE:
                match next_:
                    case DomainAgreementStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_value(self) -> float:
        return round(float(self.watermark) - float(self.attempts), 2)

    def copy(self) -> DomainAgreement:
        return DomainAgreement(
            code=self.code,
            label=self.label,
            drift=self.drift,
            weight=self.weight,
            watermark=self.watermark,
            contact_email=self.contact_email,
            attempts=self.attempts,
            phone=self.phone,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_domain_agreement(code: str, label: str) -> DomainAgreement:
    """Starts a domain agreement in status new."""
    return DomainAgreement(
        code=code,
        label=label,
        drift=0.0,
        weight=0.0,
        watermark=0,
        contact_email="",
        attempts=0,
        phone="",
        batch_size=0,
        status=DomainAgreementStatus.NEW,
    )


class DomainAgreementRule(Protocol):
    """A rule a domain agreement must pass. Check returns its problems, or none."""

    def check(self, item: DomainAgreement) -> list[str]: ...


@dataclass
class DomainAgreementDriftRangeRule:
    min: float
    max: float

    def check(self, item: DomainAgreement) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class DomainAgreementPhoneLengthRule:
    max_length: int

    def check(self, item: DomainAgreement) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainAgreementRequiredCodeRule:
    message: str

    def check(self, item: DomainAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainAgreementValidator:
    """Runs every rule of a domain agreement."""

    rules: list[DomainAgreementRule]

    def validate(self, item: DomainAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_agreement_validator() -> DomainAgreementValidator:
    return DomainAgreementValidator(
        rules=[DomainAgreementDriftRangeRule(min=2.4, max=3489.3), DomainAgreementPhoneLengthRule(max_length=255), DomainAgreementRequiredCodeRule(message="domain agreement needs an entry")],
    )


class DomainAgreementStore(Protocol):
    """Keeps domain agreements by code."""

    def find(self, code: str) -> DomainAgreement | None: ...

    def save(self, item: DomainAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainAgreement]: ...


@dataclass
class MemoryDomainAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainAgreement]
    order: list[str]

    def find(self, code: str) -> DomainAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainAgreement) -> None:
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

    def list(self) -> list[DomainAgreement]:
        out: list[DomainAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_agreement_store() -> DomainAgreementStore:
    return MemoryDomainAgreementStore(items={}, order=[])


@dataclass
class CachedDomainAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainAgreementStore
    entries: dict[str, DomainAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainAgreement]:
        return self.inner.list()


def new_cached_domain_agreement_store(
    inner: MemoryDomainAgreementStore,
    ttl: int,
    clock: Clock,
) -> DomainAgreementStore:
    return CachedDomainAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainAgreementQuery:
    """Selects domain agreements. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: DomainAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainAgreement]) -> list[DomainAgreement]:
        matched: list[DomainAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_agreements(store: DomainAgreementStore, query: DomainAgreementQuery) -> list[DomainAgreement]:
    return query.apply(store.list())


class DomainAgreementModifier(Protocol):
    """One step of the domain agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainAgreement, value: float) -> float: ...


@dataclass
class DomainAgreementWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: DomainAgreement, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentDomainAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDomainAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDomainAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDomainAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DomainAgreementEngine:
    """Runs the domain agreement steps in order and keeps a trace of each."""

    steps: list[DomainAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DomainAgreement) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[DomainAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_domain_agreement_engine() -> DomainAgreementEngine:
    return DomainAgreementEngine(
        steps=[DomainAgreementWeightOffsetAdjuster(weight=0.47), PercentDomainAgreementAdjuster(percent=20.5), RoundingDomainAgreementAdjuster(step=0.25), TieredDomainAgreementAdjuster(bounds=[1005.0, 4926.0], rates=[0.92, 0.88]), MinimumDomainAgreementAdjuster(minimum=6.9)],
        trace=[],
        floor=3.9,
        ceiling=5221.1,
    )


@dataclass
class DomainAgreementReport:
    """Totals of domain agreements by label."""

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


def build_domain_agreement_report(title: str, items: list[DomainAgreement], clock: Clock) -> DomainAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return DomainAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DomainAgreementManager:
    """Moves domain agreements through their life cycle and keeps a journal of what it did."""

    store: DomainAgreementStore
    validator: DomainAgreementValidator
    clock: Clock
    journal: list[str]
    engine: DomainAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainAgreementStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainAgreementStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain agreement {code} not found")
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


def new_domain_agreement_manager(store: DomainAgreementStore, clock: Clock) -> DomainAgreementManager:
    return DomainAgreementManager(
        store=store,
        validator=default_domain_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_domain_agreement_engine(),
    )


def normalize_domain_agreement_code(code: str) -> str:
    """Puts a domain agreement code in its canonical DA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DA-"):
        return clean
    return f"DA-{clean.replace(' ', '-')}"


def domain_agreement_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def domain_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51763.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51763.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_domain_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("domain-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
