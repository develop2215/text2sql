"""Creates a sample online-shop database (shop.db) so you have data to query.

Run once:  python setup_db.py
"""
import os
import random
import sqlite3
from datetime import date, timedelta

DB_PATH = os.getenv("DB_PATH", "shop.db")
random.seed(42)

SCHEMA = """
DROP TABLE IF EXISTS order_items;
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS products;
DROP TABLE IF EXISTS customers;

CREATE TABLE customers (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL,
    city         TEXT,
    signup_date  TEXT            -- format YYYY-MM-DD
);

CREATE TABLE products (
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL,
    category  TEXT,
    price     REAL NOT NULL
);

CREATE TABLE orders (
    id           INTEGER PRIMARY KEY,
    customer_id  INTEGER NOT NULL REFERENCES customers(id),
    order_date   TEXT NOT NULL,  -- format YYYY-MM-DD
    status       TEXT            -- 'delivered', 'shipped', 'cancelled', 'pending'
);

CREATE TABLE order_items (
    id          INTEGER PRIMARY KEY,
    order_id    INTEGER NOT NULL REFERENCES orders(id),
    product_id  INTEGER NOT NULL REFERENCES products(id),
    quantity    INTEGER NOT NULL
);
"""

FIRST = ["Aarav", "Priya", "Rohan", "Sneha", "Vikram", "Ananya", "Karan", "Meera",
         "Arjun", "Isha", "Rahul", "Divya", "Amit", "Pooja", "Nikhil", "Kavya"]
LAST = ["Sharma", "Patil", "Deshmukh", "Reddy", "Iyer", "Gupta", "Khan", "Joshi", "Nair", "Singh"]
CITIES = ["Mumbai", "Pune", "Solapur", "Delhi", "Bengaluru", "Hyderabad", "Chennai", "Nagpur"]

PRODUCTS = [
    ("Wireless Mouse", "Electronics", 599), ("Mechanical Keyboard", "Electronics", 2499),
    ("USB-C Charger", "Electronics", 899), ("Bluetooth Speaker", "Electronics", 1799),
    ("Running Shoes", "Fashion", 2999), ("Denim Jacket", "Fashion", 1999),
    ("Cotton T-Shirt", "Fashion", 499), ("Backpack", "Fashion", 1299),
    ("Python Crash Course", "Books", 699), ("SQL for Beginners", "Books", 449),
    ("Data Science Handbook", "Books", 899), ("Notebook Pack", "Stationery", 199),
    ("Gel Pens (10)", "Stationery", 149), ("Desk Lamp", "Home", 1099),
    ("Water Bottle", "Home", 349), ("Yoga Mat", "Home", 799),
]
STATUSES = ["delivered"] * 6 + ["shipped"] * 2 + ["pending", "cancelled"]


def rand_date(start: date, end: date) -> str:
    return (start + timedelta(days=random.randint(0, (end - start).days))).isoformat()


def main():
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)

    customers = [
        (i, f"{random.choice(FIRST)} {random.choice(LAST)}", random.choice(CITIES),
         rand_date(date(2023, 1, 1), date(2025, 6, 30)))
        for i in range(1, 61)
    ]
    conn.executemany("INSERT INTO customers VALUES (?,?,?,?)", customers)
    conn.executemany("INSERT INTO products (name, category, price) VALUES (?,?,?)", PRODUCTS)

    item_id = 1
    for order_id in range(1, 301):
        conn.execute(
            "INSERT INTO orders VALUES (?,?,?,?)",
            (order_id, random.randint(1, 60), rand_date(date(2024, 1, 1), date(2025, 12, 31)),
             random.choice(STATUSES)),
        )
        for pid in random.sample(range(1, len(PRODUCTS) + 1), random.randint(1, 4)):
            conn.execute("INSERT INTO order_items VALUES (?,?,?,?)",
                         (item_id, order_id, pid, random.randint(1, 3)))
            item_id += 1

    conn.commit()
    conn.close()
    print(f"Created {DB_PATH} with 60 customers, {len(PRODUCTS)} products, 300 orders.")


if __name__ == "__main__":
    main()
