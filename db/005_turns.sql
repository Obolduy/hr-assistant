create table if not exists turns(
    id         bigserial primary key,
    ts         timestamptz not null default now(),
    trace_id   text not null,
    session_id text,
    login      text,
    message    text not null
);
create index if not exists turns_trace on turns(trace_id);
