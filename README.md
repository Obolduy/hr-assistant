# Ассистент HR-портала

Чат на портале для сотрудников. Отвечает про остаток отпуска, расчетный листок и правила отдела
кадров, а заявления на отпуск и смену контактов проводит через карточку подтверждения. Основная
модель работает локально, облако подключается вторым провайдером.

Проект к воркшопам четвертого модуля профессии "LLM-разработчик" на Хекслете.

Архитектура и решения: [docs/architecture.md](docs/architecture.md), [docs/adr/](docs/adr/).

## Теги

У каждой встречи два тега. `workshop-N-start` это код, который разбираем на встрече, с него
начинается домашка. `workshop-N` это решение домашки.

```sh
git fetch --tags
git checkout -b my-work workshop-2-start
git diff workshop-1-start workshop-1 -- inference/
```

## Стек

Python 3.12, OpenAI Agents SDK, MCP (streamable HTTP), FastAPI, PostgreSQL 16 с pgvector, Dogwood,
JWT RS256. Модель любая с OpenAI-совместимым API, на встречах это `google/gemma-4-e4b` в LM Studio.

## Старт первой встречи (`workshop-1-start`)

Контур готов, его менять не нужно:

- стенд: издатель JWT, MCP-серверы `employee`, `payroll`, `kb`, моки кадровой системы, веб-чат;
- action-MCP с карточками, PDP с политиками Dogwood, guardrail;
- оркестратор: планировщик, гейт, агенты `data`, `kb`, `leave`, `tickets`, редактор;
- журналы `llm_calls`, `tool_calls`, `audit_log`, `turns` с общим `trace_id`;
- `bench/bench.py` для замеров.

Модельный слой `inference/providers.py` это заготовка с сигнатурами. Пока его нет, `make api` не
стартует, а `make smoke G=6` красный.

## Решение первой встречи (`workshop-1`)

- Пул провайдеров из `.env`: порядок, повтор у следующего провайдера, пауза после сбоя, один
  провайдер на ход.
- Переключение идет внутри вызова модели, а не всего агента. Агент, который уже подал обращение,
  после сбоя провайдера не подаст его второй раз.
- Журнал `llm_calls` хранит провайдера, который ответил на самом деле.
- Замеры и расчет памяти: [docs/benchmarks.md](docs/benchmarks.md).

## Старт второй встречи (`workshop-2-start`)

Это решение первой встречи плюс батарея проверок:

- `evals/scenarios/`: четыре сценария для образца, один файл это один ход диалога;
- `evals/run.py`: прогон, отчет "было и стало", манифест с моделью, температурой, коммитом и версией
  батареи. Прогоны складываются в `runs/evals/`;
- `evals/checks.py`: сверка инструментов, аргументов, исхода и состояния кадровой системы;
- `evals/gate.py` и `scripts/pre-push`: гейт по порогам из `evals/thresholds.json`. Сейчас там
  заглушка 1.0 по всем метрикам;
- `LLM_TEMPERATURE` в `.env` и ручка стенда `/mock/admin/balances` для исходного состояния.

`inference/guided.py` это заготовка: ответ по JSON-схеме с повтором после ошибки. Пока ее нет, битый
план модели заканчивается ошибкой хода, а `make smoke G=8` красный. В `make smoke G=7` красные три
проверки: в батарее мало сценариев, нет двух классов и не записан baseline.

## Запуск

Нужны Python 3.12, Docker и LM Studio с моделью, которая умеет вызывать инструменты
(`google/gemma-4-e4b`), и эмбеддером `text-embedding-nomic-embed-text-v1.5`. Подойдет и другой
сервер с OpenAI-совместимым API, адрес задается в `.env`.

```sh
python3.12 -m venv .venv && source .venv/bin/activate
make install
cp .env.example .env
make infra && make migrate && make seed
make stand
```

Остальные процессы запускаются в отдельных терминалах, чат открывается на http://127.0.0.1:8100:

```sh
make actions
make pdp
make guardrail
make api
```

Порт 5440 занят? Поменяйте `PG_PORT` и `PG_DSN` в `.env`.

"Сегодня" на стенде всегда 21 декабря 2026 года (`DEMO_DATE`), чтобы даты в демо-данных и тестах не
устаревали.

## Проверки

```sh
make smoke G="0 2 3 4 5"
make smoke G=6
make smoke G=1
make smoke G="7 8"
make scenarios
make eval E="--label baseline"
make eval E="--only read_balance refuse"
make gate
make hooks
make bench B="--label local"
make trace T=<trace_id>
make lint
```

| Группа | Что проверяет | Нужен запущенный |
| --- | --- | --- |
| 0 | моки, токены, MCP чтения | stand |
| 1 | бэкенд, права в сессиях, гейт | stand, actions, api |
| 2 | контракты действий | stand, actions |
| 3 | разбор ответа на карточку, идемпотентность | stand |
| 4 | барьеры и политики | stand, pdp |
| 5 | guardrail | stand, guardrail |
| 6 | пул провайдеров на фальшивых серверах | stand |
| 7 | правила батареи, гейт и полнота сценариев | stand |
| 8 | ответ по схеме и повтор после ошибки, на фальшивом сервере | stand |

`make eval` прогоняет батарею на живой модели, `make gate` делает то же и сверяет метрики с порогами.
`make hooks` ставит гейт перед `git push`, разовый обход: `SKIP_GATE=1 git push`. Для батареи нужны все
процессы. Она сбрасывает демо-данные перед каждым сценарием.

`make scenarios` гоняет диалоги из `data/dialogs/` через живую модель, `make reset` возвращает
демо-данные, `make snapshot` пересчитывает векторы после правки `data/kb/`.
