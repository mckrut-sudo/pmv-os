"""Read Viriyah's daily voluntary motor underwriting report (PDF) into rows.

Report title: "รายงานการรับประกันภัยรถยนต์". Each policy takes two printed lines:

  line 1: ลำดับ | เลขรับแจ้ง | วันที่รับแจ้ง | ชื่อผู้เอาประกันภัย | รหัสรถ/ประเภท |
          เลขตัวถัง | เบี้ยสุทธิ(สมัครใจ) | เบี้ยสุทธิ(บังคับ) | PD | ผู้แจ้งงาน | สถานะ
  line 2: เลขที่กรมธรรม์ | วันที่ยืนยัน กธ. | เลขที่ใบรับฝาก | เริ่มต้น - สิ้นสุด | ยี่ห้อ |
          ทะเบียนรถ | ทุนประกัน | เบี้ยรวม(สมัครใจ) | เบี้ยรวม(บังคับ)

A long notifier name can wrap onto a short third line between policies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from datetime import date

import pdfplumber

import thai_font_fix

thai_font_fix.install()

# Column boundaries on the page, in PDF points (left edge of each column).
COLUMNS = [
    ("seq", 0),
    ("a", 70),        # เลขรับแจ้ง / เลขที่กรมธรรม์
    ("b", 160),       # วันที่รับแจ้ง / วันที่ยืนยัน กธ.
    ("c", 210),       # ชื่อผู้เอาประกัน / เลขที่ใบรับฝาก
    ("c2", 285),      # (line 2) วันที่คุ้มครอง
    ("d", 380),       # รหัสรถ/ประเภท / ยี่ห้อ
    ("e", 445),       # เลขตัวถัง / ทะเบียนรถ
    ("f", 515),       # (line 2) ทุนประกัน
    ("g", 578),       # สมัครใจ เบี้ยสุทธิ / เบี้ยรวม
    ("h", 655),       # บังคับ เบี้ยสุทธิ / เบี้ยรวม
    ("pd", 695),      # PD
    ("j", 718),       # ผู้แจ้งงาน
    ("k", 770),       # สถานะ
]
LINE1_MERGE = {"c2": "c", "f": "e"}  # on line 1 the name / chassis may run on

RE_NOTIFY = re.compile(r"^\d+/รย/\S+$")
RE_POLICY = re.compile(r"^\d+/กธ/\S+$")
RE_RECEIPT = re.compile(r"^\d+E\d+$")   # เลขที่ใบรับฝาก, e.g. 69701E16299
RE_FOOTER_TOTAL = re.compile(r"รวมทั้งสิ้น")


@dataclass
class Policy:
    seq_no: int
    notify_no: str = ""
    policy_no: str = ""
    notify_date: str = ""
    confirm_date: str = ""
    insured_name: str = ""
    receipt_no: str = ""
    cover_start: str = ""
    cover_end: str = ""
    vehicle_code: str = ""
    cover_class: str = ""
    brand: str = ""
    chassis_no: str = ""
    plate: str = ""
    sum_insured: float | None = None
    vol_net: float | None = None
    vol_gross: float | None = None
    cmi_net: float | None = None
    cmi_gross: float | None = None
    pd: str = ""
    notifier: str = ""
    status: str = ""
    page: int = 0


# Thai column labels, in output order.
LABELS = {
    "seq_no": "ลำดับ",
    "notify_no": "เลขรับแจ้ง",
    "policy_no": "เลขที่กรมธรรม์",
    "notify_date": "วันที่รับแจ้ง",
    "confirm_date": "วันที่ยืนยันกธ",
    "insured_name": "ชื่อผู้เอาประกันภัย",
    "receipt_no": "เลขที่ใบรับฝาก",
    "cover_start": "คุ้มครองเริ่ม",
    "cover_end": "คุ้มครองสิ้นสุด",
    "vehicle_code": "รหัสรถ",
    "cover_class": "ประเภทประกัน",
    "brand": "ยี่ห้อ",
    "chassis_no": "เลขตัวถัง",
    "plate": "ทะเบียนรถ",
    "sum_insured": "ทุนประกัน",
    "vol_net": "เบี้ยสุทธิ_สมัครใจ",
    "vol_gross": "เบี้ยรวม_สมัครใจ",
    "cmi_net": "เบี้ยสุทธิ_บังคับ",
    "cmi_gross": "เบี้ยรวม_บังคับ",
    "pd": "PD",
    "notifier": "ผู้แจ้งงาน",
    "status": "สถานะ",
    "page": "หน้า",
}
LABELS.update({
    "confirm_date": "วันที่ยืนยัน กธ.",
    "vol_net": "เบี้ยสุทธิ (สมัครใจ)",
    "vol_gross": "เบี้ยรวม (สมัครใจ)",
    "cmi_net": "เบี้ยสุทธิ (บังคับ)",
    "cmi_gross": "เบี้ยรวม (บังคับ)",
    "cover_class": "ประเภทประกัน (ชั้น)",
})


@dataclass
class Report:
    header: dict = field(default_factory=dict)
    policies: list[Policy] = field(default_factory=list)
    totals: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- helpers

def be_short_to_date(text: str) -> date | None:
    """'04/12/69' (Buddhist era, 2 digits) -> date(2026, 12, 4)."""
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})", text.strip())
    if not m:
        return None
    d, mth, y = int(m[1]), int(m[2]), int(m[3])
    if y < 100:
        y += 2500
    return date(y - 543, mth, d)


def be_long(text: str) -> str:
    """'04/12/69' -> '04/12/2569' (keeps Thai Buddhist-era display)."""
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2})", text.strip())
    return f"{int(m[1]):02d}/{int(m[2]):02d}/25{m[3]}" if m else text.strip()


def to_number(text: str) -> float | None:
    t = text.replace(",", "").strip()
    if t in ("", "-"):
        return None
    try:
        return float(t)
    except ValueError:
        return None


def _lines(page) -> list[dict]:
    """Group chars into printed lines, keeping PDF stream order inside a line.

    Stream order keeps Thai marks right after their base letter; sorting by x
    (what most tools do) scrambles them because marks have zero width.
    """
    lines: list[dict] = []
    for idx, ch in enumerate(page.chars):
        top = ch["top"]
        for ln in lines:
            if abs(ln["top"] - top) < 2.5:
                ln["chars"].append((idx, ch))
                break
        else:
            lines.append({"top": top, "chars": [(idx, ch)]})
    lines.sort(key=lambda l: l["top"])
    return lines


def _cells(line: dict, merge: dict[str, str] | None = None) -> dict[str, str]:
    """Split a line into column texts. Words split on gaps wider than 2pt."""
    chars = [c for _, c in sorted(line["chars"], key=lambda ic: ic[0])]
    words: list[tuple[float, str]] = []
    cur, x0, last_x1 = "", None, None
    for ch in chars:
        if ch["text"] == " ":
            continue
        if last_x1 is not None and (ch["x0"] - last_x1 > 2.0 or ch["x0"] < last_x1 - 30):
            words.append((x0, cur))
            cur, x0 = "", None
        if x0 is None:
            x0 = ch["x0"]
        cur += ch["text"]
        if ch["width"] > 0 or last_x1 is None:
            last_x1 = ch["x1"]
    if cur:
        words.append((x0, cur))

    cells: dict[str, list[str]] = {}
    for wx, text in words:
        name = COLUMNS[0][0]
        for col, left in COLUMNS:
            if wx >= left - 0.5:
                name = col
        if merge and name in merge:
            name = merge[name]
        cells.setdefault(name, []).append(text)
    return {k: thai_font_fix.normalise_thai(" ".join(v)) for k, v in cells.items()}


# --------------------------------------------------------------------------- parse

def parse(path: str) -> Report:
    rep = Report()
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, start=1):
            lines = _lines(page)
            if pno == 1:
                rep.header = _parse_header(lines)
            current: Policy | None = None
            for ln in lines:
                if ln["top"] < 175:  # page header area
                    continue
                c1 = _cells(ln, LINE1_MERGE)
                seq = c1.get("seq", "")
                a = c1.get("a", "")
                if seq.isdigit() and RE_NOTIFY.match(a.split(" ")[0] if a else ""):
                    current = Policy(seq_no=int(seq), notify_no=a.split(" ")[0], page=pno)
                    current.notify_date = be_long(c1.get("b", ""))
                    current.insured_name = c1.get("c", "")
                    current.vehicle_code, current.cover_class = _split_code(c1.get("d", ""))
                    current.chassis_no = c1.get("e", "").replace(" ", "")
                    current.vol_net = to_number(c1.get("g", ""))
                    current.cmi_net = to_number(c1.get("h", ""))
                    current.pd = c1.get("pd", "")
                    current.notifier = c1.get("j", "")
                    current.status = c1.get("k", "")
                    rep.policies.append(current)
                    continue
                c2 = _cells(ln)
                a2 = c2.get("a", "")
                first = a2.split(" ")[0] if a2 else ""
                # Line 2 of a policy. The policy number is blank until Viriyah
                # issues it (status "ตท.ยืนยัน"), so recognise the line by the
                # receipt number, which every row has.
                is_line2 = RE_POLICY.match(first) or RE_RECEIPT.match(c2.get("c", "").split(" ")[0])
                if current is not None and is_line2 and not current.receipt_no:
                    if RE_POLICY.match(first):
                        current.policy_no = first
                    rest_b = " ".join(a2.split(" ")[1:]) or c2.get("b", "")
                    current.confirm_date = be_long(c2.get("b", rest_b))
                    current.receipt_no = c2.get("c", "")
                    start, _, end = c2.get("c2", "").partition("-")
                    current.cover_start = be_long(start)
                    current.cover_end = be_long(end)
                    current.brand = c2.get("d", "")
                    current.plate = c2.get("e", "")
                    current.sum_insured = to_number(c2.get("f", ""))
                    current.vol_gross = to_number(c2.get("g", ""))
                    current.cmi_gross = to_number(c2.get("h", ""))
                    continue
                if current is not None and set(c2) <= {"j", "k"} and c2:
                    # wrapped notifier name / status
                    if c2.get("j"):
                        current.notifier = f"{current.notifier} {c2['j']}"
                    if c2.get("k"):
                        current.status = f"{current.status}{c2['k']}"
                    continue
                text = " ".join(c2.values())
                if RE_FOOTER_TOTAL.search(text):
                    rep.totals = _parse_total(lines, ln)
                    current = None
    _check(rep)
    return rep


def _split_code(text: str) -> tuple[str, str]:
    m = re.match(r"(\S+)\s*/\s*(\S+)", text)
    return (m[1], m[2]) if m else (text, "")


def _parse_header(lines: list[dict]) -> dict:
    text = " ".join(
        "".join(ch["text"] for _, ch in sorted(ln["chars"], key=lambda ic: ic[0]))
        for ln in lines if ln["top"] < 175
    )
    text = thai_font_fix.normalise_thai(text)
    h = {}
    for key, pat in {
        "รหัสตัวแทน": r"รหัสตัวแทน\s*:\s*(\d+)",
        "สาขา": r"สาขา\s*(\S+?)(?=วันที่|\s|$)",
        "วันที่พิมพ์": r"วันที่พิมพ์\s*:\s*([\d/]+\s+[\d:]+)",
        "พิมพ์โดย": r"พิมพ์โดย\s*:\s*(\d+)",
    }.items():
        m = re.search(pat, text)
        if m:
            h[key] = m[1]
    m = re.search(r"วันที่ยืนยันกรมธรรม์\s*:\s*([\d/]+)\s*ถึงวันที่\s*:\s*([\d/]+)", text)
    if m:
        h["วันที่ยืนยันกรมธรรม์_จาก"], h["วันที่ยืนยันกรมธรรม์_ถึง"] = m[1], m[2]
    m = re.search(r"วันที่รับแจ้ง\s*:\s*([\d/]+)\s*ถึงวันที่\s*:\s*([\d/]+)", text)
    if m:
        h["วันที่รับแจ้ง_จาก"], h["วันที่รับแจ้ง_ถึง"] = m[1], m[2]
    return h


def _parse_total(lines: list[dict], total_line: dict) -> dict:
    """Read 'รวมทั้งสิ้น ... จำนวน N ฉบับ  net  -' and the gross line below it."""
    idx = lines.index(total_line)
    near = [l for l in lines[max(0, idx - 1): idx + 3]]
    nums: list[float] = []
    count = None
    for ln in near:
        cells = _cells(ln)
        g = to_number(cells.get("g", ""))
        if g is not None:
            nums.append(g)
        m = re.search(r"จำนวน\s*(\d+)\s*ฉบับ", " ".join(cells.values()))
        if m:
            count = int(m[1])
    out = {"จำนวนฉบับ": count}
    if nums:
        out["เบี้ยสุทธิ_สมัครใจ"] = nums[0]
    if len(nums) > 1:
        out["เบี้ยรวม_สมัครใจ"] = nums[1]
    return out


def _check(rep: Report) -> None:
    w = rep.warnings
    seqs = [p.seq_no for p in rep.policies]
    if seqs != list(range(1, len(seqs) + 1)):
        w.append("ลำดับรายการไม่ต่อเนื่อง อาจอ่านบางรายการไม่ได้")
    t = rep.totals
    if t.get("จำนวนฉบับ") is not None and t["จำนวนฉบับ"] != len(rep.policies):
        w.append(f"จำนวนรายการที่อ่านได้ {len(rep.policies)} ไม่ตรงกับยอดท้ายรายงาน {t['จำนวนฉบับ']} ฉบับ")
    for key, attr in (("เบี้ยสุทธิ_สมัครใจ", "vol_net"), ("เบี้ยรวม_สมัครใจ", "vol_gross")):
        if key in t:
            s = round(sum(getattr(p, attr) or 0 for p in rep.policies), 2)
            if abs(s - t[key]) > 0.005:
                w.append(f"ผลรวม{LABELS[attr]} {s:,.2f} ไม่ตรงกับยอดท้ายรายงาน {t[key]:,.2f}")
    for p in rep.policies:
        # policy_no may legitimately be blank (not issued yet)
        missing = [k for k in ("receipt_no", "chassis_no", "insured_name") if not getattr(p, k)]
        if missing:
            w.append(f"รายการที่ {p.seq_no}: ไม่พบ {', '.join(missing)}")


def as_dicts(rep: Report) -> list[dict]:
    return [asdict(p) for p in rep.policies]
