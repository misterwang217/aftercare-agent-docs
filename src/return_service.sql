CREATE TABLE IF NOT EXISTS return_policy (
    sku TEXT PRIMARY KEY REFERENCES portal_policies(product_id),
    shop TEXT NOT NULL, version TEXT NOT NULL, no_reason INTEGER NOT NULL CHECK(no_reason IN (0,1))
);
CREATE TABLE IF NOT EXISTS return_shop (
    shop TEXT PRIMARY KEY, address TEXT NOT NULL, contact TEXT NOT NULL, phone TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS return_line_facts (
    order_id TEXT NOT NULL, line_id TEXT NOT NULL, received_at INTEGER,
    receipt_state TEXT NOT NULL CHECK(receipt_state IN ('confirmed','disputed','unmapped')),
    payment_cents INTEGER CHECK(payment_cents>=0), payment_ref TEXT, receipt_ref TEXT,
    PRIMARY KEY(order_id,line_id),
    FOREIGN KEY(order_id,line_id) REFERENCES order_lines(order_id,line_id),
    CHECK((payment_cents IS NULL)=(payment_ref IS NULL))
);
CREATE TABLE IF NOT EXISTS return_notice (
    customer TEXT PRIMARY KEY REFERENCES portal_profiles(customer),
    order_hint TEXT, kind TEXT NOT NULL, notified_at INTEGER NOT NULL, special TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS return_cases (
    id INTEGER PRIMARY KEY,
    request_id TEXT NOT NULL UNIQUE,
    order_id TEXT NOT NULL,
    line_id TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK(quantity>0),
    kind TEXT NOT NULL CHECK(kind IN ('return','exchange')),
    basis TEXT NOT NULL CHECK(basis IN ('no_reason','quality')),
    condition_ok INTEGER NOT NULL CHECK(condition_ok IN (0,1)),
    description TEXT NOT NULL, evidence TEXT NOT NULL, special TEXT NOT NULL,
    target_sku TEXT, notified_at INTEGER NOT NULL,
    policy_version TEXT, status TEXT NOT NULL, reason TEXT NOT NULL,
    shop TEXT, address TEXT, contact TEXT, phone TEXT,
    return_waybill TEXT, replacement_waybill TEXT,
    ticket_id INTEGER UNIQUE REFERENCES tickets(id),
    FOREIGN KEY(order_id,line_id) REFERENCES order_lines(order_id,line_id)
);
CREATE INDEX IF NOT EXISTS return_cases_order ON return_cases(order_id,line_id,id);
CREATE TABLE IF NOT EXISTS return_events (
    id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES return_cases(id),
    event_key TEXT NOT NULL UNIQUE, source TEXT NOT NULL, action TEXT NOT NULL, value TEXT NOT NULL,
    recorded_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS return_evidence (
    id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES return_cases(id),
    digest TEXT NOT NULL, name TEXT NOT NULL, content_type TEXT NOT NULL,
    body BLOB NOT NULL, UNIQUE(case_id,digest)
);
CREATE TABLE IF NOT EXISTS return_interaction (
    id INTEGER PRIMARY KEY, customer TEXT NOT NULL REFERENCES portal_profiles(customer),
    order_id TEXT NOT NULL REFERENCES orders(id), action TEXT NOT NULL, recorded_at INTEGER NOT NULL,
    UNIQUE(customer,order_id,action)
);
