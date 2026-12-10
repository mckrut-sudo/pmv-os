"""Compare Viriyah report rows with PMV's Car Insurance applications in ERPNext.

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

STATUS_TH = {
    OK: "✅ ตรงกัน พร้อมบันทึกเลขกรมธรรม์",
    ALREADY: "✅ ตรงกัน มีเลขกรมธรรม์ใน ERP แล้ว",
    MISMATCH: "⚠️ ข้อมูลไม่ตรง ทำแมนนวล",
    NOT_FOUND: "❓ ไม่พบใบคำขอใน ERP",
    MULTIPLE: "❓ พบใบคำขอมากกว่า 1 ใบ",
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

def compare(p: Policy, candidates: list[dict], fmap: dict) -> Result:
    """candidates: ERP rows found for this notify number (keys = ERP fieldnames)."""
    if not candidates:
        return Result(p, NOT_FOUND)
    if len(candidates) > 1:
        r = Result(p, MULTIPLE)
        r.pmv_no = ", ".join(str(c.get(fmap["pmv_no"]) or "") for c in candidates)
        return r

    row = candidates[0]
    res = Result(p, OK, erp_name=row.get("name", ""),
                 pmv_no=str(row.get(fmap["pmv_no"]) or ""),
                 erp_policy_no=str(row.get(fmap["policy_no"]) or "").strip())
    for f in CHECKS:
        fn = fmap.get(f)
        if not fn:
            continue
        erp_val = row.get(fn)
        res.erp_values[f] = erp_val
        rep_val = getattr(p, f)
        if not same(f, rep_val, erp_val):
            (res.diffs if f in BLOCKING else res.warnings)[f] = (rep_val, erp_val)

    want = policy_for_erp(p.policy_no)
    if res.erp_policy_no:
        if res.erp_policy_no.replace(" ", "") == want:
            res.status = ALREADY if not res.diffs else MISMATCH
        else:
            res.diffs["policy_no"] = (want, res.erp_policy_no)
            res.status = MISMATCH
    elif res.diffs:
        res.status = MISMATCH
    return res


def reconcile(policies: list[Policy], erp, doctype: str, fmap: dict) -> list[Result]:
    fields = ["name"] + sorted({v for v in fmap.values() if v})
    out = []
    for p in policies:
        key = notify_key(p.notify_no)
        rows = erp.find(doctype, [[doctype, fmap["notify_no"], "=", key]], fields)
        if not rows:  # some staff may type the full number, e.g. 69701/รย/E16299
            rows = erp.find(doctype, [[doctype, fmap["notify_no"], "like", f"%{key}"]], fields)
            rows = [r for r in rows if notify_key(str(r.get(fmap["notify_no"]) or "")) == key]
        out.append(compare(p, rows, fmap))
    return out
