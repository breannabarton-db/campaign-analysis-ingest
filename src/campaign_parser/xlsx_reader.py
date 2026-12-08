"""Lossless, dependency-free .xlsx extractor.

Why not openpyxl / spark excel reader?
  * openpyxl drops drawing shapes -> the analyst insight TEXT BOXES would be lost.
  * spark.read.format("excel") needs a fixed dataAddress range; these report-style
    workbooks shift block positions from file to file.
This module uses only the Python standard library (zipfile + ElementTree) so it runs
on serverless compute with no extra libraries.
"""
from __future__ import annotations

import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, asdict
from typing import IO, Union

NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "xdr": "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
}
_REF = re.compile(r"^([A-Z]+)(\d+)$")


@dataclass
class Cell:
    sheet_name: str
    sheet_index: int
    cell_ref: str
    row_num: int
    col_num: int
    value: str | None
    value_type: str          # s=string, n=number, b=bool, e=error, str=formula string
    formula: str | None
    merged_range: str | None  # merge range this cell anchors, if any


@dataclass
class TextBox:
    sheet_name: str
    sheet_index: int
    anchor_row: int
    anchor_col: int
    shape_name: str | None
    text: str


def col_to_num(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + (ord(ch) - 64)
    return n


def _resolve(base_dir: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(base_dir, target))


def _rels(z: zipfile.ZipFile, part: str) -> dict[str, str]:
    d, f = posixpath.split(part)
    rel_part = posixpath.join(d, "_rels", f + ".rels")
    if rel_part not in z.namelist():
        return {}
    root = ET.fromstring(z.read(rel_part))
    return {r.get("Id"): _resolve(d, r.get("Target")) for r in root.findall("rel:Relationship", NS)}


def read_workbook(src: Union[str, IO[bytes]]) -> tuple[list[Cell], list[TextBox]]:
    z = zipfile.ZipFile(src)
    names = set(z.namelist())

    shared: list[str] = []
    if "xl/sharedStrings.xml" in names:
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
            shared.append("".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")))

    wb_rels = _rels(z, "xl/workbook.xml")
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    cells: list[Cell] = []
    boxes: list[TextBox] = []

    for idx, sh in enumerate(wb.find("m:sheets", NS), start=1):
        name = sh.get("name")
        part = wb_rels[sh.get(f"{{{NS['r']}}}id")]
        ws = ET.fromstring(z.read(part))

        merges = {}
        mc = ws.find("m:mergeCells", NS)
        if mc is not None:
            for m in mc:
                ref = m.get("ref")
                merges[ref.split(":")[0]] = ref

        for row in ws.find("m:sheetData", NS):
            for c in row:
                ref = c.get("r")
                t = c.get("t") or "n"
                v = c.find("m:v", NS)
                f = c.find("m:f", NS)
                val = v.text if v is not None else None
                if t == "s" and val is not None:
                    val = shared[int(val)]
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(f"{{{NS['m']}}}t"))
                    t = "s"
                if val is None and f is None:
                    continue
                formula = None
                if f is not None:   # shared formulas carry text only on the master cell
                    formula = f.text or f"<shared si={f.get('si')}>"
                col, r = _REF.match(ref).groups()
                cells.append(Cell(name, idx, ref, int(r), col_to_num(col), val, t,
                                  formula, merges.get(ref)))

        # text boxes / shapes on the sheet's drawing part
        for rid, target in _rels(z, part).items():
            if "/drawings/" not in target or target not in names:
                continue
            dr = ET.fromstring(z.read(target))
            for anchor in list(dr):
                frm = anchor.find("xdr:from", NS)
                arow = int(frm.find("xdr:row", NS).text) + 1 if frm is not None else 0
                acol = int(frm.find("xdr:col", NS).text) + 1 if frm is not None else 0
                for sp in anchor.iter(f"{{{NS['xdr']}}}sp"):
                    nv = sp.find("xdr:nvSpPr/xdr:cNvPr", NS)
                    paras = []
                    for p in sp.iter(f"{{{NS['a']}}}p"):
                        txt = "".join(t.text or "" for t in p.iter(f"{{{NS['a']}}}t"))
                        if txt.strip():
                            paras.append(txt.strip())
                    if paras:
                        boxes.append(TextBox(name, idx, arow, acol,
                                             nv.get("name") if nv is not None else None,
                                             "\n".join(paras)))
    return cells, boxes


def to_dicts(items) -> list[dict]:
    return [asdict(i) for i in items]
