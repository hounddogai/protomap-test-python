"""Carry labeling task rules subject: reads acme.labeling.v1.LabelingTaskValidationService/GetLabelingTaskRules and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.datahub.v1 import data_share_reporting_service_pb2 as datahub_v1_data_share_reporting_service_pb2
from acme.datahub.v1 import data_share_reporting_service_pb2_grpc as datahub_v1_data_share_reporting_service_pb2_grpc
from acme.labeling.v1 import labeling_task_validation_service_pb2 as labeling_v1_labeling_task_validation_service_pb2
from acme.labeling.v1 import (
    labeling_task_validation_service_pb2_grpc as labeling_v1_labeling_task_validation_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    model_version_lifecycle_service_pb2 as modelregistry_v1_model_version_lifecycle_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_lifecycle_service_pb2_grpc as modelregistry_v1_model_version_lifecycle_service_pb2_grpc,
)

from acme_data.kit.text import normalize
from acme_data.platform.rpc import retry_transient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CarryLabelingTaskRulesSubjectRecord:
    """What carry_labeling_task_rules_subject keeps of each GetLabelingTaskRules response."""

    subject: str
    message: str
    labeling_task_id: str


class CarryLabelingTaskRulesSubjectDestination(Protocol):
    """Where carry_labeling_task_rules_subject hands each record."""

    async def apply(self, record: CarryLabelingTaskRulesSubjectRecord) -> None: ...


class CarryLabelingTaskRulesSubjectDataShareReporting:
    """Passes records to acme.datahub.v1.DataShareReportingService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = datahub_v1_data_share_reporting_service_pb2_grpc.DataShareReportingServiceStub(channel)

    @retry_transient
    async def apply(self, record: CarryLabelingTaskRulesSubjectRecord) -> None:
        await self.stub.ListDataShareReports(
            datahub_v1_data_share_reporting_service_pb2.ListDataShareReportsRequest(
                order_by=record.subject,
                filter=datahub_v1_data_share_reporting_service_pb2.ListDataShareReportsRequest.Filter(
                    query=record.labeling_task_id,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.message),
            ),
            timeout=10,
        )


class CarryLabelingTaskRulesSubjectModelVersionLifecycle:
    """Passes records to acme.modelregistry.v1.ModelVersionLifecycleService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_model_version_lifecycle_service_pb2_grpc.ModelVersionLifecycleServiceStub(channel)

    @retry_transient
    async def apply(self, record: CarryLabelingTaskRulesSubjectRecord) -> None:
        await self.stub.ReinstateModelVersion(
            modelregistry_v1_model_version_lifecycle_service_pb2.ReinstateModelVersionRequest(
                reason=record.message,
            ),
            timeout=10,
        )


class CarryLabelingTaskRulesSubjectLogOnly:
    """Only logs, for kinds no service takes yet."""

    async def apply(self, record: CarryLabelingTaskRulesSubjectRecord) -> None:
        log.info("no sink for record %s", record.subject)


async def carry_labeling_task_rules_subject(channel: grpc.aio.Channel) -> None:
    """Reads acme.labeling.v1.LabelingTaskValidationService/GetLabelingTaskRules and hands what it keeps to the sink
    of its kind.
    """
    source = labeling_v1_labeling_task_validation_service_pb2_grpc.LabelingTaskValidationServiceStub(channel)
    response = await source.GetLabelingTaskRules(
        labeling_v1_labeling_task_validation_service_pb2.GetLabelingTaskRulesRequest(labeling_task_id="primary-carry-labeling-task-rules-subject"),
        timeout=10,
    )
    entry = CarryLabelingTaskRulesSubjectRecord(
        subject=response.labeling_task.subject,
        message=normalize(response.result.message),
        labeling_task_id=normalize(response.labeling_task.labeling_task_id),
    )
    await dispatch_carry_labeling_task_rules_subject(channel, "model-version-lifecycle", entry)


async def dispatch_carry_labeling_task_rules_subject(
    channel: grpc.aio.Channel,
    kind: str,
    record: CarryLabelingTaskRulesSubjectRecord,
) -> None:
    """Picks the writer of a kind and runs it."""
    write = CarryLabelingTaskRulesSubjectLogOnly().apply
    if kind == "data-share-reporting":
        write = CarryLabelingTaskRulesSubjectDataShareReporting(channel).apply
    elif kind == "model-version-lifecycle":
        write = CarryLabelingTaskRulesSubjectModelVersionLifecycle(channel).apply
    await write(record)
