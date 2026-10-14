"""Dead letter claims: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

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


class DeadLetterClaimStatus(StrEnum):
    """Where a dead letter claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DeadLetterClaim:
    """A dead letter claim as the dead letter team keeps it."""

    code: str
    label: str
    phone: str
    retries: int
    duration_minutes: int
    capacity: int
    budget: float
    row_count: int
    external_ref: str
    column: str
    segment: str
    status: DeadLetterClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterClaimStatus) -> bool:
        match self.status:
            case DeadLetterClaimStatus.IDLE:
                return next_ == DeadLetterClaimStatus.WARMING
            case DeadLetterClaimStatus.WARMING:
                match next_:
                    case DeadLetterClaimStatus.READY | DeadLetterClaimStatus.DRAINING:
                        return True
                return False
            case DeadLetterClaimStatus.READY:
                match next_:
                    case DeadLetterClaimStatus.DRAINING:
                        return True
                return False
            case DeadLetterClaimStatus.DRAINING:
                return next_ == DeadLetterClaimStatus.STOPPED
        return False

    def move_to(self, next_: DeadLetterClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_exposure(self) -> float:
        return round(float(self.retries) + float(self.capacity), 2)

    def copy(self) -> DeadLetterClaim:
        return DeadLetterClaim(
            code=self.code,
            label=self.label,
            phone=self.phone,
            retries=self.retries,
            duration_minutes=self.duration_minutes,
            capacity=self.capacity,
            budget=self.budget,
            row_count=self.row_count,
            external_ref=self.external_ref,
            column=self.column,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_dead_letter_claim(code: str, label: str) -> DeadLetterClaim:
    """Starts a dead letter claim in status idle."""
    return DeadLetterClaim(
        code=code,
        label=label,
        phone="",
        retries=0,
        duration_minutes=0,
        capacity=0,
        budget=0.0,
        row_count=0,
        external_ref="",
        column="",
        segment="",
        status=DeadLetterClaimStatus.IDLE,
    )


class DeadLetterClaimRule(Protocol):
    """A rule a dead letter claim must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterClaim) -> list[str]: ...


@dataclass
class DeadLetterClaimBudgetRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterClaim) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterClaimExternalRefLengthRule:
    max_length: int

    def check(self, item: DeadLetterClaim) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterClaimCapacityRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterClaim) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterClaimCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterClaimValidator:
    """Runs every rule of a dead letter claim."""

    rules: list[DeadLetterClaimRule]

    def validate(self, item: DeadLetterClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_claim_validator() -> DeadLetterClaimValidator:
    return DeadLetterClaimValidator(
        rules=[DeadLetterClaimBudgetRangeRule(min=4.0, max=3333.3), DeadLetterClaimExternalRefLengthRule(max_length=86400), DeadLetterClaimCapacityRangeRule(min=255, max=86400), DeadLetterClaimCodePrefixRule(prefix="Q")],
    )


class DeadLetterClaimStore(Protocol):
    """Keeps dead letter claims by code."""

    def find(self, code: str) -> DeadLetterClaim | None: ...

    def save(self, item: DeadLetterClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterClaim]: ...


@dataclass
class MemoryDeadLetterClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterClaim]
    order: list[str]

    def find(self, code: str) -> DeadLetterClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterClaim) -> None:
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

    def list(self) -> list[DeadLetterClaim]:
        out: list[DeadLetterClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_claim_store() -> DeadLetterClaimStore:
    return MemoryDeadLetterClaimStore(items={}, order=[])


@dataclass
class CachedDeadLetterClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterClaimStore
    entries: dict[str, DeadLetterClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterClaim]:
        return self.inner.list()


def new_cached_dead_letter_claim_store(
    inner: MemoryDeadLetterClaimStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterClaimStore:
    return CachedDeadLetterClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterClaimQuery:
    """Selects dead letter claims. Empty fields match all."""

    segment: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterClaim) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterClaim]) -> list[DeadLetterClaim]:
        matched: list[DeadLetterClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_claims(store: DeadLetterClaimStore, query: DeadLetterClaimQuery) -> list[DeadLetterClaim]:
    return query.apply(store.list())


class DeadLetterClaimAdjuster(Protocol):
    """One step of the dead letter claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterClaim, value: float) -> float: ...


@dataclass
class MinimumDeadLetterClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDeadLetterClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDeadLetterClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentDeadLetterClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: DeadLetterClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DeadLetterClaimEngine:
    """Runs the dead letter claim steps in order and keeps a trace of each."""

    steps: list[DeadLetterClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeadLetterClaim) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[DeadLetterClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_dead_letter_claim_engine(flags: Registry) -> DeadLetterClaimEngine:
    return DeadLetterClaimEngine(
        steps=[MinimumDeadLetterClaimAdjuster(minimum=38.9), FlaggedDeadLetterClaimAdjuster(flags=flags, flag="dead-letter-claim-regional", percent=8.1), CapDeadLetterClaimAdjuster(cap=34631.0), SegmentDeadLetterClaimAdjuster(factors={"north": 0.72, "online": 0.83, "east": 0.92})],
        trace=[],
        floor=1.3,
        ceiling=90982.1,
    )


@dataclass
class DeadLetterClaimReport:
    """Totals of dead letter claims by segment."""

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


def build_dead_letter_claim_report(title: str, items: list[DeadLetterClaim], clock: Clock) -> DeadLetterClaimReport:
    groups: dict[str, list[DeadLetterClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeadLetterClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return DeadLetterClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeadLetterClaimWorkflow:
    """Moves dead letter claims through their life cycle and keeps a journal of what it did."""

    store: DeadLetterClaimStore
    validator: DeadLetterClaimValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterClaimStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterClaimStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter claim {code} not found")
        result = self.engine.evaluate(item)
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


def new_dead_letter_claim_workflow(
    store: DeadLetterClaimStore,
    clock: Clock,
    flags: Registry,
) -> DeadLetterClaimWorkflow:
    return DeadLetterClaimWorkflow(
        store=store,
        validator=default_dead_letter_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_claim_engine(flags),
    )


def probe_dead_letter_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_dead_letter_claim_code(code: str) -> str:
    """Puts a dead letter claim code in its canonical DLC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLC-"):
        return clean
    return f"DLC-{clean.replace(' ', '-')}"


def dead_letter_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5504.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5504.0:
            break
        spent += amount
        accepted += 1
    return accepted


def dead_letter_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
