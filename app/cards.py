import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from psycopg.types.json import Json, Jsonb

from core import config, db

YES = {"да", "ага", "давай", "конечно", "подтверждаю", "верно", "угу", "ок", "окей"}
NO = {"нет", "не", "отмена", "отменить", "отменяй", "стоп", "передумал", "передумала"}
OPERATOR = ("оператор", "кадровик", "человек", "отдел кадров")
TARGET_WORDS = {"май", "мая", "мае"}
TARGET_PARTS = (
    "за свой",
    "ежегодн",
    "недел",
    "январ",
    "феврал",
    "март",
    "апрел",
    "июн",
    "июл",
    "август",
    "сентябр",
    "октябр",
    "ноябр",
    "декабр",
    "@",
)


@dataclass
class Card:
    pending_id: str
    action: str
    details: dict
    view: dict

    def public(self) -> dict:
        return {**self.view, "action": self.action, "ttl_sec": config.CARD_TTL_SEC}


def create(session, action: str, details: dict, view: dict) -> Card:
    card = Card(f"p_{uuid.uuid4().hex[:8]}", action, details, view)
    with db.connect() as conn:
        conn.execute(
            "update pending_cards set state = 'replaced' where session_id = %s and state = 'pending'",
            (session.session_id,),
        )
        conn.execute(
            "insert into pending_cards(pending_id, session_id, employee_id, action, details, view, expires_at)"
            " values (%s, %s, %s, %s, %s, %s, %s)",
            (
                card.pending_id,
                session.session_id,
                session.employee_id,
                action,
                Jsonb(details),
                Json(view),
                datetime.now(UTC) + timedelta(seconds=config.CARD_TTL_SEC),
            ),
        )
    return card


def active(session) -> Card | None:
    row = db.fetchone(
        "select pending_id, action, details, view from pending_cards"
        " where session_id = %s and state = 'pending' and expires_at > now()",
        (session.session_id,),
    )
    return Card(**row) if row else None


def find(session, pending_id: str) -> Card | None:
    row = db.fetchone(
        "select pending_id, action, details, view from pending_cards where session_id = %s and pending_id = %s",
        (session.session_id, pending_id),
    )
    return Card(**row) if row else None


def settle(card: Card, state: str) -> bool:
    with db.connect() as conn:
        cur = conn.execute(
            "update pending_cards set state = %s where pending_id = %s and state = 'pending' and expires_at > now()",
            (state, card.pending_id),
        )
        return cur.rowcount == 1


def mark(card: Card, state: str) -> None:
    with db.connect() as conn:
        conn.execute("update pending_cards set state = %s where pending_id = %s", (state, card.pending_id))


def expire(card: Card) -> bool:
    with db.connect() as conn:
        cur = conn.execute(
            "update pending_cards set state = 'expired' where pending_id = %s and state = 'pending'"
            " and expires_at <= now()",
            (card.pending_id,),
        )
        return cur.rowcount == 1


def take_expired(session) -> Card | None:
    with db.connect() as conn:
        row = conn.execute(
            "update pending_cards set state = 'expired' where session_id = %s and state = 'pending'"
            " and expires_at <= now() returning pending_id, action, details, view",
            (session.session_id,),
        ).fetchone()
    return Card(**row) if row else None


def classify_answer(text: str) -> str:
    lowered = text.strip().lower()
    words = set(re.findall(r"[\w@.]+", lowered))
    if any(w in lowered for w in OPERATOR):
        return "operator"
    if words & NO:
        return "no"
    if words & TARGET_WORDS or any(p in lowered for p in TARGET_PARTS) or re.search(r"\d", lowered):
        return "other"
    if words & YES:
        return "yes"
    if lowered.endswith("?"):
        return "topic"
    return "other"
