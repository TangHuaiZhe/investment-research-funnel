"""Local handoff from the reviewed queue to per-company research."""
import argparse
import json
import re
import sqlite3
from datetime import date
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS research (
    as_of TEXT NOT NULL,
    ticker TEXT NOT NULL,
    name TEXT NOT NULL,
    position INTEGER NOT NULL,
    input_sha256 TEXT NOT NULL,
    candidate TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    started_at TEXT,
    finished_at TEXT,
    report TEXT,
    facts TEXT,
    PRIMARY KEY (as_of, ticker)
)
"""


def enqueue(db, batch):
    as_of = date.fromisoformat(batch["as_of"]).isoformat()
    digest = batch["input_sha256"]
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid research input hash")
    selected = batch["selected"]
    if batch["counts"]["selected"] != len(selected):
        raise ValueError("Reviewed queue count does not match")
    tickers = [candidate["ticker"] for candidate in selected]
    if len(set(tickers)) != len(tickers):
        raise ValueError("Duplicate research candidates")
    with db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT input_sha256 FROM research WHERE as_of = ? AND input_sha256 != ? LIMIT 1",
            (as_of, digest),
        ).fetchone()
        if existing:
            raise ValueError(f"A different reviewed batch already exists for {as_of}")
        for position, row in enumerate(selected, 1):
            if row["quote_date"] != as_of or row["review"]["decision"] != "advance":
                raise ValueError(f"Candidate has not passed dated review: {row['ticker']}")
            db.execute(
                "INSERT OR IGNORE INTO research (as_of, ticker, name, position, input_sha256, candidate)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (as_of, row["ticker"], row["name"], position, digest, json.dumps(row, ensure_ascii=False)),
            )
    return list_items(db)


def list_items(db):
    return [
        dict(row)
        for row in db.execute(
            "SELECT as_of, ticker, name, position, status, started_at, finished_at, report, facts "
            "FROM research ORDER BY as_of, position, ticker"
        )
    ]


def claim(db):
    with db:
        row = db.execute(
            "UPDATE research SET status = 'in_progress', started_at = datetime('now') "
            "WHERE rowid = (SELECT rowid FROM research WHERE status = 'pending' "
            "ORDER BY as_of, position, ticker LIMIT 1) RETURNING *"
        ).fetchone()
    if row is None:
        return None
    return dict(row, candidate=json.loads(row["candidate"]))


def finish(db, as_of, ticker, status, report, facts):
    reports = [path.resolve(strict=True) for path in (report, facts)]
    if any(not path.is_file() or path.stat().st_size == 0 for path in reports):
        raise ValueError("Both nonempty report and facts files are required")
    document = json.loads(reports[1].read_text())
    research = document["research"]
    if research["ticker"] != ticker or date.fromisoformat(research["as_of_date"]) < date.fromisoformat(as_of):
        raise ValueError("Fact pack does not match the issuer and queue date")
    with db:
        cursor = db.execute(
            "UPDATE research SET status = ?, finished_at = datetime('now'), report = ?, facts = ? "
            "WHERE as_of = ? AND ticker = ? AND status = 'in_progress'",
            (status, str(reports[0]), str(reports[1]), as_of, ticker),
        )
        if cursor.rowcount != 1:
            raise ValueError("No matching in-progress research item")
    return list_items(db)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    loader = commands.add_parser("enqueue")
    loader.add_argument("--queue", type=Path, required=True)
    commands.add_parser("list")
    commands.add_parser("claim")
    done = commands.add_parser("finish")
    done.add_argument("--as-of", required=True)
    done.add_argument("--ticker", required=True)
    done.add_argument("--status", choices=("complete", "limited"), required=True)
    done.add_argument("--report", type=Path, required=True)
    done.add_argument("--facts", type=Path, required=True)
    args = parser.parse_args()
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(args.db, timeout=30) as db:
        db.row_factory = sqlite3.Row
        db.execute(SCHEMA)
        if args.command == "enqueue":
            result = enqueue(db, json.loads(args.queue.read_text()))
        elif args.command == "claim":
            result = claim(db)
        elif args.command == "finish":
            result = finish(db, args.as_of, args.ticker, args.status, args.report, args.facts)
        else:
            result = list_items(db)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
