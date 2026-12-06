"""Lexical projection of structured Portuguese pronunciation records."""

def is_phonetic_record(record):
    return (isinstance(record, dict)
            and isinstance(record.get("fonetica"), str)
            and bool(record["fonetica"].strip())
            and any(key in record for key in ("silabificacao", "silaba_tonica",
                                               "variedade_regional", "categoria_gramatical",
                                               "id_fonetica")))


def structure_phonetic(record, lemma):
    if not is_phonetic_record(record):
        return None
    result = {"lemma": lemma, "phonetics": [record["fonetica"].strip()],
              # Prevent the generic legacy importer from flattening the record.
              "definitions": []}
    fields = {"silabificacao": "syllabification",
              "silaba_tonica": "stressed_syllable",
              "variedade_regional": "regional_variety"}
    for source, target in fields.items():
        value = record.get(source)
        if isinstance(value, str) and value.strip():
            result[target] = value.strip()
    category = record.get("categoria_gramatical")
    if isinstance(category, str) and category.strip():
        result["grammar"] = {"pos": [category.strip()]}
    # Some source records contain genuine definitions. Preserve explicit ones,
    # never a definition fabricated from the whole record.
    return result
