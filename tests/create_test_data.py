"""Create sample test data for validating the RFP Agent pipeline."""

from pathlib import Path
from openpyxl import Workbook

TEST_DIR = Path(__file__).parent / "fixtures"


def create_history_excel():
    """Create a sample historical RFP with responses (for import)."""
    TEST_DIR.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    ws = wb.active
    ws.title = "Test Cases"

    headers = [
        "Test Case ID", "Test Case Description", "Category",
        "Specification Reference", "Vendor Response", "Vendor Comments"
    ]
    ws.append(headers)

    cases = [
        ["TC-5G-NR-001", "UE shall support NR SA Mode in Band n77", "RF",
         "TS 38.101-1", "Supported", "Fully supported in all product variants."],
        ["TC-5G-NR-002", "UE shall support NR NSA Mode (EN-DC) in Band n78", "RF",
         "TS 38.101-3", "Supported", "EN-DC supported with LTE Band 3 as anchor."],
        ["TC-5G-NR-003", "UE shall support 256QAM DL in NR", "RF",
         "TS 38.101-1", "Supported", "256QAM DL supported in all NR bands."],
        ["TC-5G-NR-004", "UE shall support NR CA (2CC DL)", "RF",
         "TS 38.101-1", "Partially Supported", "2CC DL CA supported for n77+n78. Other combos planned for Q3."],
        ["TC-5G-PROT-001", "UE shall support 5G NAS Registration", "Protocol",
         "TS 24.501", "Supported", "All registration types supported per 3GPP Rel-16."],
        ["TC-5G-PROT-002", "UE shall support PDU Session Establishment", "Protocol",
         "TS 24.501", "Supported", "IPv4, IPv6 and IPv4v6 PDU sessions supported."],
        ["TC-5G-PROT-003", "UE shall support Service Request procedure", "Protocol",
         "TS 24.501", "Supported", "Both mobile-originated and network-triggered supported."],
        ["TC-IMS-001", "UE shall support VoLTE", "IMS",
         "TS 24.229", "Supported", "VoLTE supported per GSMA IR.92 profile."],
        ["TC-IMS-002", "UE shall support VoNR (Voice over NR)", "IMS",
         "TS 24.229", "Supported", "VoNR supported in SA mode with EPS fallback."],
        ["TC-IMS-003", "UE shall support Emergency Calling over IMS", "IMS",
         "TS 24.229", "Supported", "Emergency calls supported over VoLTE and VoNR."],
    ]

    for case in cases:
        ws.append(case)

    filepath = TEST_DIR / "history_verizon_2024.xlsx"
    wb.save(filepath)
    print(f"Created: {filepath}")
    return filepath


def create_new_rfp_excel():
    """Create a sample new RFP to be answered (mix of known and new cases)."""
    TEST_DIR.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    ws = wb.active
    ws.title = "Test Cases"

    headers = [
        "Test Case ID", "Test Case Description", "Category",
        "Specification Reference", "Vendor Response", "Vendor Comments"
    ]
    ws.append(headers)

    cases = [
        # Cases that exist in history (exact match)
        ["TC-5G-NR-001", "UE shall support NR SA Mode in Band n77", "RF",
         "TS 38.101-1", "", ""],
        ["TC-5G-NR-002", "UE shall support NR NSA Mode (EN-DC) in Band n78", "RF",
         "TS 38.101-3", "", ""],
        ["TC-5G-PROT-001", "UE shall support 5G NAS Registration", "Protocol",
         "TS 24.501", "", ""],
        ["TC-IMS-001", "UE shall support VoLTE", "IMS",
         "TS 24.229", "", ""],

        # Case with version variant (fuzzy match)
        ["TC-5G-NR-003_V2", "UE shall support 256QAM DL in NR (updated)", "RF",
         "TS 38.101-1", "", ""],

        # New cases (no match expected)
        ["TC-5G-ORAN-001", "UE shall support O-RAN Fronthaul interface testing", "O-RAN",
         "O-RAN.WG4.CUS", "", ""],
        ["TC-5G-SLICE-001", "UE shall support Network Slicing with URSP rules", "Slicing",
         "TS 24.526", "", ""],
        ["TC-5G-SEC-001", "UE shall support SUPI concealment (SUCI)", "Security",
         "TS 33.501", "", ""],
    ]

    for case in cases:
        ws.append(case)

    filepath = TEST_DIR / "new_verizon_2025.xlsx"
    wb.save(filepath)
    print(f"Created: {filepath}")
    return filepath


if __name__ == "__main__":
    create_history_excel()
    create_new_rfp_excel()
    print("Test data created successfully!")
