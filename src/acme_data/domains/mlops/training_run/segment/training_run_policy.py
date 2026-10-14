"""Training run policies: the record, its policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.mlops.training_run.manifests.legacy_training_run_batch import LegacyTrainingRunBatch
from acme_data.domains.mlops.training_run.manifests.training_run_group import training_run_group_weight
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TrainingRunPolicyStatus(StrEnum):
    """Where a training run policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TrainingRunPolicy:
    """One training run policy, with what the planners need to act on it."""

    code: str
    name: str
    checksum: str
    floor_value: float
    pinned: bool
    attributes: dict[str, str]
    status: TrainingRunPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunPolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TrainingRunPolicyStatus) -> bool:
        match self.status:
            case TrainingRunPolicyStatus.PROPOSED:
                return next_ == TrainingRunPolicyStatus.WITHDRAWN
            case TrainingRunPolicyStatus.APPROVED:
                return next_ == TrainingRunPolicyStatus.WITHDRAWN
            case TrainingRunPolicyStatus.REJECTED:
                return next_ == TrainingRunPolicyStatus.WITHDRAWN
        return False

    def move_to(self, next_: TrainingRunPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'training run policy'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> TrainingRunPolicy:
        return TrainingRunPolicy(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            floor_value=self.floor_value,
            pinned=self.pinned,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_training_run_policy(code: str, name: str) -> TrainingRunPolicy:
    """Starts a training run policy in status proposed."""
    return TrainingRunPolicy(
        code=code,
        name=name,
        checksum="",
        floor_value=0.0,
        pinned=False,
        attributes={},
        status=TrainingRunPolicyStatus.PROPOSED,
    )


def training_run_policy_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_training_run_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_legacy_training_run_batches_for_policy(items: list[LegacyTrainingRunBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_training_run_policies_from_batch(items: list[LegacyTrainingRunBatch]) -> list[TrainingRunPolicy]:
    out: list[TrainingRunPolicy] = []
    for item in items:
        derived = new_training_run_policy(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_training_run_policy(item: TrainingRunPolicy) -> float:
    return training_run_group_weight(4, True)
