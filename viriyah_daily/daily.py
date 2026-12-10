"""Daily Viriyah job: report PDF -> check against ERPNext -> cover sheet -> save policy numbers.

Usage (run on a PC that can reach erp.pmvbroker.com):

    python daily.py inspect                 # one-off: list Car Insurance fields -> erp_fields.txt
    python daily.py รายงาน.pdf               # check + cover sheet, NO writing to ERP (trial mode)
    python daily.py รายงาน.pdf --save        # same, then write policy numbers for matching rows
    python daily.py รายงาน.pdf --offline     # cover sheet only, without ERP

The bot password is asked each run and never stored.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

import cover_sheet
import reconcile as rc
import viriyah_report as vr
from erpnext_client import ERPNext, ERPNextError

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "config.json")

RED = PatternFill("solid", fgColor="F8CBAD")
YELLOW = PatternFill("solid", fgColor="FFF2CC")
GREEN = PatternFill("solid", fgColor="E2EFDA")
GREY = PatternFill("solid", fgColor="EDEDED")
BOLD = Font(bold=True)


def load_config() -> dict:
    if not os.path.exists(CONFIG):
        sys.exit(f"ไม่พบ {CONFIG} ให้คัดลอก config.example.json เป็น config.json แล้วกรอกข้อมูล")
    with open(CONFIG, encoding="utf-8") as fh:
        return json.load(fh)


def connect(cfg: dict) -> ERPNext:
    erp = ERPNext(cfg["erp_url"])
    pwd = getpass.getpass(f"รหัสผ่านของ {cfg['erp_user']}: ")
    erp.login(cfg["erp_user"], pwd)
    return erp


# --------------------------------------------------------------------------- inspect

def cmd_inspect(cfg: dict) -> None:
    erp = connect(cfg)
    try:
        meta = erp.get_meta(cfg["doctype"])
    finally:
        erp.logout()
    lines = [f"DocType: {meta.get('name')}  is_submittable={meta.get('is_submittable')}", ""]
    lines.append("fieldname\tlabel\tfieldtype\tallow_on_submit\toptions")
    for f in meta.get("fields", []):
        if f.get("fieldtype") in ("Section Break", "Column Break", "HTML"):
            continue
        lines.append("\t".join(str(f.get(k) or "") for k in
                               ("fieldname", "label", "fieldtype", "allow_on_submit", "options")))
    out = os.path.join(HERE, "erp_fields.txt")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    print(f"บันทึกรายชื่อช่องข้อมูล {len(lines) - 3} ช่อง -> {out}")
    print("ไฟล์นี้มีแค่ชื่อช่อง ไม่มีข้อมูลลูกค้า ส่งให้ Claude ได้")


# --------------------------------------------------------------------------- report

def write_check_sheet(wb: Workbook, results: list[rc.Result]) -> None:
    ws = wb.create_sheet("ผลตรวจเทียบ")
    head = ["ลำดับ", "สถานะ", "เลข PMV", "เอกสาร ERP", "เลขรับแจ้ง", "เลขกรมธรรม์ (ที่จะบันทึก)",
            "ชื่อ (วิริยะ)", "ชื่อ (ERP)", "ทะเบียน (วิริยะ)", "ทะเบียน (ERP)",
            "เลขตัวถัง (วิริยะ)", "เลขตัวถัง (ERP)", "เบี้ยสุทธิ (วิริยะ)", "เบี้ยสุทธิ (ERP)",
            "เบี้ยรวม (วิริยะ)", "เบี้ยรวม (ERP)", "ทุนประกัน (วิริยะ)", "ทุนประกัน (ERP)",
            "เริ่มคุ้มครอง (วิริยะ)", "เริ่มคุ้มครอง (ERP)", "สิ้นสุด (วิริยะ)", "สิ้นสุด (ERP)",
            "หมายเหตุ", "ผลการบันทึก"]
    ws.append(head)
    for c in ws[1]:
        c.font, c.fill = BOLD, GREY
        c.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
    pairs = ["insured_name", "plate", "chassis_no", "vol_net", "vol_gross",
             "sum_insured", "cover_start", "cover_end"]
    for res in sorted(results, key=lambda x: x.policy.policy_no):
        p = res.policy
        row = [p.seq_no, rc.STATUS_TH[res.status], res.pmv_no, res.erp_name, p.notify_no,
               rc.policy_for_erp(p.policy_no)]
        for f in pairs:
            row += [getattr(p, f), res.erp_values.get(f)]
        notes = [f"{rc.CHECKS.get(f, 'เลขกรมธรรม์ใน ERP')} ไม่ตรง" for f in res.diffs]
        notes += [f"{rc.CHECKS[f]} ไม่ตรง (ไม่บล็อก)" for f in res.warnings]
        row += ["; ".join(notes), getattr(res, "save_note", "")]
        ws.append(row)
        rr = ws.max_row
        ws.cell(rr, 2).fill = GREEN if res.status in (rc.OK, rc.ALREADY) else YELLOW
        for i, f in enumerate(pairs):
            if f in res.diffs:
                ws.cell(rr, 7 + 2 * i).fill = RED
                ws.cell(rr, 8 + 2 * i).fill = RED
            elif f in res.warnings:
                ws.cell(rr, 7 + 2 * i).fill = YELLOW
                ws.cell(rr, 8 + 2 * i).fill = YELLOW
    widths = [6, 30, 12, 15, 17, 18, 30, 30, 13, 13, 20, 20] + [13] * 10 + [36, 24]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = w
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = ws.dimensions


def save_policies(erp: ERPNext, cfg: dict, results: list[rc.Result]) -> None:
    todo = [r for r in results if r.write_ok]
    if not todo:
        print("ไม่มีรายการที่พร้อมบันทึก")
        return
    print(f"\nพร้อมบันทึกเลขกรมธรรม์ {len(todo)} รายการ (เฉพาะที่ข้อมูลตรงทุกช่อง)")
    if input("พิมพ์ YES เพื่อยืนยันการบันทึกเข้า ERP: ").strip() != "YES":
        print("ยกเลิก ไม่ได้บันทึกอะไร")
        return
    field = cfg["fields"]["policy_no"]
    for r in todo:
        value = rc.policy_for_erp(r.policy.policy_no)
        try:
            erp.update(cfg["doctype"], r.erp_name, {field: value})
            r.save_note = f"บันทึกแล้ว {datetime.now():%d/%m/%Y %H:%M}"
            print(f"  ✅ {r.pmv_no} {r.erp_name} <- {value}")
        except ERPNextError as e:
            r.save_note = f"บันทึกไม่สำเร็จ: {e}"
            print(f"  ❌ {r.pmv_no} {r.erp_name}: {e}")


def cmd_run(cfg: dict | None, pdf: str, save: bool, offline: bool) -> None:
    rep = vr.parse(pdf)
    print(f"อ่านรายงานได้ {len(rep.policies)} รายการ")
    for w in rep.warnings:
        print("⚠️", w)

    results: list[rc.Result] = []
    erp = None
    if not offline:
        missing = [k for k in ("notify_no", "pmv_no", "policy_no") if not cfg["fields"].get(k)]
        if missing:
            sys.exit(f"config.json ยังไม่ได้ใส่ fieldname ของ: {', '.join(missing)}")
        erp = connect(cfg)
        results = rc.reconcile(rep.policies, erp, cfg["doctype"], cfg["fields"])
        counts = {}
        for r in results:
            counts[r.status] = counts.get(r.status, 0) + 1
        for st, n in counts.items():
            print(f"  {rc.STATUS_TH[st]}: {n}")

    if save and erp:
        save_policies(erp, cfg, results)
    elif erp:
        n = sum(r.write_ok for r in results)
        print(f"\nโหมดทดลอง: มี {n} รายการที่จะบันทึกเลขกรมธรรม์ ถ้าสั่ง --save (ยังไม่ได้บันทึก)")
    if erp:
        erp.logout()

    wb = cover_sheet.build(rep, None, {r.policy.notify_no: r for r in results} if results else None)
    if results:
        write_check_sheet(wb, results)
    base = os.path.splitext(pdf)[0]
    out = f"{base}_ใบปะหน้าและผลตรวจ.xlsx"
    wb.save(out)
    print(f"\nไฟล์ผลลัพธ์: {out}")


def main() -> None:
    ap = argparse.ArgumentParser(description="งานรายวันวิริยะ: ตรวจเทียบ ERP + ใบปะหน้า + บันทึกเลขกรมธรรม์")
    ap.add_argument("pdf", help="ไฟล์รายงาน PDF ของวิริยะ หรือคำว่า inspect")
    ap.add_argument("--save", action="store_true", help="บันทึกเลขกรมธรรม์เข้า ERP (เฉพาะรายการที่ตรงทุกช่อง)")
    ap.add_argument("--offline", action="store_true", help="ไม่เชื่อมต่อ ERP ทำแค่ใบปะหน้า")
    a = ap.parse_args()
    try:
        if a.pdf == "inspect":
            cmd_inspect(load_config())
        else:
            cmd_run(None if a.offline else load_config(), a.pdf, a.save, a.offline)
    except ERPNextError as e:
        sys.exit(f"❌ {e}")


if __name__ == "__main__":
    main()
