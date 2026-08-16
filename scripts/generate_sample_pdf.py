"""
generate_sample_pdf.py — Creates a realistic fake Indian infrastructure tender PDF
for testing the document_parser.py pipeline.

Run: python scripts/generate_sample_pdf.py
Output: test_files/sample_tender.pdf
"""

import os
import sys

OUTPUT_PATH = os.path.join(os.path.dirname(__file__), "..", "test_files", "sample_tender.pdf")

TENDER_TEXT = """
NAGPUR METROPOLITAN REGION DEVELOPMENT AUTHORITY
DETAILED PROJECT REPORT (DPR)

PROPOSED INDORA-DIGHORI ELEVATED CORRIDOR
Package No.: NMRDA/FLYOVER/2024-25/017

Prepared by: M/s. STUP Consultants Pvt. Ltd.
Client: Nagpur Metropolitan Region Development Authority (NMRDA)
Date: January 2025

---

1. PROJECT OVERVIEW

The proposed Indora-Dighori Elevated Corridor is an elevated road project in Nagpur, Maharashtra,
designed to decongest the heavily loaded Indora Chowk to Dighori corridor. The project involves
construction of a 2.1 km long, 12 m wide (2-lane) flyover structure with an underclearance of
6 metres above road level at all cross-road junctions.

2. ALIGNMENT DESCRIPTION

The alignment follows the existing Indora-Dighori Road broadly, starting from Indora Chowk
(chainage 0+000) and terminating near Dighori Naka (chainage 2+100).

Key alignment coordinates (WGS84, EPSG:4326):
  - Start Point (Indora Chowk):       Latitude 21.1720, Longitude 79.0760
  - Intermediate Point 1 (Ashok Nagar Jn.): Latitude 21.1690, Longitude 79.0800
  - Intermediate Point 2 (Kamptee Road Crossing): Latitude 21.1660, Longitude 79.0840
  - Intermediate Point 3 (Prashant Nagar):  Latitude 21.1630, Longitude 79.0880
  - End Point (Dighori Naka):         Latitude 21.1560, Longitude 79.0990

3. STRUCTURAL SPECIFICATIONS

  3.1 Superstructure
    - Type: Prestressed Concrete (PSC) Box Girder
    - Span arrangement: 30 m typical span
    - Total spans: 70 nos.

  3.2 Substructure
    - Pier type: Single column hammer head
    - Pile foundation: 1.2 m dia bored cast-in-situ piles

  3.3 Key Dimensions
    - Total length of flyover:         2,100 m
    - Width of carriageway:            12.00 m
    - Minimum vertical clearance:       6.00 m (above existing road surface)
    - Minimum horizontal clearance:    15.00 m (from edge of flyover to any structure)

4. LAND ACQUISITION AND STRUCTURES

A preliminary list of structures identified within the Right of Way (RoW) is provided in Appendix B.
Structures within 15 m of the alignment centerline will require physical verification survey.
Structures within 5 m are classified as immediate acquisition priority.

The following structure types were identified during desktop study:
  - Residential buildings (pucca): 48 nos. (estimated)
  - Shops/commercial: 21 nos. (estimated)
  - Boundary walls: 12 nos. (estimated)
  - Trees: 340 nos. (estimated)

NOTE: The above counts are based on Google Earth imagery and OSM data dated 2023.
A fresh ground-truth survey is recommended before finalizing the RoW boundary.

5. COORDINATE REFERENCE SYSTEM

All survey work shall be carried out in the WGS84 datum (EPSG:4326) for geographic coordinates.
Design work and distance calculations shall use UTM Zone 43N (EPSG:32643).

6. CONTACT

Project Director: Shri A.K. Verma, Chief Engineer (Projects)
Nagpur Metropolitan Region Development Authority
Phone: 0712-2567890
Email: ce-projects@nmrda.gov.in
"""


def main():
    try:
        from fpdf import FPDF
        has_fpdf = True
    except ImportError:
        has_fpdf = False

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)

    if has_fpdf:
        pdf = FPDF()
        pdf.set_margins(15, 15, 15)
        pdf.add_page()
        pdf.set_font("Helvetica", size=9)
        for line in TENDER_TEXT.strip().split("\n"):
            safe_line = line.encode("latin-1", errors="replace").decode("latin-1")
            if safe_line.strip() == "":
                pdf.ln(3)
            else:
                pdf.multi_cell(0, 5, safe_line, new_x="LMARGIN", new_y="NEXT")
        pdf.output(OUTPUT_PATH)
        print(f"[OK] Generated PDF (via fpdf2): {OUTPUT_PATH}")
    else:
        # Fallback: use reportlab
        try:
            from reportlab.lib.pagesizes import A4
            from reportlab.platypus import SimpleDocTemplate, Paragraph
            from reportlab.lib.styles import getSampleStyleSheet

            doc = SimpleDocTemplate(OUTPUT_PATH, pagesize=A4)
            styles = getSampleStyleSheet()
            story = []
            for line in TENDER_TEXT.strip().split("\n"):
                story.append(Paragraph(line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") or "&nbsp;", styles["Normal"]))
            doc.build(story)
            print(f"[OK] Generated PDF (via reportlab): {OUTPUT_PATH}")
        except ImportError:
            txt_path = OUTPUT_PATH.replace(".pdf", "_raw.txt")
            with open(txt_path, "w", encoding="utf-8") as f:
                f.write(TENDER_TEXT)
            print(f"[WARN] Neither fpdf2 nor reportlab installed.")
            print(f"   Written raw text to {txt_path}")
            print(f"   Install fpdf2:  pip install fpdf2")
            print(f"   Then re-run this script to generate the actual PDF.")
            sys.exit(1)


if __name__ == "__main__":
    main()
