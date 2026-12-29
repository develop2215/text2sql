
from agent import validate_sql

# Test valid queries
valid_queries = [
    "SELECT * FROM products",
    "SELECT COUNT(*) FROM customers",
    "SELECT 'update' AS message",
    "WITH recent AS (SELECT * FROM products) SELECT * FROM recent",
    "SELECT name FROM products UNION SELECT name FROM customers",
]

for query in valid_queries:
    try:
        print("VALID:", validate_sql(query))
    except ValueError as e:
        print("FAILED:", query)
        print("REASON:", e)


# Test invalid queries
invalid_queries = [
    "DELETE FROM products",
    "DROP TABLE products",
    "UPDATE products SET price = 100",
    "SELECT * FROM products; DELETE FROM products",
    "SELECT FROM products",
]

for query in invalid_queries:
    try:
        validate_sql(query)
        print("FAILED: Query should have been rejected:", query)
    except ValueError as e:
        print("REJECTED:", query, "| Reason:", e)
