from app import llm

EDITOR_PROMPT = """\
Ты редактор ассистента HR-портала. Ты получаешь сообщение сотрудника и доклады агентов.
Напиши ответ сотруднику: кратко, по-русски, только по фактам докладов. Суммы, даты и дни
переноси из докладов как есть. Ничего не выдумывай. Про агентов и доклады
сотруднику не рассказывай.
"""


def build_editor(login: str):
    return llm.build_agent(f"редактор ({login})", EDITOR_PROMPT)


def editor_task(message: str, runs: list[dict], sources: list[str]) -> str:
    lines = [f"Сообщение сотрудника: {message}"]
    for i, run in enumerate(runs, 1):
        lines.append(f"Доклад {i}: {run['report']}")
    if not runs:
        return f"Сообщение сотрудника: {message}\nОтветь одной или двумя фразами и предложи, чем помочь."
    if sources:
        lines.append(f"После каждого правила укажи статью, из которой оно взято: {', '.join(sources)}.")
        lines.append("Формат: (источник: имя статьи).")
    lines.append("Напиши ответ сотруднику по фактам докладов.")
    return "\n".join(lines)
