#!/usr/bin/env python3
"""Quet file BOM (CSV/XLSX xuat tu quote hang) va tu dong xac dinh so port NIC/HBA qua card_catalog.yaml.

Dong khong khop entry nao trong catalog thi KHONG tu doan so port: dien tay data_ports hoac bo sung
entry (co nguon xac minh) vao card_catalog.yaml roi chay lai.

Hieu 2 dang file (logic giong parseTabularRows2D trong web/app.js - sua 1 ben thi sua ca ben kia):
  - BOM phan cap nhom/linh kien (Cisco/HPE CTO): header nam sau vai dong metadata; dong khong co
    "Start Date" la nhom (qty = so he thong), qty linh kien duoc nhan voi qty nhom.
  - Cisco CCW (co cot "Line Number"): 1.0 = may, 1.1... = linh kien, qty DA la tong; dong khong co so = tieu de.
  - Bao gia Dell (cot SKU dang 210-XXXX): bang lap lai cho tung cau hinh, xem _parse_dell.
  - CSV phang: dong dau la header, co cot description hoac part_number, nen co qty.

Day la module logic - dung qua CLI thong nhat: `python app.py scan-bom --bom ...`
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, replace
from pathlib import Path

import yaml


@dataclass
class CardCatalogEntry:
    match: str
    ports: int
    type: str  # "nic" hoac "hba"
    source: str


def load_catalog(path: Path) -> list[CardCatalogEntry]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [CardCatalogEntry(**c) for c in raw.get("cards") or []]


def resolve_ports(catalog: list[CardCatalogEntry], text: str) -> CardCatalogEntry | None:
    """Tim 1 entry catalog khop voi text (substring, khong phan biet hoa/thuong).
    Tra None neu khong khop entry nao, hoac khop nhieu hon 1 (ambiguous - can nguoi kiem tra tay,
    khong tu doan chon 1 trong so do)."""
    text_lower = text.lower()
    matches = [c for c in catalog if c.match.lower() in text_lower]
    return matches[0] if len(matches) == 1 else None


# Thu tu quan trong: mau CU THE truoc mau CHUNG (giong TYPE_KEYWORD_RULES trong web/app.js).
TYPE_KEYWORD_RULES: list[tuple[str, list[str]]] = [
    ("config", [r"^no\b", r"processor selected", r"\bshipping\b", r"installation declined"]),
    ("license", [r"\bltu\b", r"windows server", r"\bopenmanage\b", r"\blicense\b", r"\blic\b", r"\bsubscription\b", r"\s[al]-[a-z0-9-]+$"]),
    ("support", [r"tech care", r"\bprosupport\b", r"\b(limited|hardware) warranty\b", r"\bsupport\b", r"\bsupp\b", r"\bsntc\b", r"\s(svs|con)-"]),
    ("service", [r"\bsvc\b", r"\bstartup\b", r"learning credits"]),
    ("battery", [r"\bbattery\b"]),
    ("fan", [r"fan kit", r"(performance|standard|silver|gold|gen ?\d) fan\b"]),
    ("heatsink", [r"heat ?sink"]),
    ("rail", [r"rail (\d+ )?kit", r"\bsliding rails?\b"]),
    ("chassis_component", [r"backplane", r"\bchassis\b.*\b(up to|drives?)\b", r"\briser config\b", r"drive cage", r"riser kit", r"\briser ?\d", r"\binterposer\b", r"\btpm\b", r"dimm blank", r"expansion module"]),
    ("cable", [r"\bcable\b"]),
    ("power_cord", [r"power cord"]),
    ("memory", [r"memory kit", r"\brdimm\b"]),
    ("hba", [r"\bhba\b", r"host bus adapter"]),
    ("nic", [r"ethernet.*adapter", r"sfp.*adapter", r"\b(nic|vic)\b", r"\d+gbe.*\b(adapter|lom|ocp)\b", r"\d+gb on-board lom\b"]),
    ("transceiver", [r"transceiver", r"sfp module", r"\bq?sfp[\w+-]* (sr|lr|sw|lw|rj-?45)? ?optics?\b", r"\bds-q?sfp|\bq?sfp-\d+g"]),
    ("cpu", [r"\bprocessor\b", r"\bxeon\b", r"ghz/\d+w"]),
    ("storage_drive", [r"\bssd\b", r"\bhdd\b", r"\bhard drive\b", r"\bnvme\b.*\b(mixed use|read intensive|write intensive)\b"]),
    ("gpu", [r"\bgpu\b", r"\baccelerator\b"]),
    ("psu", [r"power supply"]),
    ("storage_controller", [r"storage controller", r"raid controller", r"\bperc\b", r"\bboss-"]),
    ("firewall", [r"\bfirewall\b", r"\bfortigate\b"]),
    ("switch", [r"fibre channel switch", r"\bswitch\b", r"\bpowerswitch\b"]),
    ("backup_device", [r"storeonce", r"\bpowerprotect (data domain )?dd ?\d{4}\b"]),
    ("storage_array", [r"\bstorage\b", r"\bpowervault me\d", r"\bpowerstore \d+t\b", r"^(hitachi (vantara )?)?vsp (one block|[eg]\d)"]),
    ("server_chassis", [r"configure-to-order server", r"\bserver\b", r"^(dell )?(emc )?poweredge [a-z]\w+ \d{3}-", r"\bappliance\b", r"^(xfusion )?fusionserver \d{4}h? v\d", r"^(fujitsu )?(server )?primergy [rt]x\d{4} m\d"]),
    ("config", [r"fio.*kit", r"configuration tracking", r"enablement kit", r"localization"]),
]


def classify_component_type(text: str) -> str:
    for kind, patterns in TYPE_KEYWORD_RULES:
        if any(re.search(p, text, re.IGNORECASE) for p in patterns):
            return kind
    return "unknown"


@dataclass
class BomLine:
    row: dict  # part_number, description, qty (da nhan nhom), unit_qty, group_qty, group, row_no
    resolved: CardCatalogEntry | None
    type: str = "unknown"

    @property
    def total_ports(self) -> int | None:
        return self.resolved.ports * self.row["qty"] if self.resolved else None


def _cell(v: object) -> str:
    return "" if v is None else str(v).strip()


def _qty(v: object) -> int:
    try:
        return int(float(_cell(v)))
    except ValueError:
        return 0


def _find_header(rows: list[list]) -> int | None:
    for i, row in enumerate(rows[:20]):
        cells = [_cell(c).lower() for c in row]
        product = any(c in ("product #", "product#") or "part number" in c or "part no" in c or c in ("item name", "sku", "sku #") for c in cells)
        if product and any(c in ("qty", "quantity") for c in cells):
            return i
    return None


def _col(header: list[str], candidates: list[str]) -> int | None:
    for cand in candidates:
        for i, c in enumerate(header):
            if cand in c:
                return i
    return None


def _parse_ccw(rows: list[list], head: int, line_col: int, product: int | None, desc: int | None, qty_col: int | None) -> list[dict]:
    """BOM Cisco CCW: nhom theo phan nguyen cua Line Number ("2.0", "2.0.1", "2.10" -> muc 2)."""
    out: list[dict] = []
    title, item, group = None, "", None
    for n, row in enumerate(rows[head + 1:], start=head + 2):
        at = lambda c: _cell(row[c]) if c is not None and c < len(row) else ""  # noqa: E731
        if not at(line_col):  # tieu de xen giua (o cot bat ky), bo qua dong trong / SubTotal
            text = next((_cell(c) for c in row if _cell(c)), "")
            title = text if text and "total" not in text.lower() else None
            continue
        major = at(line_col).split(".")[0]
        if major != item:
            item, group, title = major, f"{major}. {title or at(desc) or at(product)}", None
        qty = _qty(at(qty_col)) or 1
        out.append({"part_number": at(product), "description": at(desc), "qty": qty, "unit_qty": qty, "group_qty": 1, "group": group, "row_no": n})
    return out


DELL_SKU = re.compile(r"(?:^|\[)\d{3}-[A-Z0-9]{4}\b")


def _parse_dell(rows: list[list], sku_col: int, desc: int | None, qty_col: int | None) -> list[dict]:
    """Bao gia Dell: bang Description / SKU / Quantity lap lai cho tung cau hinh, tieu de cau hinh nam TREN bang (khong co SKU).
    So luong linh kien thuong da la tong; dong than may (SKU 210-xxxx) = 1 ma tieu de ghi nhieu may -> so luong ghi cho 1 may.
    Giong parse_dell trong dc-sim/crates/dc-core/src/bom.rs."""
    blocks: list[tuple[str, int, list[dict]]] = []
    pending: tuple[str, int] | None = None
    for n, row in enumerate(rows, start=1):
        at = lambda c: _cell(row[c]) if c is not None and c < len(row) else ""  # noqa: E731
        sku = at(sku_col)
        if not DELL_SKU.search(sku):
            text = next((_cell(c) for c in row if _cell(c)), "")
            if not sku and re.search(r"\bpower(edge|vault|store|switch|scale|protect|flex)\b|\[[A-Z]{2,}_", text, re.I):
                pending = (text, _qty(at(qty_col)))
            continue
        qty = _qty(at(qty_col)) or 1
        if pending or not blocks or (not blocks[-1][1] and "210-" in sku and any("210-" in r["part_number"] for r in blocks[-1][2])):
            title, machines = pending or (at(desc), 0)
            blocks.append((title, machines, []))
            pending = None
        blocks[-1][2].append({"part_number": sku, "description": at(desc), "qty": qty, "unit_qty": qty, "group_qty": 1, "group": None, "row_no": n})
    out: list[dict] = []
    for i, (title, machines, items) in enumerate(blocks, start=1):
        each = machines if machines > 1 and max((r["qty"] for r in items if "210-" in r["part_number"]), default=0) == 1 else 1
        out += [{**r, "group": f"{i}. {title}", "group_qty": each, "qty": r["qty"] * each} for r in items]
    return out


def parse_rows(rows: list[list]) -> list[dict]:
    """Bang 2 chieu -> danh sach linh kien, qty da nhan so he thong cua nhom."""
    if not rows:
        return []
    out: list[dict] = []
    head = _find_header(rows)
    if head is None:  # CSV phang
        names = [_cell(c).lower() for c in rows[0]]
        for n, row in enumerate(rows[1:], start=2):
            if not any(_cell(c) for c in row):
                continue
            item = {name: _cell(row[i]) if i < len(row) else "" for i, name in enumerate(names)}
            qty = _qty(item.get("qty")) or 1
            out.append({**item, "qty": qty, "unit_qty": qty, "group_qty": 1, "group": None, "row_no": n})
        return out

    header = [_cell(c).lower() for c in rows[head]]
    product, desc = _col(header, ["product #", "product#", "part number", "part no", "item name"]), _col(header, ["product description", "description"])
    qty_col, start = _col(header, ["qty", "quantity"]), _col(header, ["start date"])
    sku = _col(header, ["sku"])
    if product is None and sku is not None:
        if any(DELL_SKU.search(_cell(r[sku])) for r in rows[head + 1:] if sku < len(r)):
            return _parse_dell(rows, sku, desc, qty_col)
        product = sku
    line_col = _col(header, ["line number"])
    if line_col is not None:
        return _parse_ccw(rows, head, line_col, product, desc, qty_col)
    group, group_qty = None, 1
    for n, row in enumerate(rows[head + 1:], start=head + 2):
        if not any(_cell(c) for c in row):
            continue
        at = lambda c: _cell(row[c]) if c is not None and c < len(row) else ""  # noqa: E731
        qty = _qty(at(qty_col))
        if start is not None and not at(start):  # dong nhom
            group, group_qty = at(product) or None, qty or 1
            continue
        out.append({"part_number": at(product), "description": at(desc), "qty": (qty or 1) * group_qty,
                    "unit_qty": qty or 1, "group_qty": group_qty, "group": group, "row_no": n})
    return out


def read_rows(path: Path) -> list[list]:
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        import openpyxl  # chi can khi doc Excel
        book = openpyxl.load_workbook(path, read_only=False, data_only=True)
        sheets = [[list(r) for r in ws.iter_rows(min_row=1, values_only=True)] for ws in book.worksheets]
        # nhieu sheet: lay sheet dau tien co header BOM, khong co thi sheet dau
        return next((r for r in sheets if _find_header(r) is not None), sheets[0] if sheets else [])
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.reader(f))


def ports_from_text(kind: str, desc: str) -> CardCatalogEntry | None:
    """Card chua co trong catalog nhung mo ta cua hang ghi ro so port ("4-port", "Dual Port") -> doc tu mo ta.
    HBA phai la Fibre Channel (HBA SAS khong tinh). Giong card_from_text trong dc-sim/crates/dc-core/src/bom.rs."""
    if kind not in ("nic", "hba") or (kind == "hba") != bool(re.search(r"fibre channel|\bFC\d*\b", desc, re.I)):
        return None
    n = described_ports(desc)
    return CardCatalogEntry(match=desc[:48], ports=n, type=kind, source="mo ta trong BOM") if n else None


def described_ports(desc: str) -> int | None:
    m = re.search(r"\b([1-8])[-\u2010-\u2015 ]?p(?:orts?)?\b", desc, re.I) or re.search(r"\b([1-8])x ?\d+(?:/\d+)*g", desc, re.I)
    if m:
        return int(m[1])
    m = re.search(r"\b(single|dual|quad)[- ]?port\b", desc, re.I)
    return {"single": 1, "dual": 2, "quad": 4}[m[1].lower()] if m else None


def scan_rows(catalog: list[CardCatalogEntry], rows: list[list]) -> list[BomLine]:
    lines: list[BomLine] = []
    for row in parse_rows(rows):
        text = f"{row.get('description') or ''} {row.get('part_number') or ''}".strip()
        hit = resolve_ports(catalog, text)
        desc = row.get("description") or ""
        kind = hit.type if hit else classify_component_type(text)
        if hit and (n := described_ports(desc)):  # cung ma nhung co ban 1 port / 2 port
            hit = replace(hit, ports=n)
        lines.append(BomLine(row=row, resolved=hit or ports_from_text(kind, desc), type=kind))
    return lines


def scan_bom(catalog: list[CardCatalogEntry], bom_path: Path) -> list[BomLine]:
    return scan_rows(catalog, read_rows(bom_path))


def needs_review(line: BomLine) -> bool:
    """Card mang (hoac dong khong nhan ra loai) ma catalog chua co so port."""
    return line.resolved is None and line.type in ("nic", "hba", "unknown")


def render_report(lines: list[BomLine]) -> str:
    """Chi in card NIC/HBA va dong can kiem tra; linh kien khac (CPU, RAM...) chi dem."""
    out: list[str] = []
    for line in lines:
        r = line.row
        desc = r.get("description") or r.get("part_number") or "(khong ro)"
        where = f"dong {r['row_no']}" + (f", {r['group']}" if r.get("group") else "")
        if line.resolved:
            out.append(f"OK   qty={r['qty']:>3}  {desc!r} -> {line.resolved.ports} port x {r['qty']} = {line.total_ports} port "
                       f"({line.resolved.type}, {where}, nguon: {line.resolved.source})")
        elif needs_review(line):
            out.append(f"???  qty={r['qty']:>3}  {desc!r} -> CHUA XAC DINH duoc port ({where})")
    others: dict[str, int] = {}
    for line in lines:
        if line.resolved is None and not needs_review(line):
            others[line.type] = others.get(line.type, 0) + 1
    if others:
        out.append("\nLinh kien khac (khong co port mang): " + ", ".join(f"{k} {n} dong" for k, n in sorted(others.items())))
    for kind in ("hba", "nic"):
        total = sum(line.total_ports for line in lines if line.resolved and line.resolved.type == kind)
        if total:
            out.append(f"Tong port {kind.upper()}: {total}")
    unresolved = sum(map(needs_review, lines))
    if unresolved:
        out.append(f"\n{unresolved}/{len(lines)} dong chua xac dinh duoc port. Dien tay data_ports cho "
                   f"cac dong nay, hoac bo sung entry (co nguon xac minh) vao card_catalog.yaml roi chay lai.")
    return "\n".join(out)
