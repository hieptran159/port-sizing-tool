"""Self-check cho bom_import.py. Chay: python test_bom_import.py"""
from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from bom_import import CardCatalogEntry, classify_component_type, load_catalog, parse_rows, ports_from_text, resolve_ports, scan_bom, scan_rows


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
                writer.writerow({"description": "Broadcom 57414 NIC", "qty": "8"})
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
                           ("StoreOnce SFP Adapter LTU", "license"), ("HPE DL380 Gen12 Configure-to-order Server", "server_chassis"), ("MDS 32G FC Port Expansion module, w/ 16 active ports for Base", "chassis_component"), ("abc", "unknown")]:
            self.assertEqual(classify_component_type(text), kind, text)

    def test_cisco_ccw(self) -> None:
        rows = [["Line Number", "Item Name", "Smart Account Mandatory", "Description", "Quantity"], ["", "", "He thong hop"],
                ["1.0", "BE7M-M7-K9", "-", "Cisco Business Edition 7000M (M7) Appliance", 2],
                ["1.1", "BECE-PCIENIC-M7", "-", "Intel X710 quad-port 10G SFP+ NIC", 2], ["", "", "", "", "SubTotal"],
                ["2.0", "A-CMS", "-", "Cisco Meeting Server Subscription", 1]]
        got = [(x.row["group"], x.row["qty"], x.type, x.row["row_no"]) for x in scan_rows([CardCatalogEntry("X710 quad-port", 4, "nic", "s")], rows)]
        self.assertEqual(got, [("1. He thong hop", 2, "server_chassis", 3), ("1. He thong hop", 2, "nic", 4), ("2. Cisco Meeting Server Subscription", 1, "license", 6)])

    def test_real_ccw(self) -> None:
        """BOM Cisco that (khong nam trong git): 3 VIC x4 + 8 X710 x4 + 4 X710-T2L x2 = 52 port."""
        here = Path(__file__).resolve().parent
        path = next((here.parent / "dc-sim").glob("BOM_collab*.xlsx"), None)
        if path is None:
            self.skipTest("khong co file CCW")
        lines = scan_bom(load_catalog(here / "card_catalog.yaml"), path)
        self.assertEqual((sum(x.total_ports or 0 for x in lines), [x.row["row_no"] for x in lines if x.type == "unknown"]), (52, []))

    def test_ports_from_vendor_text(self) -> None:
        for kind, desc, n in [("nic", "Broadcom BCM57504 Ethernet 10/25Gb 4-port SFP28 OCP3 Adapter for HPE", 4), ("nic", "Broadcom 57414 Dual Port 10/25GbE SFP28, OCP NIC 3.0", 2),
                              ("hba", "HPE SN1610E 32Gb 1-port Fibre Channel Host Bus Adapter", 1), ("hba", "HPE 12Gb SAS 2-port HBA", None), ("cpu", "Dual Port", None)]:
            got = ports_from_text(kind, desc)
            self.assertEqual(got.ports if got else None, n, desc)

    def test_dell_quote(self) -> None:
        """Bo cuc bao gia Dell; noi dung tu dat. Linh kien ghi tong (x3) hay ghi cho 1 may deu ra 3 may."""
        for k in (3, 1):
            rows = [["PowerEdge R750xs - [AMER_1]", "", "", 3, ""], ["Estimated delivery", "", "", "", ""], ["Description", "SKU", "Unit Price", "Quantity", "Subtotal"],
                    ["2.5 Chassis with up to 8 Hard Drives", "321-BKKR", "-", k, "-"], ["PowerEdge R750xs Server", "210-BGLV", "-", k, "-"], ["Windows Server 2025 Standard,16CORE", "634-CVGB", "-", k, "-"],
                    ["No Hard Drive", "400-ABHL", "-", k, "-"], ["Intel E810-XXV Dual Port 10/25GbE SFP28, OCP NIC 3.0", "540-BCXW", "-", k, "-"],
                    ["Dell PowerVault ME5024", "", "", 1, ""], ["Description", "SKU", "Unit Price", "Quantity", "Subtotal"], ["Dell PowerVault ME5024 Storage Array", "210-BBOO", "-", 1, "-"]]
            lines = scan_rows([], rows)
            self.assertEqual([x.type for x in lines], ["chassis_component", "server_chassis", "license", "config", "nic", "storage_array"])
            self.assertEqual((lines[1].row["qty"], lines[4].total_ports, lines[4].row["row_no"]), (3, 6, 8))
            self.assertEqual([x.row["group"][:12] for x in lines][3:], ["1. PowerEdge", "1. PowerEdge", "2. Dell Powe"])

    def test_sku_column_of_other_vendors(self) -> None:
        self.assertEqual(parse_rows([["SKU", "Description", "Qty"], ["P52534-B21", "HPE ProLiant DL380 Gen11 Server", 2]])[0]["part_number"], "P52534-B21")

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
