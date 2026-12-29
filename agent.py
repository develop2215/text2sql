
"""Text-to-SQL agent (powered by Google Gemini).

Flow:
  1. Read the database schema (tables, columns, sample rows).
  2. Ask Gemini to write a SQL query for the user's question.
  3. Validate the SQL (read-only, single statement).
  4. Run it. If it fails, send the error back to Gemini and retry.
  5. Ask Gemini to explain the result in plain English.
"""

import os
import re
import sqlite3
import time
from dataclasses import dataclass, field

import pandas as pd
import sqlglot
from sqlglot import exp
from google import genai
from google.genai import types
from google.genai import errors
from dotenv import load_dotenv

load_dotenv()

DB_PATH = os.getenv("DB_PATH", "shop.db")
MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
MAX_RETRIES = 3
MAX_ROWS = 200

_client = None


# ---------- 0. Gemini Client ----------

def client():
    global _client

    if _client is None:
        _client = genai.Client(
            api_key=os.getenv("GEMINI_API_KEY"),
            http_options=types.HttpOptions(timeout=120_000),
        )

    return _client


def llm(system: str, messages: list, max_tokens: int = 1000) -> str:
    contents = [
        types.Content(
            role="model" if m["role"] == "assistant" else "user",
            parts=[types.Part(text=m["content"])]
        )
        for m in messages
    ]

    for attempt in range(3):
        try:
            resp = client().models.generate_content(
                model=MODEL,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=system or None,
                    max_output_tokens=max_tokens,
                    temperature=0,
                ),
            )

            return (resp.text or "").strip()

        except errors.ServerError:
            if attempt == 2:
                raise

            time.sleep(3 * (attempt + 1))


# ---------- 1. Schema ----------

def get_schema(db_path: str = DB_PATH, sample_rows: int = 3) -> str:
    """Return database schema, foreign keys and sample rows."""

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    tables = [
        r[0]
        for r in cur.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    ]

    parts = []

    for t in tables:
        cols = cur.execute(
            f"PRAGMA table_info({t})"
        ).fetchall()

        fks = cur.execute(
            f"PRAGMA foreign_key_list({t})"
        ).fetchall()

        lines = [f"TABLE {t}"]

        lines += [
            f"  - {c[1]} ({c[2]})"
            f"{' PRIMARY KEY' if c[5] else ''}"
            for c in cols
        ]

        lines += [
            f"  - FOREIGN KEY {fk[3]} -> {fk[2]}.{fk[4]}"
            for fk in fks
        ]

        rows = cur.execute(
            f"SELECT * FROM {t} LIMIT {sample_rows}"
        ).fetchall()

        lines.append(f"  sample rows: {rows}")
        parts.append("\n".join(lines))

    conn.close()

    return "\n\n".join(parts)


# ---------- 2. Safety ----------

def validate_sql(sql: str) -> str:
    """Validate that SQL contains exactly one read-only SELECT query."""

    sql = sql.strip()

    if not sql:
        raise ValueError("Empty SQL query.")

    # Parse SQL using SQLite dialect
    try:
        statements = sqlglot.parse(sql, read="sqlite")

    except sqlglot.errors.ParseError as e:
        raise ValueError(f"Invalid SQL syntax: {e}") from e

    statements = [
        stmt for stmt in statements
        if stmt is not None
    ]

    # Allow only one SQL statement
    if len(statements) != 1:
        raise ValueError("Only one SQL statement is allowed.")

    tree = statements[0]

    # Allow SELECT and UNION queries
    if not isinstance(tree, (exp.Select, exp.Union)):
        raise ValueError("Only SELECT queries are allowed.")

    # Validate SELECT expressions
    select_nodes = (
        [tree] if isinstance(tree, exp.Select)
        else list(tree.find_all(exp.Select))
    )

    for select in select_nodes:
        if not select.expressions:
            raise ValueError(
                "SELECT query must specify at least one column."
            )

    # Ensure the query is a SELECT-type query
    if not isinstance(tree, exp.Query):
        raise ValueError("Only SELECT queries are allowed.")

    # Reject destructive SQL operations
    forbidden_nodes = (
        exp.Insert,
        exp.Update,
        exp.Delete,
        exp.Drop,
        exp.Create,
        exp.Alter,
        exp.Command,
    )

    if any(
        next(tree.find_all(node), None) is not None
        for node in forbidden_nodes
    ):
        raise ValueError("Query contains a forbidden operation.")

    return sql.rstrip(";").strip()


