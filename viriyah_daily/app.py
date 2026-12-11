"""Window for PMV staff: one program, two daily steps (built into the .exe)."""

from __future__ import annotations

import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, simpledialog

import daily
from erpnext_client import ERPNextError, LoginError

try:  # Windows Credential Manager (encrypted per Windows user)
    import keyring
except Exception:  # not installed / no backend: always ask the password
    keyring = None

FONT = ("Tahoma", 11)
DEFAULT_CONFIG = daily.DEFAULT_CONFIG


KEYRING_SERVICE = "PMV-Viriyah-ERP"


def open_file(path: str) -> None:
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]


def stored_password(user: str) -> str | None:
    if not keyring or not user:
        return None
    try:
        return keyring.get_password(KEYRING_SERVICE, user)
    except Exception:
        return None


def store_password(user: str, password: str) -> bool:
    if not keyring:
        return False
    try:
        keyring.set_password(KEYRING_SERVICE, user, password)
        return True
    except Exception:
        return False


def forget_password(user: str) -> bool:
    if not keyring or not user:
        return False
    try:
        keyring.delete_password(KEYRING_SERVICE, user)
        return True
    except Exception:
        return False


def downloads_dir() -> str:
    d = os.path.join(os.path.expanduser("~"), "Downloads")
    return d if os.path.isdir(d) else os.path.expanduser("~")


def newest_pdf(folder: str) -> str:
    try:
        pdfs = [e for e in os.scandir(folder) if e.is_file() and e.name.lower().endswith(".pdf")]
    except OSError:
        return ""
    return max(pdfs, key=lambda e: e.stat().st_mtime).name if pdfs else ""


