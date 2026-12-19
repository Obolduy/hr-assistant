import sys

from app import audit
from core import db


def main() -> None:
    trace_id = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else None
    if trace_id is None:
        row = db.fetchone("select trace_id from audit_log where trace_id is not null order by id desc limit 1")
        trace_id = row["trace_id"] if row else ""
    print(f"trace {trace_id}")
    for row in audit.trace(trace_id):
        print(f"{row['ts']:%H:%M:%S.%f}"[:12], f"{row['source']:<5}", row["event"], row["detail"])


if __name__ == "__main__":
    main()
