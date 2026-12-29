"""Text-to-SQL agent (powered by Google Gemini).

Flow:
  1. Read the database schema (tables, columns, sample rows).
  2. Ask Gemini to write a SQL query for the user's question.
  3. Validate the SQL (read-only, single statement).
  4. Run it. If it fails, send the error back to Gemini and retry (this loop is what makes it an "agent").
  5. Ask Gemini to explain the result in plain English.
"""
import os
import re
import sqlite3
from dataclasses import dataclass, field

import pandas as pd
from google import genai
from google.genai import types
from dotenv import load_dotenv
import time
from google.genai import errors
load_dotenv()

DB_PATH = os.getenv("DB_PATH", "shop.db")
MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
MAX_RETRIES = 3
MAX_ROWS = 200

_client = None


def client():
    global _client
    if _client is None:
        # reads GEMINI_API_KEY from the environment (.env file)
        _client = genai.Client(
    api_key=os.getenv("GEMINI_API_KEY"),
    http_options=types.HttpOptions(timeout=120_000),  # give up after 120 seconds
)
    return _client


def llm(system: str, messages: list, max_tokens: int = 1000) -> str:
    contents = [
        types.Content(role="model" if m["role"] == "assistant" else "user",
                      parts=[types.Part(text=m["content"])])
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
        except errors.ServerError:  # 500/503/504: Google's side is slow or busy
            if attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))

# ---------- 1. Schema ----------
def get_schema(db_path: str = DB_PATH, sample_rows: int = 3) -> str:
    """Return a text description of every table: columns, foreign keys and a few sample rows."""
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    tables = [r[0] for r in cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    parts = []
    for t in tables:
        cols = cur.execute(f"PRAGMA table_info({t})").fetchall()
        fks = cur.execute(f"PRAGMA foreign_key_list({t})").fetchall()
        lines = [f"TABLE {t}"]
        lines += [f"  - {c[1]} ({c[2]}){' PRIMARY KEY' if c[5] else ''}" for c in cols]
        lines += [f"  - FOREIGN KEY {fk[3]} -> {fk[2]}.{fk[4]}" for fk in fks]
        rows = cur.execute(f"SELECT * FROM {t} LIMIT {sample_rows}").fetchall()
        lines.append(f"  sample rows: {rows}")
        parts.append("\n".join(lines))
    conn.close()
    return "\n\n".join(parts)


# ---------- 2. Safety ----------
FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum|truncate)\b",
    re.IGNORECASE)


def validate_sql(sql: str) -> str:
    """Raise ValueError unless the SQL is a single read-only SELECT. Returns cleaned SQL."""
    sql = sql.strip().rstrip(";").strip()
    if not sql:
        raise ValueError("Empty query.")
    if ";" in sql:
        raise ValueError("Only one statement is allowed.")
    if not re.match(r"^(select|with)\b", sql, re.IGNORECASE):
        raise ValueError("Only SELECT queries are allowed.")
    if FORBIDDEN.search(sql):
        raise ValueError("Query contains a forbidden keyword.")
    return sql


def run_query(sql: str, db_path: str = DB_PATH) -> pd.DataFrame:
    """Run SQL on a READ-ONLY connection (second layer of safety)."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description]
        rows = cur.fetchmany(MAX_ROWS)
        return pd.DataFrame(rows, columns=cols)
    finally:
        conn.close()


# ---------- 3. LLM calls ----------
SYSTEM_PROMPT = """You are an expert SQLite analyst. Convert the user's question into ONE SQL query.

Rules:
- Use only the tables and columns in the schema below. Never invent columns.
- Write SQLite-compatible SQL only. Dates are TEXT in YYYY-MM-DD format (use strftime / date functions).
- Read-only: SELECT (or WITH ... SELECT) only.
- Revenue = SUM(order_items.quantity * products.price). Ignore 'cancelled' orders for revenue unless asked.
- Add a sensible LIMIT for "top N" questions; use clear column aliases.
- Reply with the SQL inside a ```sql code block and nothing else.

SCHEMA:
{schema}
"""


def extract_sql(text: str) -> str:
    m = re.search(r"```(?:sql)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    return (m.group(1) if m else text).strip()


@dataclass
class AgentResult:
    question: str
    sql: str = ""
    data: pd.DataFrame = field(default_factory=pd.DataFrame)
    answer: str = ""
    attempts: int = 0
    error: str = ""


def ask(question: str, db_path: str = DB_PATH) -> AgentResult:
    result = AgentResult(question=question)
    system = SYSTEM_PROMPT.format(schema=get_schema(db_path))
    messages = [{"role": "user", "content": question}]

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
        except Exception as e:  # feed the error back so Gemini can fix its own query
            result.error = str(e)
            messages += [
                {"role": "assistant", "content": raw},
                {"role": "user", "content": f"That query failed with: {e}\nFix it and return only the corrected SQL."},
            ]

    if result.error:
        result.answer = "Sorry, I couldn't produce a working query for that question."
        return result

    try:
        result.answer = explain(question, result.sql, result.data)
    except Exception:
        result.answer = "Here are the results (the plain-English summary timed out)."
    return result


def explain(question: str, sql: str, df: pd.DataFrame) -> str:
    if df.empty:
        return "The query ran successfully but returned no rows."
    preview = df.head(20).to_string(index=False)
    return llm("", [{"role": "user", "content":
                     f"Question: {question}\nSQL used: {sql}\nResult (first rows):\n{preview}\n\n"
                     "Answer the question in 1-3 plain-English sentences using only these results."}],
               max_tokens=1500)


if __name__ == "__main__":  # quick terminal test
    q = input("Ask a question: ")
    r = ask(q)
    print("\nSQL:\n", r.sql, "\n")
    print(r.data.to_string(index=False) if not r.data.empty else "(no rows)")
    print("\nAnswer:", r.answer)
