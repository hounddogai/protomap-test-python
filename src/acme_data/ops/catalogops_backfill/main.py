"""Command catalogops-backfill backfills catalogops's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.catalogops_backfill.hand_off_scenario_status import hand_off_scenario_status
from acme_data.ops.catalogops_backfill.carry_venue_rules_name import carry_venue_rules_name
from acme_data.ops.catalogops_backfill.settle_lineage_edge_conflict_status import settle_lineage_edge_conflict_status
from acme_data.ops.catalogops_backfill.backfill_model_version_id import backfill_model_version_id
from acme_data.ops.catalogops_backfill.propagate_registered_model_workflow_status import (
    propagate_registered_model_workflow_status,
)
from acme_data.ops.catalogops_backfill.route_pipeline_step_export_id import route_pipeline_step_export_id
from acme_data.ops.catalogops_backfill.sync_datasets_id import sync_datasets_id
from acme_data.ops.catalogops_backfill.sync_detector_id import sync_detector_id
from acme_data.ops.catalogops_backfill.forward_checkout_session_number import forward_checkout_session_number
from acme_data.ops.catalogops_backfill.route_tickets_id import route_tickets_id
from acme_data.ops.catalogops_backfill.route_analytics_event_source import route_analytics_event_source
from acme_data.ops.catalogops_backfill.settle_dashboard_number import settle_dashboard_number
from acme_data.ops.catalogops_backfill.propagate_trips_message import propagate_trips_message
from acme_data.ops.catalogops_backfill.hand_off_video_visit_title import hand_off_video_visit_title
from acme_data.ops.catalogops_backfill.mirror_concession_stands_id import mirror_concession_stands_id
from acme_data.ops.catalogops_backfill.carry_data_share_workflow_message import carry_data_share_workflow_message
from acme_data.ops.catalogops_backfill.backfill_forum_message import backfill_forum_message
from acme_data.ops.catalogops_backfill.mirror_venue_id import mirror_venue_id
from acme_data.ops.catalogops_backfill.export_metric_alert_export_description import (
    export_metric_alert_export_description,
)
from acme_data.ops.catalogops_backfill.copy_dataset_version_id import copy_dataset_version_id
from acme_data.ops.catalogops_backfill.relay_pipeline_runs_code import relay_pipeline_runs_code
from acme_data.ops.catalogops_backfill.hand_off_customer_message import hand_off_customer_message
from acme_data.ops.catalogops_backfill.route_data_schema_decision_status import route_data_schema_decision_status

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("catalogops-backfill starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await hand_off_scenario_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off scenario status failed: %s", error)
            failed += 1
        try:
            await carry_venue_rules_name(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry venue rules name failed: %s", error)
            failed += 1
        try:
            await settle_lineage_edge_conflict_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle lineage edge conflict status failed: %s", error)
            failed += 1
        try:
            await backfill_model_version_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill model version id failed: %s", error)
            failed += 1
        try:
            await propagate_registered_model_workflow_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate registered model workflow status failed: %s", error)
            failed += 1
        try:
            await route_pipeline_step_export_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route pipeline step export id failed: %s", error)
            failed += 1
        try:
            await sync_datasets_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync datasets id failed: %s", error)
            failed += 1
        try:
            await sync_detector_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync detector id failed: %s", error)
            failed += 1
        try:
            await forward_checkout_session_number(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward checkout session number failed: %s", error)
            failed += 1
        try:
            await route_tickets_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route tickets id failed: %s", error)
            failed += 1
        try:
            await route_analytics_event_source(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route analytics event source failed: %s", error)
            failed += 1
        try:
            await settle_dashboard_number(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle dashboard number failed: %s", error)
            failed += 1
        try:
            await propagate_trips_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate trips message failed: %s", error)
            failed += 1
        try:
            await hand_off_video_visit_title(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off video visit title failed: %s", error)
            failed += 1
        try:
            await mirror_concession_stands_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror concession stands id failed: %s", error)
            failed += 1
        try:
            await carry_data_share_workflow_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry data share workflow message failed: %s", error)
            failed += 1
        try:
            await backfill_forum_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill forum message failed: %s", error)
            failed += 1
        try:
            await mirror_venue_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror venue id failed: %s", error)
            failed += 1
        try:
            await export_metric_alert_export_description(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export metric alert export description failed: %s", error)
            failed += 1
        try:
            await copy_dataset_version_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy dataset version id failed: %s", error)
            failed += 1
        try:
            await relay_pipeline_runs_code(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay pipeline runs code failed: %s", error)
            failed += 1
        try:
            await hand_off_customer_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off customer message failed: %s", error)
            failed += 1
        try:
            await route_data_schema_decision_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route data schema decision status failed: %s", error)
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
