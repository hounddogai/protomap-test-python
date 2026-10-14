"""Pending parameter rules: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingParameterRuleStatus(StrEnum):
    """Where a pending parameter rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingParameterRule:
    """A pending parameter rule. Its code is unique within a tenant."""

    code: str
    label: str
    limit: int
    phone: str
    margin: float
    version: int
    amount: float
    owner_id: str
    attempts: int
    status: PendingParameterRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingParameterRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingParameterRuleStatus) -> bool:
        match self.status:
            case PendingParameterRuleStatus.NEW:
                match next_:
                    case PendingParameterRuleStatus.QUEUED:
                        return True
                return False
            case PendingParameterRuleStatus.QUEUED:
                return next_ == PendingParameterRuleStatus.RUNNING or next_ == PendingParameterRuleStatus.FAILED
            case PendingParameterRuleStatus.RUNNING:
                match next_:
                    case PendingParameterRuleStatus.DONE | PendingParameterRuleStatus.FAILED:
                        return True
                return False
            case PendingParameterRuleStatus.DONE:
                return next_ == PendingParameterRuleStatus.FAILED
        return False

    def move_to(self, next_: PendingParameterRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending parameter rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_total(self) -> float:
        return round(self.margin * float(self.attempts), 2)

    def copy(self) -> PendingParameterRule:
        return PendingParameterRule(
            code=self.code,
            label=self.label,
            limit=self.limit,
            phone=self.phone,
            margin=self.margin,
            version=self.version,
            amount=self.amount,
            owner_id=self.owner_id,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_parameter_rule(code: str, label: str) -> PendingParameterRule:
    """Starts a pending parameter rule in status new."""
    return PendingParameterRule(
        code=code,
        label=label,
        limit=0,
        phone="",
        margin=0.0,
        version=0,
        amount=0.0,
        owner_id="",
        attempts=0,
        status=PendingParameterRuleStatus.NEW,
    )


class PendingParameterRuleRule(Protocol):
    """A rule a pending parameter rule must pass. Check returns its problems, or none."""

    def check(self, item: PendingParameterRule) -> list[str]: ...


@dataclass
class PendingParameterRuleRequiredOwnerIdRule:
    message: str

    def check(self, item: PendingParameterRule) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingParameterRuleRequiredLabelRule:
    message: str

    def check(self, item: PendingParameterRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingParameterRuleLabelLengthRule:
    max_length: int

    def check(self, item: PendingParameterRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingParameterRuleRequiredPhoneRule:
    message: str

    def check(self, item: PendingParameterRule) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingParameterRuleValidator:
    """Runs every rule of a pending parameter rule."""

    rules: list[PendingParameterRuleRule]

    def validate(self, item: PendingParameterRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingParameterRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingParameterRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_parameter_rule_validator() -> PendingParameterRuleValidator:
    return PendingParameterRuleValidator(
        rules=[PendingParameterRuleRequiredOwnerIdRule(message="pending parameter rule needs a value"), PendingParameterRuleRequiredLabelRule(message="pending parameter rule needs this field"), PendingParameterRuleLabelLengthRule(max_length=80), PendingParameterRuleRequiredPhoneRule(message="pending parameter rule needs this field")],
    )


class PendingParameterRuleStore(Protocol):
    """Keeps pending parameter rules by code."""

    def find(self, code: str) -> PendingParameterRule | None: ...

    def save(self, item: PendingParameterRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingParameterRule]: ...


@dataclass
class MemoryPendingParameterRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingParameterRule]
    order: list[str]

    def find(self, code: str) -> PendingParameterRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingParameterRule) -> None:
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

    def list(self) -> list[PendingParameterRule]:
        out: list[PendingParameterRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_parameter_rule_store() -> PendingParameterRuleStore:
    return MemoryPendingParameterRuleStore(items={}, order=[])


@dataclass
class CachedPendingParameterRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingParameterRuleStore
    entries: dict[str, PendingParameterRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingParameterRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingParameterRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingParameterRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingParameterRule]:
        return self.inner.list()


def new_cached_pending_parameter_rule_store(
    inner: MemoryPendingParameterRuleStore,
    ttl: int,
    clock: Clock,
) -> PendingParameterRuleStore:
    return CachedPendingParameterRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingParameterRuleQuery:
    """Selects pending parameter rules. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingParameterRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingParameterRule]) -> list[PendingParameterRule]:
        matched: list[PendingParameterRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_parameter_rules(
    store: PendingParameterRuleStore,
    query: PendingParameterRuleQuery,
) -> list[PendingParameterRule]:
    return query.apply(store.list())


class PendingParameterRuleModifier(Protocol):
    """One step of the pending parameter rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingParameterRule, value: float) -> float: ...


@dataclass
class PendingParameterRuleAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: PendingParameterRule, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class CapPendingParameterRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingParameterRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPendingParameterRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingParameterRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingParameterRuleEngine:
    """Runs the pending parameter rule steps in order and keeps a trace of each."""

    steps: list[PendingParameterRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingParameterRule) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingParameterRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_parameter_rule_engine() -> PendingParameterRuleEngine:
    return PendingParameterRuleEngine(
        steps=[PendingParameterRuleAmountOffsetAdjuster(weight=0.14), CapPendingParameterRuleAdjuster(cap=26241.0), PercentPendingParameterRuleAdjuster(percent=-21.6)],
        trace=[],
        floor=4.1,
        ceiling=26005.7,
    )


@dataclass
class PendingParameterRuleView:
    """How screens and exports show a pending parameter rule."""

    code: str
    label: str
    limit: str
    phone: str
    margin: str
    version: str
    amount_text: str
    owner_id: str
    attempts: str
    status_label: str


def to_pending_parameter_rule_view(item: PendingParameterRule) -> PendingParameterRuleView:
    return PendingParameterRuleView(
        code=item.code,
        label=item.label,
        limit=str(item.limit),
        phone=item.phone,
        margin=format(item.margin, ".2f"),
        version=str(item.version),
        amount_text=format(item.amount, ".2f"),
        owner_id=item.owner_id,
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_pending_parameter_rule_views(items: list[PendingParameterRule]) -> list[PendingParameterRuleView]:
    views: list[PendingParameterRuleView] = []
    for item in items:
        views.append(to_pending_parameter_rule_view(item))
    return views


def sum_pending_parameter_rule_view(view: PendingParameterRuleView) -> float:
    parsed_limit = int(view.limit)
    parsed_margin = float(view.margin)
    parsed_version = int(view.version)
    return float(parsed_limit) + parsed_margin + float(parsed_version)


@dataclass
class PendingParameterRuleReport:
    """Totals of pending parameter rules by label."""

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


def build_pending_parameter_rule_report(
    title: str,
    items: list[PendingParameterRule],
    clock: Clock,
) -> PendingParameterRuleReport:
    groups: dict[str, list[PendingParameterRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingParameterRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return PendingParameterRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingParameterRuleDesk:
    """Moves pending parameter rules through their life cycle and keeps a journal of what it did."""

    store: PendingParameterRuleStore
    validator: PendingParameterRuleValidator
    clock: Clock
    journal: list[str]
    engine: PendingParameterRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending parameter rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingParameterRuleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending parameter rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingParameterRuleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending parameter rule {code} not found")
        result = self.engine.price(item)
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


def new_pending_parameter_rule_desk(store: PendingParameterRuleStore, clock: Clock) -> PendingParameterRuleDesk:
    return PendingParameterRuleDesk(
        store=store,
        validator=default_pending_parameter_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_parameter_rule_engine(),
    )


def normalize_pending_parameter_rule_code(code: str) -> str:
    """Puts a pending parameter rule code in its canonical PPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPR-"):
        return clean
    return f"PPR-{clean.replace(' ', '-')}"


def probe_pending_parameter_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-parameter-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_parameter_rule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_pending_parameter_rule(score: float) -> str:
    """Names the band a pending parameter rule score falls in."""
    if score < 13.3:
        return "minimal"
    if score < 16.0:
        return "high"
    if score < 37.5:
        return "elevated"
    return "medium"
