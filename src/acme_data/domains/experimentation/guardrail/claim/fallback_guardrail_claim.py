"""Fallback guardrail claims: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackGuardrailClaimStatus(StrEnum):
    """Where a fallback guardrail claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackGuardrailClaim:
    """One fallback guardrail claim, with what the planners need to act on it."""

    code: str
    label: str
    channel: str
    maximum: float
    floor_value: float
    notes: str
    amount: float
    status: FallbackGuardrailClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackGuardrailClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackGuardrailClaimStatus) -> bool:
        match self.status:
            case FallbackGuardrailClaimStatus.NEW:
                match next_:
                    case FallbackGuardrailClaimStatus.DONE | FallbackGuardrailClaimStatus.FAILED:
                        return True
                return False
            case FallbackGuardrailClaimStatus.QUEUED:
                match next_:
                    case FallbackGuardrailClaimStatus.RUNNING | FallbackGuardrailClaimStatus.DONE:
                        return True
                return False
            case FallbackGuardrailClaimStatus.RUNNING:
                return next_ == FallbackGuardrailClaimStatus.FAILED
            case FallbackGuardrailClaimStatus.DONE:
                match next_:
                    case FallbackGuardrailClaimStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackGuardrailClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback guardrail claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback guardrail claim'} {self.code}"

    def net_value(self) -> float:
        return round(self.maximum + self.floor_value, 2)

    def copy(self) -> FallbackGuardrailClaim:
        return FallbackGuardrailClaim(
            code=self.code,
            label=self.label,
            channel=self.channel,
            maximum=self.maximum,
            floor_value=self.floor_value,
            notes=self.notes,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_guardrail_claim(code: str, label: str) -> FallbackGuardrailClaim:
    """Starts a fallback guardrail claim in status new."""
    return FallbackGuardrailClaim(
        code=code,
        label=label,
        channel="",
        maximum=0.0,
        floor_value=0.0,
        notes="",
        amount=0.0,
        status=FallbackGuardrailClaimStatus.NEW,
    )


class FallbackGuardrailClaimRule(Protocol):
    """A rule a fallback guardrail claim must pass. Check returns its problems, or none."""

    def check(self, item: FallbackGuardrailClaim) -> list[str]: ...


@dataclass
class FallbackGuardrailClaimCodeLengthRule:
    max_length: int

    def check(self, item: FallbackGuardrailClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackGuardrailClaimRequiredChannelRule:
    message: str

    def check(self, item: FallbackGuardrailClaim) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackGuardrailClaimAmountRangeRule:
    min: float
    max: float

    def check(self, item: FallbackGuardrailClaim) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackGuardrailClaimRequiredLabelRule:
    message: str

    def check(self, item: FallbackGuardrailClaim) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackGuardrailClaimRequiredCodeRule:
    message: str

    def check(self, item: FallbackGuardrailClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackGuardrailClaimValidator:
    """Runs every rule of a fallback guardrail claim."""

    rules: list[FallbackGuardrailClaimRule]

    def validate(self, item: FallbackGuardrailClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackGuardrailClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackGuardrailClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_guardrail_claim_validator() -> FallbackGuardrailClaimValidator:
    return FallbackGuardrailClaimValidator(
        rules=[FallbackGuardrailClaimCodeLengthRule(max_length=3600), FallbackGuardrailClaimRequiredChannelRule(message="fallback guardrail claim needs an entry"), FallbackGuardrailClaimAmountRangeRule(min=6.1, max=2131.6), FallbackGuardrailClaimRequiredLabelRule(message="fallback guardrail claim needs an entry"), FallbackGuardrailClaimRequiredCodeRule(message="fallback guardrail claim needs an entry")],
    )


class FallbackGuardrailClaimStore(Protocol):
    """Keeps fallback guardrail claims by code."""

    def find(self, code: str) -> FallbackGuardrailClaim | None: ...

    def save(self, item: FallbackGuardrailClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackGuardrailClaim]: ...


@dataclass
class MemoryFallbackGuardrailClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackGuardrailClaim]
    order: list[str]

    def find(self, code: str) -> FallbackGuardrailClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackGuardrailClaim) -> None:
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

    def list(self) -> list[FallbackGuardrailClaim]:
        out: list[FallbackGuardrailClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_guardrail_claim_store() -> FallbackGuardrailClaimStore:
    return MemoryFallbackGuardrailClaimStore(items={}, order=[])


@dataclass
class CachedFallbackGuardrailClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackGuardrailClaimStore
    entries: dict[str, FallbackGuardrailClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackGuardrailClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackGuardrailClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackGuardrailClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackGuardrailClaim]:
        return self.inner.list()


def new_cached_fallback_guardrail_claim_store(
    inner: MemoryFallbackGuardrailClaimStore,
    ttl: int,
    clock: Clock,
) -> FallbackGuardrailClaimStore:
    return CachedFallbackGuardrailClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackGuardrailClaimQuery:
    """Selects fallback guardrail claims. Empty fields match all."""

    channel: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackGuardrailClaim) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackGuardrailClaim]) -> list[FallbackGuardrailClaim]:
        matched: list[FallbackGuardrailClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_guardrail_claims(
    store: FallbackGuardrailClaimStore,
    query: FallbackGuardrailClaimQuery,
) -> list[FallbackGuardrailClaim]:
    return query.apply(store.list())


class FallbackGuardrailClaimAdjuster(Protocol):
    """One step of the fallback guardrail claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackGuardrailClaim, value: float) -> float: ...


@dataclass
class TieredFallbackGuardrailClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackGuardrailClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelFallbackGuardrailClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: FallbackGuardrailClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumFallbackGuardrailClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackGuardrailClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedFallbackGuardrailClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackGuardrailClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentFallbackGuardrailClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackGuardrailClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackGuardrailClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackGuardrailClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackGuardrailClaimEngine:
    """Runs the fallback guardrail claim steps in order and keeps a trace of each."""

    steps: list[FallbackGuardrailClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackGuardrailClaim) -> float:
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

    def evaluate_all(self, items: list[FallbackGuardrailClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_guardrail_claim_engine(flags: Registry) -> FallbackGuardrailClaimEngine:
    return FallbackGuardrailClaimEngine(
        steps=[TieredFallbackGuardrailClaimAdjuster(bounds=[3070.0, 8042.0], rates=[0.95, 0.9]), ChannelFallbackGuardrailClaimAdjuster(factors={"west": 1.2}), MinimumFallbackGuardrailClaimAdjuster(minimum=25.7), FlaggedFallbackGuardrailClaimAdjuster(flags=flags, flag="fallback-guardrail-claim-weighted", percent=-3.8), PercentFallbackGuardrailClaimAdjuster(percent=10.5), RoundingFallbackGuardrailClaimAdjuster(step=0.25)],
        trace=[],
        floor=2.0,
        ceiling=42576.4,
    )


@dataclass
class FallbackGuardrailClaimReport:
    """Totals of fallback guardrail claims by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_fallback_guardrail_claim_report(
    title: str,
    items: list[FallbackGuardrailClaim],
    clock: Clock,
) -> FallbackGuardrailClaimReport:
    groups: dict[str, list[FallbackGuardrailClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackGuardrailClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return FallbackGuardrailClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackGuardrailClaimManager:
    """Moves fallback guardrail claims through their life cycle and keeps a journal of what it did."""

    store: FallbackGuardrailClaimStore
    validator: FallbackGuardrailClaimValidator
    clock: Clock
    journal: list[str]
    engine: FallbackGuardrailClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback guardrail claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackGuardrailClaimStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback guardrail claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackGuardrailClaimStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback guardrail claim {code} not found")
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


def new_fallback_guardrail_claim_manager(
    store: FallbackGuardrailClaimStore,
    clock: Clock,
    flags: Registry,
) -> FallbackGuardrailClaimManager:
    return FallbackGuardrailClaimManager(
        store=store,
        validator=default_fallback_guardrail_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_guardrail_claim_engine(flags),
    )


def fallback_guardrail_claim_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_fallback_guardrail_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-guardrail-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
