"""Conservative lexical segmentation of Luft OCR; never overwrite source text."""
from collections import Counter
import re
import unicodedata

_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_HYPHEN = re.compile(r"(?<![\w-])([^\W\d_]{3,})-\s+([^\W\d_]{2,})(?!\w)", re.UNICODE)
_CLITICS = {"me", "te", "se", "lhe", "lhes", "lo", "la", "los", "las", "nos", "vos", "na", "nas", "no", "nos", "as", "os"}
# Deliberately limited to recognizable printed verbal labels, not arbitrary caps.
_CODE = r"(?:TD(?:I|A|p|pi|D|\(D\)?)?|TI(?:p)?|Int|TDI|Th)(?:\s+Pred)?"
_PREP = r"(?:a|ante|após|até|com|contra|de|desde|em|entre|para|perante|por|sem|sob|sobre|trás)"
_PREPS = _PREP + r"(?:\s*(?:,|/|ou|e)\s*" + _PREP + r")*"
_LABEL = re.compile(r"^(?:V\.\s*)?(?P<label>" + _CODE + r"|" + _PREPS + r")\s*:")
# Require an explicit separator AND a numbered sense, with sequential numbers.
_NUMBER = re.compile(r"(?:(?<=/)|(?<=\n)|^)[ \t]*(\d{1,2})\.\s*(?=" + _CODE + r"\s*:|" + _PREPS + r"\s*:)")
# A foreign headword needs strong typographic evidence; uppercase words alone
# are insufficient, because quotations and references can be uppercase too.
_FOREIGN = re.compile(
    r"(?:(?<=\|)|(?<=\n)|(?<=/)|(?<=\.)|(?<=;))[ \t]*"
    r"(?P<head>[A-ZÀ-ÖØ-Þ]{4,}(?:-[A-ZÀ-ÖØ-Þ]{2,})*)"
    r"(?P<mark>[!?¹²³]?)\s+(?P<following>(?:\([^)\n]{1,80}\)\s*)?(?:\d{1,2}\.\s*)?"
    + _CODE + r"\s*:)"
)


def folded(value):
    return unicodedata.normalize("NFC", value).casefold()


def vocabulary(records):
    """Learn intact word evidence from the source itself, not guessed spellings."""
    counts = Counter()
    heads = set()
    for record in records:
        lemma = record.get("lemma")
        if isinstance(lemma, str):
            heads.add(folded(lemma))
        definition = record.get("definition")
        if isinstance(definition, str):
            counts.update(folded(m.group()) for m in _WORD.finditer(definition))
    return heads, {word for word, count in counts.items() if count >= 2}


def structure(record, heads, intact):
    raw = record.get("definition")
    if not isinstance(raw, str) or not raw.strip():
        return record, {}
    body = raw.strip()
    lemma = str(record.get("lemma", ""))
    issues = {}
    # Preserve unresolved spill text separately, rather than contaminating
    # the definition or reassigning text to an unrelated record automatically.
    for match in _FOREIGN.finditer(body):
        candidate = match.group("head")
        if folded(candidate) == folded(lemma):
            continue
        # A known headword or marked etymological heading is required.
        if folded(candidate) not in heads and not (
            match.group("mark") and match.group("following").startswith("(")
        ):
            continue
        issues["foreign_headword"] = candidate
        issues["foreign_headword_in_index"] = folded(candidate) in heads
        issues["overflow"] = body[match.start("head"):]
        body = body[:match.start("head")].rstrip(" \t\n|")
        break

    # Remove only an exact typographic heading, not a lower-case example
    # beginning with the lemma.
    if lemma:
        prefix = re.compile(r"^" + re.escape(lemma.upper()) + r"(?=\s)")
        candidate = prefix.sub("", body, count=1).strip()
        if candidate:
            body = candidate

    joined = 0
    ambiguous = 0
    def dehyphenate(match):
        nonlocal joined, ambiguous
        left, right = match.groups()
        if not right.islower():
            ambiguous += 1
            return match.group()
        if folded(right) in _CLITICS:
            # Keep the orthographic hyphen, remove the layout whitespace.
            return left + "-" + right
        combined = folded(left + right)
        hyphenated = folded(left + "-" + right)
        if (combined in heads or combined in intact) and hyphenated not in heads:
            joined += 1
            return left + right
        ambiguous += 1
        return match.group()

    body = _HYPHEN.sub(dehyphenate, body)
    # Numbered sense breaks must start at 1 and advance consecutively.
    marks = list(_NUMBER.finditer(body))
    boundaries = []
    if marks and marks[0].start() == 0 and int(marks[0].group(1)) == 1:
        for mark in marks:
            if int(mark.group(1)) != len(boundaries) + 1:
                issues["nonsequential_sense_marker"] = mark.group(1)
                break
            boundaries.append(mark)
    if len(boundaries) >= 2:
        sections = [(int(mark.group(1)),
                     body[mark.end():boundaries[i+1].start() if i+1 < len(boundaries) else len(body)].strip().rstrip("/").rstrip())
                    for i, mark in enumerate(boundaries)]
    else:
        sections = [(1, body)]
        if boundaries:
            sections = [(1, body[boundaries[0].end():].strip())]
    senses = []
    for number, content in sections:
        if not content:
            continue
        sense = {"index": number, "definition": content}
        label = _LABEL.match(content)
        if label:
            value = label.group("label")
            rest = content[label.end():].strip()
            if rest:
                sense["definition"] = rest
                key = "patterns" if re.fullmatch(_CODE, value) else "prepositions"
                sense["regency"] = {key: [value]}
        senses.append(sense)
    if not senses:
        return record, {"empty_after_segmentation": True}
    result = dict(record, senses=senses)
    # Global OCR candidates may describe the spilled next entry. Preserve
    # these as evidence in the source payload, not as asserted regencies.
    result.pop("regency", None)
    if record.get("regency"):
        issues["unassigned_regency"] = record["regency"]
    if ambiguous:
        issues["ambiguous_hyphens"] = ambiguous
    if joined:
        issues["joined_hyphens"] = joined
    if len(senses) > 1:
        issues["segmented_senses"] = len(senses)
    return result, issues
