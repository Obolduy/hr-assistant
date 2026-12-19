import json

import yaml

from core import db
from core.config import ROOT

DEMO_FILE = ROOT / "data" / "demo.yaml"
SNAPSHOT_FILE = ROOT / "kb" / "vectors.json"

TABLES = (
    "idempotency",
    "pending_cards",
    "kb_chunks",
    "hr_operations",
    "leave_submissions",
    "tickets",
    "payslip_lines",
    "leave_requests",
    "leave_balances",
    "users",
    "employees",
    "leave_types",
    "holidays",
)

EMPLOYEE_FIELDS = (
    "id",
    "full_name",
    "position",
    "department",
    "manager_id",
    "email",
    "phone",
    "passport",
    "snils",
    "bank_account",
    "salary_kop",
)


def insert(conn, table: str, row: dict) -> None:
    names = ", ".join(row)
    marks = ", ".join(["%s"] * len(row))
    conn.execute(f"insert into {table}({names}) values ({marks})", tuple(row.values()))


def seed() -> dict:
    demo = yaml.safe_load(DEMO_FILE.read_text(encoding="utf-8"))
    articles = json.loads(SNAPSHOT_FILE.read_text(encoding="utf-8"))
    with db.connect() as conn:
        for table in TABLES:
            conn.execute(f"delete from {table}")
        for day in demo["holidays"]:
            insert(conn, "holidays", {"day": day})
        for row in demo["leave_types"]:
            insert(conn, "leave_types", row)
        for e in demo["employees"]:
            insert(conn, "employees", {k: e[k] for k in EMPLOYEE_FIELDS})
            for code, days in e["balances"].items():
                insert(conn, "leave_balances", {"employee_id": e["id"], "type_code": code, "days": days})
        for row in demo["leave_requests"]:
            insert(conn, "leave_requests", row)
        for row in demo["users"]:
            insert(conn, "users", row)
        for row in demo["payslips"]:
            insert(conn, "payslip_lines", row)
        for a in articles:
            conn.execute(
                "insert into kb_chunks(source, title, body, embedding) values (%s, %s, %s, %s::vector)",
                (a["source"], a["title"], a["body"], str(a["vector"])),
            )
    return {"employees": len(demo["employees"]), "users": len(demo["users"]), "kb_chunks": len(articles)}


if __name__ == "__main__":
    print("seed:", seed())
