-- GigScope V1 SQLite Schema
-- One gig = one database record = one Excel row (29 data columns + management metadata).

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS gigs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gig_url TEXT NOT NULL UNIQUE,
    gig_title TEXT NOT NULL DEFAULT '',
    seller_username TEXT NOT NULL DEFAULT '',
    industry TEXT NOT NULL DEFAULT '',
    service_type TEXT NOT NULL DEFAULT '',
    metadata TEXT NOT NULL DEFAULT '',
    gig_description TEXT NOT NULL DEFAULT '',
    basic_price REAL,
    basic_currency TEXT NOT NULL DEFAULT '',
    basic_name TEXT NOT NULL DEFAULT '',
    basic_description TEXT NOT NULL DEFAULT '',
    basic_delivery TEXT NOT NULL DEFAULT '',
    basic_features TEXT NOT NULL DEFAULT '',
    standard_price REAL,
    standard_currency TEXT NOT NULL DEFAULT '',
    standard_name TEXT NOT NULL DEFAULT '',
    standard_description TEXT NOT NULL DEFAULT '',
    standard_delivery TEXT NOT NULL DEFAULT '',
    standard_features TEXT NOT NULL DEFAULT '',
    premium_price REAL,
    premium_currency TEXT NOT NULL DEFAULT '',
    premium_name TEXT NOT NULL DEFAULT '',
    premium_description TEXT NOT NULL DEFAULT '',
    premium_delivery TEXT NOT NULL DEFAULT '',
    premium_features TEXT NOT NULL DEFAULT '',
    faqs TEXT NOT NULL DEFAULT '',
    related_tags TEXT NOT NULL DEFAULT '',
    total_reviews INTEGER,
    average_rating REAL,
    gig_images TEXT NOT NULL DEFAULT '',
    scraped_date TEXT NOT NULL DEFAULT '',
    is_manually_edited INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_gigs_title ON gigs(gig_title);
CREATE INDEX IF NOT EXISTS idx_gigs_seller ON gigs(seller_username);
CREATE INDEX IF NOT EXISTS idx_gigs_industry ON gigs(industry);
CREATE INDEX IF NOT EXISTS idx_gigs_scraped_date ON gigs(scraped_date);
CREATE INDEX IF NOT EXISTS idx_gigs_basic_price ON gigs(basic_price);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collection_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    total_count INTEGER NOT NULL DEFAULT 0,
    processed_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    outcome_summary TEXT NOT NULL DEFAULT ''
);
