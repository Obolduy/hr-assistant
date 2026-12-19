create table if not exists policy_events(
    id         bigserial primary key,
    ts         timestamptz not null default now(),
    session_id text,
    sub        text,
    action     text not null,
    decision   text not null,
    reason     text
);
