CREATE TABLE IF NOT EXISTS goal_clock (
    id INTEGER PRIMARY KEY CHECK (id=1), instant INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS goal_buyers (
    customer TEXT PRIMARY KEY REFERENCES portal_profiles(customer)
);
CREATE TABLE IF NOT EXISTS goal_products (
    sku TEXT PRIMARY KEY REFERENCES portal_policies(product_id),
    shop TEXT NOT NULL, price_cents INTEGER NOT NULL CHECK(price_cents>0),
    stock INTEGER NOT NULL CHECK(stock>=0), ml INTEGER NOT NULL, grams INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS goal_quotes (
    id INTEGER PRIMARY KEY, sku TEXT NOT NULL REFERENCES goal_products(sku),
    carrier TEXT NOT NULL, arrives_at INTEGER, dispatch_hours INTEGER,
    updated_at INTEGER NOT NULL, CHECK(arrives_at IS NOT NULL OR dispatch_hours IS NOT NULL)
);
CREATE TABLE IF NOT EXISTS goal_preferences (
    id INTEGER PRIMARY KEY, customer TEXT NOT NULL REFERENCES goal_buyers(customer),
    preference TEXT NOT NULL CHECK(preference IN ('light','large')),
    scope TEXT NOT NULL CHECK(scope='self'), quote TEXT NOT NULL, effective_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS shopping_goals (
    id TEXT PRIMARY KEY, customer TEXT NOT NULL REFERENCES goal_buyers(customer),
    version INTEGER NOT NULL DEFAULT 1, budget INTEGER, deadline INTEGER,
    budget_source TEXT, deadline_source TEXT, purpose TEXT NOT NULL DEFAULT 'self',
    follow INTEGER NOT NULL DEFAULT 0, accepts_unknown INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'planning', order_id TEXT UNIQUE REFERENCES orders(id),
    next_check INTEGER, wake_source TEXT, stop_reason TEXT, recommendation TEXT, updated_at INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS goal_one_active ON shopping_goals(customer)
    WHERE status IN ('planning','watching','paused','dispute');
CREATE TABLE IF NOT EXISTS goal_confirmations (
    token TEXT PRIMARY KEY, goal_id TEXT NOT NULL REFERENCES shopping_goals(id),
    version INTEGER NOT NULL, shop TEXT NOT NULL, sku TEXT NOT NULL REFERENCES goal_products(sku),
    quantity INTEGER NOT NULL CHECK(quantity=1), total_cents INTEGER NOT NULL,
    quote_id INTEGER REFERENCES goal_quotes(id), order_id TEXT UNIQUE REFERENCES orders(id),
    UNIQUE(goal_id,version)
);
CREATE TABLE IF NOT EXISTS goal_order_cancellations (
    order_id TEXT PRIMARY KEY REFERENCES orders(id),
    token TEXT NOT NULL UNIQUE,
    amount_cents INTEGER NOT NULL CHECK(amount_cents>0),
    ticket_id INTEGER UNIQUE REFERENCES tickets(id)
);
CREATE TABLE IF NOT EXISTS goal_tasks (
    id INTEGER PRIMARY KEY, goal_id TEXT NOT NULL REFERENCES shopping_goals(id),
    order_id TEXT NOT NULL REFERENCES orders(id), kind TEXT NOT NULL, status TEXT NOT NULL,
    request TEXT NOT NULL, facts TEXT NOT NULL, question TEXT NOT NULL,
    assignee TEXT, resolution TEXT, updated_at INTEGER NOT NULL, UNIQUE(order_id,kind)
);
CREATE TABLE IF NOT EXISTS goal_activity (
    id INTEGER PRIMARY KEY, goal_id TEXT NOT NULL REFERENCES shopping_goals(id),
    version INTEGER NOT NULL, trigger TEXT NOT NULL, action TEXT NOT NULL,
    reason TEXT NOT NULL, evidence TEXT NOT NULL, receipt TEXT NOT NULL, happened_at INTEGER NOT NULL
);
