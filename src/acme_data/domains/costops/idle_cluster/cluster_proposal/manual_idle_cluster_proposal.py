"""Manual idle cluster proposals: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualIdleClusterProposalStatus(StrEnum):
    """Where a manual idle cluster proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualIdleClusterProposal:
    """A manual idle cluster proposal as the idle cluster team keeps it."""

    code: str
    name: str
    ceiling: float
    column: str
    model_id: str
    weight: float
    batch_size: int
    reviewer: str
    duration_minutes: int
    status: ManualIdleClusterProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualIdleClusterProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualIdleClusterProposalStatus) -> bool:
        match self.status:
            case ManualIdleClusterProposalStatus.DRAFT:
                match next_:
                    case ManualIdleClusterProposalStatus.PENDING | ManualIdleClusterProposalStatus.ACTIVE:
                        return True
                return False
            case ManualIdleClusterProposalStatus.PENDING:
                return next_ == ManualIdleClusterProposalStatus.ACTIVE
            case ManualIdleClusterProposalStatus.ACTIVE:
                match next_:
                    case ManualIdleClusterProposalStatus.SUSPENDED | ManualIdleClusterProposalStatus.CLOSED:
                        return True
                return False
            case ManualIdleClusterProposalStatus.SUSPENDED:
                match next_:
                    case ManualIdleClusterProposalStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualIdleClusterProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual idle cluster proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual idle cluster proposal'} {self.code}"

    def projected_value(self) -> float:
        return round(self.ceiling * float(self.duration_minutes), 2)

    def copy(self) -> ManualIdleClusterProposal:
        return ManualIdleClusterProposal(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            column=self.column,
            model_id=self.model_id,
            weight=self.weight,
            batch_size=self.batch_size,
            reviewer=self.reviewer,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_idle_cluster_proposal(code: str, name: str) -> ManualIdleClusterProposal:
    """Starts a manual idle cluster proposal in status draft."""
    return ManualIdleClusterProposal(
        code=code,
        name=name,
        ceiling=0.0,
        column="",
        model_id="",
        weight=0.0,
        batch_size=0,
        reviewer="",
        duration_minutes=0,
        status=ManualIdleClusterProposalStatus.DRAFT,
    )


class ManualIdleClusterProposalRule(Protocol):
    """A rule a manual idle cluster proposal must pass. Check returns its problems, or none."""

    def check(self, item: ManualIdleClusterProposal) -> list[str]: ...


@dataclass
class ManualIdleClusterProposalCodeLengthRule:
    max_length: int

    def check(self, item: ManualIdleClusterProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualIdleClusterProposalRequiredModelIdRule:
    message: str

    def check(self, item: ManualIdleClusterProposal) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualIdleClusterProposalBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ManualIdleClusterProposal) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ManualIdleClusterProposalCodePrefixRule:
    prefix: str

    def check(self, item: ManualIdleClusterProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualIdleClusterProposalAllowedColumnRule:
    allowed: list[str]

    def check(self, item: ManualIdleClusterProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is missing"]
        return []


@dataclass
class ManualIdleClusterProposalCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ManualIdleClusterProposal) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualIdleClusterProposalValidator:
    """Runs every rule of a manual idle cluster proposal."""

    rules: list[ManualIdleClusterProposalRule]

    def validate(self, item: ManualIdleClusterProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualIdleClusterProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualIdleClusterProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_idle_cluster_proposal_validator() -> ManualIdleClusterProposalValidator:
    return ManualIdleClusterProposalValidator(
        rules=[ManualIdleClusterProposalCodeLengthRule(max_length=32), ManualIdleClusterProposalRequiredModelIdRule(message="manual idle cluster proposal needs this field"), ManualIdleClusterProposalBatchSizeRangeRule(min=64, max=3600), ManualIdleClusterProposalCodePrefixRule(prefix="ACM"), ManualIdleClusterProposalAllowedColumnRule(allowed=["regional", "adaptive", "scheduled"]), ManualIdleClusterProposalCeilingRangeRule(min=9.3, max=3408.3)],
    )


class ManualIdleClusterProposalStore(Protocol):
    """Keeps manual idle cluster proposals by code."""

    def find(self, code: str) -> ManualIdleClusterProposal | None: ...

    def save(self, item: ManualIdleClusterProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualIdleClusterProposal]: ...


@dataclass
class MemoryManualIdleClusterProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualIdleClusterProposal]
    order: list[str]

    def find(self, code: str) -> ManualIdleClusterProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualIdleClusterProposal) -> None:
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

    def list(self) -> list[ManualIdleClusterProposal]:
        out: list[ManualIdleClusterProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_idle_cluster_proposal_store() -> ManualIdleClusterProposalStore:
    return MemoryManualIdleClusterProposalStore(items={}, order=[])


@dataclass
class CachedManualIdleClusterProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualIdleClusterProposalStore
    entries: dict[str, ManualIdleClusterProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualIdleClusterProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualIdleClusterProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualIdleClusterProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualIdleClusterProposal]:
        return self.inner.list()


def new_cached_manual_idle_cluster_proposal_store(
    inner: MemoryManualIdleClusterProposalStore,
    ttl: int,
    clock: Clock,
) -> ManualIdleClusterProposalStore:
    return CachedManualIdleClusterProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualIdleClusterProposalQuery:
    """Selects manual idle cluster proposals. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualIdleClusterProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualIdleClusterProposal]) -> list[ManualIdleClusterProposal]:
        matched: list[ManualIdleClusterProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_idle_cluster_proposals(
    store: ManualIdleClusterProposalStore,
    query: ManualIdleClusterProposalQuery,
) -> list[ManualIdleClusterProposal]:
    return query.apply(store.list())


class ManualIdleClusterProposalStep(Protocol):
    """One step of the manual idle cluster proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualIdleClusterProposal, value: float) -> float: ...


@dataclass
class CapManualIdleClusterProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualIdleClusterProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingManualIdleClusterProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualIdleClusterProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumManualIdleClusterProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualIdleClusterProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualIdleClusterProposalEngine:
    """Runs the manual idle cluster proposal steps in order and keeps a trace of each."""

    steps: list[ManualIdleClusterProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualIdleClusterProposal) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[ManualIdleClusterProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_idle_cluster_proposal_engine() -> ManualIdleClusterProposalEngine:
    return ManualIdleClusterProposalEngine(
        steps=[CapManualIdleClusterProposalAdjuster(cap=35935.0), RoundingManualIdleClusterProposalAdjuster(step=0.05), MinimumManualIdleClusterProposalAdjuster(minimum=47.2)],
        trace=[],
        floor=1.2,
        ceiling=79981.4,
    )


@dataclass
class ManualIdleClusterProposalView:
    """How screens and exports show a manual idle cluster proposal."""

    code_text: str
    name_text: str
    ceiling: str
    column: str
    model_id: str
    weight_text: str
    batch_size: str
    reviewer: str
    duration_minutes: str
    status_label: str


def to_manual_idle_cluster_proposal_view(item: ManualIdleClusterProposal) -> ManualIdleClusterProposalView:
    return ManualIdleClusterProposalView(
        code_text=item.code,
        name_text=item.name,
        ceiling=format(item.ceiling, ".2f"),
        column=item.column,
        model_id=truncate(item.model_id, 120),
        weight_text=format(item.weight, ".2f"),
        batch_size=str(item.batch_size),
        reviewer=item.reviewer,
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_manual_idle_cluster_proposal_views(
    items: list[ManualIdleClusterProposal],
) -> list[ManualIdleClusterProposalView]:
    views: list[ManualIdleClusterProposalView] = []
    for item in items:
        views.append(to_manual_idle_cluster_proposal_view(item))
    return views


def sum_manual_idle_cluster_proposal_view(view: ManualIdleClusterProposalView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_weight = float(view.weight_text)
    parsed_batch_size = int(view.batch_size)
    return parsed_ceiling + parsed_weight + float(parsed_batch_size)


@dataclass
class ManualIdleClusterProposalReport:
    """Totals of manual idle cluster proposals by name."""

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


def build_manual_idle_cluster_proposal_report(
    title: str,
    items: list[ManualIdleClusterProposal],
    clock: Clock,
) -> ManualIdleClusterProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualIdleClusterProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualIdleClusterProposalDesk:
    """Moves manual idle cluster proposals through their life cycle and keeps a journal of what it did."""

    store: ManualIdleClusterProposalStore
    validator: ManualIdleClusterProposalValidator
    clock: Clock
    journal: list[str]
    engine: ManualIdleClusterProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual idle cluster proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualIdleClusterProposalStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual idle cluster proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualIdleClusterProposalStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual idle cluster proposal {code} not found")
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


def new_manual_idle_cluster_proposal_desk(
    store: ManualIdleClusterProposalStore,
    clock: Clock,
) -> ManualIdleClusterProposalDesk:
    return ManualIdleClusterProposalDesk(
        store=store,
        validator=default_manual_idle_cluster_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_idle_cluster_proposal_engine(),
    )


def normalize_manual_idle_cluster_proposal_code(code: str) -> str:
    """Puts a manual idle cluster proposal code in its canonical MICP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MICP-"):
        return clean
    return f"MICP-{clean.replace(' ', '-')}"


def probe_manual_idle_cluster_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-idle-cluster-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