class LoginDialog(simpledialog.Dialog):
    """Email + password in one window, with 'remember password'."""

    def __init__(self, parent, user: str):
        self.user0 = user
        self.result = None
        super().__init__(parent, "ล็อกอิน ERP")

    def body(self, master):
        tk.Label(master, text="อีเมลบัญชีบอท:", font=FONT).grid(row=0, column=0, sticky="e", padx=4, pady=4)
        tk.Label(master, text="รหัสผ่าน:", font=FONT).grid(row=1, column=0, sticky="e", padx=4, pady=4)
        self.e_user = tk.Entry(master, font=FONT, width=32)
        self.e_pwd = tk.Entry(master, font=FONT, width=32, show="*")
        self.e_user.insert(0, self.user0)
        self.e_user.grid(row=0, column=1, padx=4, pady=4)
        self.e_pwd.grid(row=1, column=1, padx=4, pady=4)
        self.remember = tk.BooleanVar(value=keyring is not None)
        cb = tk.Checkbutton(master, text="จำรหัสผ่านไว้ในเครื่องนี้ (ไม่ต้องใส่ครั้งต่อไป)",
                            variable=self.remember, font=FONT)
        if keyring is None:
            cb.config(state="disabled")
        cb.grid(row=2, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        return self.e_pwd if self.user0 else self.e_user

    def validate(self):
        if not self.e_user.get().strip() or not self.e_pwd.get():
            messagebox.showwarning("ล็อกอิน ERP", "ใส่อีเมลและรหัสผ่านให้ครบ", parent=self)
            return False
        return True

    def apply(self):
        self.result = (self.e_user.get().strip(), self.e_pwd.get(), bool(self.remember.get()))


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("PMV งานรายวันวิริยะ")
        root.geometry("1000x600")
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
            tk.Button(bar, text="ทดสอบการเชื่อมต่อ ERP", font=FONT, width=22, height=2,
                      command=self.settings),
            tk.Button(bar, text="ล้างรหัสที่จำไว้", font=FONT, width=14, height=2,
                      command=self.forget),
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
            return dict(DEFAULT_CONFIG)  # first run: created after the login window

    def ask_login(self, cfg: dict) -> dict | None:
        """Returns {"password", "remember", "stored"}; uses the remembered
        password when there is one, otherwise one window for email + password."""
        pwd = stored_password(cfg.get("erp_user", ""))
        if pwd:
            return {"password": pwd, "remember": False, "stored": True}
        dlg = LoginDialog(self.root, cfg.get("erp_user", ""))
        if not dlg.result:
            return None
        user, pwd, remember = dlg.result
        if user != cfg.get("erp_user") or not os.path.exists(daily.CONFIG):
            cfg["erp_user"] = user
            daily.save_config(cfg)
        return {"password": pwd, "remember": remember, "stored": False}

    def connect(self, cfg: dict, cred: dict):
        """Log in from the worker thread; remember or forget the password."""
        user = cfg["erp_user"]
        try:
            erp = daily.connect(cfg, cred["password"])
        except LoginError:
            if cred["stored"]:
                forget_password(user)
                raise LoginError("รหัสผ่านที่จำไว้ใช้ไม่ได้แล้ว (อาจเปลี่ยนรหัสใน ERP) "
                                 "ลบรหัสเดิมแล้ว กดปุ่มอีกครั้งเพื่อใส่รหัสใหม่")
            raise
        if cred["remember"]:
            if store_password(user, cred["password"]):
                self.ui(lambda: self.log("จำรหัสผ่านไว้แล้ว ครั้งต่อไปไม่ต้องใส่"))
            else:
                self.ui(lambda: self.log("⚠️ จำรหัสผ่านไม่สำเร็จ ครั้งต่อไปต้องใส่รหัสอีกครั้ง"))
        return erp

    def forget(self) -> None:
        cfg = self.get_config()
        user = (cfg or {}).get("erp_user", "")
        if forget_password(user):
            self.log(f"ล้างรหัสผ่านที่จำไว้ของ {user} แล้ว ครั้งต่อไปจะถามใหม่")
        else:
            self.log("ไม่มีรหัสผ่านที่จำไว้")

    # ------------------------------------------------------------------ actions
    def settings(self) -> None:
        cfg = self.get_config()
        if not cfg:
            return
        cred = self.ask_login(cfg)
        if not cred:
            return
        self.set_busy(True)
        self.log("\nกำลังทดสอบการเชื่อมต่อ ERP ...")

        def work():
            try:
                erp = self.connect(cfg, cred)
                missing, out = daily.inspect(erp, cfg)
                erp.logout()
                if not missing:
                    self.ui(lambda: self.log("✅ เชื่อมต่อได้ ช่องข้อมูลครบ"))
                else:
                    self.ui(lambda: self.log(
                        f"❌ เชื่อมต่อได้ แต่ไม่พบช่องข้อมูลใน ERP: {', '.join(missing)}\n"
                        f"บันทึกรายชื่อช่องข้อมูลไว้ที่ {out}\nส่งไฟล์นี้ให้ Claude เพื่อแก้โปรแกรม"))
            except Exception as e:  # show any failure to the user
                self.ui(lambda e=e: self.log(f"❌ {e}"))
            finally:
                self.ui(lambda: self.set_busy(False))
        threading.Thread(target=work, daemon=True).start()

    def start(self, step: str) -> None:
        title = daily.STEPS[step]["title"]
        folder = downloads_dir()
        pdf = filedialog.askopenfilename(title=f"{title}: เลือกรายงาน PDF จากวิริยะ",
                                         initialdir=folder, initialfile=newest_pdf(folder),
                                         filetypes=[("PDF", "*.pdf")])
        if not pdf:
            return
        cfg = self.get_config()
        if not cfg:
            return
        cred = self.ask_login(cfg)
        if not cred:
            return
        self.set_busy(True)
        self.log(f"\n===== {title}: {os.path.basename(pdf)} =====")
        threading.Thread(target=self.run_step, args=(step, pdf, cfg, cred), daemon=True).start()

    def run_step(self, step: str, pdf: str, cfg: dict, cred: dict) -> None:
        label = daily.STEPS[step]["label"]
        erp = None
        try:
            erp = self.connect(cfg, cred)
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
            out2 = daily.write_output(step, pdf, rep, results, saved=True)
            self.ui(lambda: self.log(f"บันทึกสำเร็จ {n} จาก {ready} รายการ\nไฟล์ผลการบันทึก: {out2}"))
            self.ui(lambda: open_file(out2))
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
