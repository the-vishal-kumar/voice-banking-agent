-- Gyaan Bank (fictional) core banking schema. Rebuilt from scratch on every seed.
DROP TABLE IF EXISTS tickets, transactions, loans, cards, accounts, customers CASCADE;
DROP SEQUENCE IF EXISTS ticket_seq;

CREATE TABLE customers (
    id              serial PRIMARY KEY,
    customer_ref    text NOT NULL UNIQUE,            -- GB0000123
    full_name       text NOT NULL,
    phone           text NOT NULL UNIQUE,            -- +91 5xxxxxxxxx: the 5 prefix is not a mobile range in India
    dob             date NOT NULL,
    email           text NOT NULL,
    city            text NOT NULL,
    language        text NOT NULL CHECK (language IN ('en', 'hi', 'hinglish')),
    kyc_status      text NOT NULL CHECK (kyc_status IN ('verified', 'expired', 'pending')),
    kyc_due_on      date NOT NULL,
    status          text NOT NULL CHECK (status IN ('active', 'locked', 'deceased')),
    failed_auth     int  NOT NULL DEFAULT 0,
    is_demo         boolean NOT NULL DEFAULT false,
    demo_note       text
);

CREATE TABLE accounts (
    id              serial PRIMARY KEY,
    customer_id     int  NOT NULL REFERENCES customers(id),
    joint_holder_id int  REFERENCES customers(id),
    account_no      text NOT NULL UNIQUE,            -- 14 digits, never spoken in full
    kind            text NOT NULL CHECK (kind IN ('savings', 'current', 'salary')),
    ifsc            text NOT NULL,
    balance         numeric(14, 2) NOT NULL,
    status          text NOT NULL CHECK (status IN ('active', 'frozen', 'dormant')),
    opened_on       date NOT NULL
);

-- Only the last 4 digits of a card exist anywhere in this system.
CREATE TABLE cards (
    id              serial PRIMARY KEY,
    customer_id     int  NOT NULL REFERENCES customers(id),
    account_id      int  REFERENCES accounts(id),    -- debit cards only
    kind            text NOT NULL CHECK (kind IN ('debit', 'credit')),
    network         text NOT NULL,
    last4           text NOT NULL,
    status          text NOT NULL CHECK (status IN ('active', 'blocked', 'expired')),
    expires_on      date NOT NULL,
    blocked_reason  text,
    blocked_at      timestamptz,
    credit_limit    numeric(12, 2),
    outstanding     numeric(12, 2),
    statement_date  date,
    due_date        date,
    min_due         numeric(12, 2)
);

CREATE TABLE transactions (
    id              bigserial PRIMARY KEY,
    account_id      int REFERENCES accounts(id),
    card_id         int REFERENCES cards(id),       -- credit card spends have no account
    posted_at       timestamptz NOT NULL,
    amount          numeric(12, 2) NOT NULL,        -- negative = money out
    channel         text NOT NULL,                  -- UPI, IMPS, NEFT, CARD, ATM, EMI, SALARY, INTEREST, CHARGE
    description     text NOT NULL,
    reference       text NOT NULL,
    suspicious      boolean NOT NULL DEFAULT false,
    CHECK (account_id IS NOT NULL OR card_id IS NOT NULL)
);
CREATE INDEX transactions_account ON transactions (account_id, posted_at DESC);
CREATE INDEX transactions_card ON transactions (card_id, posted_at DESC);

CREATE TABLE loans (
    id              serial PRIMARY KEY,
    customer_id     int  NOT NULL REFERENCES customers(id),
    kind            text NOT NULL CHECK (kind IN ('home', 'personal', 'car', 'education')),
    loan_no         text NOT NULL UNIQUE,
    principal       numeric(14, 2) NOT NULL,
    outstanding     numeric(14, 2) NOT NULL,
    rate_pct        numeric(5, 2) NOT NULL,
    emi             numeric(12, 2) NOT NULL,
    next_due_on     date NOT NULL,
    overdue_emis    int NOT NULL DEFAULT 0,
    status          text NOT NULL CHECK (status IN ('active', 'closed'))
);

-- Disputes, complaints and handoffs to a human.
CREATE TABLE tickets (
    id              serial PRIMARY KEY,
    ticket_no       text NOT NULL UNIQUE,            -- GBT-2612-000123
    customer_id     int  NOT NULL REFERENCES customers(id),
    kind            text NOT NULL CHECK (kind IN ('dispute', 'complaint', 'handoff')),
    transaction_id  bigint REFERENCES transactions(id),
    summary         text NOT NULL,
    status          text NOT NULL CHECK (status IN ('open', 'in_progress', 'resolved')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    due_by          timestamptz NOT NULL
);
CREATE SEQUENCE ticket_seq START 1000;
