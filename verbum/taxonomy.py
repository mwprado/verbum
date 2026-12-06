"""Lexicographic sidebar taxonomy, independent of VLF identity and language."""
import unicodedata

# Primary purpose, not the audience or number of declared languages.
CATEGORIES = (
    ("general", "Significados e acepções"),
    ("synonyms", "Sinônimos e antônimos"),
    ("regency", "Regência"),
    ("orthographic", "Ortográficos"),
    ("phonetic", "Fonéticos e ortoépicos"),
    ("etymological", "Etimológicos"),
    ("bilingual", "Bilíngues e multilíngues"),
    ("phraseological", "Fraseológicos"),
    ("terminological", "Terminológicos"),
    ("ideological", "Ideológicos e analógicos"),
    ("other", "Outros dicionários"),
)
CATEGORY_NAMES = dict(CATEGORIES)
_ALIASES = {
    "learner": "general", "pedagogical": "general", "school": "general",
    "definitions": "general", "monolingual": "general",
    "antonyms": "synonyms", "synonym": "synonyms",
    "regency-verbal": "regency", "regency-nominal": "regency",
    "spelling": "orthographic",
    "pronunciation": "phonetic", "orthoepic": "phonetic",
    "etymology": "etymological",
    "multilingual": "bilingual", "translation": "bilingual",
    "phraseology": "phraseological", "idioms": "phraseological",
    "terminology": "terminological", "technical": "terminological",
    "thesaurus": "ideological", "analogical": "ideological",
}


def category_for(manifest):
    """Use the declared primary function, with legacy aliases; never infer
    translation merely from the presence of more than one language."""
    function = str(manifest.get("function", "")).strip().lower()
    category = _ALIASES.get(function, function)
    return category if category in CATEGORY_NAMES else "other"


def language_tag(manifest):
    """Display base language codes in source-first order, without duplication.

    Preserve honest unknown/multiple-language markers when no concrete codes
    are declared. Never invent the languages of a dictionary.
    """
    additional = manifest.get("languages", [])
    if isinstance(additional, str):
        additional = [additional]
    if not isinstance(additional, (tuple, list)):
        additional = []
    codes = []
    for value in [manifest.get("language"), *additional]:
        if not isinstance(value, str):
            continue
        code = value.strip().lower().replace("_", "-").split("-", 1)[0]
        if code.isascii() and code.isalpha() and code not in codes:
            codes.append(code)
    concrete = [code for code in codes if code not in ("und", "mul")]
    return "[" + "-".join(concrete or codes[:1] or ["und"]) + "]"


def alphabetical_key(name):
    """Accent-insensitive, deterministic display order."""
    return "".join(ch for ch in unicodedata.normalize("NFKD", name.casefold())
                   if not unicodedata.combining(ch))
