"""Generate the hackathon-period P&L. Every figure is $0 because that is the truth."""
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

Z = "$0"
doc = SimpleDocTemplate("Ledgerhound_PL_Hackathon.pdf", pagesize=letter)
s = getSampleStyleSheet()
el = [
    Paragraph("Ledgerhound — Profit &amp; Loss Statement", s["Title"]),
    Paragraph("Build with Gemini XPRIZE hackathon period, May 19 – August 17, 2026", s["Normal"]),
    Paragraph("Prepared August 18, 2026. All figures USD.", s["Normal"]),
    Spacer(1, 18),
]
rows = [
    ["Line item", "May", "June", "July", "August", "Total"],
    ["REVENUE", "", "", "", "", ""],
    ["Platform fees", Z, Z, Z, Z, Z],
    ["Take-rate on recovered cash", Z, Z, Z, Z, Z],
    ["Related-party revenue", Z, Z, Z, Z, Z],
    ["Total revenue", Z, Z, Z, Z, Z],
    ["EXPENSES", "", "", "", "", ""],
    ["Cost of goods sold (COGS)", Z, Z, Z, Z, Z],
    ["Sales & marketing", Z, Z, Z, Z, Z],
    ["Research & development", Z, Z, Z, Z, Z],
    ["General & administrative", Z, Z, Z, Z, Z],
    ["Total expenses", Z, Z, Z, Z, Z],
    ["NET PROFIT / (LOSS)", Z, Z, Z, Z, Z],
]
t = Table(rows, colWidths=[190, 60, 60, 60, 60, 70])
t.setStyle(TableStyle([
    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#16150f")),
    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
    ("FONTNAME", (0, 1), (0, 1), "Helvetica-Bold"),
    ("FONTNAME", (0, 6), (0, 6), "Helvetica-Bold"),
    ("FONTNAME", (0, 5), (-1, 5), "Helvetica-Bold"),
    ("FONTNAME", (0, 11), (-1, 11), "Helvetica-Bold"),
    ("FONTNAME", (0, 12), (-1, 12), "Helvetica-Bold"),
    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cccccc")),
    ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
    ("FONTSIZE", (0, 0), (-1, -1), 9),
]))
el += [t, Spacer(1, 18), Paragraph("<b>Notes</b>", s["Heading4"])]
for n in [
    "No merchant was onboarded and no customer was charged during the hackathon period. Total revenue is $0.",
    "No cash expenses were incurred. Development ran on free tiers (Gemini API free tier; no paid Google Cloud usage). Founder time was unpaid.",
    "Users acquired: 0. Paying users: 0. Related-party revenue: $0.",
    "Intended pricing on launch: $99/month platform fee plus 8% take-rate on cash recovered. No revenue under this model has yet been earned.",
    "This statement is complete and reflects zero financial activity. It is provided in place of a bank or Stripe statement, neither of which exists for this project.",
]:
    el.append(Paragraph("• " + n, s["Normal"]))
doc.build(el)
print("PDF written")
