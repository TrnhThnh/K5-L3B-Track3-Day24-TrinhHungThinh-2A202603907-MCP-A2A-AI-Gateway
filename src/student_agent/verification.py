"""Pure verifier: no tools and no filesystem access."""

from __future__ import annotations

from decimal import Decimal


def verify_output(output, evidence, case):
    assessment = output["assessment"]
    finance = output["financial_resolution"]
    amount = Decimal(str(finance["recommended_refund_brl"]))
    lines = finance["refund_lines"]
    if not amount.is_finite() or amount < 0:
        return False
    if sum((Decimal(str(r["amount_brl"])) for r in lines), Decimal(0)) != amount:
        return False
    if any(Decimal(str(r["amount_brl"])) < 0 for r in lines):
        return False
    if assessment["case_status"] == "no_action" and amount:
        return False
    if assessment["case_status"] == "action_required" and not output["resolution_actions"]:
        return False
    if not 0 <= assessment["confidence"] <= 1:
        return False
    if assessment["primary_issue"] == "insufficient_evidence" and (
        assessment["confidence"] > 0.3 or amount
    ):
        return False
    known_refs = {e["evidence_ref"] for e in evidence}
    if not set(output["evidence_refs"]) <= known_refs:
        return False
    if output["case_id"] != case["case_id"]:
        return False
    known = {key: set() for key in output["affected_entities"]}
    refund_ids = set()
    for row in evidence:
        data = row["data"]
        if data.get("order_id"):
            if data["order_id"] not in case.get("referenced_order_ids", []):
                return False
            if data.get("found", True):
                known["order_ids"].add(data["order_id"])
        for item in data.get("items", []):
            known["item_ids"].add(str(item["item_id"]))
            known["seller_ids"].add(item["seller_id"])
        for payment in data.get("payments", []):
            known["payment_references"].add(payment["payment_reference"])
        refund_ids.update(r["refund_id"] for r in data.get("refunds", []))
        if data.get("shipment_id"):
            known["shipment_ids"].add(data["shipment_id"])
    if any(not set(values) <= known[key] for key, values in output["affected_entities"].items()):
        return False
    allowed = known["order_ids"] | known["payment_references"] | refund_ids
    return all(row["entity_id"] in allowed for row in lines)
