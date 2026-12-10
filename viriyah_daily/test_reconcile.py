"""Tests with a fake ERP built from the sample report (no network)."""
import os
import sys

import reconcile as rc
import viriyah_report as vr

SAMPLE = os.environ.get("VIRIYAH_SAMPLE_PDF")
FMAP = {k: k for k in ("notify_no", "pmv_no", "policy_no", "insured_name", "plate", "chassis_no",
                       "sum_insured", "vol_net", "vol_gross", "cover_start", "cover_end")}


class FakeERP:
    def __init__(self, rows):
        self.rows = rows
        self.updates = []

    def find(self, doctype, filters, fields, limit=20):
        _, f, op, v = filters[0]
        if op == "=":
            return [r for r in self.rows if r[f] == v]
        import fnmatch  # SQL LIKE, case-insensitive like MySQL
        pat = v.replace("%", "*").lower()
        return [r for r in self.rows if fnmatch.fnmatch(str(r[f]).lower(), pat)]


def erp_row(p, i):
    d = rc.to_date
    return {"name": f"PMV2612-{i:04d}", "notify_no": rc.notify_key(p.notify_no), "pmv_no": f"P281/{9300+i}",
            "policy_no": "", "insured_name": p.insured_name, "plate": p.plate, "chassis_no": p.chassis_no,
            "sum_insured": p.sum_insured, "vol_net": p.vol_net, "vol_gross": p.vol_gross,
            "cover_start": d(p.cover_start).isoformat(), "cover_end": d(p.cover_end).isoformat()}


def test_unit():
    assert rc.notify_key("69701/รย/E16299") == "E16299"
    assert rc.policy_for_erp("69701/กธ/E15770-10") == "69701-E15770-10"
    assert rc.norm_plate("82-8757 สฎ") == rc.norm_plate("82 8757 สฎ")
    assert rc.norm_name("บริษัท แสงศิริเคมีเกษตร จำกัด") == rc.norm_name("บจ. แสงศิริเคมีเกษตร")
    assert rc.norm_name("น.ส. สุธิดา นาคสด") == rc.norm_name("นางสาว สุธิดา  นาคสด")
    assert rc.to_date("21-12-2026") == rc.to_date("21/12/2569") == rc.to_date("2026-12-21")
    assert rc.same("vol_net", 14499.76, 14499.757009) and rc.same("vol_net", 4188.61, 4188.607477)
    assert not rc.same("vol_net", 100.00, 100.02)
    assert rc.same("sum_insured", None, 100000)          # 2+/3+: no sum insured in report
    assert rc.same("chassis_no", "LN908244779", "ln90-8244779")
    assert rc.norm_name("องค์การบริหารส่วนตำบล นาใต้") == rc.norm_name("อบต. นาใต้")
    assert rc.norm_name("เทศบาลตำบลท่าข้าม") == rc.norm_name("ทต.ท่าข้าม")
    test_reused_notify()
    test_output_name()


def test_reused_notify():
    """E16153 is reused across years: keep the application whose cover start matches."""
    p = vr.Policy(seq_no=1, notify_no="69701/รย/E16153", policy_no="69701/กธ/E16153-10",
                  insured_name="นาย ก ข", plate="1กข 1234", chassis_no="ABC123",
                  vol_net=1000.0, vol_gross=1074.0, cover_start="09/12/2569", cover_end="09/12/2570")
    base = {"notify_no": "E16153", "policy_no": "", "insured_name": p.insured_name, "plate": p.plate,
            "chassis_no": "ABC123", "sum_insured": None, "vol_net": 1000.0, "vol_gross": 1074.0,
            "cover_end": "2027-12-09"}
    rows = [dict(base, name="PMV2312-0001", pmv_no="P229/9314", cover_start="2023-05-01", chassis_no="OLD1"),
            dict(base, name="PMV2412-0002", pmv_no="K028/0677", cover_start="2024-08-01", chassis_no="OLD2"),
            dict(base, name="PMV2612-0003", pmv_no="P292/9595", cover_start="2026-12-09")]
    r = rc.reconcile([p], FakeERP(rows), "Car Insurance", FMAP)[0]
    assert r.status == rc.OK and r.pmv_no == "P292/9595", (r.status, r.pmv_no)
    # same start date twice -> chassis decides
    rows.append(dict(base, name="PMV2612-0004", pmv_no="P293/0001", cover_start="2026-12-09", chassis_no="ZZZ"))
    r = rc.reconcile([p], FakeERP(rows), "Car Insurance", FMAP)[0]
    assert r.status == rc.OK and r.pmv_no == "P292/9595", (r.status, r.pmv_no)
    # still ambiguous -> manual
    rows.append(dict(base, name="PMV2612-0005", pmv_no="P294/0002", cover_start="2026-12-09"))
    r = rc.reconcile([p], FakeERP(rows), "Car Insurance", FMAP)[0]
    assert r.status == rc.MULTIPLE, r.status


