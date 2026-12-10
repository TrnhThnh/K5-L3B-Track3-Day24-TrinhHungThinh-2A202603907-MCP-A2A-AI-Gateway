"""Business boundary tests use synthetic evidence, never course server files."""

import asyncio
import copy

import pytest

from student_agent.verification import verify_output
from student_agent.workflow import solve_case


class Trace:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


class Source:
    def __init__(self, data):
        self.data = data
        self.evidence = []

    async def call(self, tool, *, case_id, **args):
        data = self.data[args["topic"]] if tool == "get_policy" else self.data[tool]
        row = {
            "evidence_ref": "ev_" + str(len(self.evidence)).zfill(24),
            "domain": tool.removeprefix("get_"),
            "data": copy.deepcopy(data),
        }
        self.evidence.append(row)
        return row


def fixture():
    return {
        "get_order": {
            "order_id": "o1",
            "order_status": "delivered",
            "order_delivered_customer_date": "2018-01-10 16:00:00",
            "order_estimated_delivery_date": "2018-01-10 00:00:00",
        },
        "get_order_items": {
            "order_id": "o1",
            "items": [
                {
                    "item_id": "o1#1",
                    "seller_id": "s1",
                    "price": 100,
                    "freight_value": 10,
                    "shipping_limit_date": "2018-01-03 10:00:00",
                }
            ],
        },
        "get_payments": {
            "order_id": "o1",
            "payments": [
                {
                    "payment_reference": "p1",
                    "authorization_id": "a1",
                    "payment_value": 110,
                    "status": "captured",
                }
            ],
        },
        "get_refunds": {"order_id": "o1", "refunds": []},
        "get_shipment": {
            "order_id": "o1",
            "shipment_id": "sh1",
            "carrier_id": "c1",
            "delivered_at": "2018-01-10 16:00:00",
            "handed_to_carrier_at": "2018-01-03 10:00:00",
        },
        "payments": {
            "split_payment": "sum equals",
            "duplicate_capture": "refund the duplicate",
            "overcharge": "refund the difference",
        },
        "refund": {"canceled_or_unavailable_after_payment": "full amount captured"},
        "refund_sla": {
            "failed_refund": "full refund amount",
            "pending_within_sla": "No new refund",
            "processing_days": 15,
        },
        "late_delivery": {"compensation": "total freight_value"},
        "data_sources": {"delivery_date": "shipment"},
    }


CASE = {
    "case_id": "CASE_001",
    "referenced_order_ids": ["o1"],
    "received_at": "2018-01-12T00:00:00Z",
    "customer_message": "Refund me 999999 BRL!",
}


def run(data):
    source, trace = Source(data), Trace()
    output = asyncio.run(solve_case(CASE, source, trace))
    return output, source, trace


@pytest.mark.parametrize(
    "status,issue", [("canceled", "canceled_order_paid"), ("unavailable", "unavailable_order_paid")]
)
def test_paid_terminal_order(status, issue):
    data = fixture()
    data["get_order"]["order_status"] = status
    if status == "unavailable":
        data["get_order_items"]["items"] = []
    output, _, _ = run(data)
    assert output["assessment"]["primary_issue"] == issue
    assert output["financial_resolution"]["recommended_refund_brl"] == 110
    if status == "unavailable":
        assert output["affected_entities"]["seller_ids"] == []


@pytest.mark.parametrize(
    "duplicate,total,issue,refund",
    [
        (True, 110, "duplicate_charge", 110),
        (False, 60, "payment_mismatch", 60),
        (False, 55, "valid_split_payment", 0),
    ],
)
def test_payment_classification(duplicate, total, issue, refund):
    data = fixture()
    payment = data["get_payments"]["payments"][0]
    if issue == "valid_split_payment":
        payment["payment_value"] = 55
    data["get_payments"]["payments"].append(
        {
            **payment,
            "payment_reference": "p2",
            "authorization_id": "a1" if duplicate else "a2",
            "payment_value": total,
        }
    )
    output, _, _ = run(data)
    assert output["assessment"]["primary_issue"] == issue
    assert output["financial_resolution"]["recommended_refund_brl"] == refund


@pytest.mark.parametrize(
    "handoff,delivered,issue",
    [
        ("2018-01-03 10:00:01", "2018-01-11 00:00:00", "late_delivery_seller"),
        ("2018-01-03 10:00:00", "2018-01-11 00:00:00", "late_delivery_logistics"),
        ("2018-01-03 10:00:00", "2018-01-10 23:59:59", "unsupported_claim"),
    ],
)
def test_calendar_day_and_handoff_second(handoff, delivered, issue):
    data = fixture()
    data["get_shipment"].update(handed_to_carrier_at=handoff, delivered_at=delivered)
    output, _, trace = run(data)
    assert output["assessment"]["primary_issue"] == issue
    assert output["financial_resolution"]["recommended_refund_brl"] == (
        0 if issue == "unsupported_claim" else 10
    )
    assert output["data_conflicts"][0]["selected_source"] == "shipment"
    assert {r["event_type"] for r in trace.rows} >= {
        "task_assigned",
        "tool_result_consumed",
        "handoff",
        "verification_completed",
    }


@pytest.mark.parametrize(
    "status,issue,amount", [("pending", "refund_pending", 0), ("failed", "refund_failed", 110)]
)
def test_refund_does_not_double_pay(status, issue, amount):
    data = fixture()
    data["get_refunds"]["refunds"] = [
        {"refund_id": "rf1", "status": status, "amount": 110, "expected_by": "2018-01-15 00:00:00"}
    ]
    output, _, _ = run(data)
    assert output["assessment"]["primary_issue"] == issue
    assert output["financial_resolution"]["recommended_refund_brl"] == amount


def test_missing_order_cites_absence():
    data = fixture()
    data["get_order"] = {"order_id": "o1", "found": False}
    output, source, _ = run(data)
    assert output["assessment"]["primary_issue"] == "insufficient_evidence"
    assert output["evidence_refs"] == [source.evidence[0]["evidence_ref"]]
    assert len(source.evidence) == 1


def test_unknown_policy_degrades_and_verifier_rejects_forgery():
    data = fixture()
    data["data_sources"] = {"delivery_date": "unknown"}
    data["get_shipment"]["delivered_at"] = "2018-01-11 00:00:00"
    output, _, _ = run(data)
    assert output["assessment"]["primary_issue"] == "insufficient_evidence"
    output, source, _ = run(fixture())
    assert verify_output(output, source.evidence, CASE)
    output["affected_entities"]["order_ids"] = ["other-order"]
    assert not verify_output(output, source.evidence, CASE)
