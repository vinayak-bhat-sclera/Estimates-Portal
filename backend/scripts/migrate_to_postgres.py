"""Copy an existing SQLite database into PostgreSQL, and fill in the new links.

    python scripts/migrate_to_postgres.py \
        --source sqlite:///./estimates.db \
        --target postgresql+psycopg://estimates:estimates@localhost:5432/estimates

Reads through the ORM rather than dumping SQL, so the same model definitions decide
what a row means on both sides — a text dump would carry SQLite's typing quirks
straight into Postgres, and its naive timestamps with them.

Three things this does beyond copying:

* **Backfills ``owner_id`` and ``client_id``.** They did not exist in SQLite. The
  owner is matched from the name the proposal was quoted under; the client comes from
  ``record['client']``, which is where the real link has always been hiding. The name
  columns are left exactly as they were — see the model comment for why.
* **Resets every sequence.** Postgres identity columns do not know about ids inserted
  explicitly. Skip this and the next insert collides with an existing row, which
  shows up as a duplicate-key error at 3am rather than at migration time.
* **Refuses a non-empty target** unless ``--force``, because running this twice into
  the same database is a mistake you make once.

Verification is not optional here and is done for you: every proposal's total and
margin is computed on both sides and compared. Money that does not match is the only
signal that matters, and the run exits non-zero if any of it moves.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine, func, select, text          # noqa: E402
from sqlalchemy.orm import sessionmaker                            # noqa: E402

from app import models                                             # noqa: E402
from app.database import Base                                      # noqa: E402

# FK order. Parents before children, or the inserts fail on the first constraint.
ORDER = [
    models.Category,        # self-referencing; ordered by depth below
    models.Supplier,
    models.Product,
    models.Client,
    models.Location,
    models.CoverImage,
    models.User,
    models.GroupPerm,
    models.Config,
    models.Proposal,        # after users + clients, for the new FKs
    models.ProposalVersion,
    models.Session,
]


def _rows_in_depth_order(rows: list) -> list:
    """Categories reference their own table, so a child inserted before its parent
    violates the FK. Roots first, then each level beneath."""
    by_parent: dict = {}
    for r in rows:
        by_parent.setdefault(getattr(r, "parent_id", None), []).append(r)
    out, queue = [], list(by_parent.get(None, []))
    while queue:
        node = queue.pop(0)
        out.append(node)
        queue.extend(by_parent.get(node.id, []))
    # Anything orphaned (parent missing) still has to travel.
    seen = {r.id for r in out}
    out.extend(r for r in rows if r.id not in seen)
    return out


def _clone(row, model):
    """A detached copy carrying every mapped column and nothing else."""
    data = {c.key: getattr(row, c.key) for c in model.__table__.columns}
    return model(**data)


def copy_data(src_session, dst_session) -> dict[str, int]:
    counts: dict[str, int] = {}
    for model in ORDER:
        rows = list(src_session.scalars(select(model)).all())
        if model is models.Category:
            rows = _rows_in_depth_order(rows)
        for row in rows:
            dst_session.merge(_clone(row, model))
        dst_session.flush()
        counts[model.__tablename__] = len(rows)
    dst_session.commit()
    return counts


def backfill_links(dst_session) -> dict[str, int]:
    """Give every proposal the foreign keys SQLite never had."""
    users = {u.name: u.id for u in dst_session.scalars(select(models.User)).all()}
    client_ids = {c.id for c in dst_session.scalars(select(models.Client)).all()}

    owners = clients = 0
    for p in dst_session.scalars(select(models.Proposal)).all():
        if p.owner_id is None and p.owner in users:
            p.owner_id = users[p.owner]
            owners += 1
        if p.client_id is None:
            cid = (p.record or {}).get("client")
            if cid in client_ids:
                p.client_id = cid
                clients += 1
    dst_session.commit()
    return {"owner_id": owners, "client_id": clients}


def reset_sequences(dst_engine) -> list[str]:
    """Point every identity sequence past the largest id that was just inserted."""
    if dst_engine.dialect.name != "postgresql":
        return []
    done = []
    with dst_engine.begin() as conn:
        for model in ORDER:
            for col in model.__table__.columns:
                if not (col.primary_key and col.autoincrement and
                        str(col.type).upper().startswith("INTEGER")):
                    continue
                table = model.__tablename__
                seq = conn.execute(
                    text("SELECT pg_get_serial_sequence(:t, :c)"),
                    {"t": table, "c": col.name}).scalar()
                if not seq:
                    continue
                conn.execute(text(
                    f"SELECT setval(:seq, COALESCE((SELECT MAX({col.name}) FROM {table}), 0) + 1, false)"
                ), {"seq": seq})
                done.append(f"{table}.{col.name}")
    return done


def verify_money(src_session, dst_session) -> list[str]:
    """Recompute every proposal's total and margin on both sides and compare.

    Row counts prove rows moved. Only this proves the business moved.
    """
    from app import services
    problems = []
    for p_src in src_session.scalars(select(models.Proposal)).all():
        p_dst = dst_session.get(models.Proposal, p_src.id)
        if p_dst is None:
            problems.append(f"#{p_src.id}: missing in target")
            continue
        a = (services.proposal_totals(src_session, p_src.record or {})["total"],
             services.proposal_profit(src_session, p_src.record or {})["amount"])
        b = (services.proposal_totals(dst_session, p_dst.record or {})["total"],
             services.proposal_profit(dst_session, p_dst.record or {})["amount"])
        if a != b:
            problems.append(f"#{p_src.id}: total {a[0]} -> {b[0]}, profit {a[1]} -> {b[1]}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True, help="SQLite URL to read from")
    ap.add_argument("--target", required=True, help="PostgreSQL URL to write to")
    ap.add_argument("--force", action="store_true",
                    help="write even though the target already holds proposals")
    args = ap.parse_args()

    src_engine = create_engine(args.source, future=True,
                               connect_args={"check_same_thread": False})
    dst_engine = create_engine(args.target, future=True)
    Src = sessionmaker(bind=src_engine, future=True)
    Dst = sessionmaker(bind=dst_engine, future=True)

    print(f"source : {args.source}")
    print(f"target : {args.target}\n")

    Base.metadata.create_all(bind=dst_engine)

    with Src() as src, Dst() as dst:
        existing = dst.scalar(select(func.count(models.Proposal.id))) or 0
        if existing and not args.force:
            print(f"REFUSED: target already holds {existing} proposal(s). "
                  f"Re-run with --force only if you mean to merge into them.")
            return 2

        print("copying ...")
        for table, n in copy_data(src, dst).items():
            print(f"   {table:22} {n:>5}")

        print("\nbackfilling links the old schema could not hold ...")
        for k, n in backfill_links(dst).items():
            print(f"   {k:22} {n:>5}")

        seqs = reset_sequences(dst_engine)
        print(f"\nsequences reset: {len(seqs)}" + (f" ({', '.join(seqs)})" if seqs else ""))

        print("\nverifying money on both sides ...")
        problems = verify_money(src, dst)
        if problems:
            print(f"   {len(problems)} DISCREPANCIES — migration is NOT good:")
            for line in problems[:20]:
                print(f"     {line}")
            return 1
        total = dst.scalar(select(func.count(models.Proposal.id)))
        print(f"   {total} proposals: every total and margin identical.")

    print("\nDone. Point ESTIMATES_DATABASE_URL at the target and restart.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
