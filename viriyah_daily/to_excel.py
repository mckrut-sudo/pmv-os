"""Convert a Viriyah daily underwriting report PDF to Excel.

    python to_excel.py รายงาน.pdf [ผลลัพธ์.xlsx]
"""

from __future__ import annotations

import os
import sys
from dataclasses import asdict

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import viriyah_report as vr

MONEY = {"sum_insured", "vol_net", "vol_gross", "cmi_net", "cmi_gross"}
HEAD_FILL = PatternFill("solid", fgColor="DDEBF7")
BOLD = Font(bold=True)


def write_excel(rep: vr.Report, out_path: str) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "รายการกรมธรรม์"
    keys = list(vr.LABELS)
    ws.append([vr.LABELS[k] for k in keys])
    for cell in ws[1]:
        cell.font, cell.fill = BOLD, HEAD_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for p in rep.policies:
        d = asdict(p)
        ws.append([d[k] for k in keys])
    for i, k in enumerate(keys, start=1):
        col = get_column_letter(i)
        if k in MONEY:
            for c in ws[col][1:]:
                c.number_format = "#,##0.00"
        width = max(len(str(c.value or "")) for c in ws[col]) + 2
        ws.column_dimensions[col].width = min(max(width, 8), 45)
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = ws.dimensions

    # totals row
    n = len(rep.policies) + 1
    ws.append([])
    total_row = n + 2
    ws.cell(total_row, 1, "รวม").font = BOLD
    ws.cell(total_row, 2, f"{len(rep.policies)} ฉบับ").font = BOLD
    for i, k in enumerate(keys, start=1):
        if k in MONEY and k != "sum_insured":
            col = get_column_letter(i)
            c = ws.cell(total_row, i, f"=SUM({col}2:{col}{n})")
            c.number_format, c.font = "#,##0.00", BOLD

    s = wb.create_sheet("สรุปและผลตรวจ")
    s.column_dimensions["A"].width = 32
    s.column_dimensions["B"].width = 60
    s.append(["ข้อมูลรายงาน"])
    s["A1"].font = BOLD
    for k, v in rep.header.items():
        s.append([k.replace("_", " "), v])
    s.append([])
    s.append(["ยอดท้ายรายงาน (วิริยะ)", "อ่านได้จาก PDF"])
    s.cell(s.max_row, 1).font = BOLD
    count = len(rep.policies)
    s.append(["จำนวนฉบับ", f"{rep.totals.get('จำนวนฉบับ', '-')} / อ่านได้ {count}"])
    for key, attr in (("เบี้ยสุทธิ_สมัครใจ", "vol_net"), ("เบี้ยรวม_สมัครใจ", "vol_gross")):
        got = round(sum(getattr(p, attr) or 0 for p in rep.policies), 2)
        want = rep.totals.get(key)
        s.append([vr.LABELS[attr], f"{want:,.2f} / อ่านได้ {got:,.2f}" if want is not None else f"อ่านได้ {got:,.2f}"])
    s.append([])
    s.append(["ผลตรวจ"])
    s.cell(s.max_row, 1).font = BOLD
    if rep.warnings:
        for w in rep.warnings:
            s.append(["⚠️", w])
    else:
        s.append(["✅", "อ่านครบทุกรายการ จำนวนฉบับและยอดเบี้ยตรงกับท้ายรายงาน"])
    wb.save(out_path)


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    pdf_path = argv[0]
    out = argv[1] if len(argv) > 1 else os.path.splitext(pdf_path)[0] + ".xlsx"
    rep = vr.parse(pdf_path)
    write_excel(rep, out)
    print(f"อ่านได้ {len(rep.policies)} รายการ -> {out}")
    for w in rep.warnings:
        print("⚠️", w)
    if not rep.warnings:
        print("✅ จำนวนฉบับและยอดเบี้ยตรงกับท้ายรายงาน")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
