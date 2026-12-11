"""Smoke-test Relate features relevant to DecisionTrace."""
import relate


def main():
    db = relate.connect(":memory:")
    try:
        db.execute("CREATE (:A {id: 'a'})-[:R]->(:B {id: 'b'})-[:R]->(:C {id: 'c'})")
        rows = list(db.execute("MATCH (a:A {id: 'a'})-[:R]->+(x) RETURN x.id AS id ORDER BY id"))
        print("quantified traversal:", [dict(r) for r in rows])

        db.execute("CREATE (:Doc {id: 'd1', embedding: vector([1.0, 0.0, 0.0], 3, FLOAT32)})")
        db.execute("CREATE (:Doc {id: 'd2', embedding: vector([0.0, 1.0, 0.0], 3, FLOAT32)})")
        db.execute("CREATE VECTOR INDEX doc_embed FOR (d:Doc) ON d.embedding")
        vector_rows = list(db.execute(
            "MATCH (d:Doc) SEARCH d IN (VECTOR INDEX doc_embed FOR $q LIMIT 2) "
            "SCORE AS score RETURN d.id AS id, score ORDER BY score DESC",
            {"q": [1.0, 0.0, 0.0]},
        ))
        print("vector search:", [dict(r) for r in vector_rows])

        db.autocommit = False
        db.execute("CREATE (:Tx {id: 'committed'})")
        bookmark = db.commit()
        db.autocommit = True
        print("transaction bookmark:", bookmark)
        print("counts:", [dict(r) for r in db.execute("MATCH (n) RETURN count(n) AS n")])
    finally:
        db.close()


if __name__ == "__main__":
    main()
