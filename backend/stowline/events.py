"""Webhooks: events are queued in the same transaction as the change, then delivered by a background thread
with an HMAC-SHA256 signature and retries."""

import hashlib
import hmac
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from stowline.db import SessionLocal
from stowline.models import Webhook, WebhookDelivery

log = logging.getLogger("stowline.webhooks")
EVENTS = [
    "operation.posted", "stock.low", "purchase_order.approved", "purchase_order.received", "bill.posted",
    "sales_order.confirmed", "shipment.shipped", "shipment.delivered", "invoice.posted", "credit_note.posted",
    "payment.recorded", "return.received", "count.posted",
]
MAX_ATTEMPTS = 8


def operation_posted(db: Session, op) -> None:
    """Emit operation.posted, and stock.low for each product of the operation now at or under its reorder point."""
    from sqlalchemy import func

    from stowline.models import Location, Product, StockQuant
    emit(db, "operation.posted", {"id": op.id, "number": op.number, "kind": op.kind})
    db.flush()
    for pid in sorted({m.product_id for m in op.moves}):
        p = db.get(Product, pid)
        if p is None or p.reorder_point is None:
            continue
        on_hand = db.scalar(select(func.coalesce(func.sum(StockQuant.qty), 0)).join(Location)
                            .where(StockQuant.product_id == pid, Location.usage.in_(("internal", "transit"))))
        if on_hand <= p.reorder_point:
            emit(db, "stock.low", {"product_id": p.id, "sku": p.sku, "on_hand": str(on_hand), "reorder_point": str(p.reorder_point),
                                   "reorder_qty": str(p.reorder_qty) if p.reorder_qty is not None else None})


def emit(db: Session, event: str, data: dict) -> None:
    hooks = db.scalars(select(Webhook).where(Webhook.is_active))
    payload = {"event": event, "created_at": datetime.now(UTC).isoformat(), "data": data}
    for h in hooks:
        if not h.events or event in h.events:
            db.add(WebhookDelivery(webhook_id=h.id, event=event, payload=payload))


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def deliver_due(limit: int = 20) -> int:
    """Send what is due now. Safe to run from several processes: rows are claimed first (SKIP LOCKED) and no lock is
    held while waiting for somebody else's server."""
    sent, now = 0, datetime.now(UTC)
    with SessionLocal() as db:
        ids = []
        for d in db.scalars(select(WebhookDelivery).where(WebhookDelivery.status == "pending", WebhookDelivery.next_attempt_at <= now)
                            .order_by(WebhookDelivery.id).limit(limit).with_for_update(skip_locked=True)):
            d.attempts += 1
            d.next_attempt_at = now + timedelta(seconds=300 + 30 * 2 ** (d.attempts - 1))  # if this process dies, try again then
            ids.append(d.id)
        db.commit()
        for did in ids:
            d = db.get(WebhookDelivery, did, populate_existing=True)
            hook = db.get(Webhook, d.webhook_id) if d else None
            if hook is None:  # removed in the meantime
                continue
            body = json.dumps({"id": d.id, **d.payload}, default=str).encode()
            req = urllib.request.Request(hook.url, data=body, method="POST", headers={
                "Content-Type": "application/json", "User-Agent": "Stowline-Webhooks/1",
                "X-Stowline-Event": d.event, "X-Stowline-Delivery": str(d.id),
                "X-Stowline-Signature": sign(hook.secret, body)})
            attempts = d.attempts
            db.commit()
            code, error = None, None
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    code = r.status
            except urllib.error.HTTPError as e:
                code, error = e.code, f"HTTP {e.code}"
            except Exception as e:  # network errors, timeouts
                error = str(e)[:300] or type(e).__name__
            d.last_status_code, d.last_error = code, error
            if error is None:
                d.status, d.sent_at = "sent", datetime.now(UTC)
                sent += 1
            elif attempts >= MAX_ATTEMPTS:
                d.status = "failed"
            else:
                d.next_attempt_at = datetime.now(UTC) + timedelta(seconds=30 * 2 ** (attempts - 1))
            db.commit()
    return sent


def start_dispatcher() -> None:
    if os.environ.get("STOWLINE_WEBHOOKS", "on").lower() in ("off", "0", "false"):
        return

    def loop():
        while True:
            try:
                deliver_due()
            except Exception:  # keep the thread alive; the next round tries again
                log.exception("webhook delivery round failed")
            time.sleep(3)

    threading.Thread(target=loop, name="webhooks", daemon=True).start()
