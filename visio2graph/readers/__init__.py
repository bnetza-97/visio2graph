"""File format dispatch. Legacy binary .vsd files are converted first."""
from __future__ import annotations
import os
import zipfile
from .vsdx import read_vsdx
from .vdx import read_vdx
from .legacy import convert_legacy

ZIP_EXT = {".vsdx", ".vsdm", ".vssx", ".vssm", ".vstx", ".vstm"}
XML_EXT = {".vdx", ".vsx", ".vtx"}
BIN_EXT = {".vsd", ".vss", ".vst", ".vdw"}
ALL_EXT = ZIP_EXT | XML_EXT | BIN_EXT | {".fodg"}


def read_document(path, cfg=None, workdir=None):
    ext = os.path.splitext(path)[1].lower()
    if ext in BIN_EXT or (ext not in XML_EXT and not zipfile.is_zipfile(path) and _looks_binary(path)):
        new_path, fmt, notes = convert_legacy(path, (cfg or {}).get("legacy", {}), workdir)
        doc = read_document(new_path, cfg, workdir) if fmt != "fodg" else _read_fodg(new_path)
        doc.path, doc.name = path, os.path.basename(path)
        doc.fmt = f"vsd>{fmt}"
        doc.warnings += notes
        return doc
    if ext == ".fodg":
        return _read_fodg(path)
    if ext in XML_EXT or not zipfile.is_zipfile(path):
        return read_vdx(path)
    return read_vsdx(path)


def _looks_binary(path):
    with open(path, "rb") as f:
        return f.read(8) == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"   # OLE2 compound file


def _read_fodg(path):
    from .fodg import read_fodg
    return read_fodg(path)
