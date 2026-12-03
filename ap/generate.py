"""Synthetic accounts payable data with planted issues, all derived from one seed.

Writes the enterprise tables (vendor master, POs, goods receipts, payment history) as CSVs, the invoice PDFs
(batch + held-back "live" uploads), and ground_truth.json with each invoice's fields and expected exceptions.
All company, person and bank names are fictitious.

Usage: python -m ap.generate --vendors 15 --seed 7
"""

import argparse
import csv
import io
import json
import random
import shutil
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageFilter
from reportlab.lib import colors
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import BaseDocTemplate, Frame, HRFlowable, PageTemplate, Paragraph, Spacer, Table

from ap.config import AS_OF, BUYER, DATA

# name, city/state, catalog of (sku, description, unit price)
CATALOG = [
    ("Corvane Office Supply LLC", "Columbus, OH", [
        ("OS-1101", "Copy paper, letter, 10-ream case", 48.90), ("OS-1240", "Toner cartridge, black, high yield", 132.00),
        ("OS-1315", "Gel pens, blue, box of 12", 11.25), ("OS-1402", "Hanging file folders, box of 25", 18.40),
        ("OS-1588", "Desk organizer, steel mesh", 24.75), ("OS-1630", "Sticky notes, 3x3, 24-pack", 21.60)]),
    ("Tallis Fastener Works Inc.", "Akron, OH", [
        ("TF-2210", "Hex bolt M10x40, zinc, box of 100", 36.80), ("TF-2234", "Flange nut M10, box of 200", 29.50),
        ("TF-2301", "Socket cap screw M6x20, box of 100", 22.10), ("TF-2390", "Flat washer M10, box of 500", 17.95),
        ("TF-2455", "Threaded rod 3/8-16 x 6ft", 9.85), ("TF-2510", "Rivet nut M8, box of 50", 41.20)]),
    ("Quillmark Industrial Electric", "Dayton, OH", [
        ("QE-3105", "THHN wire 12 AWG, 500ft spool", 118.00), ("QE-3170", "Breaker 20A single pole", 14.60),
        ("QE-3222", "LED high-bay fixture 150W", 189.00), ("QE-3290", "Conduit EMT 3/4in x 10ft", 8.45),
        ("QE-3348", "Junction box 4in square", 3.95), ("QE-3401", "Motor starter, 3-phase, 10HP", 412.00)]),
    ("Brennick Packaging Group", "Fort Wayne, IN", [
        ("BP-4010", "Corrugated box 18x12x12, bundle of 25", 31.75), ("BP-4055", "Stretch film 18in x 1500ft", 22.40),
        ("BP-4102", "Pallet, heat-treated 48x40", 16.50), ("BP-4160", "Void fill paper, 1000ft roll", 44.90),
        ("BP-4203", "Packing tape 2in, case of 36", 58.20), ("BP-4250", "Edge protector 2x2x36, bundle of 100", 39.00)]),
    ("Sorrel & Pike Safety Equipment", "Erie, PA", [
        ("SP-5012", "Safety glasses, clear, box of 12", 27.60), ("SP-5040", "Cut-resistant gloves A4, 12 pairs", 64.80),
        ("SP-5088", "Hard hat, type I, white", 18.25), ("SP-5120", "Hi-vis vest class 2, 10-pack", 52.00),
        ("SP-5164", "Ear plugs, box of 200 pairs", 34.40), ("SP-5199", "First aid kit, 50-person", 89.00)]),
    ("Kestrel Scientific Supply", "Ann Arbor, MI", [
        ("KS-6001", "Nitrile gloves M, box of 100", 12.80), ("KS-6012", "Pipette tips 200uL, rack of 96", 9.40),
        ("KS-6019", "Beaker, borosilicate 600mL", 7.65), ("KS-6027", "Graduated cylinder 100mL", 14.20),
        ("KS-6033", "Lab wipes, box of 280", 6.30), ("KS-6041", "Sample vials 20mL, pack of 100", 38.90),
        ("KS-6048", "pH buffer solution 7.00, 500mL", 19.75), ("KS-6055", "Weighing boats, medium, 500", 24.10),
        ("KS-6062", "Centrifuge tubes 50mL, 500", 96.00), ("KS-6070", "Lab coat, white, size L", 28.50),
        ("KS-6078", "Isopropyl alcohol 70%, 4L", 22.60), ("KS-6085", "Petri dishes 100mm, 500", 71.40),
        ("KS-6093", "Magnetic stir bar set", 33.80), ("KS-6101", "Thermometer, digital probe", 46.25),
        ("KS-6110", "Wash bottle 500mL, 6-pack", 15.90), ("KS-6118", "Parafilm 4in x 125ft", 41.70)]),
    ("Ardent Facility Services", "Toledo, OH", [
        ("AF-7005", "Janitorial service, monthly", 2450.00), ("AF-7030", "Floor strip and wax, per 1000 sq ft", 185.00),
        ("AF-7062", "Window cleaning, exterior", 640.00), ("AF-7090", "Restroom supply restock", 312.50),
        ("AF-7114", "Carpet extraction, per room", 95.00)]),
    ("Northgate HVAC Parts", "Lansing, MI", [
        ("NH-8120", "Pleated filter 20x25x2 MERV 13, case of 12", 96.00), ("NH-8155", "Condenser fan motor 1/3HP", 168.00),
        ("NH-8190", "Capacitor 45/5 MFD", 21.40), ("NH-8231", "Contactor 2-pole 40A", 26.80),
        ("NH-8277", "Refrigerant R-410A, 25lb", 245.00), ("NH-8302", "Thermostat, programmable", 74.50)]),
    ("Ironvale Tool & Supply", "Pittsburgh, PA", [
        ("IV-9104", "Carbide end mill 1/2in 4-flute", 58.40), ("IV-9150", "Drill bit set, cobalt, 29pc", 129.00),
        ("IV-9188", "Cutting fluid, 5 gal", 87.50), ("IV-9233", "Grinding wheel 7in x 1/4in", 12.95),
        ("IV-9270", "Torque wrench 1/2in drive", 214.00), ("IV-9315", "Deburring tool kit", 31.60)]),
    ("Lumen Peak IT Solutions", "Cleveland, OH", [
        ("LP-1012", "Laptop, 14in, 32GB RAM", 1489.00), ("LP-1048", "27in monitor, USB-C", 329.00),
        ("LP-1090", "Docking station", 189.00), ("LP-1133", "Network switch 24-port PoE", 612.00),
        ("LP-1175", "Wireless access point", 248.00), ("LP-1210", "Managed services, monthly per seat", 85.00)]),
    ("Halcyon Uniform Co.", "Indianapolis, IN", [
        ("HU-1301", "Work shirt, navy, embroidered", 24.50), ("HU-1325", "Work pants, khaki", 29.75),
        ("HU-1350", "Coverall, flame resistant", 112.00), ("HU-1377", "Uniform rental, weekly per employee", 14.20),
        ("HU-1402", "Winter jacket, insulated", 86.00)]),
    ("Westbrook Freight Lines", "Detroit, MI", [
        ("WF-1410", "LTL freight, Toledo to Chicago", 685.00), ("WF-1433", "Liftgate delivery", 75.00),
        ("WF-1460", "Fuel surcharge", 112.40), ("WF-1488", "Full truckload, regional", 2150.00),
        ("WF-1512", "Detention, per hour", 85.00)]),
    ("Pellucid Water Treatment", "Grand Rapids, MI", [
        ("PW-1520", "Cooling tower chemical treatment, monthly", 780.00), ("PW-1548", "Water softener salt, 50lb", 9.80),
        ("PW-1575", "Boiler water test kit", 145.00), ("PW-1601", "RO membrane cartridge", 268.00),
        ("PW-1630", "Service visit, technician", 195.00)]),
    ("Cobaltline Print & Signage", "Cincinnati, OH", [
        ("CP-1705", "Safety signage, aluminum 10x14", 18.60), ("CP-1733", "Floor marking tape, 2in x 100ft", 27.40),
        ("CP-1760", "Business cards, box of 500", 39.00), ("CP-1788", "Banner, vinyl 3x8ft", 92.00),
        ("CP-1812", "Label rolls, thermal 4x6, case of 12", 64.50)]),
    ("Merrow Compressed Air Systems", "Youngstown, OH", [
        ("MC-1902", "Air filter element", 48.30), ("MC-1930", "Compressor oil, synthetic, 5 gal", 189.00),
        ("MC-1957", "Quick coupler, 1/2in", 11.20), ("MC-1981", "Air hose 3/8in x 50ft", 34.75),
        ("MC-2010", "Preventive maintenance visit", 425.00), ("MC-2034", "Pressure regulator", 66.40)]),
    ("Dunmore Abrasives Ltd.", "Buffalo, NY", [
        ("DA-2105", "Sanding disc 5in P120, box of 50", 23.40), ("DA-2133", "Flap disc 4.5in, box of 10", 38.60),
        ("DA-2160", "Sanding belt 2x72 P80, 10-pack", 44.90), ("DA-2188", "Wire wheel 6in", 19.80)]),
    ("Fernhollow Catering", "Toledo, OH", [
        ("FC-2205", "Boxed lunches, per person", 14.50), ("FC-2230", "Coffee service, per gallon", 22.00),
        ("FC-2258", "Breakfast platter, serves 20", 165.00), ("FC-2281", "Delivery and setup", 45.00)]),
    ("Granite Ridge Steel Supply", "Gary, IN", [
        ("GR-2301", "Steel plate A36 1/4in, 4x8 sheet", 312.00), ("GR-2335", "Square tube 2x2x1/8, 20ft", 96.40),
        ("GR-2368", "Angle iron 2x2x3/16, 20ft", 61.20), ("GR-2399", "Flat bar 1/4x2, 20ft", 48.75),
        ("GR-2430", "Round bar 1in, 12ft", 57.90)]),
    ("Tessaly Software Licensing", "Columbus, OH", [
        ("TS-2510", "CAD license, annual subscription", 2280.00), ("TS-2544", "ERP user license, annual", 960.00),
        ("TS-2580", "Endpoint security, per device annual", 42.00), ("TS-2615", "Support plan, premium", 1450.00)]),
    ("Ravensworth Pallet & Crate", "Lima, OH", [
        ("RP-2701", "Custom crate 48x40x36", 128.00), ("RP-2733", "Pallet, recycled 48x40", 9.50),
        ("RP-2766", "Skid, heavy duty 60x48", 42.00), ("RP-2798", "Crate repair, per unit", 18.00)]),
]
STREETS = ["Commerce Pkwy", "Industrial Dr", "Market St", "Riverside Ave", "Enterprise Blvd", "Lakeview Rd",
           "Mill St", "Harbor Way", "Summit Ave", "Canal St", "Depot Rd", "Granger Ct"]
