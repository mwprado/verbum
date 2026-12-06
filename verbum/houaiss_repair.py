"""Repair previously converted Houaiss VLF3 from retained source records."""
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from .core import connect_read
from .houaiss import is_apple_record
from .tei import entry_xml, xml_string


def repair_houaiss(registry, output, dictionary="pt-br-houaiss-general"):
    manifest, source = registry.dictionary(dictionary)
    if manifest.get("origin") != "houaiss" or manifest.get("format_version") != 3:
        raise ValueError("Selecione uma base Houaiss VLF 3 ativa.")
    output = Path(output).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    target = output / (manifest["slug"] + ".vlf")
    if target.exists():
        raise ValueError("Arquivo de destino já existe: " + str(target))
    fd, name = tempfile.mkstemp(dir=output, suffix=".tmp")
    os.close(fd)
    temp = Path(name)
    repaired = 0
    try:
        with closing(connect_read(source)) as src, closing(sqlite3.connect(temp)) as dst:
            if src.execute("PRAGMA user_version").fetchone()[0] != 3:
                raise ValueError("Esperado VLF 3")
            src.backup(dst)
            resource_mime = dict(dst.execute("SELECT sha256,mime FROM resources"))
            count = dst.execute("SELECT count(*) FROM entries").fetchone()[0]
            rows = dst.execute("""SELECT e.id,e.lemma,e.language,s.payload
                                FROM entries e JOIN source_records s ON s.id=e.id
                                ORDER BY e.id""")
            for rowid, lemma, lang, raw in rows:
                payload = json.loads(raw)
                if not is_apple_record(payload):
                    continue
                entry, _ = entry_xml(rowid, lemma, lang, payload, resource_mime)
                dst.execute("UPDATE entries SET xml=? WHERE id=?", (xml_string(entry), rowid))
                dst.execute("DELETE FROM search_index WHERE rowid=?", (rowid,))
                dst.execute("INSERT INTO search_index(rowid,lemma,body) VALUES (?,?,?)",
                            (rowid, lemma, " ".join(entry.itertext())))
                repaired += 1
            if not repaired:
                raise ValueError("Nenhum registro Apple reconhecido na proveniência VLF 3.")
            if count != dst.execute("SELECT count(*) FROM entries").fetchone()[0]:
                raise ValueError("Quantidade de verbetes alterada")
            updated = dict(manifest, validation="not-validated")
            dst.executemany("INSERT OR REPLACE INTO metadata VALUES (?,?)", [
                ("manifest", json.dumps(updated, ensure_ascii=False)),
                ("tei_schema_sha256", ""),
                ("houaiss_repair_report", json.dumps({"repaired": repaired, "unchanged": count - repaired}))])
            dst.commit()
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Falha de integridade VLF 3")
        os.link(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return {"dictionary": manifest["slug"], "path": str(target), "repaired": repaired,
            "unchanged": count - repaired, "activated": False, "validation": "not-validated"}
