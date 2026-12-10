"""Window for PMV staff: one program, two daily steps (built into the .exe)."""

from __future__ import annotations

import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, simpledialog

import daily
from erpnext_client import ERPNextError

FONT = ("Tahoma", 11)
DEFAULT_CONFIG = {
    "erp_url": "https://erp.pmvbroker.com",
    "erp_user": "",
    "doctype": "Car Insurance",
    "fields": {k: "" for k in ("notify_no", "pmv_no", "policy_no", "insured_name", "plate",
                               "chassis_no", "sum_insured", "vol_net", "vol_gross",
                               "cover_start", "cover_end")},
}


def open_file(path: str) -> None:
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("PMV งานรายวันวิริยะ")
        root.geometry("860x580")
        self.q: queue.Queue = queue.Queue()
        self.busy = False

        tk.Label(root, text="งานรายวันวิริยะ", font=("Tahoma", 16, "bold")).pack(pady=(12, 4))
        tk.Label(root, text="ทุกขั้นตอนจะตรวจและแสดงผลก่อน บันทึกเข้า ERP เมื่อกดยืนยันเท่านั้น",
                 font=FONT, fg="#555").pack()

        bar = tk.Frame(root)
        bar.pack(pady=10)
        self.buttons = [
            tk.Button(bar, text="1) ลงเลขรับแจ้ง", font=FONT, width=22, height=2,
                      command=lambda: self.start("notify")),
            tk.Button(bar, text="2) ลงเลขกรมธรรม์ + ใบปะหน้า", font=FONT, width=26, height=2,
                      command=lambda: self.start("policy")),
            tk.Button(bar, text="ตั้งค่า / ตรวจโครงสร้าง ERP", font=FONT, width=22, height=2,
                      command=self.settings),
        ]
        for b in self.buttons:
            b.pack(side="left", padx=6)

        self.log_box = scrolledtext.ScrolledText(root, font=("Tahoma", 10), height=22)
        self.log_box.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.log("พร้อมใช้งาน")
        root.after(100, self.poll)

    # ------------------------------------------------------------------ ui helpers
    def log(self, text: str) -> None:
        self.log_box.insert("end", text + "\n")
        self.log_box.see("end")

    def poll(self) -> None:
        """Run UI work queued by the worker thread (tk is not thread safe)."""
        try:
            while True:
                fn = self.q.get_nowait()
                fn()
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def ui(self, fn) -> None:
        self.q.put(fn)

    def ask_ui(self, fn):
        """Call fn on the UI thread from the worker and wait for its answer."""
        box: dict = {}
        done = threading.Event()

        def run():
            box["v"] = fn()
            done.set()
        self.q.put(run)
        done.wait()
        return box["v"]

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        for b in self.buttons:
            b.config(state="disabled" if busy else "normal")

    # ------------------------------------------------------------------ config
    def get_config(self) -> dict | None:
        try:
            return daily.load_config()
        except ERPNextError:
            pass
        user = simpledialog.askstring("ตั้งค่าครั้งแรก", "อีเมลของบัญชีบอท ERP:", parent=self.root)
        if not user:
            return None
        cfg = dict(DEFAULT_CONFIG, erp_user=user.strip())
        daily.save_config(cfg)
        self.log(f"สร้างไฟล์ตั้งค่า {daily.CONFIG}")
        return cfg

    def ask_password(self, cfg: dict) -> str | None:
        return simpledialog.askstring("ล็อกอิน ERP", f"รหัสผ่านของ {cfg['erp_user']}:",
                                      show="*", parent=self.root)

    # ------------------------------------------------------------------ actions
    def settings(self) -> None:
        cfg = self.get_config()
        if not cfg:
            return
        pwd = self.ask_password(cfg)
        if not pwd:
            return
        self.set_busy(True)
        self.log("\nกำลังตรวจโครงสร้าง ERP ...")

        def work():
            try:
                erp = daily.connect(cfg, pwd)
                out = daily.inspect(erp, cfg)
                erp.logout()
                self.ui(lambda: self.log(f"✅ ล็อกอินได้ บันทึกรายชื่อช่องข้อมูลที่ {out}\n"
                                         "ส่งไฟล์นี้ให้ Claude เพื่อใส่ชื่อช่องในไฟล์ตั้งค่า"))
                self.ui(lambda: open_file(out))
            except Exception as e:  # show any failure to the user
                self.ui(lambda e=e: self.log(f"❌ {e}"))
            finally:
                self.ui(lambda: self.set_busy(False))
        threading.Thread(target=work, daemon=True).start()

    def start(self, step: str) -> None:
        title = daily.STEPS[step]["title"]
        pdf = filedialog.askopenfilename(title=f"{title}: เลือกรายงาน PDF จากวิริยะ",
                                         filetypes=[("PDF", "*.pdf")])
        if not pdf:
            return
        cfg = self.get_config()
        if not cfg:
            return
        pwd = self.ask_password(cfg)
        if not pwd:
            return
        self.set_busy(True)
        self.log(f"\n===== {title}: {os.path.basename(pdf)} =====")
        threading.Thread(target=self.run_step, args=(step, pdf, cfg, pwd), daemon=True).start()

    def run_step(self, step: str, pdf: str, cfg: dict, pwd: str) -> None:
        label = daily.STEPS[step]["label"]
        erp = None
        try:
            erp = daily.connect(cfg, pwd)
            self.ui(lambda: self.log("ล็อกอิน ERP สำเร็จ กำลังตรวจเทียบ ..."))
            rep, results = daily.check(step, pdf, erp, cfg)
            lines = [f"อ่านรายงานได้ {len(rep.policies)} รายการ"]
            lines += [f"⚠️ {w}" for w in rep.warnings]
            lines += ["  " + s for s in daily.summary(results)]
            self.ui(lambda: self.log("\n".join(lines)))

            out = daily.write_output(step, pdf, rep, results)
            self.ui(lambda: self.log(f"ไฟล์ผลตรวจ: {out}"))
            self.ui(lambda: open_file(out))

            ready = sum(r.write_ok for r in results)
            if not ready:
                self.ui(lambda: self.log("ไม่มีรายการที่พร้อมบันทึก"))
                return
            ok = self.ask_ui(lambda: messagebox.askyesno(
                "ยืนยันการบันทึก",
                f"ตรวจไฟล์ผลตรวจแล้วใช่ไหม?\n\nบันทึก{label}เข้า ERP {ready} รายการ\n"
                f"(เฉพาะรายการที่ข้อมูลตรงทุกช่อง รายการที่ไฮไลต์จะไม่ถูกบันทึก)",
                parent=self.root))
            if not ok:
                self.ui(lambda: self.log("ยกเลิก ไม่ได้บันทึกอะไรเข้า ERP"))
                return
            n = daily.save(erp, cfg, results, log=lambda s: self.ui(lambda s=s: self.log(s)))
            out2 = daily.write_output(step, pdf, rep, results)
            self.ui(lambda: self.log(f"บันทึกสำเร็จ {n} จาก {ready} รายการ\nไฟล์ผลการบันทึก: {out2}"))
        except Exception as e:  # show any failure to the user
            self.ui(lambda e=e: self.log(f"❌ {e}"))
        finally:
            if erp is not None:
                erp.logout()
            self.ui(lambda: self.set_busy(False))


def main() -> None:
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