BANKS = ["First Meridian Bank", "Harborline Trust", "Pinecrest National Bank", "Union Ledger Bank",
         "Great Lakes Commerce Bank", "Ashford Savings & Trust"]
TERMS = ["Net 30", "Net 30", "Net 45", "2/10 Net 30"]
INV_FORMATS = ["INV-{n:05d}", "{y}-{n:04d}", "A{n:05d}", "SI-{n:05d}", "{n:06d}"]
LAYOUTS = ["classic", "banner", "compact", "letterhead", "ledger"]
TAX_RATE = 0.0725  # Ohio-ish sales tax for vendors that charge it


@dataclass
class Line:
    sku: str
    description: str
    qty: int
    unit_price: float

    @property
    def amount(self) -> float:
        return round(self.qty * self.unit_price, 2)


@dataclass
class Invoice:
    doc_id: str
    vendor_id: str
    invoice_number: str
    invoice_date: date
    po_number: str
    lines: list[Line]
    tax_rate: float
    terms: str
    bank_name: str
    routing_number: str
    account_number: str
    layout: str
    set: str = "batch"  # batch | live
    scanned: bool = False
    smudge: str = ""  # field obscured by an ink smudge on a fax-quality scan (drives human review)
    note: str = ""
    planted: list[str] = field(default_factory=list)

    @property
    def subtotal(self) -> float:
        return round(sum(l.amount for l in self.lines), 2)

    @property
    def tax(self) -> float:
        return round(self.subtotal * self.tax_rate, 2)

    @property
    def total(self) -> float:
        return round(self.subtotal + self.tax, 2)

    @property
    def due_date(self) -> date:
        return self.invoice_date + timedelta(days=int(self.terms.split("Net ")[-1]))


