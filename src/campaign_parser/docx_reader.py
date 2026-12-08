"""Lossless, dependency-free .docx extractor (stdlib zipfile + ElementTree).

Emits one element per body paragraph and one per table cell, in document order, with a stable
reference (P<n> for paragraphs, T<t>R<r>C<c> for table cells) so every piece of text has lineage.
Cell text keeps paragraph breaks as '\n' (e.g. 'Group A: ...' and the audience name are separate lines).
"""
from __future__ import annotations

import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, asdict
from typing import IO, Union

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


@dataclass
class DocElement:
    element_seq: int
    element_ref: str          # P12 | T3R2C1
    element_type: str         # paragraph | table_cell
    table_index: int | None
    row_index: int | None
    col_index: int | None
    style: str | None
    text: str


def _para_text(p) -> str:
    out = []
    for node in p.iter():
        if node.tag == W + "t" and node.text:
            out.append(node.text)
        elif node.tag in (W + "tab",):
            out.append("\t")
        elif node.tag in (W + "br", W + "cr"):
            out.append("\n")
    return "".join(out)


def _style(p):
    s = p.find(f"{W}pPr/{W}pStyle")
    return s.get(W + "val") if s is not None else None


def read_docx(src: Union[str, IO[bytes]]) -> list[DocElement]:
    body = ET.fromstring(zipfile.ZipFile(src).read("word/document.xml")).find(W + "body")
    out: list[DocElement] = []
    seq = p_idx = t_idx = 0
    for child in body:
        if child.tag == W + "p":
            p_idx += 1
            txt = _para_text(child).strip()
            if txt:
                seq += 1
                out.append(DocElement(seq, f"P{p_idx}", "paragraph", None, None, None, _style(child), txt))
        elif child.tag == W + "tbl":
            t_idx += 1
            for r_i, tr in enumerate(child.findall(W + "tr"), start=1):
                for c_i, tc in enumerate(tr.findall(W + "tc"), start=1):
                    lines = [_para_text(p).strip() for p in tc.iter(W + "p")]
                    txt = "\n".join(l for l in lines if l)
                    if txt:
                        seq += 1
                        first = next(tc.iter(W + "p"), None)
                        out.append(DocElement(seq, f"T{t_idx}R{r_i}C{c_i}", "table_cell", t_idx, r_i, c_i,
                                              _style(first) if first is not None else None, txt))
    return out


def to_dicts(items) -> list[dict]:
    return [asdict(i) for i in items]
