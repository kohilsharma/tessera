"""Port of `backend/src/market/tickers.ts`: the curated organization-to-ticker map the resolution pass writes onto Entities.

A deliberately small, reviewable mapping for organizations common in the retained GKG corpus. Names are normalized exactly as graph
resolution stores them, and keyed on the names GDELT actually emits ("Google", not "Alphabet Inc"). Trading names and well-known
subsidiaries resolve to the issuer that is listed: the panel's question is which quoted company a story touches.
"""

from sqlalchemy import text
from sqlalchemy.engine import Connection

CURATED_TICKERS = {
    "amd": "AMD",
    "advanced micro devices": "AMD",
    "alphabet": "GOOGL",
    "alphabet inc": "GOOGL",
    "amazon": "AMZN",
    "amazon com": "AMZN",
    "apple": "AAPL",
    "apple inc": "AAPL",
    "intel": "INTC",
    "intel corporation": "INTC",
    "meta platforms": "META",
    "meta platforms inc": "META",
    "microsoft": "MSFT",
    "microsoft corporation": "MSFT",
    "nvidia": "NVDA",
    "nvidia corporation": "NVDA",
    "tsmc": "TSM",
    "taiwan semiconductor manufacturing company": "TSM",
    "tesla": "TSLA",
    "tesla inc": "TSLA",
    "google": "GOOGL",
    "youtube": "GOOGL",
    "facebook": "META",
    "instagram": "META",
    "meta": "META",
    "boeing": "BA",
    "the boeing company": "BA",
    "chevron": "CVX",
    "chevron corporation": "CVX",
    "disney": "DIS",
    "walt disney": "DIS",
    "the walt disney company": "DIS",
    "netflix": "NFLX",
    "netflix inc": "NFLX",
}


def apply_curated_tickers(conn: Connection) -> None:
    entries = list(CURATED_TICKERS.items())
    cases = " ".join(f'WHEN "normalizedName" = :n{i} THEN :t{i}' for i in range(len(entries)))
    names = ", ".join(f":n{i}" for i in range(len(entries)))
    params = {f"n{i}": name for i, (name, _) in enumerate(entries)} | {f"t{i}": ticker for i, (_, ticker) in enumerate(entries)}
    conn.execute(
        text(f'UPDATE "entities" SET "ticker" = CASE {cases} END WHERE "kind" = \'organization\' AND "normalizedName" IN ({names})'),
        params,
    )