def money(x: float) -> str:
    return f"{x:,.2f}"


def build(n_vendors: int, seed: int) -> dict:
    rng = random.Random(seed)
    vendors, pos, po_lines, receipts, payments, invoices = [], [], [], [], [], []
    po_seq, rcpt_seq, pay_seq = 4500, 8800, 30000

    for i, (name, city, items) in enumerate(CATALOG[:n_vendors]):
        vid = f"V{i + 1:03d}"
        layout = "ledger" if name.startswith("Kestrel") else LAYOUTS[i % 4]
        vendors.append({
            "vendor_id": vid, "name": name,
            "address": f"{rng.randint(100, 9800)} {rng.choice(STREETS)}, {city} {rng.randint(43000, 49999)}",
            "tax_id": f"{rng.randint(10, 99)}-{rng.randint(1000000, 9999999)}",
            "bank_name": rng.choice(BANKS), "routing_number": f"0{rng.randint(10000000, 99999999)}",
            "bank_account": str(rng.randint(10**9, 10**11)), "payment_terms": rng.choice(TERMS),
            "charges_tax": rng.random() < 0.5, "layout": layout, "inv_format": INV_FORMATS[i % len(INV_FORMATS)],
            "next_inv": 1000 + 600 * i + rng.randint(0, 200), "items": items, "status": "active",
        })

    def next_inv_number(v):
        v["next_inv"] += rng.randint(3, 40)
        return v["inv_format"].format(n=v["next_inv"], y=AS_OF.year)

    def new_po(v, po_date, lines):
        nonlocal po_seq, rcpt_seq
        po_seq += rng.randint(1, 9)
        po = f"PO-{po_seq}"
        pos.append({"po_number": po, "vendor_id": v["vendor_id"], "po_date": po_date.isoformat(),
                    "buyer": rng.choice(["M. Okafor", "J. Lindqvist", "R. Santos", "A. Patel"]), "status": "open"})
        for n, l in enumerate(lines, 1):
            po_lines.append({"po_number": po, "line_no": n, "sku": l.sku, "description": l.description,
                             "qty": l.qty, "unit_price": l.unit_price})
            rcpt_seq += 1
            receipts.append({"receipt_id": f"GR-{rcpt_seq}", "po_number": po, "line_no": n, "sku": l.sku,
                             "qty_received": l.qty, "received_date": (po_date + timedelta(days=rng.randint(3, 9))).isoformat()})
        return po

    def make_invoice(v, set_="batch", age=None, n_lines=None):
        items = v["items"]
        k = n_lines or rng.randint(2, min(5, len(items)))
        chosen = rng.sample(items, k)
        lines = [Line(s, d, rng.choice([1, 2, 3, 4, 5, 6, 8, 10, 12, 20, 24]), p) for s, d, p in chosen]
        inv_date = AS_OF - timedelta(days=age if age is not None else rng.randint(4, 40))
        po = new_po(v, inv_date - timedelta(days=rng.randint(12, 30)), lines)
        inv = Invoice(
            doc_id="", vendor_id=v["vendor_id"], invoice_number=next_inv_number(v), invoice_date=inv_date,
            po_number=po, lines=lines, tax_rate=TAX_RATE if v["charges_tax"] else 0.0, terms=v["payment_terms"],
            bank_name=v["bank_name"], routing_number=v["routing_number"], account_number=v["bank_account"],
            layout=v["layout"], set=set_,
        )
        invoices.append(inv)
        return inv

    # Payment history: invoices already paid (no PDFs; this is the ERP's record).
    for v in vendors:
        for _ in range(rng.randint(3, 5)):
            inv_date = AS_OF - timedelta(days=rng.randint(45, 200))
            pay_seq += 1
            payments.append({"payment_id": f"PAY-{pay_seq}", "vendor_id": v["vendor_id"],
                             "invoice_number": next_inv_number(v), "invoice_date": inv_date.isoformat(),
                             "amount": round(rng.uniform(150, 6000), 2),
                             "paid_date": (inv_date + timedelta(days=rng.randint(20, 40))).isoformat(), "payment_method": "ACH"})

    # Batch: 2-3 invoices per vendor, older than the 2/10 discount window unless chosen for it below.
    for v in vendors:
        for _ in range(rng.choice([2, 3, 3])):
            n = 16 if v["layout"] == "ledger" and not any(i.vendor_id == v["vendor_id"] for i in invoices) else None
            make_invoice(v, age=rng.randint(12, 40), n_lines=n)

    batch = [i for i in invoices if i.set == "batch"]
    pool = [i for i in batch if len(i.lines) < 10]
    rng.shuffle(pool)
    vendor = {v["vendor_id"]: v for v in vendors}

    def change_bank(inv, note):
        other = [b for b in BANKS if b != inv.bank_name]
        inv.bank_name, inv.routing_number = rng.choice(other), f"0{rng.randint(10000000, 99999999)}"
        inv.account_number = str(rng.randint(10**9, 10**11))
        inv.note = note
        inv.planted.append("BANK_MISMATCH")

    def make_duplicate(inv):
        nonlocal pay_seq
        pay_seq += 1
        inv.invoice_date = AS_OF - timedelta(days=rng.randint(32, 40))
        for p in pos:  # keep the PO dated before the (re-sent) invoice
            if p["po_number"] == inv.po_number:
                p["po_date"] = (inv.invoice_date - timedelta(days=rng.randint(12, 20))).isoformat()
        payments.append({"payment_id": f"PAY-{pay_seq}", "vendor_id": inv.vendor_id, "invoice_number": inv.invoice_number,
                         "invoice_date": inv.invoice_date.isoformat(), "amount": inv.total,
                         "paid_date": (inv.invoice_date + timedelta(days=18)).isoformat(), "payment_method": "ACH"})
        inv.planted.append("DUPLICATE")

    def overprice(inv):
        line = max(inv.lines, key=lambda l: l.amount)  # on the biggest line, so it matters
        if line.qty < 5:
            for coll, key in ((po_lines, "qty"), (receipts, "qty_received")):
                for row in coll:
                    if row["po_number"] == inv.po_number and row["sku"] == line.sku:
                        row[key] = 5
            line.qty = 5
        line.unit_price = round(line.unit_price * rng.uniform(1.10, 1.18), 2)
        inv.planted.append("PRICE_OVER_PO")

    def short_receipt(inv):
        n = max(range(len(inv.lines)), key=lambda k: inv.lines[k].unit_price)
        inv.lines[n].qty = max(inv.lines[n].qty, 8)
        for pl in po_lines:
            if pl["po_number"] == inv.po_number and pl["line_no"] == n + 1:
                pl["qty"] = inv.lines[n].qty
        for r in receipts:
            if r["po_number"] == inv.po_number and r["line_no"] == n + 1:
                r["qty_received"] = inv.lines[n].qty - rng.randint(2, 4)
        inv.planted.append("QTY_OVER_RECEIPT")

    def unknown_po(inv):
        global_pos = {p["po_number"] for p in pos}
        drop = inv.po_number
        pos[:] = [p for p in pos if p["po_number"] != drop]
        po_lines[:] = [p for p in po_lines if p["po_number"] != drop]
        receipts[:] = [r for r in receipts if r["po_number"] != drop]
        inv.po_number = f"PO-{rng.randint(7000, 7999)}"
        assert inv.po_number not in global_pos
        inv.planted.append("NO_PO")

    # Planted issues in the batch, one vendor per issue so the queue reads clearly.
    used = set()

    def pick(pred=lambda i: True):
        inv = next(i for i in pool if i.vendor_id not in used and pred(i))
        used.add(inv.vendor_id)
        return inv

    change_bank(pick(), "Please note: our banking details have changed. Kindly update your records and remit to the account below.")
    change_bank(pick(), "")
    make_duplicate(pick())
    overprice(pick())
    overprice(pick())
    short_receipt(pick())
    unknown_po(pick())
    # Two clean invoices from 2/10 vendors still inside the discount window -> "pay now" savings.
    for _ in range(2):
        inv = pick(lambda i: vendor[i.vendor_id]["payment_terms"].startswith("2/10") and not i.planted)
        inv.invoice_date = AS_OF - timedelta(days=rng.randint(3, 7))
    # Scanned copies: three clean, one with a planted bank change (detection survives a bad scan).
    clean = [i for i in batch if not i.planted and len(i.lines) < 10]
    for inv in rng.sample(clean, 3):
        inv.scanned = True
    next(i for i in batch if "BANK_MISMATCH" in i.planted and not i.note).scanned = True
    # Two fax-quality copies with an ink smudge over a key field: OCR confidence drops and they go to review.
    # Separate RNG so adding these does not change any other generated data.
    rng2 = random.Random(seed + 1)
    clean = [i for i in batch if not i.planted and not i.scanned and len(i.lines) < 10
             and not (vendor[i.vendor_id]["payment_terms"].startswith("2/10") and AS_OF <= i.invoice_date + timedelta(days=10))]
    for inv, fld in zip(rng2.sample(clean, 2), ("total", "invoice_number")):
        inv.scanned, inv.smudge = True, fld

    # Held back for the live upload: one per issue, from vendors without a batch issue.
    live_vendors = [v for v in vendors if v["vendor_id"] not in used]
    rng.shuffle(live_vendors)
    plants = [
        lambda i: change_bank(i, "IMPORTANT: Effective immediately, all payments must be sent to our new bank account."),
        make_duplicate, overprice, unknown_po,
    ]
    for v, plant in zip(live_vendors, plants):
        inv = make_invoice(v, set_="live", age=rng.randint(2, 6))
        plant(inv)

    for n, inv in enumerate(sorted(invoices, key=lambda i: (i.set, i.invoice_date, i.vendor_id)), 1):
        inv.doc_id = f"{'L' if inv.set == 'live' else 'B'}{n:03d}"

    return {"vendors": vendors, "purchase_orders": pos, "po_lines": po_lines, "goods_receipts": receipts,
            "payments": payments, "invoices": invoices}


