CREATE TABLE IF NOT EXISTS fee_rules (
    id SERIAL PRIMARY KEY,
    biller_code TEXT NOT NULL,
    fee_type TEXT NOT NULL CHECK (fee_type IN ('fixed', 'percentage', 'tiered')),
    fixed_amount NUMERIC(12, 2),
    rate NUMERIC(6, 4),
    min_fee NUMERIC(12, 2),
    tier_threshold NUMERIC(12, 2),
    tier_low NUMERIC(12, 2),
    tier_high NUMERIC(12, 2),
    promo_start DATE,
    promo_end DATE,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS commissions (
    id SERIAL PRIMARY KEY,
    payment_reference TEXT NOT NULL,
    agent_id INTEGER NOT NULL,
    fee_amount NUMERIC(12, 2) NOT NULL,
    commission_amount NUMERIC(12, 2) NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'credited')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS notifications (
    id SERIAL PRIMARY KEY,
    payment_reference TEXT NOT NULL,
    channel TEXT NOT NULL,
    recipient TEXT NOT NULL,
    message TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'sent', 'undelivered')),
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);