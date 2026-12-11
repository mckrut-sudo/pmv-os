"""Daily Viriyah jobs, shared by the command line and the window (app.py).

Two steps, run at different times:
  notify  ลงเลขรับแจ้ง   report by วันที่รับแจ้ง        -> write notify number (E16299)
  policy  ลงเลขกรมธรรม์  report by วันที่ยืนยันกรมธรรม์  -> cover sheet + write policy number

Command line (on a PC that can reach erp.pmvbroker.com):
    python daily.py inspect
    python daily.py notify รายงาน.pdf [--save]
    python daily.py policy รายงาน.pdf [--save | --offline]

Without --save nothing is written to ERP (trial mode). The command line asks
the bot password each run; the window (app.py) can remember it in Windows
Credential Manager.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from datetime import datetime
from typing import Callable

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

import cover_sheet
import reconcile as rc
import viriyah_report as vr
from erpnext_client import ERPNext, ERPNextError

# config.json sits next to the .exe (or next to this file when run as a script)
APP_DIR = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
CONFIG = os.path.join(APP_DIR, "config.json")

STEPS = {
    "notify": {"title": "ลงเลขรับแจ้ง", "field": "notify_no", "label": "เลขรับแจ้ง"},
    "policy": {"title": "ลงเลขกรมธรรม์", "field": "policy_no", "label": "เลขกรมธรรม์"},
}
NEEDED_FIELDS = ("notify_no", "pmv_no", "policy_no", "chassis_no")

# Car Insurance fieldnames in PMV's ERPNext 7.2 (from erp_fields.txt, 10/12/2569)
DEFAULT_FIELDS = {
    "notify_no": "confirm_no",          # เลขที่รับแจ้ง
    "pmv_no": "receipt_no",             # ลำดับที่ (เลข PMV)
    "policy_no": "policy_number",       # เลขที่กรมธรรม์
    "insured_name": ["prefix_name", "insured_name", "last_name"],
    "plate": ["license_plate", "license_plate2"],
    "chassis_no": "chassis_no",
    "sum_insured": "damage_car",        # ความเสียหายต่อรถยนต์
    "vol_net": "in_net",                # เบี้ยสุทธิ
    "vol_gross": "in_total",            # รวมเบี้ยประกัน
    "cover_start": "posting_date",      # วันที่เริ่ม
    "cover_end": "ext_date",            # วันที่หมดอายุ
    "supplier": "supplier",             # บริษัท (ต้องเป็นวิริยะ)
    "cancel": "cancel",                 # ยกเลิก / ถอน
}
DEFAULT_CONFIG = {
    "erp_url": "https://erp.pmvbroker.com",
    "erp_user": "",
    "doctype": "Car Insurance",
    "fields": DEFAULT_FIELDS,
}

RED = PatternFill("solid", fgColor="F8CBAD")
YELLOW = PatternFill("solid", fgColor="FFF2CC")
GREEN = PatternFill("solid", fgColor="E2EFDA")
GREY = PatternFill("solid", fgColor="EDEDED")
BOLD = Font(bold=True)


# --------------------------------------------------------------------------- config / login

def load_config() -> dict:
    if not os.path.exists(CONFIG):
        raise ERPNextError(f"ไม่พบไฟล์ตั้งค่า {CONFIG}")
    with open(CONFIG, encoding="utf-8") as fh:
        cfg = json.load(fh)
    # Fill anything left empty with the built-in mapping
    fields = dict(DEFAULT_FIELDS)
    fields.update({k: v for k, v in (cfg.get("fields") or {}).items() if v})
    cfg["fields"] = fields
    for k in ("erp_url", "doctype"):
        cfg[k] = cfg.get(k) or DEFAULT_CONFIG[k]
    return cfg


def save_config(cfg: dict) -> None:
    with open(CONFIG, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)


def check_fields(cfg: dict) -> None:
    missing = [k for k in NEEDED_FIELDS if not cfg.get("fields", {}).get(k)]
    if missing:
        raise ERPNextError("ไฟล์ตั้งค่ายังไม่ได้ใส่ชื่อช่องข้อมูล (fieldname) ของ: " + ", ".join(missing))


def connect(cfg: dict, password: str) -> ERPNext:
    erp = ERPNext(cfg["erp_url"])
    erp.login(cfg["erp_user"], password)
    return erp


# --------------------------------------------------------------------------- inspect

def inspect(erp: ERPNext, cfg: dict) -> tuple[list[str], str | None]:
    """Check that every ERP field the program uses still exists.
    Returns (missing fieldnames, erp_fields.txt path); the file is written
    only when something is missing, so it can be sent for fixing."""
    meta = erp.get_meta(cfg["doctype"])
    have = {f.get("fieldname") for f in meta.get("fields", [])}
    missing = [f for f in rc.fieldnames(cfg["fields"]) if f != "name" and f not in have]
    if not missing:
        return [], None
    lines = [f"DocType: {meta.get('name')}  is_submittable={meta.get('is_submittable')}", "",
             "fieldname\tlabel\tfieldtype\tallow_on_submit\toptions"]
    for f in meta.get("fields", []):
        if f.get("fieldtype") in ("Section Break", "Column Break", "HTML"):
            continue
        lines.append("\t".join(str(f.get(k) or "") for k in
                               ("fieldname", "label", "fieldtype", "allow_on_submit", "options")))
    out = os.path.join(APP_DIR, "erp_fields.txt")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    return missing, out


# --------------------------------------------------------------------------- run a step

def check(step: str, pdf: str, erp: ERPNext | None, cfg: dict | None):
    """Read the report and compare with ERP. Writes nothing to ERP."""
    rep = vr.parse(pdf)
    results: list[rc.Result] = []
    if erp is not None:
        check_fields(cfg)
        fn = rc.reconcile_notify if step == "notify" else rc.reconcile
        results = fn(rep.policies, erp, cfg["doctype"], cfg["fields"])
    return rep, results


def summary(results: list[rc.Result]) -> list[str]:
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    return [f"{rc.STATUS_TH[k]}: {n}" for k, n in counts.items()]


def save(erp: ERPNext, cfg: dict, results: list[rc.Result],
         log: Callable[[str], None] = print) -> int:
    """Write the notify or policy number for rows whose status is OK."""
    n = 0
    for r in results:
        if not r.write_ok:
            continue
        field = cfg["fields"][r.write_field]
        try:
            erp.update(cfg["doctype"], r.erp_name, {field: r.write_value})
            r.save_note = f"บันทึกแล้ว {datetime.now():%d/%m/%Y %H:%M}"
            n += 1
            log(f"  ✅ {r.pmv_no} ({r.erp_name}) <- {r.write_value}")
        except ERPNextError as e:
            r.save_note = f"บันทึกไม่สำเร็จ: {e}"
            log(f"  ❌ {r.pmv_no} ({r.erp_name}): {e}")
    return n


OUT_TITLE = "รายการตรวจสอบรับประกัน"


def report_date(step: str, rep: vr.Report) -> str:
    """Report date as '09-12-2569': confirm date (policy step) or notify date."""
    if step == "policy":
        d = rep.header.get("วันที่ยืนยันกรมธรรม์_จาก") or next(
            (p.confirm_date for p in rep.policies if p.confirm_date), "")
    else:
        d = rep.header.get("วันที่รับแจ้ง_จาก") or next(
            (p.notify_date for p in rep.policies if p.notify_date), "")
    if not d:
        now = datetime.now()
        d = f"{now.day:02d}/{now.month:02d}/{now.year + 543}"
    return d.replace("/", "-")


def output_path(step: str, pdf: str, rep: vr.Report, saved: bool = False) -> str:
    """Folder of the PDF / รายการตรวจสอบรับประกัน_<step>_<date>[_บันทึกแล้ว].xlsx,
    adding (2), (3) ... instead of overwriting an existing file."""
    base = f"{OUT_TITLE}_{STEPS[step]['title']}_{report_date(step, rep)}"
    if saved:
        base += "_บันทึกแล้ว"
    folder = os.path.dirname(os.path.abspath(pdf))
    out = os.path.join(folder, base + ".xlsx")
    n = 2
    while os.path.exists(out):
        out = os.path.join(folder, f"{base} ({n}).xlsx")
        n += 1
    return out


def write_output(step: str, pdf: str, rep: vr.Report, results: list[rc.Result], saved: bool = False) -> str:
    """Excel: cover sheet (policy step) + check sheet. Returns the file path."""
    by_notify = {r.policy.notify_no: r for r in results}
    if step == "policy":
        issued = vr.Report(rep.header, [p for p in rep.policies if p.policy_no], rep.totals, rep.warnings)
        wb = cover_sheet.build(issued, None, by_notify or None)
    else:
        wb = Workbook()
        wb.remove(wb.active)
    if results:
        write_check_sheet(wb, step, results)
    if not wb.sheetnames:
        wb.create_sheet("ว่าง")
    out = output_path(step, pdf, rep, saved)
    wb.save(out)
    return out


MONEY = ("vol_net", "vol_gross", "sum_insured")


def money(v):
    """Round to 2 decimals for display; leave text such as '-' alone."""
    x = rc.to_float(v)
    return round(x, 2) if x is not None else v


def write_check_sheet(wb: Workbook, step: str, results: list[rc.Result]) -> None:
    ws = wb.create_sheet("ผลตรวจเทียบ")
    label = STEPS[step]["label"]
    head = ["ลำดับ", "สถานะ", "เลข PMV", "เอกสาร ERP", "เลขรับแจ้ง (วิริยะ)", "เลขกรมธรรม์ (วิริยะ)",
            f"{label} ที่จะบันทึก",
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
    first_pair_col = 8
    for res in sorted(results, key=lambda x: x.policy.seq_no):
        p = res.policy
        row = [p.seq_no, rc.STATUS_TH[res.status], res.pmv_no, res.erp_name, p.notify_no,
               p.policy_no, res.write_value if res.status == rc.OK else ""]
        for f in pairs:
            a, b = getattr(p, f), res.erp_values.get(f)
            if f in MONEY:  # ERP keeps long decimals (14499.757009): show 2 decimals
                a, b = money(a), money(b)
            row += [a, b]
        notes = [f"{rc.CHECKS.get(f, 'เลขกรมธรรม์ใน ERP')} ไม่ตรง" for f in res.diffs]
        notes += [f"{rc.CHECKS[f]} ไม่ตรง (ไม่บล็อก)" for f in res.warnings]
        if res.note:
            notes.append(res.note)
        if p.sum_insured is None and res.status not in (rc.NOT_FOUND, rc.NO_POLICY):
            notes.append("ทุนประกัน: วิริยะไม่ระบุ กรอกเองใน ERP")
        row += ["; ".join(notes), res.save_note]
        ws.append(row)
        rr = ws.max_row
        ws.cell(rr, 2).fill = GREEN if res.status in (rc.OK, rc.ALREADY) else YELLOW
        for i, f in enumerate(pairs):
            if f in MONEY:
                ws.cell(rr, first_pair_col + 2 * i).number_format = "#,##0.00"
                ws.cell(rr, first_pair_col + 1 + 2 * i).number_format = "#,##0.00"
            fill = RED if f in res.diffs else YELLOW if f in res.warnings else None
            if fill:
                ws.cell(rr, first_pair_col + 2 * i).fill = fill
                ws.cell(rr, first_pair_col + 1 + 2 * i).fill = fill
    widths = [6, 30, 12, 15, 17, 19, 17, 30, 30, 13, 13, 20, 20] + [13] * 10 + [40, 24]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = w
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = ws.dimensions


# --------------------------------------------------------------------------- command line

def main() -> None:
    ap = argparse.ArgumentParser(description="งานรายวันวิริยะ")
    ap.add_argument("step", choices=["inspect", "notify", "policy"])
    ap.add_argument("pdf", nargs="?")
    ap.add_argument("--save", action="store_true", help="บันทึกเข้า ERP เฉพาะรายการที่ตรงทุกช่อง")
    ap.add_argument("--offline", action="store_true", help="(policy) ทำแค่ใบปะหน้า ไม่เชื่อมต่อ ERP")
    a = ap.parse_args()
    try:
        cfg = None if a.offline else load_config()
        erp = None
        if cfg:
            erp = connect(cfg, getpass.getpass(f"รหัสผ่านของ {cfg['erp_user']}: "))
        if a.step == "inspect":
            missing, out = inspect(erp, cfg)
            print("✅ เชื่อมต่อได้ ช่องข้อมูลครบ" if not missing else
                  f"❌ ไม่พบช่อง: {', '.join(missing)}\nบันทึกรายชื่อช่องข้อมูล -> {out}")
            return
        if not a.pdf:
            sys.exit("ต้องระบุไฟล์ PDF")
        rep, results = check(a.step, a.pdf, erp, cfg)
        print(f"อ่านรายงานได้ {len(rep.policies)} รายการ")
        for w in rep.warnings:
            print("⚠️", w)
        for line in summary(results):
            print(" ", line)
        ready = sum(r.write_ok for r in results)
        saved = False
        if a.save and ready:
            if input(f"บันทึก{STEPS[a.step]['label']} {ready} รายการ พิมพ์ YES เพื่อยืนยัน: ").strip() == "YES":
                save(erp, cfg, results)
                saved = True
            else:
                print("ยกเลิก ไม่ได้บันทึกอะไร")
        elif erp:
            print(f"โหมดทดลอง: พร้อมบันทึก {ready} รายการ (ยังไม่ได้บันทึก)")
        print("ไฟล์ผลลัพธ์:", write_output(a.step, a.pdf, rep, results, saved))
        if erp:
            erp.logout()
    except ERPNextError as e:
        sys.exit(f"❌ {e}")


if __name__ == "__main__":
    main()