# ---------- expected exceptions (reference implementation of the rules; rules.sql must agree) ----------


def expected_exceptions(data: dict) -> dict[str, list[dict]]:
    vendors = {v["vendor_id"]: v for v in data["vendors"]}
    po_numbers = {p["po_number"] for p in data["purchase_orders"]}
    po_price = {(p["po_number"], p["sku"]): p["unit_price"] for p in data["po_lines"]}
    received = {(r["po_number"], r["sku"]): r["qty_received"] for r in data["goods_receipts"]}
    paid = {(p["vendor_id"], p["invoice_number"]) for p in data["payments"]}
    out = {}
    for inv in data["invoices"]:
        v, ex = vendors[inv.vendor_id], []
        if inv.account_number != v["bank_account"]:
            ex.append({"rule": "BANK_MISMATCH", "amount": inv.total})
        if (inv.vendor_id, inv.invoice_number) in paid:
            ex.append({"rule": "DUPLICATE", "amount": inv.total})
        if inv.po_number not in po_numbers:
            ex.append({"rule": "NO_PO", "amount": inv.total})
        else:
            over = sum((l.unit_price - po_price[(inv.po_number, l.sku)]) * l.qty
                       for l in inv.lines if l.unit_price > po_price.get((inv.po_number, l.sku), l.unit_price))
            if over > 0:
                ex.append({"rule": "PRICE_OVER_PO", "amount": round(over, 2)})
            excess = sum((l.qty - received[(inv.po_number, l.sku)]) * l.unit_price
                         for l in inv.lines if l.qty > received.get((inv.po_number, l.sku), l.qty))
            if excess > 0:
                ex.append({"rule": "QTY_OVER_RECEIPT", "amount": round(excess, 2)})
        if not ex and inv.terms.startswith("2/10") and AS_OF <= inv.invoice_date + timedelta(days=10):
            ex.append({"rule": "DISCOUNT_WINDOW", "amount": round(inv.total * 0.02, 2)})
        out[inv.doc_id] = ex
    return out


