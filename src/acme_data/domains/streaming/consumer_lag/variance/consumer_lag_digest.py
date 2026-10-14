"""Consumer lag digests: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.letter_audit.adaptive_dead_letter_audit import AdaptiveDeadLetterAudit
from acme_data.domains.streaming.dead_letter.letter_audit.batched_dead_letter_entry import (
    classify_batched_dead_letter_entry,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsumerLagDigestStatus(StrEnum):
    """Where a consumer lag digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConsumerLagDigest:
    """A consumer lag digest as the consumer lag team keeps it."""

    code: str
    label: str
    contact_email: str
    dataset_id: str
    visible: bool
    cost: float
    partition: str
    minimum: float
    maximum: float
    job_id: str
    status: ConsumerLagDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagDigestStatus) -> bool:
        match self.status:
            case ConsumerLagDigestStatus.PROPOSED:
                match next_:
                    case ConsumerLagDigestStatus.APPROVED | ConsumerLagDigestStatus.REJECTED:
                        return True
                return False
            case ConsumerLagDigestStatus.APPROVED:
                return next_ == ConsumerLagDigestStatus.REJECTED or next_ == ConsumerLagDigestStatus.WITHDRAWN
            case ConsumerLagDigestStatus.REJECTED:
                return next_ == ConsumerLagDigestStatus.WITHDRAWN
        return False

    def move_to(self, next_: ConsumerLagDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_exposure(self) -> float:
        return round(self.cost - self.minimum, 2)

    def copy(self) -> ConsumerLagDigest:
        return ConsumerLagDigest(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            dataset_id=self.dataset_id,
            visible=self.visible,
            cost=self.cost,
            partition=self.partition,
            minimum=self.minimum,
            maximum=self.maximum,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_consumer_lag_digest(code: str, label: str) -> ConsumerLagDigest:
    """Starts a consumer lag digest in status proposed."""
    return ConsumerLagDigest(
        code=code,
        label=label,
        contact_email="",
        dataset_id="",
        visible=False,
        cost=0.0,
        partition="",
        minimum=0.0,
        maximum=0.0,
        job_id="",
        status=ConsumerLagDigestStatus.PROPOSED,
    )


class ConsumerLagDigestRule(Protocol):
    """A rule a consumer lag digest must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagDigest) -> list[str]: ...


@dataclass
class ConsumerLagDigestCodeLengthRule:
    max_length: int

    def check(self, item: ConsumerLagDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagDigestLabelLengthRule:
    max_length: int

    def check(self, item: ConsumerLagDigest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagDigestRequiredContactEmailRule:
    message: str

    def check(self, item: ConsumerLagDigest) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagDigestRequiredDatasetIdRule:
    message: str

    def check(self, item: ConsumerLagDigest) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagDigestRequiredLabelRule:
    message: str

    def check(self, item: ConsumerLagDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagDigestValidator:
    """Runs every rule of a consumer lag digest."""

    rules: list[ConsumerLagDigestRule]

    def validate(self, item: ConsumerLagDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_digest_validator() -> ConsumerLagDigestValidator:
    return ConsumerLagDigestValidator(
        rules=[ConsumerLagDigestCodeLengthRule(max_length=3600), ConsumerLagDigestLabelLengthRule(max_length=1000), ConsumerLagDigestRequiredContactEmailRule(message="consumer lag digest needs an entry"), ConsumerLagDigestRequiredDatasetIdRule(message="consumer lag digest needs a value"), ConsumerLagDigestRequiredLabelRule(message="consumer lag digest needs a value")],
    )


class ConsumerLagDigestStore(Protocol):
    """Keeps consumer lag digests by code."""

    def find(self, code: str) -> ConsumerLagDigest | None: ...

    def save(self, item: ConsumerLagDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagDigest]: ...


@dataclass
class MemoryConsumerLagDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagDigest]
    order: list[str]

    def find(self, code: str) -> ConsumerLagDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagDigest) -> None:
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

    def list(self) -> list[ConsumerLagDigest]:
        out: list[ConsumerLagDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_digest_store() -> ConsumerLagDigestStore:
    return MemoryConsumerLagDigestStore(items={}, order=[])


@dataclass
class CachedConsumerLagDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagDigestStore
    entries: dict[str, ConsumerLagDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagDigest]:
        return self.inner.list()


def new_cached_consumer_lag_digest_store(
    inner: MemoryConsumerLagDigestStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagDigestStore:
    return CachedConsumerLagDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagDigestQuery:
    """Selects consumer lag digests. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagDigest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagDigest]) -> list[ConsumerLagDigest]:
        matched: list[ConsumerLagDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_digests(
    store: ConsumerLagDigestStore,
    query: ConsumerLagDigestQuery,
) -> list[ConsumerLagDigest]:
    return query.apply(store.list())


class ConsumerLagDigestModifier(Protocol):
    """One step of the consumer lag digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagDigest, value: float) -> float: ...


@dataclass
class ConsumerLagDigestMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: ConsumerLagDigest, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class LabelConsumerLagDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ConsumerLagDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredConsumerLagDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumConsumerLagDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingConsumerLagDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsumerLagDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConsumerLagDigestEngine:
    """Runs the consumer lag digest steps in order and keeps a trace of each."""

    steps: list[ConsumerLagDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConsumerLagDigest) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsumerLagDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_consumer_lag_digest_engine() -> ConsumerLagDigestEngine:
    return ConsumerLagDigestEngine(
        steps=[ConsumerLagDigestMinimumOffsetAdjuster(weight=0.96), LabelConsumerLagDigestAdjuster(factors={"south": 0.91}), TieredConsumerLagDigestAdjuster(bounds=[1947.0, 3938.0, 7328.0, 8547.0], rates=[0.85, 1.16, 0.95, 0.9]), MinimumConsumerLagDigestAdjuster(minimum=13.7), RoundingConsumerLagDigestAdjuster(step=0.05)],
        trace=[],
        floor=4.4,
        ceiling=31508.0,
    )


@dataclass
class ConsumerLagDigestView:
    """How screens and exports show a consumer lag digest."""

    code_text: str
    label_text: str
    contact_email_text: str
    dataset_id: str
    visible_text: str
    cost: str
    partition_text: str
    minimum: str
    maximum: str
    job_id: str
    status_label: str


def to_consumer_lag_digest_view(item: ConsumerLagDigest) -> ConsumerLagDigestView:
    return ConsumerLagDigestView(
        code_text=truncate(item.code, 64),
        label_text=item.label,
        contact_email_text=item.contact_email,
        dataset_id=item.dataset_id,
        visible_text=f"{item.visible}",
        cost=format(item.cost, ".2f"),
        partition_text=item.partition,
        minimum=format(item.minimum, ".2f"),
        maximum=format(item.maximum, ".2f"),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_digest_views(items: list[ConsumerLagDigest]) -> list[ConsumerLagDigestView]:
    views: list[ConsumerLagDigestView] = []
    for item in items:
        views.append(to_consumer_lag_digest_view(item))
    return views


def sum_consumer_lag_digest_view(view: ConsumerLagDigestView) -> float:
    parsed_cost = float(view.cost)
    parsed_minimum = float(view.minimum)
    parsed_maximum = float(view.maximum)
    return parsed_cost + parsed_minimum + parsed_maximum


@dataclass
class ConsumerLagDigestReport:
    """Totals of consumer lag digests by label."""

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


def build_consumer_lag_digest_report(
    title: str,
    items: list[ConsumerLagDigest],
    clock: Clock,
) -> ConsumerLagDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ConsumerLagDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsumerLagDigestWorkflow:
    """Moves consumer lag digests through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagDigestStore
    validator: ConsumerLagDigestValidator
    clock: Clock
    journal: list[str]
    engine: ConsumerLagDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagDigestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagDigestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag digest {code} not found")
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


def new_consumer_lag_digest_workflow(store: ConsumerLagDigestStore, clock: Clock) -> ConsumerLagDigestWorkflow:
    return ConsumerLagDigestWorkflow(
        store=store,
        validator=default_consumer_lag_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_consumer_lag_digest_engine(),
    )


def classify_consumer_lag_digest(score: float) -> str:
    """Names the band a consumer lag digest score falls in."""
    if score < 19.2:
        return "critical"
    if score < 53.2:
        return "low"
    if score < 57.3:
        return "high"
    if score < 63.0:
        return "elevated"
    return "watch"


def probe_consumer_lag_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consumer-lag-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def consumer_lag_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23550.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23550.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_adaptive_dead_letter_audits_for_digest(items: list[AdaptiveDeadLetterAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_consumer_lag_digests_from_audit(items: list[AdaptiveDeadLetterAudit]) -> list[ConsumerLagDigest]:
    out: list[ConsumerLagDigest] = []
    for item in items:
        derived = new_consumer_lag_digest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_consumer_lag_digest(item: ConsumerLagDigest) -> str:
    return classify_batched_dead_letter_entry(item.net_exposure())
