"""Conversion of binary .vsd files, which cannot be parsed directly.

Tried in the order given by legacy.converters:
  command      your own converter producing .vsdx
  visio        Microsoft Visio via COM automation (Windows, lossless)
  libreoffice  LibreOffice headless -> flat ODG (cross-platform, DEGRADED:
               geometry and text survive, stencil names, Shape Data and
               connector glue do not; links are then rebuilt by proximity)
"""
from __future__ import annotations
import hashlib
import os
import shlex
import shutil
import subprocess
import sys

_PS = r"""
$ErrorActionPreference='Stop'
$v = New-Object -ComObject Visio.InvisibleApp
try { $v.AlertResponse = 7
      $d = $v.Documents.OpenEx('{input}', 0x82)
      $d.SaveAs('{output}'); $d.Close() }
finally { $v.Quit() }
"""


def convert_legacy(path, lcfg, workdir=None):
    workdir = workdir or os.path.dirname(os.path.abspath(path))
    os.makedirs(workdir, exist_ok=True)
    st = os.stat(path)
    tag = hashlib.sha1(f"{os.path.abspath(path)}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:10]
    stem = os.path.join(workdir, f"{os.path.splitext(os.path.basename(path))[0]}_{tag}")
    errors = []
    for conv in lcfg.get("converters", ["command", "visio", "libreoffice"]):
        out = stem + (".fodg" if conv == "libreoffice" else ".vsdx")
        if os.path.exists(out) and os.path.getsize(out):
            return out, "fodg" if conv == "libreoffice" else "vsdx", _notes(conv)
        try:
            if conv == "command":
                if not lcfg.get("command"):
                    continue
                subprocess.run(shlex.split(lcfg["command"].format(input=path, output=out)), check=True,
                               capture_output=True, timeout=600)
            elif conv == "visio":
                if sys.platform != "win32":
                    continue
                script = _PS.replace("{input}", os.path.abspath(path).replace("'", "''")) \
                            .replace("{output}", os.path.abspath(out).replace("'", "''"))
                subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True, capture_output=True,
                               timeout=600)
            elif conv == "libreoffice":
                exe = shutil.which(lcfg.get("soffice", "soffice")) or shutil.which("libreoffice")
                if not exe:
                    continue
                tmp = stem + "_lo"
                os.makedirs(tmp, exist_ok=True)
                subprocess.run([exe, "--headless", "--convert-to", "fodg", "--outdir", tmp, path], check=True,
                               capture_output=True, timeout=600,
                               env={**os.environ, "HOME": os.environ.get("HOME", tmp)})
                made = [f for f in os.listdir(tmp) if f.endswith(".fodg")]
                if not made:
                    raise RuntimeError("LibreOffice produced no output")
                shutil.move(os.path.join(tmp, made[0]), out)
                shutil.rmtree(tmp, ignore_errors=True)
            if os.path.exists(out) and os.path.getsize(out):
                return out, "fodg" if conv == "libreoffice" else "vsdx", _notes(conv)
        except Exception as e:
            errors.append(f"{conv}: {e}")
    raise RuntimeError("cannot convert binary .vsd file - open it in Visio and save as .vsdx, or install "
                       "LibreOffice / configure legacy.command. " + "; ".join(errors))


def _notes(conv):
    if conv == "libreoffice":
        return ["converted with LibreOffice: stencil names, Shape Data and connector glue are lost; "
                "devices are typed from text only and links are rebuilt by proximity - review carefully"]
    return []