# ---------- PDF rendering ----------

PAGE_WIDTH, PAGE_HEIGHT = letter
MARGIN, MARGIN_BOTTOM = 58, 70  # the text area: 48 pt (60 at the bottom) plus a 10 pt body margin
WIDTH = PAGE_WIDTH - 2 * MARGIN
REGULAR, BOLD = "Helvetica", "Helvetica-Bold"
INK, MUTED, RULE, LIGHT_RULE = HexColor("#222222"), HexColor("#666666"), HexColor("#333333"), HexColor("#cccccc")
NAVY, ON_NAVY, NOTE, BOX = HexColor("#1f3a5f"), HexColor("#dfe7f1"), HexColor("#bb0000"), HexColor("#999999")


def para(markup: str, size: float = 10, bold: bool = False, color=INK, align: int = TA_LEFT) -> Paragraph:
    """A paragraph of ReportLab markup (<b>, <br/>), line height 1.2."""
    return Paragraph(markup, ParagraphStyle("p", fontName=BOLD if bold else REGULAR, fontSize=size, leading=size * 1.2,
                                            textColor=color, alignment=align))


def gap(points: float) -> Spacer:
    return Spacer(0, points)


def cells(row: list, widths: list[float], padding: float = 3, **style) -> Table:
    """One row of side-by-side cells, top-aligned (a layout table)."""
    commands = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), padding),
                ("RIGHTPADDING", (0, 0), (-1, -1), padding), ("TOPPADDING", (0, 0), (-1, -1), padding),
                ("BOTTOMPADDING", (0, 0), (-1, -1), padding)]
    commands += [(k.upper(), (0, 0), (-1, -1), *v) for k, v in style.items()]
    return Table([row], colWidths=widths, style=commands, hAlign="LEFT")


