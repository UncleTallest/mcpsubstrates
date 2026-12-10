"""Read verified live grant metadata through the private candidate without a consent change."""
import json
import os
from sqlalchemy import func
from app.database import SessionLocal, User
from picker_app import picker_config

with SessionLocal() as db:
    admins = [row for row in db.query(User).filter_by(is_admin=True)
              if json.loads(picker_config(row, db).body)["accounts"].get(os.environ["CHECK_ACCOUNT"]) == "can_migrate"]
    assert len(admins) == 1
    pilot = db.query(User).filter(func.lower(User.email) == os.environ["CHECK_PILOT_USER"]).one()
    pilot_config = json.loads(picker_config(pilot, db).body)
    assert pilot_config["enabled"] is False
    assert pilot_config["accounts"].get(os.environ["CHECK_PILOT_ACCOUNT"]) == "limited"
print("Admin migration is eligible. Existing non-admin limited Picker remains available, with new opt-in gated.")
