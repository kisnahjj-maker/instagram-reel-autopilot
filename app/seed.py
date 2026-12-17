"""Seed script: demo user, sample briefs, default settings.

Run: python -m app.seed   (or `make seed`)
"""
from __future__ import annotations

import sys

from app.db import SessionLocal, init_db
from app.models import Brief, User
from app.security import hash_password
from app.services.publisher import ensure_default_settings

DEMO_EMAIL = "demo@autopilot.local"
DEMO_PASSWORD = "demo12345"


def seed() -> None:
    init_db()
    db = SessionLocal()
    try:
        ensure_default_settings(db)

        user = db.query(User).filter(User.email == DEMO_EMAIL).first()
        if user is None:
            user = User(email=DEMO_EMAIL, password_hash=hash_password(DEMO_PASSWORD))
            db.add(user)
            db.commit()
            print(f"Created demo user: {DEMO_EMAIL} / {DEMO_PASSWORD}")
        else:
            print(f"Demo user already exists: {DEMO_EMAIL}")

        if db.query(Brief).filter(Brief.user_id == user.id).count() == 0:
            samples = [
                Brief(
                    user_id=user.id,
                    title="Handmade Copper Bottle",
                    description="Keeps water cool for 24 hours. Pure copper, artisan-crafted in Moradabad.",
                    price="₹899",
                    cta="Order now — link in bio",
                    template="bold",
                    duration_seconds=15,
                ),
                Brief(
                    user_id=user.id,
                    title="Midnight Leather Wallet",
                    description="Genuine leather, RFID-blocking, slim profile. Built to last a decade.",
                    price="₹1,299",
                    cta="Tap to shop",
                    template="countdown",
                    duration_seconds=20,
                    music=False,
                ),
                Brief(
                    user_id=user.id,
                    title="Before: Dull Skin → After: Glow",
                    description="7-day vitamin C routine. See the difference yourself.",
                    price="₹649",
                    cta="Start your glow-up",
                    template="beforeafter",
                    duration_seconds=15,
                    pre_approved=False,
                ),
            ]
            db.add_all(samples)
            db.commit()
            print(f"Created {len(samples)} sample briefs.")
        else:
            print("Sample briefs already exist.")
        print("Seed complete.")
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(0 if seed() is None else 0)
