create table if not exists idempotency(
    key        text primary key,
    employee_id text not null,
    action     text not null,
    result     jsonb,
    created_at timestamptz not null default now()
);

create table if not exists audit_log(
    id              bigserial primary key,
    ts              timestamptz not null default now(),
    trace_id        text,
    session_id      text,
    who             text not null,
    what            text not null,
    outcome         text not null,
    args            jsonb,
    before          jsonb,
    after           jsonb,
    idempotency_key text,
    detail          text
);

create table if not exists llm_calls(
    id            bigserial primary key,
    ts            timestamptz not null default now(),
    trace_id      text,
    agent         text not null,
    model         text not null,
    provider      text not null,
    input_tokens  int not null,
    output_tokens int not null,
    peak_tokens   int not null default 0,
    latency_ms    int not null
);

create table if not exists tool_calls(
    id         bigserial primary key,
    ts         timestamptz not null default now(),
    trace_id   text,
    tool       text not null,
    args       jsonb,
    outcome    text not null,
    latency_ms int not null
);