def text_width(text: str, bold: bool = False) -> float:
    return stringWidth(text, BOLD if bold else REGULAR, 10)


def items_table(inv: Invoice, labels=("Item", "Description", "Qty", "Unit price", "Amount")) -> Table:
    return line_items([list(labels)] + [[l.sku, l.description, str(l.qty), money(l.unit_price), money(l.amount)]
                                        for l in inv.lines], description=1)


def line_items(rows: list[list[str]], description: int, notes: tuple[int, ...] = ()) -> Table:
    """The line-item table: bold header over a dark rule, light rules under the rows, the numbers in the last three
    columns right-aligned (the header stays left-aligned). Columns fit their content and the description column takes
    the rest of the width. A note row's text runs from the description column to the end, in grey."""
    widths = [max(text_width(r[c], k == 0) for k, r in enumerate(rows) if k not in notes) + 8
              for c in range(len(rows[0]))]
    widths[description] += WIDTH - sum(widths)
    style = [("FONT", (0, 0), (-1, 0), BOLD, 10), ("FONT", (0, 1), (-1, -1), REGULAR, 10),
             ("TEXTCOLOR", (0, 0), (-1, -1), INK), ("ALIGN", (-3, 1), (-1, -1), "RIGHT"),
             ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
             ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
             ("LINEBELOW", (0, 0), (-1, 0), 1, RULE), ("LINEBELOW", (0, 1), (-1, -1), 1, LIGHT_RULE)]
    for r in notes:
        style += [("SPAN", (description, r), (-1, r)), ("ALIGN", (description, r), (-1, r), "LEFT"),
                  ("TEXTCOLOR", (description, r), (-1, r), MUTED)]
    return Table(rows, colWidths=widths, style=style, hAlign="LEFT")


def totals(inv: Invoice, label_total="Total due") -> Table:
    """Subtotal, tax and total, right of center: two columns that fit their content, the total in bold."""
    rows = [["Subtotal", money(inv.subtotal)]]
    if inv.tax_rate:
        rows.append([f"Sales tax ({inv.tax_rate * 100:.2f}%)", money(inv.tax)])
    rows.append([label_total, f"USD {money(inv.total)}"])
    widths = [max(text_width(r[c], k == len(rows) - 1) for k, r in enumerate(rows)) + 6 for c in (0, 1)]
    style = [("FONT", (0, 0), (-1, -1), REGULAR, 10), ("FONT", (0, -1), (-1, -1), BOLD, 10),
             ("TEXTCOLOR", (0, 0), (-1, -1), INK), ("ALIGN", (-1, 0), (-1, -1), "RIGHT"),
             ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
             ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]
    return Table([[""] + row for row in rows], colWidths=[0.55 * WIDTH] + widths, style=style, hAlign="LEFT")


def bank_block(inv: Invoice, title="Remit to") -> list:
    """The bank-change note, if any (red box), then the boxed payment instructions."""
    out = []
    if inv.note:
        out += [gap(10), cells([para(escape(inv.note), color=NOTE)], [WIDTH], padding=7, box=(1, NOTE))]
    body = (f"<b>{title}</b><br/>{escape(inv.bank_name)}<br/>Routing (ABA): {inv.routing_number}"
            f"<br/>Account: {inv.account_number}")
    return out + [gap(12), cells([para(body)], [WIDTH], padding=7, box=(1, BOX))]


def bill_to() -> Paragraph:
    return para(f"<b>Bill to</b><br/>{escape(BUYER['name'])}<br/>{'<br/>'.join(map(escape, BUYER['address']))}"
                f"<br/>{escape(BUYER['ap_email'])}")


