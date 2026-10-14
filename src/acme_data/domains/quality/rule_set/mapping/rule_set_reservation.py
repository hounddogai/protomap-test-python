"""Rule set reservations: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RuleSetReservationStatus(StrEnum):
    """Where a rule set reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RuleSetReservation:
    """A rule set reservation as the rule set team keeps it."""

    code: str
    name: str
    dataset_id: str
    null_ratio: float
    currency: str
    threshold: float
    status: RuleSetReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RuleSetReservationStatus) -> bool:
        match self.status:
            case RuleSetReservationStatus.OPEN:
                return next_ == RuleSetReservationStatus.REOPENED or next_ == RuleSetReservationStatus.ARCHIVED
            case RuleSetReservationStatus.IN_REVIEW:
                return next_ == RuleSetReservationStatus.RESOLVED or next_ == RuleSetReservationStatus.REOPENED
            case RuleSetReservationStatus.RESOLVED:
                match next_:
                    case RuleSetReservationStatus.REOPENED:
                        return True
                return False
            case RuleSetReservationStatus.REOPENED:
                match next_:
                    case RuleSetReservationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_total(self) -> float:
        return round(self.null_ratio + self.threshold, 2)

    def copy(self) -> RuleSetReservation:
        return RuleSetReservation(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            null_ratio=self.null_ratio,
            currency=self.currency,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rule_set_reservation(code: str, name: str) -> RuleSetReservation:
    """Starts a rule set reservation in status open."""
    return RuleSetReservation(
        code=code,
        name=name,
        dataset_id="",
        null_ratio=0.0,
        currency="",
        threshold=0.0,
        status=RuleSetReservationStatus.OPEN,
    )


class RuleSetReservationRule(Protocol):
    """A rule a rule set reservation must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetReservation) -> list[str]: ...


@dataclass
class RuleSetReservationCurrencyLengthRule:
    max_length: int

    def check(self, item: RuleSetReservation) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetReservationDatasetIdLengthRule:
    max_length: int

    def check(self, item: RuleSetReservation) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetReservationRequiredCurrencyRule:
    message: str

    def check(self, item: RuleSetReservation) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetReservationRequiredCodeRule:
    message: str

    def check(self, item: RuleSetReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetReservationRequiredNameRule:
    message: str

    def check(self, item: RuleSetReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetReservationAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: RuleSetReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is too long"]
        return []


@dataclass
class RuleSetReservationValidator:
    """Runs every rule of a rule set reservation."""

    rules: list[RuleSetReservationRule]

    def validate(self, item: RuleSetReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_reservation_validator() -> RuleSetReservationValidator:
    return RuleSetReservationValidator(
        rules=[RuleSetReservationCurrencyLengthRule(max_length=1000), RuleSetReservationDatasetIdLengthRule(max_length=16), RuleSetReservationRequiredCurrencyRule(message="rule set reservation needs a value"), RuleSetReservationRequiredCodeRule(message="rule set reservation needs a value"), RuleSetReservationRequiredNameRule(message="rule set reservation needs this field"), RuleSetReservationAllowedDatasetIdRule(allowed=["seasonal", "tiered"])],
    )


class RuleSetReservationStore(Protocol):
    """Keeps rule set reservations by code."""

    def find(self, code: str) -> RuleSetReservation | None: ...

    def save(self, item: RuleSetReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetReservation]: ...


@dataclass
class MemoryRuleSetReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetReservation]
    order: list[str]

    def find(self, code: str) -> RuleSetReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetReservation) -> None:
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

    def list(self) -> list[RuleSetReservation]:
        out: list[RuleSetReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_reservation_store() -> RuleSetReservationStore:
    return MemoryRuleSetReservationStore(items={}, order=[])


@dataclass
class CachedRuleSetReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetReservationStore
    entries: dict[str, RuleSetReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetReservation]:
        return self.inner.list()


def new_cached_rule_set_reservation_store(
    inner: MemoryRuleSetReservationStore,
    ttl: int,
    clock: Clock,
) -> RuleSetReservationStore:
    return CachedRuleSetReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RuleSetReservationQuery:
    """Selects rule set reservations. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetReservation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetReservation]) -> list[RuleSetReservation]:
        matched: list[RuleSetReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_reservations(
    store: RuleSetReservationStore,
    query: RuleSetReservationQuery,
) -> list[RuleSetReservation]:
    return query.apply(store.list())


class RuleSetReservationModifier(Protocol):
    """One step of the rule set reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetReservation, value: float) -> float: ...


@dataclass
class NameRuleSetReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RuleSetReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRuleSetReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRuleSetReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRuleSetReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRuleSetReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RuleSetReservationEngine:
    """Runs the rule set reservation steps in order and keeps a trace of each."""

    steps: list[RuleSetReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RuleSetReservation) -> float:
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

    def evaluate_all(self, items: list[RuleSetReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rule_set_reservation_engine(flags: Registry) -> RuleSetReservationEngine:
    return RuleSetReservationEngine(
        steps=[NameRuleSetReservationAdjuster(factors={"east": 0.94}), TieredRuleSetReservationAdjuster(bounds=[903.0, 6411.0, 8045.0], rates=[0.81, 1.08, 1.04]), MinimumRuleSetReservationAdjuster(minimum=21.4), CapRuleSetReservationAdjuster(cap=47110.0), FlaggedRuleSetReservationAdjuster(flags=flags, flag="rule-set-reservation-primary", percent=8.5)],
        trace=[],
        floor=3.3,
        ceiling=66554.6,
    )


@dataclass
class RuleSetReservationView:
    """How screens and exports show a rule set reservation."""

    code: str
    name_text: str
    dataset_id: str
    null_ratio_text: str
    currency: str
    threshold: str
    status_label: str


def to_rule_set_reservation_view(item: RuleSetReservation) -> RuleSetReservationView:
    return RuleSetReservationView(
        code=item.code,
        name_text=truncate(item.name, 80),
        dataset_id=item.dataset_id,
        null_ratio_text=format(item.null_ratio, ".2f"),
        currency=item.currency,
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_reservation_views(items: list[RuleSetReservation]) -> list[RuleSetReservationView]:
    views: list[RuleSetReservationView] = []
    for item in items:
        views.append(to_rule_set_reservation_view(item))
    return views


def sum_rule_set_reservation_view(view: RuleSetReservationView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_threshold = float(view.threshold)
    return parsed_null_ratio + parsed_threshold


@dataclass
class RuleSetReservationReport:
    """Totals of rule set reservations by name."""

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


def build_rule_set_reservation_report(
    title: str,
    items: list[RuleSetReservation],
    clock: Clock,
) -> RuleSetReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return RuleSetReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RuleSetReservationWorkflow:
    """Moves rule set reservations through their life cycle and keeps a journal of what it did."""

    store: RuleSetReservationStore
    validator: RuleSetReservationValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetReservationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetReservationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set reservation {code} not found")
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


def new_rule_set_reservation_workflow(
    store: RuleSetReservationStore,
    clock: Clock,
    flags: Registry,
) -> RuleSetReservationWorkflow:
    return RuleSetReservationWorkflow(
        store=store,
        validator=default_rule_set_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_reservation_engine(flags),
    )


def merge_rule_set_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rule_set_reservation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_rule_set_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
