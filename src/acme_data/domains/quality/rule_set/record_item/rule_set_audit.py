"""Rule set audits: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RuleSetAuditStatus(StrEnum):
    """Where a rule set audit is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RuleSetAudit:
    """A rule set audit as the rule set team keeps it."""

    code: str
    title: str
    grace_days: int
    owner_team: str
    name: str
    ratio: float
    ceiling: float
    weight: float
    active: bool
    status: RuleSetAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetAuditStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RuleSetAuditStatus) -> bool:
        match self.status:
            case RuleSetAuditStatus.NEW:
                match next_:
                    case RuleSetAuditStatus.RUNNING | RuleSetAuditStatus.DONE:
                        return True
                return False
            case RuleSetAuditStatus.QUEUED:
                return next_ == RuleSetAuditStatus.RUNNING or next_ == RuleSetAuditStatus.DONE
            case RuleSetAuditStatus.RUNNING:
                match next_:
                    case RuleSetAuditStatus.FAILED:
                        return True
                return False
            case RuleSetAuditStatus.DONE:
                return next_ == RuleSetAuditStatus.FAILED
        return False

    def move_to(self, next_: RuleSetAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_exposure(self) -> float:
        return round(self.weight * self.ceiling, 2)

    def copy(self) -> RuleSetAudit:
        return RuleSetAudit(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            owner_team=self.owner_team,
            name=self.name,
            ratio=self.ratio,
            ceiling=self.ceiling,
            weight=self.weight,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rule_set_audit(code: str, title: str) -> RuleSetAudit:
    """Starts a rule set audit in status new."""
    return RuleSetAudit(
        code=code,
        title=title,
        grace_days=0,
        owner_team="",
        name="",
        ratio=0.0,
        ceiling=0.0,
        weight=0.0,
        active=False,
        status=RuleSetAuditStatus.NEW,
    )


class RuleSetAuditRule(Protocol):
    """A rule a rule set audit must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetAudit) -> list[str]: ...


@dataclass
class RuleSetAuditNameLengthRule:
    max_length: int

    def check(self, item: RuleSetAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetAuditRequiredTitleRule:
    message: str

    def check(self, item: RuleSetAudit) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetAuditTitleLengthRule:
    max_length: int

    def check(self, item: RuleSetAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetAuditGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetAudit) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class RuleSetAuditOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RuleSetAudit) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetAuditWeightRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetAudit) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class RuleSetAuditValidator:
    """Runs every rule of a rule set audit."""

    rules: list[RuleSetAuditRule]

    def validate(self, item: RuleSetAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_audit_validator() -> RuleSetAuditValidator:
    return RuleSetAuditValidator(
        rules=[RuleSetAuditNameLengthRule(max_length=3600), RuleSetAuditRequiredTitleRule(message="rule set audit needs a value"), RuleSetAuditTitleLengthRule(max_length=1000), RuleSetAuditGraceDaysRangeRule(min=120, max=1000), RuleSetAuditOwnerTeamLengthRule(max_length=86400), RuleSetAuditWeightRangeRule(min=1.3, max=3303.1)],
    )


class RuleSetAuditStore(Protocol):
    """Keeps rule set audits by code."""

    def find(self, code: str) -> RuleSetAudit | None: ...

    def save(self, item: RuleSetAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetAudit]: ...


@dataclass
class MemoryRuleSetAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetAudit]
    order: list[str]

    def find(self, code: str) -> RuleSetAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetAudit) -> None:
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

    def list(self) -> list[RuleSetAudit]:
        out: list[RuleSetAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_audit_store() -> RuleSetAuditStore:
    return MemoryRuleSetAuditStore(items={}, order=[])


@dataclass
class CachedRuleSetAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetAuditStore
    entries: dict[str, RuleSetAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetAudit]:
        return self.inner.list()


def new_cached_rule_set_audit_store(inner: MemoryRuleSetAuditStore, ttl: int, clock: Clock) -> RuleSetAuditStore:
    return CachedRuleSetAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetAuditQuery:
    """Selects rule set audits. Empty fields match all."""

    owner_team: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetAudit) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetAudit]) -> list[RuleSetAudit]:
        matched: list[RuleSetAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_audits(store: RuleSetAuditStore, query: RuleSetAuditQuery) -> list[RuleSetAudit]:
    return query.apply(store.list())


class RuleSetAuditModifier(Protocol):
    """One step of the rule set audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetAudit, value: float) -> float: ...


@dataclass
class CapRuleSetAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRuleSetAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RuleSetAuditCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: RuleSetAudit, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class RoundingRuleSetAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RuleSetAuditEngine:
    """Runs the rule set audit steps in order and keeps a trace of each."""

    steps: list[RuleSetAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RuleSetAudit) -> float:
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

    def evaluate_all(self, items: list[RuleSetAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rule_set_audit_engine(flags: Registry) -> RuleSetAuditEngine:
    return RuleSetAuditEngine(
        steps=[CapRuleSetAuditAdjuster(cap=44529.0), FlaggedRuleSetAuditAdjuster(flags=flags, flag="rule-set-audit-capped", percent=-0.9), RuleSetAuditCeilingOffsetAdjuster(weight=1.07), RoundingRuleSetAuditAdjuster(step=0.1)],
        trace=[],
        floor=4.9,
        ceiling=36497.5,
    )


@dataclass
class RuleSetAuditCoordinator:
    """Moves rule set audits through their life cycle and keeps a journal of what it did."""

    store: RuleSetAuditStore
    validator: RuleSetAuditValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetAuditStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetAuditStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set audit {code} not found")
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


def new_rule_set_audit_coordinator(
    store: RuleSetAuditStore,
    clock: Clock,
    flags: Registry,
) -> RuleSetAuditCoordinator:
    return RuleSetAuditCoordinator(
        store=store,
        validator=default_rule_set_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_audit_engine(flags),
    )


def rule_set_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_rule_set_audit_code(code: str) -> str:
    """Puts a rule set audit code in its canonical RSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSA-"):
        return clean
    return f"RSA-{clean.replace(' ', '-')}"


def probe_rule_set_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
