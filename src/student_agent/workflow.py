"""Evidence-only coordinator; specialists own tools, verifier owns final invariants."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .fallback import insufficient_evidence_output
from .resilience import ResilientGateway
from .trace import TraceWriter
from .verification import verify_output


def money(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    cid = case["case_id"]
    refs: list[str] = []
    evidence: list[dict[str, Any]] = []

    def emit(event: str, actor: str, **kwargs: Any) -> None:
        trace.emit(case_id=cid, event_type=event, actor=actor, **kwargs)

    async def specialist(actor: str, tool: str, **args: str) -> dict[str, Any]:
        emit("task_assigned", "coordinator", target=actor, decision_code=tool.upper())
        result = await gateway.call(tool, case_id=cid, **args)
        refs.append(result["evidence_ref"])
        evidence.append(result)
        emit("tool_result_consumed", actor, tool_name=tool, evidence_refs=[result["evidence_ref"]])
        emit(
            "handoff",
            actor,
            target="coordinator",
            decision_code="EVIDENCE_READY",
            evidence_refs=[result["evidence_ref"]],
        )
        return result["data"]

    async def policy(topic: str) -> dict[str, Any]:
        return await specialist("policy-agent", "get_policy", topic=topic)

    def insufficient(reason: str) -> dict[str, Any]:
        output = insufficient_evidence_output(cid, reason=reason, evidence_refs=refs)
        emit(
            "verification_completed",
            "verifier",
            decision_code=reason,
            evidence_refs=output["evidence_refs"],
        )
        return output

    ids = case.get("referenced_order_ids", [])
    if len(ids) != 1:
        return insufficient("ORDER_SCOPE_AMBIGUOUS")
    oid = ids[0]
    order = await specialist("order-agent", "get_order", order_id=oid)
    if not order.get("found", True):
        return insufficient("ORDER_NOT_FOUND")
    items = (await specialist("order-agent", "get_order_items", order_id=oid))["items"]
    payments = (await specialist("payment-agent", "get_payments", order_id=oid))["payments"]
    refunds = (await specialist("refund-agent", "get_refunds", order_id=oid))["refunds"]
    output = insufficient_evidence_output(cid, reason="UNCLASSIFIED", evidence_refs=refs)
    entities = output["affected_entities"]
    entities.update(
        order_ids=[oid],
        item_ids=list(dict.fromkeys(str(i["item_id"]) for i in items)),
        seller_ids=list(dict.fromkeys(i["seller_id"] for i in items)),
    )
    entities["payment_references"] = list(dict.fromkeys(p["payment_reference"] for p in payments))
    captured = [p for p in payments if p.get("status") == "captured"]
    paid = sum((money(p["payment_value"]) for p in captured), Decimal(0))
    expected = sum((money(i["price"]) + money(i["freight_value"]) for i in items), Decimal(0))
    issue, party, actions = "unsupported_claim", "customer", ["EXPLAIN_EVIDENCE"]
    amount, lines = Decimal(0), []
    conflicts: list[dict[str, Any]] = []
    party_id = None

    if refunds:
        rules = await policy("refund_sla")
        failed = [r for r in refunds if r.get("status") == "failed"]
        pending = [r for r in refunds if r.get("status") in {"pending", "processing"}]
        if failed:
            issue, party, actions = "refund_failed", "payment_provider", ["RETRY_REFUND"]
            if "full refund amount" not in rules.get("failed_refund", "").lower():
                return insufficient("REFUND_POLICY_UNSUPPORTED")
            amount = sum((money(r["amount"]) for r in failed), Decimal(0))
            lines = [
                {
                    "reason_code": "REFUND_FAILED",
                    "amount_brl": float(money(r["amount"])),
                    "entity_id": r["refund_id"],
                }
                for r in failed
            ]
        elif pending:
            if "no new refund" not in rules.get("pending_within_sla", "").lower():
                return insufficient("REFUND_POLICY_UNSUPPORTED")
            issue, party, actions = "refund_pending", "payment_provider", ["WAIT_REFUND_SLA"]
            now = timestamp(case["received_at"]).replace(tzinfo=None)
            if any(now > timestamp(r["expected_by"]).replace(tzinfo=None) for r in pending):
                return insufficient("REFUND_SLA_EXCEEDED")
        else:
            return insufficient("REFUND_STATE_UNSUPPORTED")
    elif order.get("order_status") in {"canceled", "unavailable"} and paid > 0:
        rules = await policy("refund")
        if (
            "full amount captured"
            not in rules.get("canceled_or_unavailable_after_payment", "").lower()
        ):
            return insufficient("REFUND_POLICY_UNSUPPORTED")
        issue = (
            "canceled_order_paid"
            if order["order_status"] == "canceled"
            else "unavailable_order_paid"
        )
        party, amount, actions = "platform", paid, ["ISSUE_FULL_REFUND"]
        lines = [{"reason_code": issue.upper(), "amount_brl": float(amount), "entity_id": oid}]
    else:
        groups: dict[tuple[str, Decimal], list[dict[str, Any]]] = defaultdict(list)
        for payment in captured:
            if payment.get("authorization_id"):
                groups[(payment["authorization_id"], money(payment["payment_value"]))].append(
                    payment
                )
        duplicates = [p for group in groups.values() for p in group[1:]]
        if duplicates or paid > expected + Decimal("0.01") or len(captured) > 1:
            rules = await policy("payments")
            if duplicates:
                if "refund the duplicate" not in rules.get("duplicate_capture", "").lower():
                    return insufficient("PAYMENT_POLICY_UNSUPPORTED")
                issue, party = "duplicate_charge", "payment_provider"
                actions = ["REFUND_DUPLICATE_CAPTURE"]
                lines = [
                    {
                        "reason_code": "DUPLICATE_CAPTURE",
                        "amount_brl": float(money(p["payment_value"])),
                        "entity_id": p["payment_reference"],
                    }
                    for p in duplicates
                ]
                amount = sum((money(p["payment_value"]) for p in duplicates), Decimal(0))
            elif paid > expected + Decimal("0.01"):
                if "refund the difference" not in rules.get("overcharge", "").lower():
                    return insufficient("PAYMENT_POLICY_UNSUPPORTED")
                issue, party, amount = "payment_mismatch", "payment_provider", paid - expected
                actions = ["REFUND_OVERCHARGE"]
                lines = [
                    {"reason_code": "OVERCHARGE", "amount_brl": float(amount), "entity_id": oid}
                ]
            elif abs(paid - expected) <= Decimal("0.01"):
                if "sum equals" not in rules.get("split_payment", "").lower():
                    return insufficient("PAYMENT_POLICY_UNSUPPORTED")
                issue, party, actions = "valid_split_payment", "customer", ["EXPLAIN_SPLIT_PAYMENT"]
            else:
                return insufficient("PAYMENT_TOTAL_UNRESOLVED")
        else:
            shipment = await specialist("shipment-agent", "get_shipment", order_id=oid)
            if not shipment.get("found", True):
                return insufficient("SHIPMENT_NOT_FOUND")
            entities["shipment_ids"] = (
                [shipment["shipment_id"]] if shipment.get("shipment_id") else []
            )
            rules = await policy("late_delivery")
            delivered = shipment.get("delivered_at")
            if delivered != order.get("order_delivered_customer_date"):
                source_rules = await policy("data_sources")
                if "shipment" not in source_rules.get("delivery_date", "").lower():
                    return insufficient("SOURCE_CONFLICT_UNRESOLVED")
                conflicts.append(
                    {
                        "field": "delivered_at",
                        "sources": ["order", "shipment"],
                        "selected_source": "shipment",
                        "resolution_code": "PREFER_CARRIER_TRACKING",
                    }
                )
            estimate = order.get("order_estimated_delivery_date")
            if not delivered or not estimate:
                return insufficient("DELIVERY_DATES_MISSING")
            late_days = (timestamp(delivered).date() - timestamp(estimate).date()).days
            if late_days > 0:
                limits = [
                    timestamp(i["shipping_limit_date"])
                    for i in items
                    if i.get("shipping_limit_date")
                ]
                handoff = shipment.get("handed_to_carrier_at")
                if not limits or not handoff:
                    return insufficient("HANDOFF_DATE_MISSING")
                seller_late = timestamp(handoff) > max(limits)
                issue = "late_delivery_seller" if seller_late else "late_delivery_logistics"
                party = "seller" if seller_late else "logistics_provider"
                if not seller_late:
                    party_id = shipment.get("carrier_id")
                if seller_late and len(entities["seller_ids"]) == 1:
                    party_id = entities["seller_ids"][0]
                actions = ["REFUND_SHIPPING_FEE"]
                amount = sum((money(i["freight_value"]) for i in items), Decimal(0))
                lines = [
                    {"reason_code": "LATE_DELIVERY", "amount_brl": float(amount), "entity_id": oid}
                ]

    if issue.startswith("late_delivery") and "total freight_value" not in rules.get(
        "compensation", ""
    ):
        return insufficient("COMPENSATION_POLICY_UNSUPPORTED")
    output["assessment"] = {
        "primary_issue": issue,
        "case_status": "no_action"
        if issue in {"unsupported_claim", "valid_split_payment", "refund_pending"}
        else "action_required",
        "confidence": 0.95 if not conflicts else 0.85,
    }
    output["root_cause_analysis"] = {
        "ranked_causes": [{"cause_code": issue.upper(), "rank": 1}],
        "responsible_parties": [{"party_type": party, "party_id": party_id}],
    }
    output["financial_resolution"].update(recommended_refund_brl=float(amount), refund_lines=lines)
    output["resolution_actions"] = actions
    output["data_conflicts"] = conflicts
    output["evidence_refs"] = list(dict.fromkeys(refs))
    valid = (
        sum((money(line["amount_brl"]) for line in lines), Decimal(0)) == amount
        and len(refs) <= 30
        and bool(refs)
        and set(output["evidence_refs"]) <= {e["evidence_ref"] for e in evidence}
        and not (output["assessment"]["case_status"] == "no_action" and amount)
    )
    if not valid or not verify_output(output, evidence, case):
        return insufficient("VERIFICATION_FAILED")
    emit(
        "verification_completed",
        "verifier",
        decision_code="PASS",
        evidence_refs=output["evidence_refs"],
    )
    return output
