create table if not exists pending_cards(
    pending_id text primary key,
    session_id text not null,
    employee_id text not null,
    action     text not null,
    details    jsonb not null,
    view       json not null,
    state      text not null default 'pending',
    created_at timestamptz not null default now(),
    expires_at timestamptz not null
);
