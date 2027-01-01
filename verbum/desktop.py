"""Install per-user XDG desktop integration for a source checkout."""
import os
from pathlib import Path
import subprocess
import sys
import shutil

APP_ID = "io.github.mwprado.Verbum"

def desktop_quote(value):
    # Desktop Entry Exec has two escaping layers (string and argument).
    value = str(value).replace("%", "%%")
    value = "".join("\\" + c if c in '\\"$`' else c for c in value)
    return '"' + value.replace("\\", "\\\\") + '"'

def install_desktop():
    root = Path(__file__).resolve().parent.parent
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share")
    apps = data / "applications"
    icons = data / "icons/hicolor/scalable/apps"
    for directory in (apps, icons):
        directory.mkdir(parents=True, exist_ok=True)
    for command in ("update-desktop-database",):
        if not shutil.which(command):
            raise ValueError("Comando necessário não encontrado: " + command)
    source = root / "data"
    if not (source/(APP_ID+".desktop")).is_file():
        # RPM installation already supplies the desktop entry.
        installed = Path("/usr/share/applications")/(APP_ID+".desktop")
        if not installed.is_file():
            raise ValueError("Arquivos de integração não encontrados.")
        print("Verbum já registrado pelo pacote do sistema.")
        return
    desktop = (source/(APP_ID+".desktop")).read_text(encoding="utf-8")
    # A source checkout may not have installed systemd units.
    from .core import default_root
    command = " ".join([desktop_quote(sys.executable), "-m", "verbum", "--root",
                        desktop_quote(default_root()), "gui"])
    # Path is a Desktop Entry string, not an Exec argument.
    workdir = str(root).replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")
    desktop = desktop.replace("Exec=verbum gui", "Exec="+command+"\nPath="+workdir)
    (apps/(APP_ID+".desktop")).write_text(desktop, encoding="utf-8")
    shutil.copyfile(source/(APP_ID+".svg"), icons/(APP_ID+".svg"))
    subprocess.run(["update-desktop-database", str(apps)], check=True)
    print("Verbum registrado no ambiente gráfico.")
