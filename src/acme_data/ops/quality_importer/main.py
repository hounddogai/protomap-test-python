"""Command quality-importer importers quality's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.quality_importer.relay_feature_value_kind import relay_feature_value_kind
from acme_data.ops.quality_importer.mirror_notebook_workflow_status import mirror_notebook_workflow_status
from acme_data.ops.quality_importer.replay_shipments_id import replay_shipments_id
from acme_data.ops.quality_importer.carry_notebook_report_id import carry_notebook_report_id
from acme_data.ops.quality_importer.carry_annotations_id import carry_annotations_id
from acme_data.ops.quality_importer.carry_dataset_version_id import carry_dataset_version_id
from acme_data.ops.quality_importer.export_data_schema_calculation_status import export_data_schema_calculation_status
from acme_data.ops.quality_importer.sync_interaction_status import sync_interaction_status
from acme_data.ops.quality_importer.export_annotations_id import export_annotations_id
from acme_data.ops.quality_importer.propagate_customer_workflow_id import propagate_customer_workflow_id
from acme_data.ops.quality_importer.sync_conversations_status import sync_conversations_status
from acme_data.ops.quality_importer.backfill_preference_message import backfill_preference_message
from acme_data.ops.quality_importer.backfill_model_version_expiry_status import backfill_model_version_expiry_status
from acme_data.ops.quality_importer.mirror_cohort_id import mirror_cohort_id
from acme_data.ops.quality_importer.forward_notifications_token import forward_notifications_token
from acme_data.ops.quality_importer.relay_get_timesheets_id import relay_get_timesheets_id
from acme_data.ops.quality_importer.backfill_label_set_id import backfill_label_set_id
from acme_data.ops.quality_importer.replay_labeling_tasks_status import replay_labeling_tasks_status
from acme_data.ops.quality_importer.forward_feature_values_uri import forward_feature_values_uri
from acme_data.ops.quality_importer.sync_secret_status import sync_secret_status
from acme_data.ops.quality_importer.route_data_schema_id import route_data_schema_id
from acme_data.ops.quality_importer.copy_metric_series_status import copy_metric_series_status

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("quality-importer starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await relay_feature_value_kind(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay feature value kind failed: %s", error)
            failed += 1
        try:
            await mirror_notebook_workflow_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror notebook workflow status failed: %s", error)
            failed += 1
        try:
            await replay_shipments_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay shipments id failed: %s", error)
            failed += 1
        try:
            await carry_notebook_report_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry notebook report id failed: %s", error)
            failed += 1
        try:
            await carry_annotations_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry annotations id failed: %s", error)
            failed += 1
        try:
            await carry_dataset_version_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry dataset version id failed: %s", error)
            failed += 1
        try:
            await export_data_schema_calculation_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export data schema calculation status failed: %s", error)
            failed += 1
        try:
            await sync_interaction_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync interaction status failed: %s", error)
            failed += 1
        try:
            await export_annotations_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export annotations id failed: %s", error)
            failed += 1
        try:
            await propagate_customer_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate customer workflow id failed: %s", error)
            failed += 1
        try:
            await sync_conversations_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync conversations status failed: %s", error)
            failed += 1
        try:
            await backfill_preference_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill preference message failed: %s", error)
            failed += 1
        try:
            await backfill_model_version_expiry_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill model version expiry status failed: %s", error)
            failed += 1
        try:
            await mirror_cohort_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror cohort id failed: %s", error)
            failed += 1
        try:
            await forward_notifications_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward notifications token failed: %s", error)
            failed += 1
        try:
            await relay_get_timesheets_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay get timesheets id failed: %s", error)
            failed += 1
        try:
            await backfill_label_set_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill label set id failed: %s", error)
            failed += 1
        try:
            await replay_labeling_tasks_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay labeling tasks status failed: %s", error)
            failed += 1
        try:
            await forward_feature_values_uri(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward feature values uri failed: %s", error)
            failed += 1
        try:
            await sync_secret_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync secret status failed: %s", error)
            failed += 1
        try:
            await route_data_schema_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route data schema id failed: %s", error)
            failed += 1
        try:
            await copy_metric_series_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy metric series status failed: %s", error)
            failed += 1
    return failed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", default=os.environ.get("ACME_MESH", "127.0.0.1:15001"))
    parser.add_argument("--tenant", required=True)
    args = parser.parse_args()
    raise SystemExit(1 if asyncio.run(run(args.mesh, args.tenant)) else 0)


if __name__ == "__main__":
    main()
