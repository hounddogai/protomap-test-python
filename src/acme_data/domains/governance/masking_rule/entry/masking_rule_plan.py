"""Masking rule plans: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MaskingRulePlanStatus(StrEnum):
    """Where a masking rule plan is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MaskingRulePlan:
    """One masking rule plan, with what the planners need to act on it."""

    code: str
    label: str
    ratio: float
    floor_value: float
    phone: str
    revision: int
    capacity: int
    owner_id: str
    locale: str
    contact_email: str
    dataset_id: str
    status: MaskingRulePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRulePlanStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MaskingRulePlanStatus) -> bool:
        match self.status:
            case MaskingRulePlanStatus.IDLE:
                return next_ == MaskingRulePlanStatus.READY or next_ == MaskingRulePlanStatus.STOPPED
            case MaskingRulePlanStatus.WARMING:
                match next_:
                    case MaskingRulePlanStatus.DRAINING | MaskingRulePlanStatus.STOPPED:
                        return True
                return False
            case MaskingRulePlanStatus.READY:
                match next_:
                    case MaskingRulePlanStatus.DRAINING:
                        return True
                return False
            case MaskingRulePlanStatus.DRAINING:
                match next_:
                    case MaskingRulePlanStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRulePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_value(self) -> float:
        return round(float(self.capacity) * self.ratio, 2)

    def copy(self) -> MaskingRulePlan:
        return MaskingRulePlan(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            floor_value=self.floor_value,
            phone=self.phone,
            revision=self.revision,
            capacity=self.capacity,
            owner_id=self.owner_id,
            locale=self.locale,
            contact_email=self.contact_email,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_masking_rule_plan(code: str, label: str) -> MaskingRulePlan:
    """Starts a masking rule plan in status idle."""
    return MaskingRulePlan(
        code=code,
        label=label,
        ratio=0.0,
        floor_value=0.0,
        phone="",
        revision=0,
        capacity=0,
        owner_id="",
        locale="",
        contact_email="",
        dataset_id="",
        status=MaskingRulePlanStatus.IDLE,
    )


class MaskingRulePlanRule(Protocol):
    """A rule a masking rule plan must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRulePlan) -> list[str]: ...


@dataclass
class MaskingRulePlanAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: MaskingRulePlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is inconsistent"]
        return []


@dataclass
class MaskingRulePlanCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRulePlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRulePlanRequiredCodeRule:
    message: str

    def check(self, item: MaskingRulePlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRulePlanLabelLengthRule:
    max_length: int

    def check(self, item: MaskingRulePlan) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRulePlanValidator:
    """Runs every rule of a masking rule plan."""

    rules: list[MaskingRulePlanRule]

    def validate(self, item: MaskingRulePlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRulePlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRulePlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_plan_validator() -> MaskingRulePlanValidator:
    return MaskingRulePlanValidator(
        rules=[MaskingRulePlanAllowedContactEmailRule(allowed=["pending", "lenient"]), MaskingRulePlanCodePrefixRule(prefix="REF"), MaskingRulePlanRequiredCodeRule(message="masking rule plan needs a value"), MaskingRulePlanLabelLengthRule(max_length=120)],
    )


class MaskingRulePlanStore(Protocol):
    """Keeps masking rule plans by code."""

    def find(self, code: str) -> MaskingRulePlan | None: ...

    def save(self, item: MaskingRulePlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRulePlan]: ...


@dataclass
class MemoryMaskingRulePlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRulePlan]
    order: list[str]

    def find(self, code: str) -> MaskingRulePlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRulePlan) -> None:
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

    def list(self) -> list[MaskingRulePlan]:
        out: list[MaskingRulePlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_plan_store() -> MaskingRulePlanStore:
    return MemoryMaskingRulePlanStore(items={}, order=[])


@dataclass
class CachedMaskingRulePlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRulePlanStore
    entries: dict[str, MaskingRulePlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRulePlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRulePlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRulePlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRulePlan]:
        return self.inner.list()


def new_cached_masking_rule_plan_store(
    inner: MemoryMaskingRulePlanStore,
    ttl: int,
    clock: Clock,
) -> MaskingRulePlanStore:
    return CachedMaskingRulePlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MaskingRulePlanQuery:
    """Selects masking rule plans. Empty fields match all."""

    locale: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRulePlan) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRulePlan]) -> list[MaskingRulePlan]:
        matched: list[MaskingRulePlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_plans(store: MaskingRulePlanStore, query: MaskingRulePlanQuery) -> list[MaskingRulePlan]:
    return query.apply(store.list())


class MaskingRulePlanStep(Protocol):
    """One step of the masking rule plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRulePlan, value: float) -> float: ...


@dataclass
class MinimumMaskingRulePlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRulePlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredMaskingRulePlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MaskingRulePlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedMaskingRulePlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRulePlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MaskingRulePlanEngine:
    """Runs the masking rule plan steps in order and keeps a trace of each."""

    steps: list[MaskingRulePlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MaskingRulePlan) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MaskingRulePlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_masking_rule_plan_engine(flags: Registry) -> MaskingRulePlanEngine:
    return MaskingRulePlanEngine(
        steps=[MinimumMaskingRulePlanAdjuster(minimum=35.4), TieredMaskingRulePlanAdjuster(bounds=[1409.0, 1708.0, 4774.0, 9733.0], rates=[1.15, 0.94, 1.08, 0.82]), FlaggedMaskingRulePlanAdjuster(flags=flags, flag="masking-rule-plan-regional", percent=-0.1)],
        trace=[],
        floor=0.0,
        ceiling=12404.2,
    )


@dataclass
class MaskingRulePlanView:
    """How screens and exports show a masking rule plan."""

    code: str
    label: str
    ratio: str
    floor_value: str
    phone: str
    revision: str
    capacity: str
    owner_id_text: str
    locale: str
    contact_email: str
    dataset_id_text: str
    status_label: str


def to_masking_rule_plan_view(item: MaskingRulePlan) -> MaskingRulePlanView:
    return MaskingRulePlanView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 40),
        ratio=format(item.ratio, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        phone=truncate(item.phone, 40),
        revision=str(item.revision),
        capacity=str(item.capacity),
        owner_id_text=item.owner_id,
        locale=item.locale,
        contact_email=truncate(item.contact_email, 40),
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_plan_views(items: list[MaskingRulePlan]) -> list[MaskingRulePlanView]:
    views: list[MaskingRulePlanView] = []
    for item in items:
        views.append(to_masking_rule_plan_view(item))
    return views


def sum_masking_rule_plan_view(view: MaskingRulePlanView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_floor_value = float(view.floor_value)
    parsed_revision = int(view.revision)
    return parsed_ratio + parsed_floor_value + float(parsed_revision)


@dataclass
class MaskingRulePlanCoordinator:
    """Moves masking rule plans through their life cycle and keeps a journal of what it did."""

    store: MaskingRulePlanStore
    validator: MaskingRulePlanValidator
    clock: Clock
    journal: list[str]
    engine: MaskingRulePlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRulePlanStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRulePlanStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule plan {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_masking_rule_plan_coordinator(
    store: MaskingRulePlanStore,
    clock: Clock,
    flags: Registry,
) -> MaskingRulePlanCoordinator:
    return MaskingRulePlanCoordinator(
        store=store,
        validator=default_masking_rule_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_masking_rule_plan_engine(flags),
    )


def probe_masking_rule_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("masking-rule-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_masking_rule_plan(score: float) -> str:
    """Names the band a masking rule plan score falls in."""
    if score < 13.7:
        return "low"
    if score < 65.3:
        return "minimal"
    return "medium"
