"""Ranked lexical search using persistent VLF lookup indexes."""
from collections import defaultdict
from contextlib import closing
import heapq
from .indexes import fold, grams, has_indexes

def distance(a, b):
    """Optimal string alignment distance, including adjacent transposition."""
    prevprev = None
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        row = [i]
        for j, y in enumerate(b, 1):
            value = min(
                row[j - 1] + 1,
                prev[j] + 1,
                prev[j - 1] + (x != y),
            )
            if (
                i > 1
                and j > 1
                and x == b[j - 2]
                and a[i - 2] == y
            ):
                value = min(value, prevprev[j - 2] + 1)
            row.append(value)
        prevprev, prev = prev, row
    return prev[-1]


def similar(path, key, limit=20, cancel=None, db=None):
    """Bounded SQL candidate selection; legacy VLFs use a streaming fallback."""
    from .core import connect_read, check_cancel
    query = fold(key)
    if not 3 <= len(query) <= 80:
        return []
    threshold = 1 if len(query) <= 4 else 2
    qgrams = grams(query)
    lo, hi = len(query)-threshold, len(query)+threshold
    if db is None:
        with closing(connect_read(path, cancel=cancel)) as conn:
            return similar(path, key, limit, cancel, conn)
    check_cancel(cancel)
    if has_indexes(db):
        placeholders = ",".join("?" for _ in qgrams)
        if len(query) <= 4:
            # Short words can have no shared bigram. Group by folded spelling
            # so alternate accented forms cannot consume the candidate budget.
            sql = f"""SELECT w.folded,count(DISTINCT g.gram) AS score
                      FROM vlf_spell_words w LEFT JOIN vlf_spell_grams g
                      ON g.word_id=w.id AND g.gram IN ({placeholders})
                      WHERE w.size BETWEEN ? AND ? GROUP BY w.folded
                      ORDER BY score DESC,abs(length(w.folded)-?),w.folded LIMIT 4000"""
        else:
            sql = f"""SELECT w.folded,count(DISTINCT g.gram) AS score
                      FROM vlf_spell_grams g JOIN vlf_spell_words w ON w.id=g.word_id
                      WHERE g.gram IN ({placeholders}) AND w.size BETWEEN ? AND ?
                      GROUP BY w.folded
                      ORDER BY score DESC,abs(length(w.folded)-?),w.folded LIMIT 4000"""
        candidates = (row[0] for row in db.execute(sql, (*sorted(qgrams),lo,hi,len(query))))
        def originals(word):
            return (r[0] for r in db.execute("SELECT normalized FROM vlf_spell_words WHERE size=? AND folded=?", (len(word),word)))
        ranked = []
        for word in candidates:
            check_cancel(cancel)
            d = distance(query,word)
            if d <= threshold:
                ranked.extend((d,w) for w in originals(word) if w != key and not w.startswith(key))
        return heapq.nsmallest(limit, ranked)
    # Old bases remain readable, but no per-dictionary Python index is retained.
    # Bound Python memory even on very large legacy dictionaries.
    def candidates():
        for (word,) in db.execute("SELECT DISTINCT normalized FROM entries"):
            check_cancel(cancel)
            folded = fold(word)
            if lo <= len(folded) <= hi:
                overlap = len(qgrams & grams(folded))
                if overlap or len(query) <= 4:
                    yield (-overlap,abs(len(folded)-len(query)),folded,word)
    ranked = []
    distances = {}
    for _,_,folded,word in heapq.nsmallest(4000,candidates()):
        check_cancel(cancel)
        if folded not in distances:
            distances[folded] = distance(query,folded)
        d = distances[folded]
        if d <= threshold and word != key and not word.startswith(key):
            ranked.append((d,word))
    return heapq.nsmallest(limit,ranked)


def _query_terms(key):
    """Return distinct normalized terms while preserving query order."""
    return list(dict.fromkeys(part for part in key.split() if part))


