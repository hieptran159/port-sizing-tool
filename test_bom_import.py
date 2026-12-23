"""Self-check cho bom_import.py. Chay: python test_bom_import.py"""
from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from bom_import import CardCatalogEntry, classify_component_type, load_catalog, parse_rows, resolve_ports, scan_bom, scan_rows


class TestResolvePorts(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = [CardCatalogEntry(match="57414", ports=2, type="nic", source="test-source")]

    def test_match_found(self) -> None:
        entry = resolve_ports(self.catalog, "Broadcom 57414 Dual Port 25GbE OCP NIC")
        assert entry is not None
        self.assertEqual(entry.ports, 2)

    def test_case_insensitive(self) -> None:
        self.assertIsNotNone(resolve_ports(self.catalog, "broadcom 57414 nic"))

    def test_no_match_returns_none(self) -> None:
        self.assertIsNone(resolve_ports(self.catalog, "Some unknown card XYZ"))

    def test_ambiguous_match_returns_none(self) -> None:
        catalog = [
            CardCatalogEntry(match="NIC", ports=2, type="nic", source="a"),
            CardCatalogEntry(match="25GbE NIC", ports=4, type="nic", source="b"),
        ]
        # ca 2 entry deu la substring cua text nay -> ambiguous, khong tu doan
        self.assertIsNone(resolve_ports(catalog, "Some 25GbE NIC card"))


class TestScanBom(unittest.TestCase):
    def test_scan_csv_flags_unresolved(self) -> None:
        catalog = [CardCatalogEntry(match="57414", ports=2, type="nic", source="test-source")]
        with tempfile.TemporaryDirectory() as tmp:
            bom_path = Path(tmp) / "bom.csv"
            with bom_path.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=["description", "qty"])
                writer.writeheader()
                writer.writerow({"description": "Broadcom 57414 Dual Port NIC", "qty": "8"})
                writer.writerow({"description": "Unknown Card ABC", "qty": "2"})
            lines = scan_bom(catalog, bom_path)

        self.assertEqual(len(lines), 2)
        assert lines[0].resolved is not None
        self.assertEqual(lines[0].resolved.ports, 2)
        self.assertIsNone(lines[1].resolved)

    def test_empty_catalog_flags_everything(self) -> None:
        """card_catalog.yaml thuc te dang rong - phai bao unresolved het, khong crash."""
        with tempfile.TemporaryDirectory() as tmp:
            bom_path = Path(tmp) / "bom.csv"
            with bom_path.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=["description", "qty"])
                writer.writeheader()
                writer.writerow({"description": "Broadcom 57414 Dual Port NIC", "qty": "8"})
            lines = scan_bom([], bom_path)
        self.assertTrue(all(line.resolved is None for line in lines))


HIER = [
    ["Quote", "123"], [],
    ["Product #", "Product Description", "Qty", "Start Date"],
    ["He thong ung dung", "", 4, ""],
    ["P1", "HPE SN1620E 32Gb 2p FC HBA", 1, "2026-01-01"],
    ["P2", "HPE 64GB Memory Kit", 16, "2026-01-01"],
    ["He thong CSDL", "", "2", None],
    ["P1", "HPE SN1620E 32Gb 2p FC HBA", "2", "2026-01-01"],
]


class TestHierarchicalBom(unittest.TestCase):
    def test_group_qty_multiplied_and_row_numbers(self) -> None:
        got = [(r["group"], r["part_number"], r["qty"], r["unit_qty"], r["row_no"]) for r in parse_rows(HIER)]
        self.assertEqual(got, [("He thong ung dung", "P1", 4, 1, 5), ("He thong ung dung", "P2", 64, 16, 6), ("He thong CSDL", "P1", 4, 2, 8)])

    def test_total_ports(self) -> None:
        lines = scan_rows([CardCatalogEntry("SN1620E", 2, "hba", "s")], HIER)
        self.assertEqual([x.total_ports for x in lines], [8, None, 8])
        self.assertEqual([x.type for x in lines], ["hba", "memory", "hba"])

    def test_classify_specific_before_general(self) -> None:
        for text, kind in [("HPE Storage Controller Enablement Cable Kit", "cable"), ("HPE GPU Power Cable Kit", "cable"), ("HPE DL3XX Gen11 Easy Install Rail 3 Kit", "rail"),
                           ("StoreOnce SFP Adapter LTU", "license"), ("HPE DL380 Gen12 Configure-to-order Server", "server_chassis"), ("abc", "unknown")]:
            self.assertEqual(classify_component_type(text), kind, text)

    def test_empty(self) -> None:
        self.assertEqual(parse_rows([]), [])

    def test_real_bom1(self) -> None:
        """BOM that (khong nam trong git) - so lieu da doi chieu tay voi ban web."""
        here = Path(__file__).resolve().parent
        if not (here / "BOM1.xlsx").exists():
            self.skipTest("khong co BOM1.xlsx")
        lines = scan_bom(load_catalog(here / "card_catalog.yaml"), here / "BOM1.xlsx")
        total = lambda m: sum(x.total_ports for x in lines if x.resolved and x.resolved.match == m)  # noqa: E731
        self.assertEqual((len(lines), total("SN1620E"), total("BCM57414"), total("BCM5719")), (136, 12, 16, 32))


if __name__ == "__main__":
    unittest.main()
