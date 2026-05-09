"""Seed the database with KB articles and mock customers.

Run standalone: python scripts/seed_db.py
Idempotent — safe to run multiple times.
"""

import json
import sys
from pathlib import Path

# Add src/ to path so we can import app.db without needing full app config
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from app.db import init_db, get_connection


MOCK_CUSTOMERS = [
    ("cust_001", "Alice Chen", "alice@example.com", "pro", "2024-01-15T10:00:00Z"),
    ("cust_002", "Bob Martinez", "bob@example.com", "free", "2024-03-20T14:30:00Z"),
    ("cust_003", "Carol Singh", "carol@example.com", "enterprise", "2023-11-01T09:00:00Z"),
    ("cust_004", "David Kim", "david@example.com", "pro", "2024-06-10T16:45:00Z"),
    ("cust_005", "Eva Nowak", "eva@example.com", "free", "2024-08-22T11:15:00Z"),
    ("cust_006", "Frank Osei", "frank@example.com", "pro", "2024-02-14T08:00:00Z"),
    ("cust_007", "Grace Liu", "grace@example.com", "enterprise", "2023-09-05T13:20:00Z"),
    ("cust_008", "Hiro Tanaka", "hiro@example.com", "pro", "2024-04-18T15:00:00Z"),
    ("cust_009", "Isla Fernandez", "isla@example.com", "free", "2024-07-30T10:30:00Z"),
    ("cust_010", "James Okonkwo", "james@example.com", "enterprise", "2023-12-12T12:00:00Z"),
]


def seed() -> None:
    init_db()

    kb_path = Path(__file__).parent.parent / "data" / "seed_kb.json"
    articles = json.loads(kb_path.read_text())

    with get_connection() as conn:
        # Check if already seeded
        count = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
        if count > 0:
            print(f"✓ Already seeded ({count} articles, skipping)")
            return

        # Seed articles + FTS index
        for article in articles:
            conn.execute(
                "INSERT INTO articles (id, title, content, category) VALUES (?, ?, ?, ?)",
                (article["id"], article["title"], article["content"], article["category"]),
            )
            conn.execute(
                "INSERT INTO articles_fts (article_id, title, content, category) VALUES (?, ?, ?, ?)",
                (article["id"], article["title"], article["content"], article["category"]),
            )

        # Seed mock customers
        for c in MOCK_CUSTOMERS:
            conn.execute(
                "INSERT OR IGNORE INTO customers (id, name, email, plan, created_at) VALUES (?, ?, ?, ?, ?)",
                c,
            )

    print(f"✓ Seeded {len(articles)} articles and {len(MOCK_CUSTOMERS)} customers")


if __name__ == "__main__":
    seed()
