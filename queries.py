"""The warehouse SQL, run on SQLite locally (Redshift version: warehouse/redshift_schema.sql)."""
import sqlite3


def load(events):
    db = sqlite3.connect(":memory:")
    db.execute("""CREATE TABLE fact_events(event_id TEXT PRIMARY KEY, ts TEXT, user_id TEXT, session_id TEXT,
                  type TEXT, product_id TEXT, category TEXT, price REAL, qty INTEGER)""")
    db.executemany("INSERT OR IGNORE INTO fact_events VALUES(?,?,?,?,?,?,?,?,?)",
                   [(e["event_id"], e["ts"], e["user_id"], e["session_id"], e["type"], e.get("product_id"),
                     e.get("category"), e.get("price"), e.get("qty")) for e in events])   # dedupe on event_id
    return db


def funnel(db):
    r = db.execute("""SELECT COUNT(DISTINCT CASE WHEN type='view' THEN session_id END),
                             COUNT(DISTINCT CASE WHEN type='add_to_cart' THEN session_id END),
                             COUNT(DISTINCT CASE WHEN type='purchase' THEN session_id END) FROM fact_events""").fetchone()
    return {"viewed": r[0], "cart": r[1], "bought": r[2]}


def revenue_by_category(db):
    return dict(db.execute("""SELECT category, ROUND(SUM(price*qty),2) FROM fact_events
                              WHERE type='purchase' GROUP BY category ORDER BY 2 DESC""").fetchall())


def revenue_by_category_hour(db):
    return db.execute("""SELECT substr(ts,1,13) hr, category, ROUND(SUM(price*qty),2) FROM fact_events
                         WHERE type='purchase' GROUP BY 1,2 ORDER BY 1,2""").fetchall()


def top_products(db, n=10):
    return db.execute("""SELECT product_id, SUM(qty) q FROM fact_events WHERE type='purchase'
                         GROUP BY product_id ORDER BY q DESC LIMIT ?""", (n,)).fetchall()
