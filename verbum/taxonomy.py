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
    ("onomastic", "Onomásticos"),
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
    "onomastics": "onomastic", "names": "onomastic",
}


# Exact titles of known legacy sources.  The importer's old general/und
# defaults are not reliable for these works.  Keep the original VLF identity.
# (category, ordered languages, compact display name)
_LEGACY_PROFILES = {
    "dicionario aurelio": ("general", ("pt",), "Aurélio"),
    "dicionario 1913": ("general", ("pt",), "Dicionário de 1913"),
    "dicionario nomes": ("onomastic", ("pt",), "Dicionário de nomes"),
    "dicionario sonhos": ("other", ("pt",), "Dicionário de sonhos"),
    "dicionario ingles portugues": ("bilingual", ("en", "pt"), "Dicionário inglês-português"),
    "babylon ingles portugues": ("bilingual", ("en", "pt"), "Babylon inglês-português"),
    "dicionario fonetico": ("phonetic", ("pt",), "Dicionário fonético"),
    "dicionario reg ver luft": ("regency", ("pt",), "Luft — Verbal"),
    "dicionario reg nom luft": ("regency", ("pt",), "Luft — Nominal"),
}


def _profile_key(text):
    return " ".join(alphabetical_key(str(text or "")).replace("-", " ").replace("_", " ").split())


def legacy_profile(manifest):
    """Match known titles, not arbitrary occurrences of a keyword."""
    return _LEGACY_PROFILES.get(_profile_key(manifest.get("title")))


def display_name_override(manifest):
    profile = legacy_profile(manifest)
    return profile[2] if profile else None


def category_for(manifest):
    """Prefer specific declared functions; repair known legacy defaults."""
    function = str(manifest.get("function", "")).strip().lower()
    category = _ALIASES.get(function, function)
    profile = legacy_profile(manifest)
    if profile and category in ("", "general", "other", "unknown"):
        return profile[0]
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
    profile = legacy_profile(manifest)
    # Fill missing language information; retain explicitly declared languages.
    if profile and not concrete:
        concrete = list(profile[1])
    elif profile and profile[0] == "bilingual" and len(concrete) == 1 and concrete[0] in profile[1]:
        concrete = list(profile[1])
    return "[" + "-".join(concrete or codes[:1] or ["und"]) + "]"


def alphabetical_key(name):
    """Accent-insensitive, deterministic display order."""
    return "".join(ch for ch in unicodedata.normalize("NFKD", name.casefold())
                   if not unicodedata.combining(ch))
