r"""
One-time data migration:  local SQLite  ->  hosted MySQL (or Postgres).

This script copies ALL the data (employees, attendance, payslips, projects,
settings, holidays) from your local `instance/payslip.db` into the hosted database.
That way the online site gets the same historical data you currently have locally.

When to run it:
  1. First create your MySQL database (Aiven / Railway / PlanetScale - free tier).
  2. Copy its connection string (DATABASE_URL). Example for MySQL:
       mysql://user:pass@host:3306/dbname
     (For Postgres: postgresql://user:pass@host:5432/dbname)
  3. Then run this command in this folder (Windows PowerShell):

       $env:DATABASE_URL="mysql://user:pass@host:3306/dbname"
       .venv\Scripts\python migrate_data.py

     or directly as an argument:

       .venv\Scripts\python migrate_data.py "mysql://user:pass@host:3306/dbname"

WARNING: This DELETES the existing data in the destination database's tables and
makes a fresh copy. Run it only the first time / deliberately.
"""
import os
import sys

# --- 1) Get the destination URL (from arg or env) ----------------------------
dest_url = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("DATABASE_URL", "")).strip()
if not dest_url:
    print("ERROR: DATABASE_URL not found. Usage:")
    print('  python migrate_data.py "mysql://user:pass@host:3306/db"')
    sys.exit(1)
# Normalize the driver prefixes (same as app.py).
if dest_url.startswith("mysql://"):
    dest_url = dest_url.replace("mysql://", "mysql+pymysql://", 1)
elif dest_url.startswith("postgres://"):
    dest_url = dest_url.replace("postgres://", "postgresql+psycopg://", 1)
elif dest_url.startswith("postgresql://"):
    dest_url = dest_url.replace("postgresql://", "postgresql+psycopg://", 1)

# --- 2) Import the source app FORCED into SQLite mode -------------------------
# (Remove DATABASE_URL so app.py binds to the local SQLite — that is the source)
os.environ.pop("DATABASE_URL", None)

from app import (  # noqa: E402
    app, db,
    Employee, Attendance, Holiday, Payslip, Setting, Project, EmployeeProject,
    PayrollAdjustment, Education, GeneratedLetter, AuditLog,
)
from sqlalchemy import create_engine, insert, text  # noqa: E402

SQLITE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "instance", "payslip.db")
if not os.path.exists(SQLITE_PATH):
    print(f"ERROR: local database not found: {SQLITE_PATH}")
    sys.exit(1)

# Correct order by FK (parents first). Employee/Project are parents;
# everything else is their children (or has no FK), so they come AFTER.
# NOTE: PayrollAdjustment (bonus/allowance history), Education (qualifications),
# GeneratedLetter (HR letters) and AuditLog (activity trail) are copied too —
# otherwise this entire history would be lost on deploy.
MODELS = [Employee, Project, Holiday, Setting, Attendance, Payslip,
          PayrollAdjustment, Education, GeneratedLetter, EmployeeProject, AuditLog]


def row_to_dict(obj):
    return {c.name: getattr(obj, c.name) for c in obj.__table__.columns}


def main():
    # --- 3) Read all data from the source (SQLite) into python types ---------
    print(">> Reading data from local SQLite...")
    data = {}
    with app.app_context():
        for model in MODELS:
            rows = [row_to_dict(o) for o in model.query.all()]
            data[model.__tablename__] = rows
            print(f"   - {model.__tablename__}: {len(rows)} rows")

    # --- 4) Create the destination engine + schema ---------------------------
    print(f">> Connecting to database: {dest_url.split('@')[-1]}")
    dest = create_engine(dest_url)
    dialect = dest.dialect.name  # 'mysql' or 'postgresql'
    # Create all of the app's tables (if they don't already exist)
    db.metadata.create_all(bind=dest)

    with dest.begin() as conn:
        # MySQL: turn FK checks off temporarily so the delete/insert order doesn't error
        if dialect == "mysql":
            conn.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        # remove the old data (reverse order so FKs don't break)
        for model in reversed(MODELS):
            conn.execute(model.__table__.delete())
        # insert the new data
        for model in MODELS:
            rows = data.get(model.__tablename__, [])
            if rows:
                conn.execute(insert(model.__table__), rows)
                print(f"   + {model.__tablename__}: {len(rows)} rows inserted")
        if dialect == "mysql":
            conn.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
        # Postgres: set id sequences to max(id) (in MySQL AUTO_INCREMENT
        # adjusts itself, so it isn't needed there).
        if dialect == "postgresql":
            for model in MODELS:
                tbl = model.__tablename__
                if "id" in model.__table__.columns:
                    conn.execute(text(
                        f"SELECT setval(pg_get_serial_sequence('{tbl}', 'id'), "
                        f"COALESCE((SELECT MAX(id) FROM {tbl}), 1), true)"
                    ))

    print(">> DONE! Data migrated into the database. Now refresh the online site.")


if __name__ == "__main__":
    main()