def test_output_name():
    import tempfile
    import daily
    rep = vr.Report({"วันที่ยืนยันกรมธรรม์_จาก": "09/12/2569"}, [], {}, [])
    with tempfile.TemporaryDirectory() as d:
        pdf = os.path.join(d, "x.pdf")
        a = daily.output_path("policy", pdf, rep)
        assert os.path.basename(a) == "รายการตรวจสอบรับประกัน_ลงเลขกรมธรรม์_09-12-2569.xlsx", a
        open(a, "w").close()
        b = daily.output_path("policy", pdf, rep)
        assert b.endswith("_09-12-2569 (2).xlsx"), b
        c = daily.output_path("policy", pdf, rep, saved=True)
        assert c.endswith("_09-12-2569_บันทึกแล้ว.xlsx"), c


def test_sample():
    if not SAMPLE:
        print("skip sample test (set VIRIYAH_SAMPLE_PDF)")
        return
    rep = vr.parse(SAMPLE)
    rows = [erp_row(p, i) for i, p in enumerate(rep.policies)]
    rows[1]["plate"] = rows[1]["plate"].replace(" ", "-")      # format only -> still ok
    rows[2]["insured_name"] = "นาย ฝ้อง เพชรทองดี"               # name mismatch
    rows[3]["chassis_no"] = "XXX"                              # chassis mismatch
    rows[4]["vol_gross"] = 1.0                                  # premium mismatch
    rows[5]["policy_no"] = rc.policy_for_erp(rep.policies[5].policy_no)  # already saved
    rows[6]["policy_no"] = "69701-E99999-10"                   # different policy already there
    rows[7]["sum_insured"] = 1.0                                # warning only
    del rows[8]                                                 # not found
    rows.append(dict(rows[8], name="DUP"))  # duplicate of policy index 9 (list shifted by del)
    res = {r.policy.seq_no: r for r in rc.reconcile(rep.policies, FakeERP(rows), "Car Insurance", FMAP)}
    seq = [p.seq_no for p in rep.policies]
    st = {i: res[s].status for i, s in enumerate(seq)}
    assert st[0] == rc.OK and st[1] == rc.OK, st
    assert st[2] == st[3] == st[4] == st[6] == rc.MISMATCH, st
    assert st[5] == rc.ALREADY and st[7] == rc.OK and st[8] == rc.NOT_FOUND and st[9] == rc.MULTIPLE
    assert "insured_name" in res[seq[2]].diffs and "chassis_no" in res[seq[3]].diffs
    assert "sum_insured" in res[seq[7]].warnings
    print("sample ok:", {k: sum(1 for v in st.values() if v == k) for k in set(st.values())})


NOTIFY_PDF = os.environ.get("VIRIYAH_NOTIFY_PDF")


def test_notify():
    if not NOTIFY_PDF:
        print("skip notify test (set VIRIYAH_NOTIFY_PDF)")
        return
    rep = vr.parse(NOTIFY_PDF)
    assert len(rep.policies) == 12 and not rep.warnings, rep.warnings
    rows = []
    for i, p in enumerate(rep.policies):
        r = erp_row(p, i)
        r["notify_no"] = ""                       # step 1: not entered yet
        rows.append(r)
    # renewal: last year's application for car 0, already has an old number
    rows.append(dict(rows[0], name="OLD", notify_no="E10000"))
    rows[1]["chassis_no"] = rows[1]["chassis_no"].lower()   # case only -> ok
    rows[2]["insured_name"] = "นาย อื่น"                     # mismatch
    rows[3]["notify_no"] = rc.notify_key(rep.policies[3].notify_no)  # already done
    del rows[4]                                               # not in ERP
    rows.append(dict(rows[5], name="DUP"))                   # two open apps for car 6...
    rows[-1]["cover_start"] = "2025-01-01"                    # ...but only one matches dates
    res = rc.reconcile_notify(rep.policies, FakeERP(rows), "Car Insurance", FMAP)
    st = [r.status for r in res]
    assert st[0] == rc.OK and res[0].write_value == rc.notify_key(rep.policies[0].notify_no), st
    assert st[1] == rc.OK and st[2] == rc.MISMATCH and st[3] == rc.ALREADY and st[4] == rc.NOT_FOUND, st
    assert st[6] == rc.OK and res[6].erp_name != "DUP", st
    # no policy number is ever written in step 1
    assert all(r.write_field in ("", "notify_no") for r in res)
    print("notify ok:", {k: st.count(k) for k in set(st)})


