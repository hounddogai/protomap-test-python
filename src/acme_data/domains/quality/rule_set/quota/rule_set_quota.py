"""Rule set quotas: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RuleSetQuotaStatus(StrEnum):
    """Where a rule set quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RuleSetQuota:
    """A rule set quota as the rule set team keeps it."""

    code: str
    label: str
    segment: str
    name: str
    region: str
    revision: int
    null_ratio: float
    accuracy: float
    notes: str
    owner_team: str
    capacity: int
    status: RuleSetQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RuleSetQuotaStatus) -> bool:
        match self.status:
            case RuleSetQuotaStatus.PROPOSED:
                match next_:
                    case RuleSetQuotaStatus.REJECTED:
                        return True
                return False
            case RuleSetQuotaStatus.APPROVED:
                return next_ == RuleSetQuotaStatus.REJECTED or next_ == RuleSetQuotaStatus.WITHDRAWN
            case RuleSetQuotaStatus.REJECTED:
                return next_ == RuleSetQuotaStatus.WITHDRAWN
        return False

    def move_to(self, next_: RuleSetQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_value(self) -> float:
        return round(float(self.revision) + self.null_ratio, 2)

    def copy(self) -> RuleSetQuota:
        return RuleSetQuota(
            code=self.code,
            label=self.label,
            segment=self.segment,
            name=self.name,
            region=self.region,
            revision=self.revision,
            null_ratio=self.null_ratio,
            accuracy=self.accuracy,
            notes=self.notes,
            owner_team=self.owner_team,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rule_set_quota(code: str, label: str) -> RuleSetQuota:
    """Starts a rule set quota in status proposed."""
    return RuleSetQuota(
        code=code,
        label=label,
        segment="",
        name="",
        region="",
        revision=0,
        null_ratio=0.0,
        accuracy=0.0,
        notes="",
        owner_team="",
        capacity=0,
        status=RuleSetQuotaStatus.PROPOSED,
    )


class RuleSetQuotaRule(Protocol):
    """A rule a rule set quota must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetQuota) -> list[str]: ...


@dataclass
class RuleSetQuotaSegmentLengthRule:
    max_length: int

    def check(self, item: RuleSetQuota) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetQuotaAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetQuota) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetQuotaCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetQuotaNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetQuota) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetQuotaRequiredLabelRule:
    message: str

    def check(self, item: RuleSetQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetQuotaNameLengthRule:
    max_length: int

    def check(self, item: RuleSetQuota) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetQuotaValidator:
    """Runs every rule of a rule set quota."""

    rules: list[RuleSetQuotaRule]

    def validate(self, item: RuleSetQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_quota_validator() -> RuleSetQuotaValidator:
    return RuleSetQuotaValidator(
        rules=[RuleSetQuotaSegmentLengthRule(max_length=80), RuleSetQuotaAccuracyRangeRule(min=8.3, max=167.8), RuleSetQuotaCodePrefixRule(prefix="OPS"), RuleSetQuotaNullRatioRangeRule(min=4.5, max=3532.7), RuleSetQuotaRequiredLabelRule(message="rule set quota needs a value"), RuleSetQuotaNameLengthRule(max_length=80)],
    )


class RuleSetQuotaStore(Protocol):
    """Keeps rule set quotas by code."""

    def find(self, code: str) -> RuleSetQuota | None: ...

    def save(self, item: RuleSetQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetQuota]: ...


@dataclass
class MemoryRuleSetQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetQuota]
    order: list[str]

    def find(self, code: str) -> RuleSetQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetQuota) -> None:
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

    def list(self) -> list[RuleSetQuota]:
        out: list[RuleSetQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_quota_store() -> RuleSetQuotaStore:
    return MemoryRuleSetQuotaStore(items={}, order=[])


@dataclass
class CachedRuleSetQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetQuotaStore
    entries: dict[str, RuleSetQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetQuota]:
        return self.inner.list()


def new_cached_rule_set_quota_store(inner: MemoryRuleSetQuotaStore, ttl: int, clock: Clock) -> RuleSetQuotaStore:
    return CachedRuleSetQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetQuotaQuery:
    """Selects rule set quotas. Empty fields match all."""

    segment: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetQuota) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetQuota]) -> list[RuleSetQuota]:
        matched: list[RuleSetQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_quotas(store: RuleSetQuotaStore, query: RuleSetQuotaQuery) -> list[RuleSetQuota]:
    return query.apply(store.list())


class RuleSetQuotaAdjuster(Protocol):
    """One step of the rule set quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetQuota, value: float) -> float: ...


@dataclass
class CapRuleSetQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRuleSetQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentRuleSetQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RuleSetQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RuleSetQuotaEngine:
    """Runs the rule set quota steps in order and keeps a trace of each."""

    steps: list[RuleSetQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RuleSetQuota) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rule_set_quota_engine() -> RuleSetQuotaEngine:
    return RuleSetQuotaEngine(
        steps=[CapRuleSetQuotaAdjuster(cap=13583.0), PercentRuleSetQuotaAdjuster(percent=10.4), SegmentRuleSetQuotaAdjuster(factors={"north": 1.21, "central": 0.74})],
        trace=[],
        floor=4.2,
        ceiling=26614.7,
    )


@dataclass
class RuleSetQuotaManager:
    """Moves rule set quotas through their life cycle and keeps a journal of what it did."""

    store: RuleSetQuotaStore
    validator: RuleSetQuotaValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetQuotaStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetQuotaStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set quota {code} not found")
        result = self.engine.evaluate(item)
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


def new_rule_set_quota_manager(store: RuleSetQuotaStore, clock: Clock) -> RuleSetQuotaManager:
    return RuleSetQuotaManager(
        store=store,
        validator=default_rule_set_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_quota_engine(),
    )


def classify_rule_set_quota(score: float) -> str:
    """Names the band a rule set quota score falls in."""
    if score < 4.8:
        return "ok"
    if score < 48.8:
        return "high"
    return "critical"


def probe_rule_set_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
