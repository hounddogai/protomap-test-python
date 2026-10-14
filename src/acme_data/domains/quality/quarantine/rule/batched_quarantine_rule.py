"""Batched quarantine rules: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedQuarantineRuleStatus(StrEnum):
    """Where a batched quarantine rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedQuarantineRule:
    """One batched quarantine rule, with what the planners need to act on it."""

    code: str
    name: str
    discount: float
    ratio: float
    description: str
    retries: int
    partition: str
    duration_minutes: int
    model_id: str
    limit: int
    status: BatchedQuarantineRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedQuarantineRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedQuarantineRuleStatus) -> bool:
        match self.status:
            case BatchedQuarantineRuleStatus.PROPOSED:
                match next_:
                    case BatchedQuarantineRuleStatus.APPROVED:
                        return True
                return False
            case BatchedQuarantineRuleStatus.APPROVED:
                return next_ == BatchedQuarantineRuleStatus.REJECTED or next_ == BatchedQuarantineRuleStatus.WITHDRAWN
            case BatchedQuarantineRuleStatus.REJECTED:
                return next_ == BatchedQuarantineRuleStatus.WITHDRAWN
        return False

    def move_to(self, next_: BatchedQuarantineRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched quarantine rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched quarantine rule'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.retries) * float(self.limit), 2)

    def copy(self) -> BatchedQuarantineRule:
        return BatchedQuarantineRule(
            code=self.code,
            name=self.name,
            discount=self.discount,
            ratio=self.ratio,
            description=self.description,
            retries=self.retries,
            partition=self.partition,
            duration_minutes=self.duration_minutes,
            model_id=self.model_id,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_quarantine_rule(code: str, name: str) -> BatchedQuarantineRule:
    """Starts a batched quarantine rule in status proposed."""
    return BatchedQuarantineRule(
        code=code,
        name=name,
        discount=0.0,
        ratio=0.0,
        description="",
        retries=0,
        partition="",
        duration_minutes=0,
        model_id="",
        limit=0,
        status=BatchedQuarantineRuleStatus.PROPOSED,
    )


class BatchedQuarantineRuleRule(Protocol):
    """A rule a batched quarantine rule must pass. Check returns its problems, or none."""

    def check(self, item: BatchedQuarantineRule) -> list[str]: ...


@dataclass
class BatchedQuarantineRuleCodePrefixRule:
    prefix: str

    def check(self, item: BatchedQuarantineRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedQuarantineRuleRequiredDescriptionRule:
    message: str

    def check(self, item: BatchedQuarantineRule) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedQuarantineRuleNameLengthRule:
    max_length: int

    def check(self, item: BatchedQuarantineRule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedQuarantineRuleDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: BatchedQuarantineRule) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class BatchedQuarantineRuleRequiredPartitionRule:
    message: str

    def check(self, item: BatchedQuarantineRule) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedQuarantineRuleValidator:
    """Runs every rule of a batched quarantine rule."""

    rules: list[BatchedQuarantineRuleRule]

    def validate(self, item: BatchedQuarantineRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedQuarantineRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedQuarantineRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_quarantine_rule_validator() -> BatchedQuarantineRuleValidator:
    return BatchedQuarantineRuleValidator(
        rules=[BatchedQuarantineRuleCodePrefixRule(prefix="OPS"), BatchedQuarantineRuleRequiredDescriptionRule(message="batched quarantine rule needs a value"), BatchedQuarantineRuleNameLengthRule(max_length=64), BatchedQuarantineRuleDurationMinutesRangeRule(min=80, max=86400), BatchedQuarantineRuleRequiredPartitionRule(message="batched quarantine rule needs a value")],
    )


class BatchedQuarantineRuleStore(Protocol):
    """Keeps batched quarantine rules by code."""

    def find(self, code: str) -> BatchedQuarantineRule | None: ...

    def save(self, item: BatchedQuarantineRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedQuarantineRule]: ...


@dataclass
class MemoryBatchedQuarantineRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedQuarantineRule]
    order: list[str]

    def find(self, code: str) -> BatchedQuarantineRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedQuarantineRule) -> None:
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

    def list(self) -> list[BatchedQuarantineRule]:
        out: list[BatchedQuarantineRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_quarantine_rule_store() -> BatchedQuarantineRuleStore:
    return MemoryBatchedQuarantineRuleStore(items={}, order=[])


@dataclass
class CachedBatchedQuarantineRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedQuarantineRuleStore
    entries: dict[str, BatchedQuarantineRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedQuarantineRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedQuarantineRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedQuarantineRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedQuarantineRule]:
        return self.inner.list()


def new_cached_batched_quarantine_rule_store(
    inner: MemoryBatchedQuarantineRuleStore,
    ttl: int,
    clock: Clock,
) -> BatchedQuarantineRuleStore:
    return CachedBatchedQuarantineRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedQuarantineRuleQuery:
    """Selects batched quarantine rules. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedQuarantineRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedQuarantineRule]) -> list[BatchedQuarantineRule]:
        matched: list[BatchedQuarantineRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_quarantine_rules(
    store: BatchedQuarantineRuleStore,
    query: BatchedQuarantineRuleQuery,
) -> list[BatchedQuarantineRule]:
    return query.apply(store.list())


class BatchedQuarantineRuleAdjuster(Protocol):
    """One step of the batched quarantine rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedQuarantineRule, value: float) -> float: ...


@dataclass
class TieredBatchedQuarantineRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedQuarantineRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingBatchedQuarantineRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedQuarantineRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedBatchedQuarantineRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedQuarantineRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameBatchedQuarantineRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedQuarantineRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBatchedQuarantineRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedQuarantineRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedQuarantineRuleDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: BatchedQuarantineRule, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class BatchedQuarantineRuleEngine:
    """Runs the batched quarantine rule steps in order and keeps a trace of each."""

    steps: list[BatchedQuarantineRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedQuarantineRule) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[BatchedQuarantineRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_quarantine_rule_engine(flags: Registry) -> BatchedQuarantineRuleEngine:
    return BatchedQuarantineRuleEngine(
        steps=[TieredBatchedQuarantineRuleAdjuster(bounds=[4509.0, 5092.0], rates=[1.17, 1.12]), RoundingBatchedQuarantineRuleAdjuster(step=0.25), FlaggedBatchedQuarantineRuleAdjuster(flags=flags, flag="batched-quarantine-rule-manual", percent=9.1), NameBatchedQuarantineRuleAdjuster(factors={"retail": 1.11, "south": 0.9}), CapBatchedQuarantineRuleAdjuster(cap=47916.0), BatchedQuarantineRuleDiscountOffsetAdjuster(weight=0.71)],
        trace=[],
        floor=1.8,
        ceiling=92479.1,
    )


@dataclass
class BatchedQuarantineRuleReport:
    """Totals of batched quarantine rules by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_batched_quarantine_rule_report(
    title: str,
    items: list[BatchedQuarantineRule],
    clock: Clock,
) -> BatchedQuarantineRuleReport:
    groups: dict[str, list[BatchedQuarantineRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedQuarantineRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return BatchedQuarantineRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedQuarantineRuleDesk:
    """Moves batched quarantine rules through their life cycle and keeps a journal of what it did."""

    store: BatchedQuarantineRuleStore
    validator: BatchedQuarantineRuleValidator
    clock: Clock
    journal: list[str]
    engine: BatchedQuarantineRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched quarantine rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedQuarantineRuleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched quarantine rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedQuarantineRuleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched quarantine rule {code} not found")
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


def new_batched_quarantine_rule_desk(
    store: BatchedQuarantineRuleStore,
    clock: Clock,
    flags: Registry,
) -> BatchedQuarantineRuleDesk:
    return BatchedQuarantineRuleDesk(
        store=store,
        validator=default_batched_quarantine_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_quarantine_rule_engine(flags),
    )


def merge_batched_quarantine_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_quarantine_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_batched_quarantine_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-quarantine-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_quarantine_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97787.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97787.0:
            break
        spent += amount
        accepted += 1
    return accepted
