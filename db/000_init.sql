create extension if not exists vector;

create table if not exists holidays(
    day date primary key
);

create table if not exists leave_types(
    code        text primary key,
    name        text not null,
    paid        boolean not null,
    notice_days int not null
);

create table if not exists employees(
    id           text primary key,
    full_name    text not null,
    position     text not null,
    department   text not null,
    manager_id   text,
    email        text not null,
    phone        text not null,
    passport     text not null,
    snils        text not null,
    bank_account text not null,
    salary_kop   bigint not null
);

create table if not exists users(
    login       text primary key,
    sub         text unique not null,
    name        text not null,
    role        text not null,
    scopes      text[] not null,
    employee_id text references employees(id)
);

create table if not exists leave_balances(
    employee_id text not null references employees(id),
    type_code   text not null references leave_types(code),
    days        int not null check (days >= 0),
    primary key (employee_id, type_code)
);

create table if not exists leave_requests(
    id          text primary key,
    employee_id text not null references employees(id),
    type_code   text not null references leave_types(code),
    date_from   date not null,
    date_to     date not null,
    days        int not null,
    status      text not null
);

create table if not exists payslip_lines(
    id          bigserial primary key,
    employee_id text not null references employees(id),
    period      text not null,
    label       text not null,
    amount_kop  bigint not null
);

create table if not exists leave_submissions(
    id              bigserial primary key,
    employee_id     text not null references employees(id),
    idempotency_key text not null,
    created_at      timestamptz not null default now()
);

create table if not exists hr_operations(
    idempotency_key text primary key,
    employee_id     text not null,
    result          jsonb not null,
    created_at      timestamptz not null default now()
);

create table if not exists tickets(
    id          text primary key,
    employee_id text not null,
    subject     text not null,
    note        text not null,
    status      text not null default 'open',
    created_at  timestamptz not null default now()
);