def story_for(inv: Invoice, v: dict) -> list:
    """The invoice's flowables in the vendor's layout: classic, banner, compact, letterhead or ledger."""
    d, due = inv.invoice_date.strftime("%B %d, %Y"), inv.due_date.strftime("%B %d, %Y")
    name, address = escape(v["name"]), escape(v["address"])
    if inv.layout == "classic":
        vend = para(f"<b>{name}</b><br/>{address}<br/>Tax ID: {v['tax_id']}")
        head = [para("INVOICE", 22, bold=True, align=TA_RIGHT),
                para(f"Invoice #: {inv.invoice_number}<br/>Date: {d}<br/>PO #: {inv.po_number}<br/>Terms: {inv.terms}"
                     f"<br/>Due: {due}", align=TA_RIGHT)]
        return [cells([vend, head], [WIDTH / 2, WIDTH / 2]), gap(9), bill_to(), gap(12), items_table(inv), gap(8),
                totals(inv), *bank_block(inv)]
    if inv.layout == "banner":
        banner = [para(name, 18, bold=True, color=colors.white), gap(1),
                  para(f"{address} | Tax ID {v['tax_id']}", color=ON_NAVY)]
        facts = [("Invoice No.", inv.invoice_number), ("Invoice Date", d), ("Purchase Order", inv.po_number),
                 ("Payment Terms", inv.terms), ("Due Date", due)]
        facts = Table([[para(label, color=MUTED), para(value)] for label, value in facts], colWidths=[77, 86],
                      style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 3),
                             ("RIGHTPADDING", (0, 0), (-1, -1), 3), ("TOPPADDING", (0, 0), (-1, -1), 2),
                             ("BOTTOMPADDING", (0, 0), (-1, -1), 2)], hAlign="LEFT")
        return [cells([banner], [WIDTH], padding=10, background=(NAVY,), toppadding=(6.5,)), gap(8),
                para("Tax Invoice", 22, bold=True),
                gap(1), cells([bill_to(), facts], [306.5, WIDTH - 306.5]), gap(13),
                items_table(inv, ("Product code", "Description", "Quantity", "Price", "Line total")), gap(8),
                totals(inv, "Amount due"), *bank_block(inv, "Payment by ACH")]
    if inv.layout == "compact":
        refs = Table([[para(f"<b>Bill No.</b> {inv.invoice_number}"), para(f"<b>Dated</b> {inv.invoice_date:%m/%d/%Y}"),
                       para(f"<b>Your ref</b> {inv.po_number}")],
                      [para(f"<b>Terms</b> {inv.terms}"), para(f"<b>Due</b> {inv.due_date:%m/%d/%Y}"), ""]],
                     colWidths=[158, 150, WIDTH - 14 - 308], hAlign="LEFT",
                     style=[("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                            ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)])
        return [para(f"<b>{name}</b>", 14), gap(14), para(f"{address} - EIN {v['tax_id']}", color=MUTED), gap(11),
                cells([refs], [WIDTH], padding=7, box=(1, BOX)), gap(12.5), bill_to(), gap(12),
                items_table(inv, ("SKU", "Item", "Qty", "Rate", "Amount")), gap(8), totals(inv, "Balance due"),
                *bank_block(inv, "Wire / ACH instructions")]
    if inv.layout == "letterhead":
        letter_text = (f"Invoice number <b>{inv.invoice_number}</b>, issued {d}, against purchase order "
                       f"<b>{inv.po_number}</b>. Payment terms: {inv.terms}; payment is due by {due}.")
        return [para(f"<b>{name.upper()}</b>", 16, align=TA_CENTER), gap(20),
                para(f"{address}<br/>Federal Tax ID {v['tax_id']}", color=MUTED, align=TA_CENTER), gap(11),
                HRFlowable(width="100%", thickness=1.2, color=RULE, spaceBefore=0, spaceAfter=11), bill_to(), gap(10),
                para(letter_text), gap(12), items_table(inv), gap(8), totals(inv),
                *bank_block(inv, "Please remit payment to"), gap(10),
                para("Thank you for your business.", color=MUTED)]
    # ledger: a long line list with a note under each item, over two pages
    vend = [para(name, 22, bold=True), para(f"{address}<br/>Tax ID {v['tax_id']}")]
    head_lines = [f"INVOICE {inv.invoice_number}", f"Date {d}", f"Customer PO {inv.po_number}",
                  f"{inv.terms}, due {due}"]
    head = para(f"<b>{head_lines[0]}</b><br/>{'<br/>'.join(head_lines[1:])}", align=TA_RIGHT)
    head_width = max(text_width(line, k == 0) for k, line in enumerate(head_lines)) + 6
    rows, notes = [["#", "Catalog no.", "Description", "Qty", "Unit", "Ext. price"]], []
    for n, l in enumerate(inv.lines, 1):
        rows.append([str(n), l.sku, l.description, str(l.qty), money(l.unit_price), money(l.amount)])
        note = f"Lot {inv.invoice_number[-3:]}{n:02d}, ships from Ann Arbor DC, hazard class: none"
        rows.append(["", "", note, "", "", ""])
        notes.append(len(rows) - 1)
    return [cells([vend, head], [WIDTH - head_width, head_width]), gap(9), bill_to(), gap(12),
            line_items(rows, description=2, notes=tuple(notes)), gap(8), totals(inv), *bank_block(inv)]


def render(inv: Invoice, v: dict, path: Path) -> None:
    """Typeset the invoice (US letter, footer on every page), as a scan if it's one."""
    footer = f"{v['name']}  |  Invoice {inv.invoice_number}  |  Page {{}} of {{}}"

    class Numbered(Canvas):
        """Draws the footer once the page count is known."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.pages = []

        def showPage(self):
            self.pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            for n, state in enumerate(self.pages, 1):
                self.__dict__.update(state)
                self.setFont(REGULAR, 7)
                self.setFillGray(0.45)
                self.drawString(48, 30, footer.format(n, len(self.pages)))
                super().showPage()
            super().save()

    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=letter, title=f"Invoice {inv.invoice_number}", author=v["name"], creator="",
                          invariant=True)
    area = Frame(MARGIN, MARGIN_BOTTOM, WIDTH, PAGE_HEIGHT - MARGIN - MARGIN_BOTTOM, leftPadding=0, rightPadding=0,
                 topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(frames=[area])])
    doc.build(story_for(inv, v), canvasmaker=Numbered)
    data = buf.getvalue()
    if inv.scanned:
        smudge = {"total": money(inv.total), "invoice_number": inv.invoice_number}.get(inv.smudge)
        data = scan(data, random.Random(inv.doc_id), smudge, f"Invoice {inv.invoice_number}", v["name"])
    path.write_bytes(data)


def scan(pdf: bytes, rng: random.Random, smudge: str | None, title: str, author: str) -> bytes:
    """Make a clean PDF look like a mediocre office scan: raster, slight skew, noise, blur, JPEG.
    With smudge (text on the page), it becomes a fax-quality copy with an ink blot over that text."""
    buf = io.BytesIO()
    out = Canvas(buf, invariant=True)
    out.setTitle(title)
    out.setAuthor(author)
    out.setCreator("")
    dpi, noise, blur, quality = (110, 22, 0.9, 40) if smudge else (150, 14, 0.6, 55)
    with pdfium.PdfDocument(pdf) as doc:
        for page in doc:
            width, height = page.get_size()
            img = page.render(scale=dpi / 72).to_pil().convert("L")
            if smudge:
                arr = np.asarray(img).astype(np.float32)
                yy, xx = np.mgrid[0:img.height, 0:img.width]
                text = page.get_textpage()
                search = text.search(smudge)
                while (found := search.get_next()) is not None:  # (first character, count)
                    # The value's box: its characters' loose boxes (advance width, font ascent to descent)
                    boxes = [text.get_charbox(i, loose=True) for i in range(found[0], sum(found))]
                    left, bottom, right, top = zip(*boxes)  # points, from the bottom left
                    x0, y0, x1, y1 = (v * dpi / 72
                                      for v in (min(left), height - max(top), max(right), height - min(bottom)))
                    cx, cy = x0 + (x1 - x0) * 0.62, (y0 + y1) / 2  # covers the right part of the value
                    rx, ry = (x1 - x0) * 0.42, (y1 - y0) * 0.9
                    blot = np.exp(-(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2) ** 1.5)
                    arr = arr * (1 - 0.82 * blot) + 60 * 0.82 * blot
                img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
            img = img.rotate(rng.uniform(0.5, 1.5) * rng.choice([-1, 1]), fillcolor=255, resample=Image.BICUBIC)
            arr = np.asarray(img).astype(np.int16) + np.random.default_rng(rng.randint(0, 10**6)).normal(0, 14, (img.height, img.width)).astype(np.int16)
            img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.6))
            jpg = io.BytesIO()
            img.save(jpg, "JPEG", quality=55)
            out.setPageSize((width, height))
            out.drawImage(ImageReader(io.BytesIO(jpg.getvalue())), 0, 0, width, height)
            out.showPage()
    out.save()
    return buf.getvalue()


# ---------- output ----------


def write(data: dict, out: Path) -> None:
    if out.exists():
        shutil.rmtree(out)
    for sub in ("pdfs", "live", "tables"):
        (out / sub).mkdir(parents=True)
    vendors = {v["vendor_id"]: v for v in data["vendors"]}
    tables = {
        "vendors": [{k: v[k] for k in ("vendor_id", "name", "address", "tax_id", "bank_name", "routing_number",
                                       "bank_account", "payment_terms", "status")} for v in data["vendors"]],
        **{k: data[k] for k in ("purchase_orders", "po_lines", "goods_receipts", "payments")},
    }
    for name, rows in tables.items():
        with open(out / "tables" / f"{name}.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    expected = expected_exceptions(data)
    truth = {}
    for inv in data["invoices"]:
        fname = f"{inv.doc_id}_{inv.vendor_id}_{inv.invoice_number}.pdf"
        render(inv, vendors[inv.vendor_id], out / ("live" if inv.set == "live" else "pdfs") / fname)
        rec = asdict(inv)
        rec.update(file=fname, vendor_name=vendors[inv.vendor_id]["name"], invoice_date=inv.invoice_date.isoformat(),
                   due_date=inv.due_date.isoformat(), subtotal=inv.subtotal, tax=inv.tax, total=inv.total,
                   expected_exceptions=expected[inv.doc_id])
        for l in rec["lines"]:
            l["amount"] = round(l["qty"] * l["unit_price"], 2)
        truth[inv.doc_id] = rec
    (out / "ground_truth.json").write_text(json.dumps({"as_of": AS_OF.isoformat(), "invoices": truth}, indent=2))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--vendors", type=int, default=15, help=f"number of vendors (max {len(CATALOG)})")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", type=Path, default=DATA)
    args = ap.parse_args()
    data = build(min(args.vendors, len(CATALOG)), args.seed)
    write(data, args.out)

    invs = data["invoices"]
    exp = expected_exceptions(data)
    print(f"{len(data['vendors'])} vendors, {len(data['purchase_orders'])} POs, {len(data['payments'])} payments")
    for set_ in ("batch", "live"):
        group = [i for i in invs if i.set == set_]
        print(f"\n{set_}: {len(group)} invoices ({sum(i.scanned for i in group)} scanned)")
        for i in group:
            if exp[i.doc_id] or i.scanned:
                flags = ", ".join(f"{e['rule']} ${e['amount']:,.2f}" for e in exp[i.doc_id]) or "clean"
                print(f"  {i.doc_id} {i.vendor_id} {i.invoice_number:<11} {i.layout:<10} {'scanned ' if i.scanned else ''}{'smudged ' + i.smudge + ' ' if i.smudge else ''}{flags}")
    print(f"\nWrote {args.out}")


if __name__ == "__main__":
    main()
