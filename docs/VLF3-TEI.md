# VLF 3 — TEI P5

Baseline TEI P5 4.12.0 (namespace http://www.tei-c.org/ns/1.0).
Use TEI Lex-0 as lexicographic guidance, not as a restriction on the
full P5 multimedia vocabulary. No proprietary XML elements are needed
for the initial conversion.

## Convert the installed collection

    verbum convert-tei --output "$HOME/verbum-vlf3"

Optionally use --dictionary SLUG for a single installed work.
Supply --schema /path/to/tei_all.rng to check each entry in a complete
TEI document wrapper against a local official Relax NG schema. The
converter does not download schemas or resources. Record the supplied
schema hash. Per-entry Relax NG validation is not full-document
Schematron validation or proof of semantic fidelity.

Each result is a separate VLF 3 SQLite file, with original record IDs.
The existing registry and active VLF 2 files remain unchanged.
Existing output files are never overwritten. Each dictionary is
converted independently. A failed dictionary leaves no published file.

## Storage

- metadata: manifest, original manifest, TEI header, schema hash,
  migration report, staging and validation flags.
- entries: id, lemma, normalized, language, xml (TEI P5 entry).
- source_records: exact original VLF 2 entry rows, including JSON
  payload, plus converted/unresolved status. This is recovery and
  provenance, not a second canonical lexical representation.
- resources: original SHA-256-addressed BLOBs; every digest verified.
- search_index: FTS5 derived from XML character content.

Use standard entry/form/orth, gramGrp, sense/def, cit/quote, etym,
xr/ref, figure/graphic and media. Resource URLs are relative
resources/SHA256 identifiers resolved by the VLF container (not
network URLs). Pronunciation and example audio associations are
retained where the old payload declares them. Both thumbnail and
full-size resources are retained. Source records preserve all
original media metadata, alternate representations and unknown fields.

Explicit Glossary section / WI_SOURCE markers can be recovered when
they carry a quoted lexical headword. Unresolved records are retained
but not indexed as lexical entries. Conjugation blocks separated by
the known original UI marker are initially kept as TEI notes;
full morphological decomposition and HTML inline fidelity require
source-specific work. Unknown structures are not discarded: the
original payload is retained verbatim.

## Activation gates

Register compiled VLF 3 files through Preferences. Use Rebuild indexes when maintenance is needed.
Before activation, implement the XML reader and resource resolution,
validate against the official schema and inspect representative
entries for every dictionary family. Implement and test rollback.
The staging converter is not a claim of complete TEI compliance or
lossless semantic mapping; all original source rows remain available.

Official guidelines: https://tei-c.org/guidelines/p5/
Pinned version: https://tei-c.org/Vault/P5/4.12.0/doc/tei-p5-doc/en/html/

## Repairing previously misimported Luft containers

A VLF 2 with exactly the four keys metadados, entradas, indice and
estatisticas is a container, not four lexical entries. For recognized
regency dictionaries, the observed numeric-list alias (e.g. [4462])
for indice is also accepted; unknown fourth-row aliases fail explicitly.
The source row retains its original lemma for provenance. For a recognized
regency dictionary, expand the original PKLZ from its stored source_path.
If only a structured dictionary of records survives in the legacy VLF,
recover those records. A flattened list is not parsed heuristically;
supply the original PKLZ explicitly:

    verbum convert-tei --dictionary SLUG --source /path/to/luft.pklz --output "$HOME/verbum-vlf3-repaired"

Use a fresh output directory, never overwrite earlier staging files.
The original four source records remain in source_records with status
container-expanded. recovered_records preserves each recovered lexical
record and its parent source record. Expanded counts refer to lexical
records, not container rows. Missing lemmas or lexical content fail the
conversion rather than silently dropping entries. New Luft imports
distinguish nominal and verbal editions. Existing VLF 2 identities
remain untouched.

## Luft lexical quality pass (release 75)

The TEI converter separates explicitly numbered, sequential senses with
recognized local grammatical labels. It removes a repeated uppercase
headword, keeps uncertain OCR readings, and joins split words only when
the dictionary's own intact vocabulary supports the result. Clitic
hyphens are retained. Suspected foreign headword tails are excluded from
lexical XML and FTS, preserved in lexical_review and in the original
source/recovered record. No automatic reassignment to another headword
is made. Entry-wide OCR regency candidates are retained as evidence in
the audit rather than asserted as sense-level grammar. The
lexical_quality_report metadata counts review-required entries, foreign
headwords, segmented entries and hyphen operations. This is a conservative
pass, not complete OCR correction or TEI schema validation.
