import os
import psycopg
from fastapi import FastAPI

app = FastAPI()

@app.get("/health")
def health():
    with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=5) as conn:
        conn.execute("SELECT 1")
    return {"status": "ok", "version": "v2"}
