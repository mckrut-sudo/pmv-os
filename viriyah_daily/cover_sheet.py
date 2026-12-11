"""Build PMV's daily cover sheet (ใบปะหน้ารายวัน) from a Viriyah report.

    python cover_sheet.py รายงาน.pdf [ใบปะหน้า.xlsx]

Layout follows the paper form: a date line, then columns
ลำดับ | เลขกรมธรรม์ | ชื่อ-สกุล | ทะเบียนรถ | เบี้ยสุทธิ | เบี้ยรวม,
25 rows per A4 page with a page subtotal, a grand total (รวมทั้งหมด) on the
last page, and the signature block underneath.
"""

from __future__ import annotations

import os
import re
import sys

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.pagebreak import Break

import viriyah_report as vr

ROWS_PER_PAGE = 25
FONT_NAME = "TH SarabunPSK"
SIGN_LINE = "ลงชื่อ" + "." * 45
SIGN_NAME = "(" + "." * 45 + ")"
SIGNER_ROLE = "ผู้รับมอบ/ตัวแทน"

THAI_MONTHS = ["", "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
               "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"]
NAME_PREFIXES = ("นางสาว", "นาง", "นาย", "คุณ", "บจ.", "หจก.", "บริษัท", "ห้างหุ้นส่วนจำกัด")


def policy_label(policy_no: str) -> str:
    """'69701/กธ/E15846-10' -> '69701-E15846-10' (as written on the cover sheet)."""
    return re.sub(r"/[^/]+/", "-", policy_no)


def name_label(name: str) -> str:
    """'นาย วันชัย คล้ายรักษ์' -> 'นายวันชัย คล้ายรักษ์'."""
    for p in NAME_PREFIXES:
        if name.startswith(p + " "):
            return p + name[len(p) + 1:]
    return name


def thai_date(be_ddmmyyyy: str) -> tuple[int, int, int]:
    d, m, y = (int(x) for x in be_ddmmyyyy.split("/"))
    return d, m, y


def build(rep: vr.Report, out_path: str, results: dict | None = None, wb: Workbook | None = None) -> Workbook:
    """Write the cover sheet. ``results`` maps notify_no -> reconcile.Result;
    when given, the PMV column is filled and rows needing manual work are
    highlighted."""
    rows = sorted(rep.policies, key=lambda p: p.policy_no)
    date_text = rep.header.get("วันที่ยืนยันกรมธรรม์_จาก") or (rows[0].confirm_date if rows else "")
    d, m, y = thai_date(date_text)

    own = wb is None
    wb = wb or Workbook()
    ws = wb.active if own else wb.create_sheet(index=0)
    ws.title = f"ใบปะหน้า {d:02d}-{m:02d}-{y}"
    widths = {"A": 7, "B": 15, "C": 24, "D": 42, "E": 17, "F": 16, "G": 16}
    for col, w in widths.items():
        ws.column_dimensions[col].width = w
    ncol = len(widths)

    thin = Side(style="thin")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    f_norm = Font(name=FONT_NAME, size=15)
    f_bold = Font(name=FONT_NAME, size=15, bold=True)
    center = Alignment(horizontal="center", vertical="center")
    right = Alignment(horizontal="right", vertical="center")
    name_align = Alignment(horizontal="left", vertical="center", indent=1, shrink_to_fit=True)
    money = "#,##0.00"
    flag = PatternFill("solid", fgColor="FFF2CC")
    heads = ["ลำดับ", "เลข PMV", "เลขกรมธรรม์", "ชื่อ-สกุล", "ทะเบียนรถ", "เบี้ยสุทธิ", "เบี้ยรวม"]

    pages = max(1, -(-len(rows) // ROWS_PER_PAGE))
    r = 1
    for page in range(pages):
        chunk = rows[page * ROWS_PER_PAGE:(page + 1) * ROWS_PER_PAGE]
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncol)
        c = ws.cell(r, 1, f"วันที่ {d} {THAI_MONTHS[m]} {y}")
        c.font, c.alignment = f_bold, center
        for col in range(1, ncol + 1):
            ws.cell(r, col).border = box
        r += 1
        for col, title in enumerate(heads, 1):
            c = ws.cell(r, col, title)
            c.font, c.alignment, c.border = f_bold, center, box
        r += 1
        first = r
        for i in range(ROWS_PER_PAGE):
            no = page * ROWS_PER_PAGE + i + 1
            p = chunk[i] if i < len(chunk) else None
            res = results.get(p.notify_no) if (p and results) else None
            if p:
                values = [no, res.pmv_no if res else None, policy_label(p.policy_no),
                          name_label(p.insured_name), p.plate, p.vol_net, p.vol_gross]
            else:
                values = [no] + [None] * (ncol - 1)
            for col, v in enumerate(values, 1):
                c = ws.cell(r, col, v)
                c.font, c.border = f_norm, box
                c.alignment = name_align if col == 4 else right if col >= 6 else center
                if col >= 6:
                    c.number_format = money
                if res is not None and not res.status in ("ok", "already"):
                    c.fill = flag
            ws.row_dimensions[r].height = 24
            r += 1
        last = r - 1
        # page subtotal
        for col, letter in ((6, "F"), (7, "G")):
            c = ws.cell(r, col, f"=SUM({letter}{first}:{letter}{last})")
            c.font, c.alignment, c.number_format, c.border = f_norm, right, money, box
        ws.cell(r, 5).border = box
        r += 1
        if page == pages - 1:
            ws.cell(r, 5, "รวมทั้งหมด").font = f_bold
            ws.cell(r, 5).alignment = center
            for col, attr in ((6, "vol_net"), (7, "vol_gross")):
                total = round(sum(getattr(p, attr) or 0 for p in rows), 2)
                c = ws.cell(r, col, total)
                c.font, c.alignment, c.number_format = f_bold, right, money
                c.border = Border(bottom=Side(style="double"))
            ws.cell(r, 5).border = Border(bottom=Side(style="double"))
            r += 3
            for text in (SIGN_LINE, SIGN_NAME, SIGNER_ROLE, f".....{d}..../.....{m}...../.....{str(y)[-2:]}......"):
                ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncol)
                c = ws.cell(r, 1, text)
                c.font, c.alignment = f_norm, center
                r += 1
        else:
            ws.row_breaks.append(Break(id=r))
            r += 1

    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.orientation = "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.page_margins.top = ws.page_margins.bottom = 0.5
    if out_path:
        wb.save(out_path)
    return wb


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    rep = vr.parse(argv[0])
    out = argv[1] if len(argv) > 1 else os.path.splitext(argv[0])[0] + "_ใบปะหน้า.xlsx"
    build(rep, out)
    print(f"ใบปะหน้า {len(rep.policies)} รายการ -> {out}")
    for w in rep.warnings:
        print("⚠️", w)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
