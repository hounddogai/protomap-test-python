"""Scheduled tag policy exceptions: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledTagPolicyExceptionStatus(StrEnum):
    """Where a scheduled tag policy exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledTagPolicyException:
    """One scheduled tag policy exception, with what the planners need to act on it."""

    code: str
    label: str
    priority: int
    phone: str
    schema_version: int
    null_ratio: float
    grace_days: int
    owner_id: str
    model_id: str
    status: ScheduledTagPolicyExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledTagPolicyExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledTagPolicyExceptionStatus) -> bool:
        match self.status:
            case ScheduledTagPolicyExceptionStatus.NEW:
                match next_:
                    case ScheduledTagPolicyExceptionStatus.RUNNING | ScheduledTagPolicyExceptionStatus.DONE:
                        return True
                return False
            case ScheduledTagPolicyExceptionStatus.QUEUED:
                return next_ == ScheduledTagPolicyExceptionStatus.FAILED
            case ScheduledTagPolicyExceptionStatus.RUNNING:
                return next_ == ScheduledTagPolicyExceptionStatus.DONE or next_ == ScheduledTagPolicyExceptionStatus.FAILED
            case ScheduledTagPolicyExceptionStatus.DONE:
                return next_ == ScheduledTagPolicyExceptionStatus.FAILED
        return False

    def move_to(self, next_: ScheduledTagPolicyExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled tag policy exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.schema_version) * float(self.grace_days), 2)

    def copy(self) -> ScheduledTagPolicyException:
        return ScheduledTagPolicyException(
            code=self.code,
            label=self.label,
            priority=self.priority,
            phone=self.phone,
            schema_version=self.schema_version,
            null_ratio=self.null_ratio,
            grace_days=self.grace_days,
            owner_id=self.owner_id,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_tag_policy_exception(code: str, label: str) -> ScheduledTagPolicyException:
    """Starts a scheduled tag policy exception in status new."""
    return ScheduledTagPolicyException(
        code=code,
        label=label,
        priority=0,
        phone="",
        schema_version=0,
        null_ratio=0.0,
        grace_days=0,
        owner_id="",
        model_id="",
        status=ScheduledTagPolicyExceptionStatus.NEW,
    )


class ScheduledTagPolicyExceptionRule(Protocol):
    """A rule a scheduled tag policy exception must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledTagPolicyException) -> list[str]: ...


@dataclass
class ScheduledTagPolicyExceptionLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledTagPolicyException) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledTagPolicyExceptionAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledTagPolicyException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class ScheduledTagPolicyExceptionOwnerIdLengthRule:
    max_length: int

    def check(self, item: ScheduledTagPolicyException) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledTagPolicyExceptionRequiredPhoneRule:
    message: str

    def check(self, item: ScheduledTagPolicyException) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTagPolicyExceptionNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledTagPolicyException) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class ScheduledTagPolicyExceptionPhoneLengthRule:
    max_length: int

    def check(self, item: ScheduledTagPolicyException) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledTagPolicyExceptionValidator:
    """Runs every rule of a scheduled tag policy exception."""

    rules: list[ScheduledTagPolicyExceptionRule]

    def validate(self, item: ScheduledTagPolicyException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledTagPolicyException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledTagPolicyException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_tag_policy_exception_validator() -> ScheduledTagPolicyExceptionValidator:
    return ScheduledTagPolicyExceptionValidator(
        rules=[ScheduledTagPolicyExceptionLabelLengthRule(max_length=1000), ScheduledTagPolicyExceptionAllowedCodeRule(allowed=["scheduled"]), ScheduledTagPolicyExceptionOwnerIdLengthRule(max_length=32), ScheduledTagPolicyExceptionRequiredPhoneRule(message="scheduled tag policy exception needs this field"), ScheduledTagPolicyExceptionNullRatioRangeRule(min=2.2, max=561.0), ScheduledTagPolicyExceptionPhoneLengthRule(max_length=255)],
    )


class ScheduledTagPolicyExceptionStore(Protocol):
    """Keeps scheduled tag policy exceptions by code."""

    def find(self, code: str) -> ScheduledTagPolicyException | None: ...

    def save(self, item: ScheduledTagPolicyException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledTagPolicyException]: ...


@dataclass
class MemoryScheduledTagPolicyExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledTagPolicyException]
    order: list[str]

    def find(self, code: str) -> ScheduledTagPolicyException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledTagPolicyException) -> None:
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

    def list(self) -> list[ScheduledTagPolicyException]:
        out: list[ScheduledTagPolicyException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_tag_policy_exception_store() -> ScheduledTagPolicyExceptionStore:
    return MemoryScheduledTagPolicyExceptionStore(items={}, order=[])


@dataclass
class CachedScheduledTagPolicyExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledTagPolicyExceptionStore
    entries: dict[str, ScheduledTagPolicyException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledTagPolicyException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledTagPolicyException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledTagPolicyException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledTagPolicyException]:
        return self.inner.list()


def new_cached_scheduled_tag_policy_exception_store(
    inner: MemoryScheduledTagPolicyExceptionStore,
    ttl: int,
    clock: Clock,
) -> ScheduledTagPolicyExceptionStore:
    return CachedScheduledTagPolicyExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledTagPolicyExceptionQuery:
    """Selects scheduled tag policy exceptions. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledTagPolicyException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledTagPolicyException]) -> list[ScheduledTagPolicyException]:
        matched: list[ScheduledTagPolicyException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_tag_policy_exceptions(
    store: ScheduledTagPolicyExceptionStore,
    query: ScheduledTagPolicyExceptionQuery,
) -> list[ScheduledTagPolicyException]:
    return query.apply(store.list())


class ScheduledTagPolicyExceptionStep(Protocol):
    """One step of the scheduled tag policy exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledTagPolicyException, value: float) -> float: ...


@dataclass
class PercentScheduledTagPolicyExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledTagPolicyException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelScheduledTagPolicyExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledTagPolicyException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedScheduledTagPolicyExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledTagPolicyException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledTagPolicyExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledTagPolicyException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledTagPolicyExceptionEngine:
    """Runs the scheduled tag policy exception steps in order and keeps a trace of each."""

    steps: list[ScheduledTagPolicyExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledTagPolicyException) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledTagPolicyException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_tag_policy_exception_engine(flags: Registry) -> ScheduledTagPolicyExceptionEngine:
    return ScheduledTagPolicyExceptionEngine(
        steps=[PercentScheduledTagPolicyExceptionAdjuster(percent=5.2), LabelScheduledTagPolicyExceptionAdjuster(factors={"central": 1.0}), FlaggedScheduledTagPolicyExceptionAdjuster(flags=flags, flag="scheduled-tag-policy-exception-legacy", percent=-3.6), TieredScheduledTagPolicyExceptionAdjuster(bounds=[3224.0, 4955.0, 5554.0], rates=[0.96, 0.9, 1.19])],
        trace=[],
        floor=1.6,
        ceiling=99291.6,
    )


@dataclass
class ScheduledTagPolicyExceptionView:
    """How screens and exports show a scheduled tag policy exception."""

    code: str
    label_text: str
    priority: str
    phone: str
    schema_version_text: str
    null_ratio: str
    grace_days: str
    owner_id: str
    model_id: str
    status_label: str


def to_scheduled_tag_policy_exception_view(item: ScheduledTagPolicyException) -> ScheduledTagPolicyExceptionView:
    return ScheduledTagPolicyExceptionView(
        code=truncate(item.code, 64),
        label_text=item.label,
        priority=str(item.priority),
        phone=item.phone,
        schema_version_text=str(item.schema_version),
        null_ratio=format(item.null_ratio, ".2f"),
        grace_days=str(item.grace_days),
        owner_id=truncate(item.owner_id, 40),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_tag_policy_exception_views(
    items: list[ScheduledTagPolicyException],
) -> list[ScheduledTagPolicyExceptionView]:
    views: list[ScheduledTagPolicyExceptionView] = []
    for item in items:
        views.append(to_scheduled_tag_policy_exception_view(item))
    return views


def sum_scheduled_tag_policy_exception_view(view: ScheduledTagPolicyExceptionView) -> float:
    parsed_priority = int(view.priority)
    parsed_schema_version = int(view.schema_version_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_priority) + float(parsed_schema_version) + parsed_null_ratio


@dataclass
class ScheduledTagPolicyExceptionDesk:
    """Moves scheduled tag policy exceptions through their life cycle and keeps a journal of what it did."""

    store: ScheduledTagPolicyExceptionStore
    validator: ScheduledTagPolicyExceptionValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledTagPolicyExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled tag policy exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledTagPolicyExceptionStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled tag policy exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledTagPolicyExceptionStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled tag policy exception {code} not found")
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


def new_scheduled_tag_policy_exception_desk(
    store: ScheduledTagPolicyExceptionStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledTagPolicyExceptionDesk:
    return ScheduledTagPolicyExceptionDesk(
        store=store,
        validator=default_scheduled_tag_policy_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_tag_policy_exception_engine(flags),
    )


def normalize_scheduled_tag_policy_exception_code(code: str) -> str:
    """Puts a scheduled tag policy exception code in its canonical STPE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STPE-"):
        return clean
    return f"STPE-{clean.replace(' ', '-')}"


def scheduled_tag_policy_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54836.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54836.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_tag_policy_exception_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
