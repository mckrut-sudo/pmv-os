"""Compare Viriyah report rows with PMV's Car Insurance applications in ERPNext.

Two steps, run at different times from the same kind of report:
1. ลงเลขรับแจ้ง (report filtered by วันที่รับแจ้ง): find the application by
   chassis number among those whose notify field is still empty, check it,
   and write only the short notify number (E16299).
2. ลงเลขกรมธรรม์ (report filtered by วันที่ยืนยันกรมธรรม์): rules below.

Rules agreed with PMV:
- Match on เลขที่รับแจ้ง: report '69701/รย/E16299' <-> ERP 'E16299'.
- Name, plate and chassis must match. Plates match when the letters and
  digits match, ignoring dashes and spaces ('82-8757 สฎ' == '82 8757 สฎ').
- Premiums (net / gross) must match too.
- Only fully matching rows get the policy number written to ERP.
  Everything else is highlighted for manual work.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from viriyah_report import Policy, be_short_to_date

# Status codes
OK = "ok"                    # all checks pass -> policy number will be written
ALREADY = "already"          # ERP already has this same policy number
MISMATCH = "mismatch"        # some field differs -> manual
NOT_FOUND = "not_found"      # no application with this notify number
MULTIPLE = "multiple"        # more than one application -> manual
NO_POLICY = "no_policy"      # Viriyah has not issued the policy number yet

STATUS_TH = {
    OK: "✅ ตรงกัน พร้อมบันทึก",
    ALREADY: "✅ ตรงกัน มีข้อมูลนี้ใน ERP แล้ว",
    MISMATCH: "⚠️ ข้อมูลไม่ตรง ทำแมนนวล",
    NOT_FOUND: "❓ ไม่พบใบคำขอใน ERP",
    MULTIPLE: "❓ พบใบคำขอมากกว่า 1 ใบ",
    NO_POLICY: "⏳ ยังไม่ออกกรมธรรม์ ข้าม",
}

# field -> Thai label; BLOCKING fields stop the policy number from being written
CHECKS = {
    "insured_name": "ชื่อผู้เอาประกัน",
    "plate": "ทะเบียนรถ",
    "chassis_no": "เลขตัวถัง",
    "vol_net": "เบี้ยสุทธิ",
    "vol_gross": "เบี้ยรวม",
    "sum_insured": "ทุนประกัน",
    "cover_start": "วันเริ่มคุ้มครอง",
    "cover_end": "วันสิ้นสุดคุ้มครอง",
}
BLOCKING = {"insured_name", "plate", "chassis_no", "vol_net", "vol_gross"}


@dataclass
class Result:
    policy: Policy
    status: str
    erp_name: str = ""             # ERP document id, e.g. PMV2612-0324
    pmv_no: str = ""               # ลำดับที่, e.g. P281/9366
    erp_policy_no: str = ""
    erp_notify_no: str = ""
    write_field: str = ""          # key in fmap to write: "policy_no" or "notify_no"
    write_value: str = ""
    note: str = ""
    save_note: str = ""
    erp_values: dict = field(default_factory=dict)
    diffs: dict = field(default_factory=dict)      # field -> (report, erp)
    warnings: dict = field(default_factory=dict)   # non-blocking differences

    @property
    def write_ok(self) -> bool:
        return self.status == OK


# --------------------------------------------------------------------------- normalise

def notify_key(notify_no: str) -> str:
    """'69701/รย/E16299' -> 'E16299'."""
    return notify_no.strip().split("/")[-1].upper()


def policy_for_erp(policy_no: str) -> str:
    """'69701/กธ/E15770-10' -> '69701-E15770-10'."""
    return re.sub(r"/[^/]+/", "-", policy_no.strip())


_NAME_REPL = [
    (r"^น\.ส\.", "นางสาว"),
    (r"^ห้างหุ้นส่วนจำกัด", "หจก."),
    (r"^บริษัท\s*(.*?)\s*จำกัด\s*(\(มหาชน\))?$", r"บจ.\1\2"),
    (r"^บริษัท", "บจ."),
]


def norm_name(s: str) -> str:
    s = " ".join(str(s or "").split())
    for pat, rep in _NAME_REPL:
        s = re.sub(pat, rep, s)
    return re.sub(r"[\s.]", "", s)


def norm_plate(s: str) -> str:
    return re.sub(r"[\s\-.]", "", str(s or ""))


def norm_chassis(s: str) -> str:
    return re.sub(r"[\s\-]", "", str(s or "")).upper()


def to_float(v) -> float | None:
    if v in (None, "", "-"):
        return None
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return None


def to_date(v) -> date | None:
    """ERP gives 'YYYY-MM-DD' (or 'DD-MM-YYYY'); report gives 'DD/MM/25xx'."""
    if not v:
        return None
    if isinstance(v, date):
        return v
    s = str(v).strip()[:10]
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        y = int(m[1])
        return date(y - 543 if y > 2400 else y, int(m[2]), int(m[3]))
    m = re.fullmatch(r"(\d{1,2})[-/](\d{1,2})[-/](\d{4})", s)
    if m:
        y = int(m[3])
        return date(y - 543 if y > 2400 else y, int(m[2]), int(m[1]))
    return be_short_to_date(s)


def same(field_name: str, report_val, erp_val) -> bool:
    if field_name == "insured_name":
        return norm_name(report_val) == norm_name(erp_val)
    if field_name == "plate":
        return norm_plate(report_val) == norm_plate(erp_val)
    if field_name == "chassis_no":
        return norm_chassis(report_val) == norm_chassis(erp_val)
    if field_name in ("vol_net", "vol_gross", "sum_insured"):
        a, b = to_float(report_val), to_float(erp_val)
        if a is None and b in (None, 0.0):
            return True
        return a is not None and b is not None and abs(a - b) < 0.005
    if field_name in ("cover_start", "cover_end"):
        return to_date(report_val) == to_date(erp_val)
    return str(report_val).strip() == str(erp_val).strip()


# --------------------------------------------------------------------------- compare

# Fields read from ERP only to screen candidates (not compared with the report)
SCREEN_FIELDS = ("supplier", "cancel")
CANCELLED = {"ยกเลิก", "ถอน", "ยกเลิกใบคำขอ"}
SUPPLIER_MATCH = "วิริยะ"   # applications must be with Viriyah


def fieldnames(fmap: dict) -> list[str]:
    """All ERP fieldnames to fetch (a mapping may be a list of fields)."""
    out = {"name"}
    for v in fmap.values():
        if isinstance(v, (list, tuple)):
            out.update(x for x in v if x)
        elif v:
            out.add(v)
    return sorted(out)


def erp_value(row: dict, key: str, fmap: dict):
    """Value of a logical field. A list mapping means: for the name, join the
    parts (คำนำหน้า + ชื่อ + นามสกุล); otherwise take the first non-empty one
    (ทะเบียน: license_plate, then license_plate2)."""
    fn = fmap.get(key)
    if isinstance(fn, (list, tuple)):
        vals = [str(row.get(f) or "").strip() for f in fn]
        if key == "insured_name":
            return " ".join(v for v in vals if v)
        return next((v for v in vals if v), "")
    return row.get(fn) if fn else None


def screen(rows: list[dict], fmap: dict) -> tuple[list[dict], str]:
    """Drop cancelled applications and those with another insurer.
    Returns the remaining rows and a note explaining what was dropped."""
    notes, kept = [], []
    for r in rows:
        cancel = str(erp_value(r, "cancel", fmap) or "").strip()
        supplier = str(erp_value(r, "supplier", fmap) or "")
        label = r.get(fmap.get("pmv_no")) or r.get("name")
        if cancel in CANCELLED:
            notes.append(f"{label} ถูก{cancel}")
        elif fmap.get("supplier") and SUPPLIER_MATCH not in supplier:
            notes.append(f"{label} เป็นของบริษัท {supplier or '(ว่าง)'}")
        else:
            kept.append(r)
    return kept, ("ไม่นับ: " + ", ".join(notes)) if notes else ""


def _fill(res: Result, p: Policy, row: dict, fmap: dict) -> None:
    """Compare every configured field of one ERP row with the report row."""
    res.erp_name = row.get("name", "")
    res.pmv_no = str(row.get(fmap["pmv_no"]) or "")
    res.erp_policy_no = str(row.get(fmap["policy_no"]) or "").strip()
    res.erp_notify_no = str(row.get(fmap["notify_no"]) or "").strip()
    for f in CHECKS:
        if not fmap.get(f):
            continue
        erp_val = erp_value(row, f, fmap)
        res.erp_values[f] = erp_val
        rep_val = getattr(p, f)
        if not same(f, rep_val, erp_val):
            (res.diffs if f in BLOCKING else res.warnings)[f] = (rep_val, erp_val)


def _multiple(p: Policy, rows: list[dict], fmap: dict) -> Result:
    r = Result(p, MULTIPLE)
    r.pmv_no = ", ".join(str(c.get(fmap["pmv_no"]) or "") for c in rows)
    return r


# --------------------------------------------------------------------------- step 2: policy number

def compare(p: Policy, candidates: list[dict], fmap: dict) -> Result:
    """candidates: ERP rows found for this notify number (keys = ERP fieldnames)."""
    if not p.policy_no:
        return Result(p, NO_POLICY)
    if not candidates:
        return Result(p, NOT_FOUND)
    if len(candidates) > 1:
        return _multiple(p, candidates, fmap)

    res = Result(p, OK)
    _fill(res, p, candidates[0], fmap)
    res.write_field, res.write_value = "policy_no", policy_for_erp(p.policy_no)
    if res.erp_policy_no:
        if res.erp_policy_no.replace(" ", "") == res.write_value:
            res.status = ALREADY if not res.diffs else MISMATCH
        else:
            res.diffs["policy_no"] = (res.write_value, res.erp_policy_no)
            res.status = MISMATCH
    elif res.diffs:
        res.status = MISMATCH
    return res


def reconcile(policies: list[Policy], erp, doctype: str, fmap: dict) -> list[Result]:
    fields = fieldnames(fmap)
    out = []
    for p in policies:
        key = notify_key(p.notify_no)
        rows = erp.find(doctype, [[doctype, fmap["notify_no"], "=", key]], fields)
        if not rows:  # some staff may type the full number, e.g. 69701/รย/E16299
            rows = erp.find(doctype, [[doctype, fmap["notify_no"], "like", f"%{key}"]], fields)
            rows = [r for r in rows if notify_key(str(r.get(fmap["notify_no"]) or "")) == key]
        rows, note = screen(rows, fmap)
        res = compare(p, rows, fmap)
        res.note = "; ".join(x for x in (res.note, note) if x)
        out.append(res)
    return out


# --------------------------------------------------------------------------- step 1: notify number

def compare_notify(p: Policy, candidates: list[dict], fmap: dict) -> Result:
    """candidates: ERP rows with the same chassis number.

    Only applications whose notify field is still empty may receive the
    number; older applications for the same car (renewals) are ignored.
    """
    key = notify_key(p.notify_no)
    nf = fmap["notify_no"]
    done = [r for r in candidates if notify_key(str(r.get(nf) or "")) == key]
    empty = [r for r in candidates if not str(r.get(nf) or "").strip()]

    if done:
        res = Result(p, ALREADY)
        _fill(res, p, done[0], fmap)
        res.write_field, res.write_value = "notify_no", key
        if res.diffs:
            res.status = MISMATCH
        return res
    if not empty:
        res = Result(p, NOT_FOUND)
        if candidates:  # same car, but every application already has another number
            res.note = "เลขตัวถังนี้มีใบคำขอที่ลงเลขรับแจ้งอื่นไว้แล้ว: " + ", ".join(
                f"{r.get(fmap['pmv_no']) or r.get('name')} ({r.get(nf)})" for r in candidates)
        return res
    if len(empty) > 1:
        # several open applications for one car: keep the one whose cover start matches
        start = fmap.get("cover_start")
        same_start = [r for r in empty if start and same("cover_start", p.cover_start, r.get(start))]
        if len(same_start) != 1:
            return _multiple(p, empty, fmap)
        empty = same_start

    res = Result(p, OK)
    _fill(res, p, empty[0], fmap)
    res.write_field, res.write_value = "notify_no", key
    if res.diffs:
        res.status = MISMATCH
    return res


def reconcile_notify(policies: list[Policy], erp, doctype: str, fmap: dict) -> list[Result]:
    fields = fieldnames(fmap)
    cf = fmap["chassis_no"]
    out = []
    for p in policies:
        chassis = norm_chassis(p.chassis_no)
        rows = erp.find(doctype, [[doctype, cf, "=", chassis]], fields, limit=50)
        if not rows:  # tolerate spaces/dashes or lower case typed in ERP
            rows = erp.find(doctype, [[doctype, cf, "like", f"%{chassis[-8:]}%"]], fields, limit=50)
            rows = [r for r in rows if norm_chassis(r.get(cf)) == chassis]
        rows, note = screen(rows, fmap)
        res = compare_notify(p, rows, fmap)
        res.note = "; ".join(x for x in (res.note, note) if x)
        out.append(res)
    return out