def real_row(p, i, **over):
    """An ERP row shaped like PMV's real Car Insurance fields."""
    import daily
    prefix, first, *last = p.insured_name.split(" ")
    d = rc.to_date
    row = {"name": f"PMV2612-{i:04d}", "receipt_no": f"P281/{9300+i}", "confirm_no": "",
           "policy_number": "", "prefix_name": prefix, "insured_name": first,
           "last_name": " ".join(last), "license_plate": p.plate, "license_plate2": "",
           "chassis_no": p.chassis_no, "damage_car": p.sum_insured, "in_net": p.vol_net,
           "in_total": p.vol_gross, "posting_date": d(p.cover_start).isoformat(),
           "ext_date": d(p.cover_end).isoformat(), "supplier": "วิริยะประกันภัย", "cancel": ""}
    row.update(over)
    return row


def test_real_mapping():
    if not NOTIFY_PDF:
        print("skip real-mapping test (set VIRIYAH_NOTIFY_PDF)")
        return
    import daily
    fmap = daily.DEFAULT_FIELDS
    rep = vr.parse(NOTIFY_PDF)
    P = rep.policies
    rows = [real_row(p, i) for i, p in enumerate(P)]
    rows[1].update(license_plate="", license_plate2=P[1].plate)        # plate only in 2nd field
    rows[2].update(cancel="ยกเลิก")                                     # cancelled -> not used
    rows.append(real_row(P[3], 90, supplier="ทิพยประกันภัย"))          # other insurer, same car
    rows[4].update(supplier="ทิพยประกันภัย")                           # only app is other insurer
    rows[5].update(chassis_no=P[5].chassis_no[:4] + "-" + P[5].chassis_no[4:].lower())  # old dashed chassis
    rows[6].update(chassis_no="ZZZ123456")                                # chassis typed wrong
    rows[7].update(in_net=round(P[7].vol_net, 2) + 0.004999)              # long decimals
    rows[8].update(damage_car=999999)                                      # report shows sum insured
    res = rc.reconcile_notify(P, FakeERP(rows), "Car Insurance", fmap)
    st = [r.status for r in res]
    assert st[5] == rc.OK and res[5].write_value, (st[5], res[5].note)
    assert st[6] == rc.MISMATCH and "chassis_no" in res[6].diffs and "ทะเบียนหรือชื่อ" in res[6].note, (st[6], res[6].note)
    assert st[7] == rc.OK, res[7].diffs
    assert ("sum_insured" in res[8].warnings) == (P[8].sum_insured is not None)
    assert all("sum_insured" not in r.warnings for r, p in zip(res, P) if p.sum_insured is None)
    assert st[0] == rc.OK and res[0].erp_values["insured_name"] == P[0].insured_name, res[0].erp_values
    assert st[1] == rc.OK, (st[1], res[1].diffs)
    assert st[2] == rc.NOT_FOUND and "ยกเลิก" in res[2].note, res[2].note
    assert st[3] == rc.OK and res[3].erp_name == "PMV2612-0003", (st[3], res[3].erp_name)
    assert st[4] == rc.NOT_FOUND and "ทิพย" in res[4].note
    # step 2 with the notify numbers now filled
    for r, p in zip(rows, P):
        r["confirm_no"] = rc.notify_key(p.notify_no)
    res2 = rc.reconcile(P, FakeERP(rows[:len(P)]), "Car Insurance", fmap)
    st2 = [r.status for r in res2]
    assert all(s in (rc.OK, rc.NO_POLICY, rc.NOT_FOUND, rc.MISMATCH) for s in st2), st2
    assert sum(s == rc.NO_POLICY for s in st2) == 4
    print("real mapping ok:", {k: st.count(k) for k in set(st)}, {k: st2.count(k) for k in set(st2)})


if __name__ == "__main__":
    test_unit()
    test_sample()
    test_notify()
    test_real_mapping()
    print("all tests passed")
