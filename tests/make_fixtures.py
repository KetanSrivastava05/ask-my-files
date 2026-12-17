"""Create a folder of realistic sample files for testing (made-up content, no real data).

    python tests/make_fixtures.py <empty-folder>
"""
import datetime as dt
import os
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def font(size, bold=False):
    for name in (("segoeuib.ttf" if bold else "segoeui.ttf"), "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def stamp(p: Path, y, m, d):
    t = dt.datetime(y, m, d, 11, 0).timestamp()
    os.utime(p, (t, t))


def text_image(lines, size=(1700, 2200), fs=34, bg="white", fg="black", margin=110, spacing=1.6):
    img = Image.new("RGB", size, bg)
    dr = ImageDraw.Draw(img)
    y = margin
    for ln in lines:
        bold = ln.startswith("#")
        ln = ln.lstrip("# ")
        f = font(int(fs * (1.4 if bold else 1)), bold)
        dr.text((margin, y), ln, fill=fg, font=f)
        y += int(fs * (1.4 if bold else 1) * spacing)
    return img


def main(out: Path):
    import docx
    import openpyxl
    import pymupdf
    from pptx import Presentation
    from pptx.util import Inches, Pt

    out.mkdir(parents=True, exist_ok=True)
    (out / "Scans").mkdir(exist_ok=True)
    (out / "Photos").mkdir(exist_ok=True)

    # 1. scanned rent agreement: a PDF that is only a picture of the text (needs OCR)
    lease = text_image([
        "# RESIDENTIAL LEASE AGREEMENT",
        "",
        "This Lease Agreement is made on 14 March 2026 between",
        "the Landlord, Mr. Sample Owner, and the Tenant, Ms. Test Renter.",
        "",
        "1. Premises: Flat 4B, Green Park Apartments.",
        "2. Term: eleven (11) months starting 1 April 2026.",
        "3. Monthly rent: Rs. 25,000 payable before the 5th of each month.",
        "4. Security deposit: Rs. 75,000, refundable at the end of the term.",
        "5. The tenant shall pay electricity and water charges.",
        "6. Either party may terminate with one month's written notice.",
        "",
        "Signed by the Landlord and the Tenant in presence of witnesses.",
    ])
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    import io
    buf = io.BytesIO()
    lease.save(buf, "JPEG", quality=80)
    page.insert_image(page.rect, stream=buf.getvalue())
    p = out / "Scans" / "Scan_0012.pdf"
    doc.save(p)
    doc.close()
    stamp(p, 2026, 3, 15)

    # 2. distractor agreement (different topic, different year)
    d = docx.Document()
    d.add_heading("Software License Agreement", 1)
    d.add_paragraph("This agreement grants the licensee a non-exclusive right to use the software on up to "
                    "five computers. The licensor provides updates for one year. Warranty is limited.")
    p = out / "agreement_template.docx"
    d.save(p)
    stamp(p, 2025, 6, 2)

    # 3. electricity bill (text PDF)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((60, 80), "City Power Distribution Ltd.", fontsize=18)
    page.insert_text((60, 120), "Electricity Bill - March 2026", fontsize=14)
    page.insert_text((60, 160), "Consumer no: 0000-1111   Units consumed: 312 kWh", fontsize=11)
    page.insert_text((60, 180), "Energy charges Rs. 2,340   Fixed charges Rs. 150   Total due Rs. 2,490", fontsize=11)
    page.insert_text((60, 200), "Due date: 10 April 2026. Pay online to avoid late fee.", fontsize=11)
    p = out / "invoice_2026_03.pdf"
    doc.save(p)
    doc.close()
    stamp(p, 2026, 3, 28)

    # 4. whiteboard photo with a diagram
    wb = Image.new("RGB", (2400, 1600), (236, 238, 234))
    dr = ImageDraw.Draw(wb)
    dr.rectangle((60, 60, 2340, 1540), fill=(250, 250, 248), outline=(150, 150, 150), width=12)
    blue = (30, 60, 160)
    dr.text((180, 140), "Architecture for new app", fill=blue, font=font(92, True))
    boxes = [(200, 620, "Login page"), (900, 620, "API server"), (1600, 620, "Database")]
    for x, y, label in boxes:
        dr.rectangle((x, y, x + 520, y + 240), outline=blue, width=10)
        dr.text((x + 50, y + 80), label, fill=blue, font=font(70))
    for x in (720, 1420):
        dr.line((x, 740, x + 180, 740), fill=blue, width=10)
        dr.polygon([(x + 180, 710), (x + 220, 740), (x + 180, 770)], fill=blue)
    dr.text((200, 1100), "Sprint goal: user sign up flow", fill=(180, 40, 40), font=font(70))
    dr.text((200, 1250), "Cache sessions in Redis", fill=(30, 120, 50), font=font(70))
    p = out / "Photos" / "IMG_20260412_101500.jpg"
    wb.save(p, quality=88)
    stamp(p, 2026, 4, 12)

    # 5. a photo with no text at all (sunset gradient)
    g = Image.new("RGB", (1600, 1200))
    gd = ImageDraw.Draw(g)
    for y in range(1200):
        gd.line((0, y, 1600, y), fill=(255 - y // 8, 120 + y // 12, 60 + y // 6))
    p = out / "Photos" / "IMG_0001.jpg"
    g.save(p, quality=85)
    stamp(p, 2026, 5, 20)

    # 6. screenshot of a flight booking
    shot = text_image([
        "# Booking confirmed",
        "Your flight is booked. Have a pleasant journey!",
        "Delhi (DEL)  to  Mumbai (BOM)",
        "Saturday, 7 November 2026   06:45 - 09:00",
        "PNR: TEST12   Passengers: 2 adults",
        "Total paid: Rs. 11,480",
    ], size=(1600, 900), fs=38, bg=(245, 247, 252), fg=(20, 20, 40))
    p = out / "Screenshot 2026-11-02 143000.png"
    shot.save(p)
    stamp(p, 2026, 11, 2)

    # 7. presentation
    prs = Presentation()
    for title, body in [("Q3 Sales Review", "Revenue grew 18% quarter over quarter"),
                        ("Regional performance", "North region exceeded target; South flat"),
                        ("Next quarter plan", "Hire two account managers, launch partner program")]:
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = title
        s.placeholders[1].text = body
    p = out / "Q3_review.pptx"
    prs.save(p)
    stamp(p, 2026, 10, 5)

    # 8. spreadsheet budget
    wbk = openpyxl.Workbook()
    ws = wbk.active
    ws.title = "Monthly budget"
    for row in [("Category", "Planned", "Actual"), ("Groceries", 9000, 9650), ("House rent", 25000, 25000),
                ("Electricity", 2500, 2490), ("Internet", 800, 800), ("Eating out", 3000, 4100)]:
        ws.append(row)
    p = out / "budget.xlsx"
    wbk.save(p)
    stamp(p, 2026, 9, 1)

    # 9. notes, 10. markdown
    p = out / "notes.txt"
    p.write_text("Grandma's banana bread\n3 ripe bananas, 2 cups flour, 1 tsp baking soda, 1/2 cup sugar, "
                 "1 egg, butter. Bake at 175C for 60 minutes.\n", encoding="utf-8")
    stamp(p, 2025, 12, 1)
    p = out / "trip_plan.md"
    p.write_text("# Goa trip\n\nDay 1: Baga beach, dinner at a shack.\nDay 2: Old Goa churches, Fontainhas walk.\n"
                 "Day 3: Dudhsagar falls. Book scooter rental.\n", encoding="utf-8")
    stamp(p, 2026, 1, 10)

    # 11. resume
    d = docx.Document()
    d.add_heading("Alex Example", 0)
    d.add_paragraph("Software Engineer - 6 years of experience building web applications in Python and React.")
    d.add_heading("Experience", 1)
    d.add_paragraph("Senior Developer, Example Corp (2022 - present): led migration to microservices.")
    d.add_heading("Education", 1)
    d.add_paragraph("B.Tech in Computer Science, 2018")
    p = out / "Resume_final.docx"
    d.save(p)
    stamp(p, 2026, 2, 14)

    # 12. medical report (text PDF)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((60, 80), "Sunrise Diagnostics - Laboratory Report", fontsize=16)
    page.insert_text((60, 120), "Complete Blood Count (CBC)", fontsize=13)
    for i, line in enumerate(["Hemoglobin 13.8 g/dL (13.0 - 17.0)", "WBC count 7,200 /uL", "Platelets 2.4 lakh /uL",
                              "Fasting glucose 92 mg/dL"]):
        page.insert_text((60, 150 + i * 20), line, fontsize=11)
    p = out / "report_8841.pdf"
    doc.save(p)
    doc.close()
    stamp(p, 2026, 7, 19)

    # 13-14. files we can't read inside: only findable by name
    import zipfile
    p = out / "Project Phoenix Budget FINAL.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("readme.txt", "placeholder")
    stamp(p, 2026, 8, 30)
    p = out / "Videos" / "goa_trip_video.mp4"
    p.parent.mkdir(exist_ok=True)
    p.write_bytes(b"\x00\x00\x00\x18ftypmp42" + bytes(2000))
    stamp(p, 2026, 1, 12)

    print(f"Fixtures written to {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
