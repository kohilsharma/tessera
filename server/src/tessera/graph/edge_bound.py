"""Port of `backend/src/graph/edgeBound.ts`: the both-ends bound, written once because two seams apply it.

Takes a `pair(a, b, w)` CTE in scope and leaves a `kept(a, b)` one. A pair inside either endpoint's strongest `bound`
is kept, so a node is never drawn as an isolate because its one tie was its neighbour's seventh. `bound` is a bind
placeholder; `also_keep` is the neighbourhood's one exemption, a clause keeping every tie to the focus whatever its rank.
"""


def both_ends_bound_sql(bound: str, also_keep: str = "") -> str:
    return f"""
  directed AS (
    SELECT a AS "self", b AS "other", w FROM pair
    UNION ALL
    SELECT b, a, w FROM pair
  ),
  ranked AS (
    SELECT "self", "other",
           ROW_NUMBER() OVER (PARTITION BY "self" ORDER BY w DESC, "other" ASC) AS "rank"
      FROM directed
  ),
  kept AS (
    SELECT DISTINCT LEAST("self", "other") AS a, GREATEST("self", "other") AS b
      FROM ranked WHERE "rank" <= {bound}{also_keep}
  )"""
