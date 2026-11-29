"""Idempotent startup migrations (safe to run on every boot)."""

import logging

from lib.db import db

logger = logging.getLogger(__name__)


async def run_migrations() -> None:
    # 1. Paid access: seeded sandboxes are 'demo'; every other workspace must earn add-ons via Stripe.
    await db.tenants.update_many({"access": {"$exists": False}, "id": {"$regex": "^demo-"}}, {"$set": {"access": "demo", "is_demo": True}})
    await db.tenants.update_many({"access": {"$exists": False}}, {"$set": {"access": "none", "is_demo": False, "billing": {"status": "none"}}})
    # 2. Accounting flags on legacy transactions.
    await db.transactions.update_many({"capitalized": {"$exists": False}, "kind": "expense", "source": "inventory",
                                       "category": {"$ne": "Retail refunds"}}, {"$set": {"capitalized": True}})
    await db.transactions.update_many({"capitalized": {"$exists": False}}, {"$set": {"capitalized": False}})
    await db.transactions.update_many({"processor": {"$exists": False}, "stripe_session_id": {"$exists": True}}, {"$set": {"processor": "stripe"}})
    await db.transactions.update_many({"processor": {"$exists": False}}, {"$set": {"processor": "recorded"}})
    await db.transactions.update_many({"payment_method": {"$exists": False}}, {"$set": {"payment_method": "other"}})
    await db.transactions.update_many({"reversed_by": {"$exists": False}}, {"$set": {"reversed_by": None, "reversal_of": None}})
    await db.movements.update_many({"compensates": {"$exists": False}}, {"$set": {"compensates": None}})
    # 3. Field-level PII encryption: migrate plaintext contractor tax_id -> tax_id_enc + tax_id_last4.
    await _migrate_tax_ids()
    logger.info("migrations done")


async def _migrate_tax_ids() -> None:
    """One-time: encrypt any plaintext contractor tax_id left from before field-level encryption."""
    try:
        from lib.pii import last4, pii_encrypt
        pii_encrypt("probe")
    except Exception as e:
        logger.warning("skipping tax_id encryption migration: %s", e)
        return
    n = 0
    async for c in db.contractors.find({"tax_id": {"$exists": True, "$ne": ""}, "tax_id_enc": {"$exists": False}}):
        tax_id = (c.get("tax_id") or "").strip()
        if not tax_id:
            continue
        await db.contractors.update_one(
            {"_id": c["_id"]},
            {"$set": {"tax_id_enc": pii_encrypt(tax_id), "tax_id_last4": last4(tax_id)},
             "$unset": {"tax_id": ""}})
        n += 1
    if n:
        logger.info("encrypted %d contractor tax_id values", n)
