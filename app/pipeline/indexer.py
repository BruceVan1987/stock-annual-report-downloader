from __future__ import annotations

from pathlib import Path
from typing import Any

import jieba
from whoosh import index
from whoosh.analysis import Token, Tokenizer
from whoosh.fields import ID, NUMERIC, TEXT, Schema
from whoosh.qparser import MultifieldParser
from whoosh.query import And, NumericRange, Term


class JiebaTokenizer(Tokenizer):
    def __call__(self, value: str, **kwargs: Any):
        pos = 0
        for w in jieba.cut(value, cut_all=False):
            w = w.strip()
            if not w:
                continue
            t = Token(text=w, pos=pos)
            pos += 1
            yield t


def build_schema() -> Schema:
    analyzer = JiebaTokenizer()
    return Schema(
        report_id=ID(stored=True, unique=True),
        title=TEXT(stored=True, analyzer=analyzer),
        content=TEXT(stored=False, analyzer=analyzer),
        exchange=ID(stored=True),
        board=ID(stored=True),
        fiscal_year=NUMERIC(stored=True),
        period=ID(stored=True),
        company_id=NUMERIC(stored=True),
    )


class SearchIndex:
    def __init__(self, index_dir: Path):
        self.index_dir = index_dir
        self.index_dir.mkdir(parents=True, exist_ok=True)
        if index.exists_in(str(self.index_dir)):
            self.ix = index.open_dir(str(self.index_dir))
        else:
            self.ix = index.create_in(str(self.index_dir), schema=build_schema())

    def upsert_report(
        self,
        *,
        report_id: int,
        title: str,
        content: str,
        exchange: str,
        board: str,
        fiscal_year: int,
        period: str,
        company_id: int,
    ) -> None:
        w = self.ix.writer()
        w.update_document(
            report_id=str(report_id),
            title=title,
            content=content,
            exchange=exchange,
            board=board,
            fiscal_year=fiscal_year,
            period=period,
            company_id=company_id,
        )
        w.commit()

    def search(
        self,
        *,
        q: str,
        filters: dict[str, Any] | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        filters = filters or {}
        qp = MultifieldParser(["title", "content"], schema=self.ix.schema)
        qobj = qp.parse(q or "")

        f_terms = []
        for k, v in filters.items():
            if v is None or v == "":
                continue
            if k in {"exchange", "board", "period"}:
                f_terms.append(Term(k, str(v)))
            elif k in {"fiscal_year", "company_id"}:
                iv = int(v)
                f_terms.append(NumericRange(k, iv, iv))
        final_filter = And(f_terms) if f_terms else None

        with self.ix.searcher() as s:
            results = s.search(qobj, limit=limit, filter=final_filter)
            out = []
            for r in results:
                out.append(
                    {
                        "report_id": int(r["report_id"]),
                        "title": r.get("title"),
                        "exchange": r.get("exchange"),
                        "board": r.get("board"),
                        "fiscal_year": r.get("fiscal_year"),
                        "period": r.get("period"),
                        "company_id": r.get("company_id"),
                        "score": float(r.score),
                    }
                )
            return out
