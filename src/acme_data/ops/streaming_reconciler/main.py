"""Command streaming-reconciler reconcilers streaming's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.streaming_reconciler.relay_customers_token import relay_customers_token
from acme_data.ops.streaming_reconciler.push_annotations_message import push_annotations_message
from acme_data.ops.streaming_reconciler.carry_pipeline_report_uri import carry_pipeline_report_uri
from acme_data.ops.streaming_reconciler.relay_patient_rates_id import relay_patient_rates_id
from acme_data.ops.streaming_reconciler.export_pipeline_run_id import export_pipeline_run_id
from acme_data.ops.streaming_reconciler.backfill_feature_values_kind import backfill_feature_values_kind
from acme_data.ops.streaming_reconciler.mirror_pipeline_id import mirror_pipeline_id
from acme_data.ops.streaming_reconciler.sync_entity_decision_id import sync_entity_decision_id
from acme_data.ops.streaming_reconciler.backfill_drivers_id import backfill_drivers_id
from acme_data.ops.streaming_reconciler.mirror_annotation_source import mirror_annotation_source
from acme_data.ops.streaming_reconciler.propagate_impact_report_id import propagate_impact_report_id
from acme_data.ops.streaming_reconciler.carry_product_review_message import carry_product_review_message
from acme_data.ops.streaming_reconciler.hand_off_dashboard_export_message import hand_off_dashboard_export_message
from acme_data.ops.streaming_reconciler.replay_feature_flags_message import replay_feature_flags_message
from acme_data.ops.streaming_reconciler.settle_media_asset_id import settle_media_asset_id
from acme_data.ops.streaming_reconciler.relay_contract_status import relay_contract_status
from acme_data.ops.streaming_reconciler.carry_lineage_edge_message import carry_lineage_edge_message
from acme_data.ops.streaming_reconciler.mirror_get_route_bindings_token import mirror_get_route_bindings_token
from acme_data.ops.streaming_reconciler.hand_off_metric_series_message import hand_off_metric_series_message
from acme_data.ops.streaming_reconciler.backfill_admissions_status import backfill_admissions_status
from acme_data.ops.streaming_reconciler.replay_admission_rates_message import replay_admission_rates_message
from acme_data.ops.streaming_reconciler.route_lineage_edge_approval_kind import route_lineage_edge_approval_kind
from acme_data.ops.streaming_reconciler.hand_off_lineage_edges_message import hand_off_lineage_edges_message

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("streaming-reconciler starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await relay_customers_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay customers token failed: %s", error)
            failed += 1
        try:
            await push_annotations_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push annotations message failed: %s", error)
            failed += 1
        try:
            await carry_pipeline_report_uri(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry pipeline report uri failed: %s", error)
            failed += 1
        try:
            await relay_patient_rates_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay patient rates id failed: %s", error)
            failed += 1
        try:
            await export_pipeline_run_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export pipeline run id failed: %s", error)
            failed += 1
        try:
            await backfill_feature_values_kind(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill feature values kind failed: %s", error)
            failed += 1
        try:
            await mirror_pipeline_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror pipeline id failed: %s", error)
            failed += 1
        try:
            await sync_entity_decision_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync entity decision id failed: %s", error)
            failed += 1
        try:
            await backfill_drivers_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill drivers id failed: %s", error)
            failed += 1
        try:
            await mirror_annotation_source(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror annotation source failed: %s", error)
            failed += 1
        try:
            await propagate_impact_report_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate impact report id failed: %s", error)
            failed += 1
        try:
            await carry_product_review_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry product review message failed: %s", error)
            failed += 1
        try:
            await hand_off_dashboard_export_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off dashboard export message failed: %s", error)
            failed += 1
        try:
            await replay_feature_flags_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay feature flags message failed: %s", error)
            failed += 1
        try:
            await settle_media_asset_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle media asset id failed: %s", error)
            failed += 1
        try:
            await relay_contract_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay contract status failed: %s", error)
            failed += 1
        try:
            await carry_lineage_edge_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry lineage edge message failed: %s", error)
            failed += 1
        try:
            await mirror_get_route_bindings_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror get route bindings token failed: %s", error)
            failed += 1
        try:
            await hand_off_metric_series_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off metric series message failed: %s", error)
            failed += 1
        try:
            await backfill_admissions_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill admissions status failed: %s", error)
            failed += 1
        try:
            await replay_admission_rates_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay admission rates message failed: %s", error)
            failed += 1
        try:
            await route_lineage_edge_approval_kind(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route lineage edge approval kind failed: %s", error)
            failed += 1
        try:
            await hand_off_lineage_edges_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off lineage edges message failed: %s", error)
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
