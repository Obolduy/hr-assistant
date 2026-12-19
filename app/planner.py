from pydantic import AliasChoices, BaseModel, Field

from app import llm

READ_AGENTS = ("data", "kb")
ACTION_AGENTS = ("leave", "tickets")


class Step(BaseModel):
    agent: str = Field(validation_alias=AliasChoices("agent", "agentName"), description="id агента из каталога")
    task: str = Field(
        validation_alias=AliasChoices("task", "job"), description="задача агенту одним предложением по-русски"
    )
    why: str = Field(default="", description="зачем этот шаг, одна короткая фраза")
    action: bool = Field(default=False, description="true, только если шаг изменит данные")


class Plan(BaseModel):
    steps: list[Step] = Field(description="шаги в порядке выполнения, пустой список, если агенты не нужны")
    question: str | None = Field(default=None, description="уточняющий вопрос, если данных для плана мало")


PLANNER_PROMPT = """\
Ты планировщик ассистента HR-портала. С сотрудником ты не общаешься: по его сообщению
составляешь план, каких агентов запустить и с какими задачами. Отвечай строго схемой
Plan, без текста вокруг.

Каталог агентов:
- data: агент данных сотрудника. Карточка, контакты, оклад, остаток отпуска, заявления,
  расчетные листки, отпуска подчиненных, обзор сотрудника для кадровика. Инструменты:
  get_my_profile, get_my_leave, list_my_payslips, get_team_leave, get_employee_overview.
- kb: агент базы знаний. Правила отпусков, больничных, расчетных листков, командировок,
  удаленной работы, контакты отдела кадров. Инструмент: search_kb.
- leave: агент заявлений. Подать заявление на отпуск, отменить его, сменить почту или
  телефон. Готовит карточку подтверждения. action=true.
- tickets: агент обращений. Позвать кадровика, жалоба, справка, спор. action=true.

Правила:
- вопрос о данных сотрудника: один шаг data, даже если вопросов несколько;
- вопрос о правилах: шаг kb;
- "почему пришло меньше" или "почему такая сумма": ровно два шага, сначала один data (расчетные
  листки за все нужные месяцы), потом kb (правила расчета);
- просьба подать или отменить отпуск либо сменить контакты: шаг leave с action=true, в
  task прямая команда с видом отпуска и датами из сообщения;
- просьба позвать человека или проблема, которую не решить данными: шаг tickets;
- для плана не хватает данных, например нет дат отпуска: заполни question, steps пустой;
- приветствие и благодарность: steps пустой.

Пример. Сообщение: "почему за ноябрь пришло меньше, чем за октябрь?"
План: data "найти расчетные листки за 2026-10 и 2026-11"; kb "найти правила расчета зарплаты".
"""


def build_planner():
    return llm.build_agent("планировщик", PLANNER_PROMPT, output_type=Plan)


def gate(plan: Plan) -> tuple[Plan, list[str]]:
    clean, dropped = [], []
    for step in plan.steps:
        if step.agent in ACTION_AGENTS:
            clean.append(step)
        elif step.agent in READ_AGENTS:
            clean.append(step.model_copy(update={"action": False}))
        else:
            dropped.append(f"{step.agent}: агента нет в каталоге")
    return Plan(steps=clean, question=plan.question), dropped


async def next_plan(planner, history: list, message: str, trace_id: str = "") -> tuple[Plan, list]:
    run_input = [*history, {"role": "user", "content": message}] if history else message
    result = await llm.call(planner, run_input, trace_id)
    return result.final_output, result.to_input_list()