def _lexical_rows(db, key, terms, limit, column="payload"):
    """Return the best lexical candidates from one dictionary.

    SQLite computes the relevance dimensions so substring searches do not
    require materializing the entire dictionary in Python.
    """
    term_score = " + ".join("CASE WHEN instr(normalized, ?) > 0 THEN 1 ELSE 0 END" for _ in terms)
    where = " OR ".join("instr(normalized, ?) > 0" for _ in terms)

    sql = f"""
        SELECT id, {column}, normalized,
               CASE WHEN normalized = ? THEN 1 ELSE 0 END AS exact_score,
               CASE WHEN instr(normalized, ?) > 0 THEN 1 ELSE 0 END AS phrase_score,
               ({term_score}) AS term_score
          FROM entries
         WHERE {where}
         ORDER BY exact_score DESC,
                  phrase_score DESC,
                  term_score DESC,
                  length(normalized),
                  normalized,
                  id
         LIMIT ?
    """

    params = [key, key, *terms, *terms, limit]
    return db.execute(sql, params).fetchall()


def _rank_key(item):
    score, hit = item
    lemma = hit["entry"].get("lemma", "")
    from .core import normalize

    return (
        score[0],
        score[1],
        len(normalize(lemma)),
        normalize(lemma),
        hit["dictionary"],
        hit["entry_id"],
    )


def ranked_search(registry, query, selected, paths, limit, cancel=None):
    """Search lemmas using lexical relevance before spelling similarity.

    Relevance order:
      1. complete lemma equals the query;
      2. complete query occurs as a contiguous substring;
      3. all distinct query terms occur in the lemma;
      4. partial matches, by descending number of distinct matched terms;
      5. spelling suggestions.
    """
    from pathlib import Path

    from .core import connect_read, normalize, entry_column, decode_entry, check_cancel

    key = normalize(query)
    terms = _query_terms(key)
    result = []
    seen = set()

    def add(manifest, entry_id, payload, match, score):
        ident = (manifest["slug"], entry_id)
        if ident in seen:
            return
        seen.add(ident)
        result.append(
            (
                score,
                {
                    "dictionary": manifest["slug"],
                    "entry_id": entry_id,
                    "entry": decode_entry(manifest, payload),
                    "match": match,
                },
            )
        )

    # Query at most `limit` candidates per dictionary. No dictionary can
    # contribute more than `limit` entries to the final global top-N, so this
    # bound does not discard a possible result.
    for manifest in selected:
        check_cancel(cancel)
        with closing(connect_read(paths[manifest["id"]], cancel=cancel)) as db:
            for entry_id, payload, normalized, exact, phrase, term_count in _lexical_rows(
                db,
                key,
                terms,
                limit, entry_column(manifest),
            ):
                check_cancel(cancel)
                if exact:
                    match = "exact"
                    tier = 0
                elif phrase:
                    match = "phrase"
                    tier = 1
                elif term_count == len(terms):
                    match = "all_terms"
                    tier = 2
                else:
                    match = "partial"
                    tier = 3

                # Lower tuples sort first. Partial results therefore prefer
                # more distinct query terms.
                add(
                    manifest,
                    entry_id,
                    payload,
                    match,
                    (tier, -term_count),
                )

    result.sort(key=_rank_key)
    if len(result) >= limit:
        return [hit for _, hit in result[:limit]]

    # Keep typo correction strictly below lexical relevance. It fills unused
    # result slots but never displaces exact/substring/term matches.
    remaining = limit - len(result)
    for manifest in selected:
        if remaining <= 0:
            break
        path = Path(paths[manifest["id"]])
        check_cancel(cancel)
        with closing(connect_read(path, cancel=cancel)) as db:
            for edit_distance, word in similar(path, key, limit=remaining, cancel=cancel, db=db):
                rows = db.execute(
                    f"SELECT id,{entry_column(manifest)} FROM entries "
                    "WHERE normalized=? ORDER BY id LIMIT ?",
                    (word, remaining),
                )
                for entry_id, payload in rows:
                    add(
                        manifest,
                        entry_id,
                        payload,
                        "similar",
                        (4 + edit_distance, 0),
                    )
                    remaining = limit - len(result)
                    if remaining <= 0:
                        break
                if remaining <= 0:
                    break

    result.sort(key=_rank_key)
    return [hit for _, hit in result[:limit]]
