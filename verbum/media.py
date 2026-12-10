"""Read VLF media once, with compatibility for older Longman bases."""
import shutil
from contextlib import closing
from .core import connect_read
from .resources import entry_references, select_reference, resource_digest, embedded_resource
from .process import MediaReaderProcess

def entry_media(registry,dictionary,entry_id):
    manifest,path = registry.dictionary(dictionary)
    with closing(connect_read(path)) as db:
        return manifest,entry_references(db,manifest,entry_id)

def _longman_fallback(source,archive,name):
    command = shutil.which("verbum-ldoce5-media")
    if command is None:
        raise ValueError("Leitor de mídia LDOCE5 não está instalado.")
    with MediaReaderProcess([command,source]) as reader:
        response = reader.request(archive,name)
        if not response.get("ok"):
            raise ValueError(response.get("error") or "Falha ao ler recurso LDOCE5.")
        return reader.decode(response)

def get_media(registry,dictionary,entry_id,index,fullsize=False):
    manifest,path = registry.dictionary(dictionary)
    with closing(connect_read(path)) as db:
        ref = select_reference(entry_references(db,manifest,entry_id),index)
        digest = resource_digest(ref,fullsize)
        if digest:
            return embedded_resource(db,digest)
    if manifest.get("format_version") == 3 or manifest.get("source_format") not in ("longman","idm-skn"):
        raise ValueError("Recurso não incorporado; reconstrua o dicionário para incorporar a mídia.")
    source = manifest.get("source_path")
    if not source:
        raise ValueError("A base antiga não registra a pasta original do LDOCE5; reconstrua o dicionário.")
    name = ref.get("fullsize" if fullsize else "name")
    if not name:
        raise ValueError("Recurso de mídia sem nome.")
    return _longman_fallback(source,ref["archive"],name)
