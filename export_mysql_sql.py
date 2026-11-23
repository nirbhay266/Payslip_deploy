"""
Generate MySQL SQL files from the current local SQLite data.

This script creates two files (in the mysql/ folder):
  1. schema_mysql.sql  -> CREATE TABLE for all tables (in MySQL syntax)
  2. data_mysql.sql    -> INSERT statements for the current data (including history)

How to run it (in the Payslip_deploy folder):
    .venv/Scripts/python export_mysql_sql.py

After that you can import both files into MySQL Workbench / phpMyAdmin,
or copy directly using migrate_data.py.
"""
import os
from datetime import date, datetime

# The source is always local SQLite (ignore DATABASE_URL)
os.environ.pop("DATABASE_URL", None)

from app import (  # noqa: E402
    app, Employee, Attendance, Holiday, Payslip, Setting, Project, EmployeeProject,
    PayrollAdjustment, Education, GeneratedLetter, AuditLog,
)
from sqlalchemy.dialects import mysql  # noqa: E402
from sqlalchemy.schema import CreateTable  # noqa: E402

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mysql")
os.makedirs(OUT_DIR, exist_ok=True)

# Parents first (FK order). PayrollAdjustment/Education/GeneratedLetter/AuditLog
# are also included so the full history (bonus, qualifications, HR letters, activity
# log) makes it into the MySQL dump — otherwise this data would be missing on deploy.
MODELS = [Employee, Project, Holiday, Setting, Attendance, Payslip,
          PayrollAdjustment, Education, GeneratedLetter, EmployeeProject, AuditLog]


def sql_val(v):
    """Convert a Python value into a MySQL literal."""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, datetime):
        return "'" + v.strftime("%Y-%m-%d %H:%M:%S") + "'"
    if isinstance(v, date):
        return "'" + v.strftime("%Y-%m-%d") + "'"
    s = str(v).replace("\\", "\\\\").replace("'", "\\'")
    return "'" + s + "'"


def main():
    schema_lines = [
        "-- Z-Nxt Payslip - MySQL schema (auto-generated)",
        "-- utf8mb4 recommended (emoji/regional text safe).",
        "SET FOREIGN_KEY_CHECKS = 0;",
        "",
    ]
    data_lines = [
        "-- Z-Nxt Payslip - MySQL data dump (auto-generated from local SQLite)",
        "SET FOREIGN_KEY_CHECKS = 0;",
        "",
    ]

    with app.app_context():
        for model in MODELS:
            tbl = model.__table__
            # ---- schema ----
            ddl = str(CreateTable(tbl).compile(dialect=mysql.dialect())).strip()
            schema_lines.append(f"DROP TABLE IF EXISTS `{tbl.name}`;")
            schema_lines.append(ddl.rstrip() + ";")
            schema_lines.append("")

            # ---- data ----
            cols = [c.name for c in tbl.columns]
            rows = model.query.all()
            data_lines.append(f"-- {tbl.name}: {len(rows)} rows")
            col_sql = ", ".join(f"`{c}`" for c in cols)
            for obj in rows:
                vals = ", ".join(sql_val(getattr(obj, c)) for c in cols)
                data_lines.append(
                    f"INSERT INTO `{tbl.name}` ({col_sql}) VALUES ({vals});"
                )
            data_lines.append("")

    schema_lines.append("SET FOREIGN_KEY_CHECKS = 1;")
    data_lines.append("SET FOREIGN_KEY_CHECKS = 1;")

    schema_path = os.path.join(OUT_DIR, "schema_mysql.sql")
    data_path = os.path.join(OUT_DIR, "data_mysql.sql")
    with open(schema_path, "w", encoding="utf-8") as f:
        f.write("\n".join(schema_lines))
    with open(data_path, "w", encoding="utf-8") as f:
        f.write("\n".join(data_lines))

    print(f">> schema written: {schema_path}")
    print(f">> data written:   {data_path}")


if __name__ == "__main__":
    main()
