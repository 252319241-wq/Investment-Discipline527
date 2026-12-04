"""Verify SQLite availability for the current stateless prototype."""

from contextlib import closing
import sqlite3


def main():
    with closing(sqlite3.connect(":memory:")) as database:
        version = database.execute("SELECT sqlite_version()").fetchone()[0]
    print(f"SQLite {version} available. The prototype has no persistent schema.")


if __name__ == "__main__":
    main()
