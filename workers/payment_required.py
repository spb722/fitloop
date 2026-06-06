from __future__ import annotations

from schemas import State


def payment_required_node(state: State) -> dict:
    return {
        "reply": (
            "Your free trial has ended.\n\n"
            "To continue with FitAgent, subscribe for ₹3,000/month.\n"
            "Send payment to UPI: fitagent@upi\n\n"
            "Your access will be activated within a few hours of payment confirmation."
        )
    }
