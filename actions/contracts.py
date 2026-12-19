import re

BUSINESS_RULE_CODES = frozenset(
    {
        "too_late_notice",
        "not_enough_days",
        "dates_overlap",
        "already_cancelled",
        "already_started",
        "same_contacts",
    }
)

LEAVE_ALIASES = {
    "annual": ("ежегодный отпуск", "ежегодный", "оплачиваемый", "основной", "отпуск", "обычный", "annual"),
    "unpaid": ("отпуск за свой счет", "за свой счет", "без содержания", "без сохранения зарплаты", "неоплачиваемый"),
}


class ActionError(Exception):
    def __init__(self, code: str, message: str = "", **hints) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.hints = hints

    def to_tool_result(self) -> dict:
        return {"error": self.code, "detail": self.message, **self.hints}


def _clean(raw: str | None) -> str:
    text = re.sub(r"\s+", " ", (raw or "").strip().strip("\u00ab\u00bb\"'").lower())
    return text.replace("\u0451", "\u0435")


def normalize_leave_type(raw: str, types: list[dict]) -> dict:
    wanted = _clean(raw)
    by_code = {t["code"]: t for t in types}
    for code, aliases in LEAVE_ALIASES.items():
        if wanted == code or wanted in aliases:
            return by_code[code]
    raise ActionError("unknown_leave_type", f'вида отпуска "{raw}" нет', available=[t["name"] for t in types])


def normalize_date(raw: str) -> str:
    value = (raw or "").strip()
    if match := re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", value):
        day, month, year = match.groups()
        value = f"{year}-{int(month):02d}-{int(day):02d}"
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ActionError("bad_dates", f'дата "{raw}" не в формате ГГГГ-ММ-ДД', example="2027-01-18")
    return value


def normalize_phone(raw: str | None) -> str | None:
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits[0] == "8":
        digits = "7" + digits[1:]
    if len(digits) != 11 or digits[0] != "7":
        raise ActionError("bad_phone", "нужен российский номер из 11 цифр", example="+7 900 123-45-67")
    return f"+7 {digits[1:4]} {digits[4:7]}-{digits[7:9]}-{digits[9:]}"


def normalize_email(raw: str | None) -> str | None:
    if not raw:
        return None
    value = raw.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z\u0430-\u044f]{2,}", value):
        raise ActionError("bad_email", "почта без @ или без домена", example="name@example.ru")
    return value
