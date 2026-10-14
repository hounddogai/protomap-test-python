"""Regional query plan policies: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalQueryPlanPolicyStatus(StrEnum):
    """Where a regional query plan policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalQueryPlanPolicy:
    """A regional query plan policy as the query plan team keeps it."""

    code: str
    title: str
    notes: str
    archived: bool
    job_id: str
    model_id: str
    revision: int
    status: RegionalQueryPlanPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalQueryPlanPolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalQueryPlanPolicyStatus) -> bool:
        match self.status:
            case RegionalQueryPlanPolicyStatus.PROPOSED:
                return next_ == RegionalQueryPlanPolicyStatus.REJECTED
            case RegionalQueryPlanPolicyStatus.APPROVED:
                match next_:
                    case RegionalQueryPlanPolicyStatus.REJECTED | RegionalQueryPlanPolicyStatus.WITHDRAWN:
                        return True
                return False
            case RegionalQueryPlanPolicyStatus.REJECTED:
                match next_:
                    case RegionalQueryPlanPolicyStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalQueryPlanPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional query plan policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> RegionalQueryPlanPolicy:
        return RegionalQueryPlanPolicy(
            code=self.code,
            title=self.title,
            notes=self.notes,
            archived=self.archived,
            job_id=self.job_id,
            model_id=self.model_id,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_query_plan_policy(code: str, title: str) -> RegionalQueryPlanPolicy:
    """Starts a regional query plan policy in status proposed."""
    return RegionalQueryPlanPolicy(
        code=code,
        title=title,
        notes="",
        archived=False,
        job_id="",
        model_id="",
        revision=0,
        status=RegionalQueryPlanPolicyStatus.PROPOSED,
    )


class RegionalQueryPlanPolicyRule(Protocol):
    """A rule a regional query plan policy must pass. Check returns its problems, or none."""

    def check(self, item: RegionalQueryPlanPolicy) -> list[str]: ...


@dataclass
class RegionalQueryPlanPolicyRequiredNotesRule:
    message: str

    def check(self, item: RegionalQueryPlanPolicy) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalQueryPlanPolicyNotesLengthRule:
    max_length: int

    def check(self, item: RegionalQueryPlanPolicy) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalQueryPlanPolicyArchivedGuardRule:
    limit: int

    def check(self, item: RegionalQueryPlanPolicy) -> list[str]:
        if item.archived and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while archived"]
        return []


@dataclass
class RegionalQueryPlanPolicyRevisionRangeRule:
    min: int
    max: int

    def check(self, item: RegionalQueryPlanPolicy) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalQueryPlanPolicyCodePrefixRule:
    prefix: str

    def check(self, item: RegionalQueryPlanPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalQueryPlanPolicyValidator:
    """Runs every rule of a regional query plan policy."""

    rules: list[RegionalQueryPlanPolicyRule]

    def validate(self, item: RegionalQueryPlanPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalQueryPlanPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalQueryPlanPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_query_plan_policy_validator() -> RegionalQueryPlanPolicyValidator:
    return RegionalQueryPlanPolicyValidator(
        rules=[RegionalQueryPlanPolicyRequiredNotesRule(message="regional query plan policy needs a value"), RegionalQueryPlanPolicyNotesLengthRule(max_length=255), RegionalQueryPlanPolicyArchivedGuardRule(limit=255), RegionalQueryPlanPolicyRevisionRangeRule(min=16, max=64), RegionalQueryPlanPolicyCodePrefixRule(prefix="X")],
    )


class RegionalQueryPlanPolicyStore(Protocol):
    """Keeps regional query plan policies by code."""

    def find(self, code: str) -> RegionalQueryPlanPolicy | None: ...

    def save(self, item: RegionalQueryPlanPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalQueryPlanPolicy]: ...


@dataclass
class MemoryRegionalQueryPlanPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalQueryPlanPolicy]
    order: list[str]

    def find(self, code: str) -> RegionalQueryPlanPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalQueryPlanPolicy) -> None:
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

    def list(self) -> list[RegionalQueryPlanPolicy]:
        out: list[RegionalQueryPlanPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_query_plan_policy_store() -> RegionalQueryPlanPolicyStore:
    return MemoryRegionalQueryPlanPolicyStore(items={}, order=[])


@dataclass
class CachedRegionalQueryPlanPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalQueryPlanPolicyStore
    entries: dict[str, RegionalQueryPlanPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalQueryPlanPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalQueryPlanPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalQueryPlanPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalQueryPlanPolicy]:
        return self.inner.list()


def new_cached_regional_query_plan_policy_store(
    inner: MemoryRegionalQueryPlanPolicyStore,
    ttl: int,
    clock: Clock,
) -> RegionalQueryPlanPolicyStore:
    return CachedRegionalQueryPlanPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalQueryPlanPolicyQuery:
    """Selects regional query plan policies. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalQueryPlanPolicy) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalQueryPlanPolicy]) -> list[RegionalQueryPlanPolicy]:
        matched: list[RegionalQueryPlanPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_query_plan_policies(
    store: RegionalQueryPlanPolicyStore,
    query: RegionalQueryPlanPolicyQuery,
) -> list[RegionalQueryPlanPolicy]:
    return query.apply(store.list())


class RegionalQueryPlanPolicyStep(Protocol):
    """One step of the regional query plan policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalQueryPlanPolicy, value: float) -> float: ...


@dataclass
class MinimumRegionalQueryPlanPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalQueryPlanPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRegionalQueryPlanPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalQueryPlanPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalQueryPlanPolicyRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: RegionalQueryPlanPolicy, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class CapRegionalQueryPlanPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalQueryPlanPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRegionalQueryPlanPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalQueryPlanPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalQueryPlanPolicyEngine:
    """Runs the regional query plan policy steps in order and keeps a trace of each."""

    steps: list[RegionalQueryPlanPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalQueryPlanPolicy) -> float:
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

    def evaluate_all(self, items: list[RegionalQueryPlanPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_query_plan_policy_engine(flags: Registry) -> RegionalQueryPlanPolicyEngine:
    return RegionalQueryPlanPolicyEngine(
        steps=[MinimumRegionalQueryPlanPolicyAdjuster(minimum=16.2), RoundingRegionalQueryPlanPolicyAdjuster(step=0.25), RegionalQueryPlanPolicyRevisionOffsetAdjuster(weight=0.86), CapRegionalQueryPlanPolicyAdjuster(cap=49554.0), FlaggedRegionalQueryPlanPolicyAdjuster(flags=flags, flag="regional-query-plan-policy-capped", percent=4.2)],
        trace=[],
        floor=4.7,
        ceiling=75294.0,
    )


@dataclass
class RegionalQueryPlanPolicyView:
    """How screens and exports show a regional query plan policy."""

    code: str
    title: str
    notes: str
    archived: str
    job_id: str
    model_id_text: str
    revision_text: str
    status_label: str


def to_regional_query_plan_policy_view(item: RegionalQueryPlanPolicy) -> RegionalQueryPlanPolicyView:
    return RegionalQueryPlanPolicyView(
        code=item.code,
        title=item.title,
        notes=item.notes,
        archived=f"{item.archived}",
        job_id=item.job_id,
        model_id_text=item.model_id,
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_regional_query_plan_policy_views(items: list[RegionalQueryPlanPolicy]) -> list[RegionalQueryPlanPolicyView]:
    views: list[RegionalQueryPlanPolicyView] = []
    for item in items:
        views.append(to_regional_query_plan_policy_view(item))
    return views


def sum_regional_query_plan_policy_view(view: RegionalQueryPlanPolicyView) -> float:
    parsed_revision = int(view.revision_text)
    return float(parsed_revision)


@dataclass
class RegionalQueryPlanPolicyReport:
    """Totals of regional query plan policies by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_regional_query_plan_policy_report(
    title: str,
    items: list[RegionalQueryPlanPolicy],
    clock: Clock,
) -> RegionalQueryPlanPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalQueryPlanPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalQueryPlanPolicyCoordinator:
    """Moves regional query plan policies through their life cycle and keeps a journal of what it did."""

    store: RegionalQueryPlanPolicyStore
    validator: RegionalQueryPlanPolicyValidator
    clock: Clock
    journal: list[str]
    engine: RegionalQueryPlanPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional query plan policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalQueryPlanPolicyStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional query plan policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalQueryPlanPolicyStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional query plan policy {code} not found")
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


def new_regional_query_plan_policy_coordinator(
    store: RegionalQueryPlanPolicyStore,
    clock: Clock,
    flags: Registry,
) -> RegionalQueryPlanPolicyCoordinator:
    return RegionalQueryPlanPolicyCoordinator(
        store=store,
        validator=default_regional_query_plan_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_query_plan_policy_engine(flags),
    )


def probe_regional_query_plan_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-query-plan-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_query_plan_policy_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
