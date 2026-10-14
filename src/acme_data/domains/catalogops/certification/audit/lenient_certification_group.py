"""Lenient certification groups: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.classification_claim.default_classification_claim import (
    default_classification_claim_weight,
)
from acme_data.domains.catalogops.classification.classification_claim.lenient_classification_profile import (
    LenientClassificationProfile,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientCertificationGroupStatus(StrEnum):
    """Where a lenient certification group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientCertificationGroup:
    """A lenient certification group as the certification team keeps it."""

    code: str
    title: str
    margin: float
    null_ratio: float
    drift: float
    owner_team: str
    status: LenientCertificationGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCertificationGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientCertificationGroupStatus) -> bool:
        match self.status:
            case LenientCertificationGroupStatus.NEW:
                return next_ == LenientCertificationGroupStatus.RUNNING
            case LenientCertificationGroupStatus.QUEUED:
                match next_:
                    case LenientCertificationGroupStatus.RUNNING | LenientCertificationGroupStatus.DONE:
                        return True
                return False
            case LenientCertificationGroupStatus.RUNNING:
                match next_:
                    case LenientCertificationGroupStatus.DONE | LenientCertificationGroupStatus.FAILED:
                        return True
                return False
            case LenientCertificationGroupStatus.DONE:
                return next_ == LenientCertificationGroupStatus.FAILED
        return False

    def move_to(self, next_: LenientCertificationGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient certification group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(self.margin * self.null_ratio, 2)

    def copy(self) -> LenientCertificationGroup:
        return LenientCertificationGroup(
            code=self.code,
            title=self.title,
            margin=self.margin,
            null_ratio=self.null_ratio,
            drift=self.drift,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_lenient_certification_group(code: str, title: str) -> LenientCertificationGroup:
    """Starts a lenient certification group in status new."""
    return LenientCertificationGroup(
        code=code,
        title=title,
        margin=0.0,
        null_ratio=0.0,
        drift=0.0,
        owner_team="",
        status=LenientCertificationGroupStatus.NEW,
    )


class LenientCertificationGroupRule(Protocol):
    """A rule a lenient certification group must pass. Check returns its problems, or none."""

    def check(self, item: LenientCertificationGroup) -> list[str]: ...


@dataclass
class LenientCertificationGroupRequiredCodeRule:
    message: str

    def check(self, item: LenientCertificationGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCertificationGroupOwnerTeamLengthRule:
    max_length: int

    def check(self, item: LenientCertificationGroup) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCertificationGroupRequiredOwnerTeamRule:
    message: str

    def check(self, item: LenientCertificationGroup) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCertificationGroupRequiredTitleRule:
    message: str

    def check(self, item: LenientCertificationGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCertificationGroupValidator:
    """Runs every rule of a lenient certification group."""

    rules: list[LenientCertificationGroupRule]

    def validate(self, item: LenientCertificationGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientCertificationGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCertificationGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_certification_group_validator() -> LenientCertificationGroupValidator:
    return LenientCertificationGroupValidator(
        rules=[LenientCertificationGroupRequiredCodeRule(message="lenient certification group needs a value"), LenientCertificationGroupOwnerTeamLengthRule(max_length=255), LenientCertificationGroupRequiredOwnerTeamRule(message="lenient certification group needs a value"), LenientCertificationGroupRequiredTitleRule(message="lenient certification group needs a value")],
    )


class LenientCertificationGroupStore(Protocol):
    """Keeps lenient certification groups by code."""

    def find(self, code: str) -> LenientCertificationGroup | None: ...

    def save(self, item: LenientCertificationGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCertificationGroup]: ...


@dataclass
class MemoryLenientCertificationGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCertificationGroup]
    order: list[str]

    def find(self, code: str) -> LenientCertificationGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCertificationGroup) -> None:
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

    def list(self) -> list[LenientCertificationGroup]:
        out: list[LenientCertificationGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_certification_group_store() -> LenientCertificationGroupStore:
    return MemoryLenientCertificationGroupStore(items={}, order=[])


@dataclass
class CachedLenientCertificationGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCertificationGroupStore
    entries: dict[str, LenientCertificationGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCertificationGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCertificationGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCertificationGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCertificationGroup]:
        return self.inner.list()


def new_cached_lenient_certification_group_store(
    inner: MemoryLenientCertificationGroupStore,
    ttl: int,
    clock: Clock,
) -> LenientCertificationGroupStore:
    return CachedLenientCertificationGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCertificationGroupQuery:
    """Selects lenient certification groups. Empty fields match all."""

    owner_team: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCertificationGroup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCertificationGroup]) -> list[LenientCertificationGroup]:
        matched: list[LenientCertificationGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_certification_groups(
    store: LenientCertificationGroupStore,
    query: LenientCertificationGroupQuery,
) -> list[LenientCertificationGroup]:
    return query.apply(store.list())


class LenientCertificationGroupStep(Protocol):
    """One step of the lenient certification group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientCertificationGroup, value: float) -> float: ...


@dataclass
class FlaggedLenientCertificationGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientCertificationGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientCertificationGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientCertificationGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLenientCertificationGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientCertificationGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamLenientCertificationGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: LenientCertificationGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientCertificationGroupEngine:
    """Runs the lenient certification group steps in order and keeps a trace of each."""

    steps: list[LenientCertificationGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientCertificationGroup) -> float:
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

    def evaluate_all(self, items: list[LenientCertificationGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_certification_group_engine(flags: Registry) -> LenientCertificationGroupEngine:
    return LenientCertificationGroupEngine(
        steps=[FlaggedLenientCertificationGroupAdjuster(flags=flags, flag="lenient-certification-group-scheduled", percent=-5.3), TieredLenientCertificationGroupAdjuster(bounds=[5439.0, 6789.0, 8670.0, 9812.0], rates=[0.96, 0.83, 1.08, 1.05]), CapLenientCertificationGroupAdjuster(cap=20033.0), OwnerTeamLenientCertificationGroupAdjuster(factors={"online": 0.98, "north": 1.16, "south": 1.35})],
        trace=[],
        floor=1.8,
        ceiling=33480.6,
    )


@dataclass
class LenientCertificationGroupView:
    """How screens and exports show a lenient certification group."""

    code: str
    title: str
    margin: str
    null_ratio: str
    drift: str
    owner_team_text: str
    status_label: str


def to_lenient_certification_group_view(item: LenientCertificationGroup) -> LenientCertificationGroupView:
    return LenientCertificationGroupView(
        code=item.code,
        title=truncate(item.title, 80),
        margin=format(item.margin, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        drift=format(item.drift, ".2f"),
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_certification_group_views(
    items: list[LenientCertificationGroup],
) -> list[LenientCertificationGroupView]:
    views: list[LenientCertificationGroupView] = []
    for item in items:
        views.append(to_lenient_certification_group_view(item))
    return views


def sum_lenient_certification_group_view(view: LenientCertificationGroupView) -> float:
    parsed_margin = float(view.margin)
    parsed_null_ratio = float(view.null_ratio)
    parsed_drift = float(view.drift)
    return parsed_margin + parsed_null_ratio + parsed_drift


@dataclass
class LenientCertificationGroupManager:
    """Moves lenient certification groups through their life cycle and keeps a journal of what it did."""

    store: LenientCertificationGroupStore
    validator: LenientCertificationGroupValidator
    clock: Clock
    journal: list[str]
    engine: LenientCertificationGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient certification group {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientCertificationGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient certification group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientCertificationGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient certification group {code} not found")
        result = self.engine.compute(item)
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


def new_lenient_certification_group_manager(
    store: LenientCertificationGroupStore,
    clock: Clock,
    flags: Registry,
) -> LenientCertificationGroupManager:
    return LenientCertificationGroupManager(
        store=store,
        validator=default_lenient_certification_group_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_certification_group_engine(flags),
    )


def classify_lenient_certification_group(score: float) -> str:
    """Names the band a lenient certification group score falls in."""
    if score < 44.5:
        return "high"
    if score < 52.3:
        return "medium"
    if score < 53.2:
        return "low"
    if score < 88.7:
        return "minimal"
    return "elevated"


def normalize_lenient_certification_group_code(code: str) -> str:
    """Puts a lenient certification group code in its canonical LCG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCG-"):
        return clean
    return f"LCG-{clean.replace(' ', '-')}"


def probe_lenient_certification_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-certification-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_certification_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92521.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92521.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_classification_profiles_for_group(
    items: list[LenientClassificationProfile],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_lenient_certification_groups_from_profile(
    items: list[LenientClassificationProfile],
) -> list[LenientCertificationGroup]:
    out: list[LenientCertificationGroup] = []
    for item in items:
        derived = new_lenient_certification_group(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_lenient_certification_group(item: LenientCertificationGroup) -> float:
    return default_classification_claim_weight(9, True)
