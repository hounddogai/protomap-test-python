"""Tiered masking rule proposals: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredMaskingRuleProposalStatus(StrEnum):
    """Where a tiered masking rule proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredMaskingRuleProposal:
    """A tiered masking rule proposal as the masking rule team keeps it."""

    code: str
    name: str
    owner_team: str
    feature_name: str
    window_days: int
    status: TieredMaskingRuleProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMaskingRuleProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredMaskingRuleProposalStatus) -> bool:
        match self.status:
            case TieredMaskingRuleProposalStatus.OPEN:
                match next_:
                    case TieredMaskingRuleProposalStatus.IN_REVIEW | TieredMaskingRuleProposalStatus.REOPENED:
                        return True
                return False
            case TieredMaskingRuleProposalStatus.IN_REVIEW:
                match next_:
                    case TieredMaskingRuleProposalStatus.RESOLVED | TieredMaskingRuleProposalStatus.ARCHIVED:
                        return True
                return False
            case TieredMaskingRuleProposalStatus.RESOLVED:
                return next_ == TieredMaskingRuleProposalStatus.ARCHIVED
            case TieredMaskingRuleProposalStatus.REOPENED:
                return next_ == TieredMaskingRuleProposalStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredMaskingRuleProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered masking rule proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> TieredMaskingRuleProposal:
        return TieredMaskingRuleProposal(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            feature_name=self.feature_name,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_masking_rule_proposal(code: str, name: str) -> TieredMaskingRuleProposal:
    """Starts a tiered masking rule proposal in status open."""
    return TieredMaskingRuleProposal(
        code=code,
        name=name,
        owner_team="",
        feature_name="",
        window_days=0,
        status=TieredMaskingRuleProposalStatus.OPEN,
    )


class TieredMaskingRuleProposalRule(Protocol):
    """A rule a tiered masking rule proposal must pass. Check returns its problems, or none."""

    def check(self, item: TieredMaskingRuleProposal) -> list[str]: ...


@dataclass
class TieredMaskingRuleProposalCodeLengthRule:
    max_length: int

    def check(self, item: TieredMaskingRuleProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMaskingRuleProposalOwnerTeamLengthRule:
    max_length: int

    def check(self, item: TieredMaskingRuleProposal) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMaskingRuleProposalNameLengthRule:
    max_length: int

    def check(self, item: TieredMaskingRuleProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMaskingRuleProposalWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: TieredMaskingRuleProposal) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class TieredMaskingRuleProposalCodePrefixRule:
    prefix: str

    def check(self, item: TieredMaskingRuleProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredMaskingRuleProposalRequiredFeatureNameRule:
    message: str

    def check(self, item: TieredMaskingRuleProposal) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredMaskingRuleProposalValidator:
    """Runs every rule of a tiered masking rule proposal."""

    rules: list[TieredMaskingRuleProposalRule]

    def validate(self, item: TieredMaskingRuleProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredMaskingRuleProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredMaskingRuleProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_masking_rule_proposal_validator() -> TieredMaskingRuleProposalValidator:
    return TieredMaskingRuleProposalValidator(
        rules=[TieredMaskingRuleProposalCodeLengthRule(max_length=1000), TieredMaskingRuleProposalOwnerTeamLengthRule(max_length=64), TieredMaskingRuleProposalNameLengthRule(max_length=32), TieredMaskingRuleProposalWindowDaysRangeRule(min=32, max=32), TieredMaskingRuleProposalCodePrefixRule(prefix="ACM"), TieredMaskingRuleProposalRequiredFeatureNameRule(message="tiered masking rule proposal needs a value")],
    )


class TieredMaskingRuleProposalStore(Protocol):
    """Keeps tiered masking rule proposals by code."""

    def find(self, code: str) -> TieredMaskingRuleProposal | None: ...

    def save(self, item: TieredMaskingRuleProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMaskingRuleProposal]: ...


@dataclass
class MemoryTieredMaskingRuleProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMaskingRuleProposal]
    order: list[str]

    def find(self, code: str) -> TieredMaskingRuleProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMaskingRuleProposal) -> None:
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

    def list(self) -> list[TieredMaskingRuleProposal]:
        out: list[TieredMaskingRuleProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_masking_rule_proposal_store() -> TieredMaskingRuleProposalStore:
    return MemoryTieredMaskingRuleProposalStore(items={}, order=[])


@dataclass
class CachedTieredMaskingRuleProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMaskingRuleProposalStore
    entries: dict[str, TieredMaskingRuleProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMaskingRuleProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMaskingRuleProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMaskingRuleProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMaskingRuleProposal]:
        return self.inner.list()


def new_cached_tiered_masking_rule_proposal_store(
    inner: MemoryTieredMaskingRuleProposalStore,
    ttl: int,
    clock: Clock,
) -> TieredMaskingRuleProposalStore:
    return CachedTieredMaskingRuleProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredMaskingRuleProposalQuery:
    """Selects tiered masking rule proposals. Empty fields match all."""

    owner_team: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMaskingRuleProposal) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMaskingRuleProposal]) -> list[TieredMaskingRuleProposal]:
        matched: list[TieredMaskingRuleProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_masking_rule_proposals(
    store: TieredMaskingRuleProposalStore,
    query: TieredMaskingRuleProposalQuery,
) -> list[TieredMaskingRuleProposal]:
    return query.apply(store.list())


class TieredMaskingRuleProposalStep(Protocol):
    """One step of the tiered masking rule proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredMaskingRuleProposal, value: float) -> float: ...


@dataclass
class FlaggedTieredMaskingRuleProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredMaskingRuleProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredMaskingRuleProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredMaskingRuleProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumTieredMaskingRuleProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredMaskingRuleProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingTieredMaskingRuleProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredMaskingRuleProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredMaskingRuleProposalWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: TieredMaskingRuleProposal, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class OwnerTeamTieredMaskingRuleProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: TieredMaskingRuleProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredMaskingRuleProposalEngine:
    """Runs the tiered masking rule proposal steps in order and keeps a trace of each."""

    steps: list[TieredMaskingRuleProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredMaskingRuleProposal) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[TieredMaskingRuleProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_masking_rule_proposal_engine(flags: Registry) -> TieredMaskingRuleProposalEngine:
    return TieredMaskingRuleProposalEngine(
        steps=[FlaggedTieredMaskingRuleProposalAdjuster(flags=flags, flag="tiered-masking-rule-proposal-primary", percent=-6.1), CapTieredMaskingRuleProposalAdjuster(cap=25120.0), MinimumTieredMaskingRuleProposalAdjuster(minimum=3.7), RoundingTieredMaskingRuleProposalAdjuster(step=0.25), TieredMaskingRuleProposalWindowDaysOffsetAdjuster(weight=1.36), OwnerTeamTieredMaskingRuleProposalAdjuster(factors={"south": 1.16})],
        trace=[],
        floor=2.5,
        ceiling=34231.6,
    )


@dataclass
class TieredMaskingRuleProposalView:
    """How screens and exports show a tiered masking rule proposal."""

    code: str
    name: str
    owner_team: str
    feature_name_text: str
    window_days: str
    status_label: str


def to_tiered_masking_rule_proposal_view(item: TieredMaskingRuleProposal) -> TieredMaskingRuleProposalView:
    return TieredMaskingRuleProposalView(
        code=truncate(item.code, 40),
        name=item.name,
        owner_team=item.owner_team,
        feature_name_text=item.feature_name,
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_masking_rule_proposal_views(
    items: list[TieredMaskingRuleProposal],
) -> list[TieredMaskingRuleProposalView]:
    views: list[TieredMaskingRuleProposalView] = []
    for item in items:
        views.append(to_tiered_masking_rule_proposal_view(item))
    return views


def sum_tiered_masking_rule_proposal_view(view: TieredMaskingRuleProposalView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


@dataclass
class TieredMaskingRuleProposalWorkflow:
    """Moves tiered masking rule proposals through their life cycle and keeps a journal of what it did."""

    store: TieredMaskingRuleProposalStore
    validator: TieredMaskingRuleProposalValidator
    clock: Clock
    journal: list[str]
    engine: TieredMaskingRuleProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered masking rule proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredMaskingRuleProposalStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered masking rule proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredMaskingRuleProposalStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered masking rule proposal {code} not found")
        result = self.engine.run(item)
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


def new_tiered_masking_rule_proposal_workflow(
    store: TieredMaskingRuleProposalStore,
    clock: Clock,
    flags: Registry,
) -> TieredMaskingRuleProposalWorkflow:
    return TieredMaskingRuleProposalWorkflow(
        store=store,
        validator=default_tiered_masking_rule_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_masking_rule_proposal_engine(flags),
    )


def tiered_masking_rule_proposal_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_tiered_masking_rule_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-masking-rule-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_masking_rule_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8487.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8487.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_tiered_masking_rule_proposal_code(code: str) -> str:
    """Puts a tiered masking rule proposal code in its canonical TMRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TMRP-"):
        return clean
    return f"TMRP-{clean.replace(' ', '-')}"
