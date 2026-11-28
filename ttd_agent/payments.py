"""Payment gateway.

Real Indian gateways (Razorpay, PayU, BillDesk...) share one shape, mirrored here:

1. the server creates an *order* for an amount,
2. the pilgrim pays on the gateway's own hosted checkout page (card / UPI / net
   banking): card numbers and UPI PINs never pass through this app or the model,
3. the gateway returns a payment id plus an HMAC signature, which the server
   verifies before the booking is confirmed.

`MockGateway` implements that flow in memory. To go live, write a class with the
same methods around your gateway's SDK and keep the signature check server side.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass


class PaymentError(Exception):
    pass


@dataclass
class Order:
    order_id: str
    booking_id: str
    amount: int  # rupees
    checkout_url: str
    status: str = "CREATED"  # CREATED | PAID | FAILED
    payment_id: str | None = None


class MockGateway:
    def __init__(self, secret: bytes | None = None):
        self._secret = secret or secrets.token_bytes(32)
        self._orders: dict[str, Order] = {}

    def create_order(self, booking_id: str, amount: int) -> Order:
        if amount <= 0:
            raise PaymentError("Amount must be positive")
        oid = "order_" + secrets.token_hex(7)
        order = Order(oid, booking_id, amount, f"https://checkout.example.invalid/pay/{oid}")
        self._orders[oid] = order
        return order

    def get_order(self, order_id: str) -> Order:
        try:
            return self._orders[order_id]
        except KeyError:
            raise PaymentError(f"No order {order_id}") from None

    def _sign(self, order_id: str, payment_id: str) -> str:
        return hmac.new(self._secret, f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()

    def simulate_checkout(self, order_id: str, success: bool = True) -> dict:
        """Stands in for the pilgrim paying on the hosted page (mock only)."""
        order = self.get_order(order_id)
        if not success:
            order.status = "FAILED"
            return {"order_id": order_id, "error": "Payment declined"}
        pid = "pay_" + secrets.token_hex(7)
        return {"order_id": order_id, "payment_id": pid, "signature": self._sign(order_id, pid)}

    def verify(self, order_id: str, payment_id: str, signature: str) -> Order:
        order = self.get_order(order_id)
        if not hmac.compare_digest(self._sign(order_id, payment_id), signature):
            raise PaymentError("Payment signature mismatch")
        order.status = "PAID"
        order.payment_id = payment_id
        return order
