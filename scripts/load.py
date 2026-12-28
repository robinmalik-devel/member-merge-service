"""Sends the export files to the service. Safe to run again: replays change nothing.

    API_KEY=<write key> python scripts/load.py <folder> [--url http://localhost:8000]
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import httpx

ATTEMPTS = 5


def send(client: httpx.Client, path: str, body: dict) -> dict:
    for attempt in range(1, ATTEMPTS + 1):
        try:
            response = client.post(path, json=body)
            if response.status_code != 429 and response.status_code < 500:
                if response.is_error:
                    sys.exit(f"{path}: HTTP {response.status_code} {response.text[:300]}")
                return response.json()
            wait = response.headers.get("Retry-After", "")
        except httpx.TransportError:
            wait = ""
        if attempt < ATTEMPTS:
            time.sleep(int(wait) if wait.isdigit() else 2 ** attempt)
    sys.exit(f"{path}: gave up after {ATTEMPTS} attempts. Run it again; nothing will be counted twice.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--url", default="http://localhost:8000")
    args = parser.parse_args()
    files = [(f, "/v1/ingest/members") for f in sorted(args.folder.glob("members_page_*.json"))]
    files += [(f, "/v1/ingest/claims") for f in sorted(args.folder.glob("recent_claims*.json"))]
    if not files:
        sys.exit(f"No export files in {args.folder}")
    headers = {"Authorization": f"Bearer {os.environ['API_KEY']}"}
    with httpx.Client(base_url=args.url, headers=headers, timeout=60) as client:
        for file, path in files:
            run = send(client, path, json.loads(file.read_text(encoding="utf-8")))
            print(file.name, {k: v for k, v in run.items() if k not in ("run_id", "kind")})


if __name__ == "__main__":
    main()