def run_query(sql: str, db_path: str = DB_PATH) -> pd.DataFrame:
    """Run SQL on a READ-ONLY SQLite connection."""

    conn = sqlite3.connect(
        f"file:{db_path}?mode=ro",
        uri=True
    )

    try:
        cur = conn.execute(sql)

        cols = [d[0] for d in cur.description]
        rows = cur.fetchmany(MAX_ROWS)

        return pd.DataFrame(rows, columns=cols)

    finally:
        conn.close()


# ---------- 3. LLM Calls ----------

SYSTEM_PROMPT = """You are an expert SQLite analyst.
Convert the user's question into ONE SQL query.

Rules:
- Use only the tables and columns in the schema below.
- Never invent columns.
- Write SQLite-compatible SQL only.
- Dates are TEXT in YYYY-MM-DD format
  (use strftime / date functions).
- Read-only: SELECT (or WITH ... SELECT) only.
- Revenue = SUM(order_items.quantity * products.price).
- Ignore 'cancelled' orders for revenue unless asked.
- Add a sensible LIMIT for "top N" questions.
- Use clear column aliases.
- Reply with SQL inside a ```sql code block and nothing else.

SCHEMA:
{schema}
"""


def extract_sql(text: str) -> str:
    """Extract SQL from Gemini's response."""

    m = re.search(
        r"```(?:sql)?\s*(.*?)```",
        text,
        re.DOTALL | re.IGNORECASE
    )

    return (m.group(1) if m else text).strip()


# ---------- 4. Agent Result ----------

@dataclass
class AgentResult:
    question: str
    sql: str = ""
    data: pd.DataFrame = field(default_factory=pd.DataFrame)
    answer: str = ""
    attempts: int = 0
    error: str = ""


# ---------- 5. Main Agent ----------

def ask(question: str, db_path: str = DB_PATH) -> AgentResult:
    """Generate, validate and execute SQL using Gemini."""

    result = AgentResult(question=question)

    system = SYSTEM_PROMPT.format(
        schema=get_schema(db_path)
    )

    messages = [
        {"role": "user", "content": question}
    ]

    for attempt in range(1, MAX_RETRIES + 1):
        result.attempts = attempt

        raw = llm(system, messages)
        sql = extract_sql(raw)

        result.sql = sql

        try:
            sql = validate_sql(sql)
            result.sql = sql

            result.data = run_query(sql, db_path)
            result.error = ""

            break

        except Exception as e:
            result.error = str(e)

            messages += [
                {
                    "role": "assistant",
                    "content": raw
                },
                {
                    "role": "user",
                    "content": (
                        f"That query failed with: {e}\n"
                        "Fix it and return only the corrected SQL."
                    )
                },
            ]

    if result.error:
        result.answer = (
            "Sorry, I couldn't produce a working query "
            "for that question."
        )
        return result

    try:
        result.answer = explain(
            question,
            result.sql,
            result.data
        )

    except Exception:
        result.answer = (
            "Here are the results "
            "(the plain-English summary timed out)."
        )

    return result


# ---------- 6. Explain Results ----------

def explain(
    question: str,
    sql: str,
    df: pd.DataFrame
) -> str:
    """Generate a plain-English explanation of query results."""

    if df.empty:
        return "The query ran successfully but returned no rows."

    preview = df.head(20).to_string(index=False)

    return llm(
        "",
        [
            {
                "role": "user",
                "content": (
                    f"Question: {question}\n"
                    f"SQL used: {sql}\n"
                    f"Result (first rows):\n{preview}\n\n"
                    "Answer the question in 1-3 plain-English "
                    "sentences using only these results."
                )
            }
        ],
        max_tokens=1500
    )


# ---------- 7. Terminal Test ----------

if __name__ == "__main__":
    q = input("Ask a question: ")

    r = ask(q)

    print("\nSQL:\n", r.sql, "\n")

    print(
        r.data.to_string(index=False)
        if not r.data.empty
        else "(no rows)"
    )

    print("\nAnswer:", r.answer)
