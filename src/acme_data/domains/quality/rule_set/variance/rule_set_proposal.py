"""Rule set proposals: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.notice.adaptive_profile_preference import AdaptiveProfilePreference
from acme_data.domains.quality.profile.notice.profile_preference import profile_preference_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RuleSetProposalStatus(StrEnum):
    """Where a rule set proposal is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RuleSetProposal:
    """A rule set proposal as the rule set team keeps it."""

    code: str
    title: str
    accuracy: float
    limit: int
    partition: str
    locale: str
    reviewer: str
    revision: int
    batch_size: int
    status: RuleSetProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetProposalStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RuleSetProposalStatus) -> bool:
        match self.status:
            case RuleSetProposalStatus.CREATED:
                match next_:
                    case RuleSetProposalStatus.PUBLISHED | RuleSetProposalStatus.RETIRED:
                        return True
                return False
            case RuleSetProposalStatus.VALIDATED:
                return next_ == RuleSetProposalStatus.PUBLISHED or next_ == RuleSetProposalStatus.RETIRED
            case RuleSetProposalStatus.PUBLISHED:
                match next_:
                    case RuleSetProposalStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'rule set proposal'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.revision) * self.accuracy, 2)

    def copy(self) -> RuleSetProposal:
        return RuleSetProposal(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            limit=self.limit,
            partition=self.partition,
            locale=self.locale,
            reviewer=self.reviewer,
            revision=self.revision,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rule_set_proposal(code: str, title: str) -> RuleSetProposal:
    """Starts a rule set proposal in status created."""
    return RuleSetProposal(
        code=code,
        title=title,
        accuracy=0.0,
        limit=0,
        partition="",
        locale="",
        reviewer="",
        revision=0,
        batch_size=0,
        status=RuleSetProposalStatus.CREATED,
    )


class RuleSetProposalRule(Protocol):
    """A rule a rule set proposal must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetProposal) -> list[str]: ...


@dataclass
class RuleSetProposalCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetProposalAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: RuleSetProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is above maximum"]
        return []


@dataclass
class RuleSetProposalRequiredCodeRule:
    message: str

    def check(self, item: RuleSetProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetProposalRequiredTitleRule:
    message: str

    def check(self, item: RuleSetProposal) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetProposalValidator:
    """Runs every rule of a rule set proposal."""

    rules: list[RuleSetProposalRule]

    def validate(self, item: RuleSetProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_proposal_validator() -> RuleSetProposalValidator:
    return RuleSetProposalValidator(
        rules=[RuleSetProposalCodePrefixRule(prefix="Q"), RuleSetProposalAllowedPartitionRule(allowed=["lenient", "global", "regional"]), RuleSetProposalRequiredCodeRule(message="rule set proposal needs this field"), RuleSetProposalRequiredTitleRule(message="rule set proposal needs this field")],
    )


class RuleSetProposalStore(Protocol):
    """Keeps rule set proposals by code."""

    def find(self, code: str) -> RuleSetProposal | None: ...

    def save(self, item: RuleSetProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetProposal]: ...


@dataclass
class MemoryRuleSetProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetProposal]
    order: list[str]

    def find(self, code: str) -> RuleSetProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetProposal) -> None:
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

    def list(self) -> list[RuleSetProposal]:
        out: list[RuleSetProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_proposal_store() -> RuleSetProposalStore:
    return MemoryRuleSetProposalStore(items={}, order=[])


@dataclass
class CachedRuleSetProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetProposalStore
    entries: dict[str, RuleSetProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetProposal]:
        return self.inner.list()


def new_cached_rule_set_proposal_store(
    inner: MemoryRuleSetProposalStore,
    ttl: int,
    clock: Clock,
) -> RuleSetProposalStore:
    return CachedRuleSetProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetProposalQuery:
    """Selects rule set proposals. Empty fields match all."""

    locale: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetProposal) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetProposal]) -> list[RuleSetProposal]:
        matched: list[RuleSetProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_proposals(store: RuleSetProposalStore, query: RuleSetProposalQuery) -> list[RuleSetProposal]:
    return query.apply(store.list())


class RuleSetProposalStep(Protocol):
    """One step of the rule set proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetProposal, value: float) -> float: ...


@dataclass
class RuleSetProposalBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: RuleSetProposal, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class MinimumRuleSetProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRuleSetProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RuleSetProposalEngine:
    """Runs the rule set proposal steps in order and keeps a trace of each."""

    steps: list[RuleSetProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RuleSetProposal) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rule_set_proposal_engine(flags: Registry) -> RuleSetProposalEngine:
    return RuleSetProposalEngine(
        steps=[RuleSetProposalBatchSizeOffsetAdjuster(weight=1.35), MinimumRuleSetProposalAdjuster(minimum=42.9), FlaggedRuleSetProposalAdjuster(flags=flags, flag="rule-set-proposal-seasonal", percent=5.9)],
        trace=[],
        floor=0.8,
        ceiling=94528.9,
    )


@dataclass
class RuleSetProposalView:
    """How screens and exports show a rule set proposal."""

    code: str
    title: str
    accuracy_text: str
    limit: str
    partition: str
    locale: str
    reviewer: str
    revision: str
    batch_size: str
    status_label: str


def to_rule_set_proposal_view(item: RuleSetProposal) -> RuleSetProposalView:
    return RuleSetProposalView(
        code=item.code,
        title=item.title,
        accuracy_text=format(item.accuracy, ".2f"),
        limit=str(item.limit),
        partition=truncate(item.partition, 40),
        locale=item.locale,
        reviewer=item.reviewer,
        revision=str(item.revision),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_proposal_views(items: list[RuleSetProposal]) -> list[RuleSetProposalView]:
    views: list[RuleSetProposalView] = []
    for item in items:
        views.append(to_rule_set_proposal_view(item))
    return views


def sum_rule_set_proposal_view(view: RuleSetProposalView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_limit = int(view.limit)
    parsed_revision = int(view.revision)
    return parsed_accuracy + float(parsed_limit) + float(parsed_revision)


@dataclass
class RuleSetProposalReport:
    """Totals of rule set proposals by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_rule_set_proposal_report(title: str, items: list[RuleSetProposal], clock: Clock) -> RuleSetProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return RuleSetProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RuleSetProposalService:
    """Moves rule set proposals through their life cycle and keeps a journal of what it did."""

    store: RuleSetProposalStore
    validator: RuleSetProposalValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetProposalStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetProposalStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set proposal {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_rule_set_proposal_service(
    store: RuleSetProposalStore,
    clock: Clock,
    flags: Registry,
) -> RuleSetProposalService:
    return RuleSetProposalService(
        store=store,
        validator=default_rule_set_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_proposal_engine(flags),
    )


def merge_rule_set_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rule_set_proposal_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_rule_set_proposal_code(code: str) -> str:
    """Puts a rule set proposal code in its canonical RSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSP-"):
        return clean
    return f"RSP-{clean.replace(' ', '-')}"


def probe_rule_set_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_profile_preferences_for_proposal(items: list[AdaptiveProfilePreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_rule_set_proposals_from_preference(items: list[AdaptiveProfilePreference]) -> list[RuleSetProposal]:
    out: list[RuleSetProposal] = []
    for item in items:
        derived = new_rule_set_proposal(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def compute_rule_set_proposal(item: RuleSetProposal) -> str:
    return profile_preference_bucket(item.adjusted_total())
