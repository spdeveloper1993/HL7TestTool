#!/usr/bin/env python3
"""HL7 v2 Test Tool - generate ADT/ORM/ORU, send/receive over MLLP, decode.
Pure standard library (Python 3.8+). Run:  python hl7_tool.py   (GUI)
                                           python hl7_tool.py --selftest
"""
import datetime as dt, json, os, queue, random, socket, socketserver, sys, threading

VT, FS, CR = b"\x0b", b"\x1c", b"\r"
FIRST = ["James", "Mary", "Omar", "Fatima", "Ahmed", "Sara", "John", "Aisha", "Ravi", "Priya"]
LAST = ["Smith", "Khan", "Al Mansoori", "Patel", "Johnson", "Hassan", "Nair", "Brown", "Ali", "Garcia"]
WARDS = ["ICU", "MED", "SURG", "ER", "ORTHO"]
DOCS = [("1001", "Rashid", "Layla"), ("1002", "Mehta", "Arun"), ("1003", "Clark", "Emma")]
ORDERS = [("58410-2", "CBC panel"), ("51990-0", "Basic metabolic panel"),
          ("57698-3", "Lipid panel"), ("4548-4", "Hemoglobin A1c")]
RESULTS = [("718-7", "Hemoglobin", "g/dL", 13.0, 17.0), ("6690-2", "WBC", "10*3/uL", 4.0, 11.0),
           ("777-3", "Platelets", "10*3/uL", 150, 400), ("2345-7", "Glucose", "mg/dL", 70, 99),
           ("2160-0", "Creatinine", "mg/dL", 0.6, 1.3)]
# Imaging orders by modality (DICOM modality code -> [(procedure code, description)])
MODALITIES = {
    "CT": [("CTHEAD", "CT Head without contrast"), ("CTCHEST", "CT Chest with contrast"), ("CTABD", "CT Abdomen/Pelvis")],
    "MR": [("MRBRAIN", "MRI Brain with and without contrast"), ("MRLSPINE", "MRI Lumbar Spine"), ("MRKNEE", "MRI Knee")],
    "US": [("USABD", "US Abdomen complete"), ("USPELV", "US Pelvis"), ("USTHYR", "US Thyroid")],
    "CR": [("CRCHEST", "XR Chest PA and Lateral"), ("CRHAND", "XR Hand 3 views"), ("CRKNEE", "XR Knee 2 views")],
    "DX": [("DXCHEST", "DX Chest single view"), ("DXSPINE", "DX Cervical Spine"), ("DXPELV", "DX Pelvis AP")],
    "MG": [("MGSCRN", "Mammogram screening bilateral"), ("MGDIAG", "Mammogram diagnostic")],
    "NM": [("NMBONE", "NM Bone scan whole body"), ("NMTHYR", "NM Thyroid scan")],
    "PT": [("PTCTWB", "PET/CT Whole body")],
    "XA": [("XACOR", "Coronary angiography")],
    "RF": [("RFBASW", "Fluoro Barium swallow")],
}
_last_modality = [None]
ADT_EVENTS = {"A01": "Admit", "A02": "Transfer", "A03": "Discharge", "A04": "Register", "A08": "Update"}

def ts(): return dt.datetime.now().strftime("%Y%m%d%H%M%S")

def seg(name, d):
    f = [""] * (max(d) + 1)
    for k, v in d.items(): f[k] = v
    return "|".join([name] + f[1:])

def msh(mtype, ver="2.5.1"):
    return f"MSH|^~\\&|HL7GEN|TESTFAC|RECVAPP|RECVFAC|{ts()}||{mtype}|MSG{ts()}{random.randint(100,999)}|P|{ver}"

def pid():
    sex = random.choice("MF"); y = random.randint(1940, 2015)
    dob = f"{y}{random.randint(1,12):02d}{random.randint(1,28):02d}"
    return seg("PID", {1: "1", 3: f"{random.randint(100000,999999)}^^^HOSP^MR",
                       5: f"{random.choice(LAST)}^{random.choice(FIRST)}", 7: dob, 8: sex,
                       11: "1 Test St^^Dubai^DU^00000^ARE", 13: f"0{random.randint(500000000,509999999)}"})

def pv1(cls="I", discharge=False):
    d = random.choice(DOCS)
    f = {1: "1", 2: cls, 3: f"{random.choice(WARDS)}^{random.randint(1,30)}^{random.choice('AB')}^HOSP",
         7: f"{d[0]}^{d[1]}^{d[2]}", 19: f"V{random.randint(10000,99999)}", 44: ts()}
    if discharge: f[45] = ts()
    return seg("PV1", f)

def gen_adt(trig="A01"):
    return "\r".join([msh(f"ADT^{trig}^ADT_{trig}"), seg("EVN", {1: trig, 2: ts()}), pid(),
                      pv1(discharge=(trig == "A03"))]) + "\r"

def pick_modality(modality=None):
    """Explicit modality if given, else a random one different from the previous order's."""
    if modality in MODALITIES: m = modality
    else: m = random.choice([k for k in MODALITIES if k != _last_modality[0]])
    _last_modality[0] = m
    return m

def gen_orm(modality=None):
    m = pick_modality(modality); code, desc = random.choice(MODALITIES[m])
    n = random.randint(100000, 999999); d = random.choice(DOCS); prov = f"{d[0]}^{d[1]}^{d[2]}"
    acc = f"ACC{random.randint(1000000, 9999999)}"
    return "\r".join([msh("ORM^O01^ORM_O01"), pid(), pv1("O"),
                      seg("ORC", {1: "NW", 2: str(n), 5: "SC", 9: ts(), 12: prov}),
                      seg("OBR", {1: "1", 2: str(n), 4: f"{code}^{desc}^L", 7: ts(), 16: prov,
                                  18: acc, 19: f"RP{n}", 24: m, 27: f"^^^{ts()}^^R"})]) + "\r"

def gen_oru():
    o = random.choice(ORDERS); n = random.randint(100000, 999999)
    segs = [msh("ORU^R01^ORU_R01"), pid(), pv1("O"), seg("ORC", {1: "RE", 2: str(n)}),
            seg("OBR", {1: "1", 2: str(n), 3: str(n + 1), 4: f"{o[0]}^{o[1]}^LN", 7: ts(), 22: ts(), 25: "F"})]
    for i, (code, name, unit, lo, hi) in enumerate(random.sample(RESULTS, 3), 1):
        v = round(random.uniform(lo * 0.8, hi * 1.2), 1)
        flag = "L" if v < lo else "H" if v > hi else "N"
        segs.append(seg("OBX", {1: str(i), 2: "NM", 3: f"{code}^{name}^LN", 5: str(v), 6: unit,
                                7: f"{lo}-{hi}", 8: flag, 11: "F", 14: ts()}))
    return "\r".join(segs) + "\r"

GENERATORS = {f"ADT^{k} ({v})": (lambda k=k: gen_adt(k)) for k, v in ADT_EVENTS.items()}
GENERATORS.update({"ORM^O01 (Order)": gen_orm, "ORU^R01 (Result)": gen_oru})

# ---------- parse / decode ----------
NAMES = {
 "MSH": ("Message Header", {1: "Field Separator", 2: "Encoding Characters", 3: "Sending Application", 4: "Sending Facility",
         5: "Receiving Application", 6: "Receiving Facility", 7: "Date/Time", 9: "Message Type", 10: "Control ID",
         11: "Processing ID", 12: "Version"}),
 "EVN": ("Event Type", {1: "Event Type Code", 2: "Recorded Date/Time"}),
 "PID": ("Patient Identification", {1: "Set ID", 3: "Patient ID List", 5: "Patient Name", 7: "Date of Birth", 8: "Sex",
         11: "Address", 13: "Home Phone"}),
 "PV1": ("Patient Visit", {1: "Set ID", 2: "Patient Class", 3: "Assigned Location", 7: "Attending Doctor",
         19: "Visit Number", 44: "Admit Date/Time", 45: "Discharge Date/Time"}),
 "ORC": ("Common Order", {1: "Order Control", 2: "Placer Order #", 3: "Filler Order #", 9: "Transaction Date/Time",
         5: "Order Status", 12: "Ordering Provider"}),
 "OBR": ("Observation Request", {1: "Set ID", 2: "Placer Order #", 3: "Filler Order #", 4: "Universal Service ID",
         7: "Observation Date/Time", 16: "Ordering Provider", 18: "Placer Field 1 (Accession #)",
         19: "Placer Field 2 (Requested Procedure ID)", 22: "Results Report Date/Time",
         24: "Diagnostic Serv Sect ID (Modality)", 25: "Result Status", 27: "Quantity/Timing"}),
 "OBX": ("Observation Result", {1: "Set ID", 2: "Value Type", 3: "Observation ID", 5: "Value", 6: "Units",
         7: "Reference Range", 8: "Abnormal Flags", 11: "Result Status", 14: "Observation Date/Time"}),
 "MSA": ("Message Acknowledgment", {1: "Ack Code", 2: "Control ID Acked", 3: "Text Message"}),
}

def parse(text):
    """Return (segments, seps). segments = [(name, fields)], fields[n] == SEG-n."""
    text = text.replace("\x0b", "").replace("\x1c", "").replace("\r\n", "\r").replace("\n", "\r")
    lines = [l for l in text.split("\r") if l.strip()]
    if not lines or not lines[0].startswith("MSH") or len(lines[0]) < 8:
        raise ValueError("Not an HL7 v2 message: must start with an MSH segment")
    fs = lines[0][3]; seps = lines[0][3:8]; out = []
    for l in lines:
        parts = l.split(fs)
        out.append((parts[0], ["MSH", fs] + parts[1:] if parts[0] == "MSH" else parts))
    return out, seps

def decode(text):
    try: segs, seps = parse(text)
    except ValueError as e: return f"ERROR: {e}"
    comp = seps[1]; msh_f = segs[0][1]
    out = [f"Message type : {msh_f[9] if len(msh_f) > 9 else '?'}",
           f"Control ID   : {msh_f[10] if len(msh_f) > 10 else '?'}",
           f"HL7 version  : {msh_f[12] if len(msh_f) > 12 else '?'}",
           f"Segments     : {len(segs)}", ""]
    for name, f in segs:
        title, fields = NAMES.get(name, ("", {}))
        out.append(f"{name} - {title}".rstrip(" -"))
        for i, v in enumerate(f):
            if i == 0 or v == "": continue
            label = fields.get(i, "")
            shown = v.replace(comp, " ^ ") if comp in v and not (name == "MSH" and i == 2) else v
            out.append(f"  {name}-{i:<3} {label:<24} {shown}")
        out.append("")
    return "\n".join(out)

# ---------- MLLP ----------
def frame(msg):
    return VT + msg.replace("\n", "\r").rstrip("\r").encode() + CR + FS + CR

def mllp_send(host, port, msg, timeout=10):
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.sendall(frame(msg)); buf = b""
        while FS + CR not in buf:
            d = s.recv(4096)
            if not d: break
            buf += d
    return buf.replace(VT, b"").replace(FS, b"").decode(errors="replace").replace("\r", "\n").strip()

def make_ack(msg, code="AA"):
    try: f = parse(msg)[0][0][1]
    except Exception: f = ["MSH", "|", "", "", "", "", "", "", "", "", "UNKNOWN"]
    g = lambda i: f[i] if len(f) > i else ""
    h = f"MSH|^~\\&|{g(5)}|{g(6)}|{g(3)}|{g(4)}|{ts()}||ACK|ACK{ts()}|P|{g(12) or '2.5.1'}"
    return h + "\r" + seg("MSA", {1: code, 2: g(10)}) + "\r"

class Listener:
    def __init__(self, port, on_msg, ack_code="AA"):
        outer = self
        class H(socketserver.BaseRequestHandler):
            def handle(self):
                buf = b""
                while True:
                    try: d = self.request.recv(4096)
                    except OSError: return
                    if not d: return
                    buf += d
                    while FS in buf:
                        raw, buf = buf.split(FS, 1); buf = buf.lstrip(CR)
                        msg = raw.replace(VT, b"").decode(errors="replace")
                        ack = make_ack(msg, outer.ack_code)
                        self.request.sendall(frame(ack))
                        on_msg(self.client_address[0], msg, ack)
        self.ack_code = ack_code
        socketserver.ThreadingTCPServer.allow_reuse_address = True
        socketserver.ThreadingTCPServer.daemon_threads = True
        self.srv = socketserver.ThreadingTCPServer(("0.0.0.0", port), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
    def stop(self): self.srv.shutdown(); self.srv.server_close()

# ---------- settings (saved to %APPDATA%\\HL7TestTool\\settings.json) ----------
APP_NAME, APP_VERSION, APP_AUTHOR = "HL7 Test Tool", "1.0.1", "SP"
DEFAULTS = {"host": "127.0.0.1", "port": "2575", "listen_port": "2575", "ack": "AA",
            "msg_type": "", "theme": "Light", "size": "1000x720", "modality": "Random", "regen_on_send": False}

def settings_path():
    d = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "HL7TestTool")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "settings.json")

def load_settings():
    try:
        with open(settings_path(), encoding="utf-8") as f: return {**DEFAULTS, **json.load(f)}
    except Exception: return dict(DEFAULTS)

def save_settings(s):
    try:
        with open(settings_path(), "w", encoding="utf-8") as f: json.dump(s, f, indent=2)
    except Exception: pass

THEMES = {"Light": dict(bg="#f0f0f0", fg="#000000", tbg="#ffffff", tfg="#000000", sel="#cce4f7", btn="#e1e1e1"),
          "Dark": dict(bg="#1e1e1e", fg="#e6e6e6", tbg="#252526", tfg="#d4d4d4", sel="#264f78", btn="#3c3c3c")}

# ---------- GUI ----------
def run_gui():
    import tkinter as tk
    from tkinter import ttk, messagebox
    S = load_settings()
    root = tk.Tk(); root.title(f"{APP_NAME} v{APP_VERSION}")
    try: root.geometry(S["size"])
    except Exception: root.geometry(DEFAULTS["size"])
    nb = ttk.Notebook(root); nb.pack(fill="both", expand=True, padx=6, pady=6)
    q = queue.Queue(); mono = ("Consolas", 10); state = {"listener": None, "last": ""}; texts = []

    def apply_theme(name):
        c = THEMES.get(name, THEMES["Light"]); st = ttk.Style(); st.theme_use("clam")
        st.configure(".", background=c["bg"], foreground=c["fg"], fieldbackground=c["tbg"])
        st.configure("TNotebook", background=c["bg"]); st.configure("TNotebook.Tab", background=c["btn"], foreground=c["fg"], padding=(10, 4))
        st.map("TNotebook.Tab", background=[("selected", c["bg"])])
        st.configure("TButton", background=c["btn"], foreground=c["fg"]); st.map("TButton", background=[("active", c["sel"])])
        st.configure("TEntry", fieldbackground=c["tbg"], foreground=c["tfg"], insertcolor=c["tfg"])
        st.configure("TCombobox", fieldbackground=c["tbg"], foreground=c["tfg"], background=c["btn"], arrowcolor=c["fg"])
        st.map("TCombobox", fieldbackground=[("readonly", c["tbg"])], foreground=[("readonly", c["tfg"])])
        st.configure("TScrollbar", background=c["btn"], troughcolor=c["bg"])
        root.configure(bg=c["bg"])
        for k, v in (("background", c["tbg"]), ("foreground", c["tfg"]), ("selectBackground", c["sel"]), ("selectForeground", c["tfg"])):
            root.option_add(f"*TCombobox*Listbox.{k}", v)
        for t in texts: t.config(bg=c["tbg"], fg=c["tfg"], insertbackground=c["tfg"], selectbackground=c["sel"])

    def box(parent, h=10):
        f = ttk.Frame(parent); t = tk.Text(f, font=mono, wrap="none", height=h); texts.append(t)
        sb = ttk.Scrollbar(f, command=t.yview); t.config(yscrollcommand=sb.set)
        t.pack(side="left", fill="both", expand=True); sb.pack(side="right", fill="y"); return f, t
    def put(t, s): t.delete("1.0", "end"); t.insert("1.0", s.replace("\r", "\n"))

    # Tab 1: generate & send
    t1 = ttk.Frame(nb); nb.add(t1, text="Generate & Send")
    r = ttk.Frame(t1); r.pack(fill="x", pady=4)
    typ = ttk.Combobox(r, values=list(GENERATORS), state="readonly", width=22)
    typ.set(S["msg_type"] if S["msg_type"] in GENERATORS else list(GENERATORS)[0]); typ.pack(side="left", padx=4)
    ttk.Label(r, text="Modality").pack(side="left", padx=(8, 2))
    mod = ttk.Combobox(r, values=["Random"] + list(MODALITIES), state="readonly", width=8)
    mod.set(S["modality"] if S["modality"] in MODALITIES else "Random"); mod.pack(side="left", padx=(0, 4))
    def generate():
        g = typ.get()
        return gen_orm(None if mod.get() == "Random" else mod.get()) if g.startswith("ORM") else GENERATORS[g]()
    ttk.Button(r, text="Generate", command=lambda: put(ed, generate())).pack(side="left")
    regen = tk.BooleanVar(value=bool(S["regen_on_send"]))
    ttk.Checkbutton(r, text="New message on each Send", variable=regen).pack(side="left", padx=8)
    ttk.Button(r, text="Decode >", command=lambda: (put(din, ed.get("1.0", "end")), do_decode(), nb.select(t3))).pack(side="left", padx=4)
    r2 = ttk.Frame(t1); r2.pack(fill="x", pady=4)
    host = tk.StringVar(value=S["host"]); port = tk.StringVar(value=S["port"])
    ttk.Label(r2, text="Host").pack(side="left", padx=4); ttk.Entry(r2, textvariable=host, width=18).pack(side="left")
    ttk.Label(r2, text="Port").pack(side="left", padx=4); ttk.Entry(r2, textvariable=port, width=7).pack(side="left")
    status = ttk.Label(r2, text=""); status.pack(side="right", padx=6)
    def send():
        persist()
        if regen.get(): put(ed, generate())
        msg = ed.get("1.0", "end")
        try: h, p = host.get().strip(), int(port.get())
        except ValueError: status.config(text="Invalid port"); return
        status.config(text="Sending...")
        def work():
            try: q.put(lambda: (put(resp, mllp_send(h, p, msg)), status.config(text="Sent OK")))
            except Exception as e: q.put(lambda e=e: (put(resp, f"ERROR: {e}"), status.config(text="Failed")))
        threading.Thread(target=work, daemon=True).start()
    ttk.Button(r2, text="Send (MLLP)", command=send).pack(side="left", padx=8)
    ttk.Label(t1, text="Message (editable)").pack(anchor="w"); f, ed = box(t1, 14); f.pack(fill="both", expand=True)
    ttk.Label(t1, text="Response / ACK").pack(anchor="w"); f, resp = box(t1, 6); f.pack(fill="both", expand=True)
    put(ed, gen_adt("A01"))

    # Tab 2: listener
    t2 = ttk.Frame(nb); nb.add(t2, text="Receive (Listener)")
    r = ttk.Frame(t2); r.pack(fill="x", pady=4)
    lport = tk.StringVar(value=S["listen_port"]); ack = tk.StringVar(value=S["ack"])
    ttk.Label(r, text="Port").pack(side="left", padx=4); ttk.Entry(r, textvariable=lport, width=7).pack(side="left")
    ttk.Label(r, text="ACK").pack(side="left", padx=4); ttk.Combobox(r, textvariable=ack, values=["AA", "AE", "AR"], width=4, state="readonly").pack(side="left")
    lstat = ttk.Label(r, text="Stopped"); lstat.pack(side="right", padx=6)
    def on_msg(addr, msg, a):
        state["last"] = msg
        q.put(lambda: (log.insert("end", f"=== {dt.datetime.now():%H:%M:%S} from {addr} ===\n{msg.replace(chr(13), chr(10))}\n--- ACK sent ---\n{a.replace(chr(13), chr(10))}\n"), log.see("end")))
    def toggle():
        if state["listener"]:
            state["listener"].stop(); state["listener"] = None; btn.config(text="Start"); lstat.config(text="Stopped")
        else:
            try: persist(); state["listener"] = Listener(int(lport.get()), on_msg, ack.get())
            except (OSError, ValueError) as e: lstat.config(text=f"Error: {e}"); return
            btn.config(text="Stop"); lstat.config(text=f"Listening on {lport.get()}")
    btn = ttk.Button(r, text="Start", command=toggle); btn.pack(side="left", padx=8)
    ack.trace_add("write", lambda *_: state["listener"] and setattr(state["listener"], "ack_code", ack.get()))
    ttk.Button(r, text="Decode last", command=lambda: (put(din, state["last"]), do_decode(), nb.select(t3))).pack(side="left")
    ttk.Button(r, text="Clear", command=lambda: log.delete("1.0", "end")).pack(side="left", padx=4)
    f, log = box(t2, 30); f.pack(fill="both", expand=True)

    # Tab 3: decode
    t3 = ttk.Frame(nb); nb.add(t3, text="Decode")
    ttk.Label(t3, text="Paste HL7 message").pack(anchor="w"); f, din = box(t3, 10); f.pack(fill="both", expand=True)
    def do_decode(): put(dout, decode(din.get("1.0", "end")))
    ttk.Button(t3, text="Decode", command=do_decode).pack(anchor="w", pady=4)
    f, dout = box(t3, 20); f.pack(fill="both", expand=True)

    def poll():
        while not q.empty(): q.get()()
        root.after(100, poll)
    def persist():
        save_settings({"host": host.get().strip(), "port": port.get().strip(), "listen_port": lport.get().strip(),
                       "ack": ack.get(), "msg_type": typ.get(), "theme": theme_var.get(),
                       "modality": mod.get(), "regen_on_send": regen.get(),
                       "size": f"{root.winfo_width()}x{root.winfo_height()}"})
    def on_close():
        persist()
        if state["listener"]:
            try: state["listener"].stop()
            except Exception: pass
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", on_close)

    # Menu bar: File / View > Themes > Light, Dark / Help > About
    theme_var = tk.StringVar(value=S["theme"] if S["theme"] in THEMES else "Light")
    mb = tk.Menu(root)
    fm = tk.Menu(mb, tearoff=0); fm.add_command(label="Exit", command=on_close); mb.add_cascade(label="File", menu=fm)
    vm = tk.Menu(mb, tearoff=0); tm = tk.Menu(vm, tearoff=0)
    for n in THEMES:
        tm.add_radiobutton(label=n, variable=theme_var, value=n, command=lambda: (apply_theme(theme_var.get()), persist()))
    vm.add_cascade(label="Themes", menu=tm); mb.add_cascade(label="View", menu=vm)
    hm = tk.Menu(mb, tearoff=0)
    hm.add_command(label="About", command=lambda: messagebox.showinfo(
        f"About {APP_NAME}", f"{APP_NAME}\nVersion {APP_VERSION}\nDeveloped by {APP_AUTHOR}"))
    mb.add_cascade(label="Help", menu=hm); root.config(menu=mb)
    apply_theme(theme_var.get())
    poll(); root.mainloop()

def selftest():
    for k, g in GENERATORS.items():
        m = g(); parse(m); print(f"OK generate+parse {k}")
    got = []; L = Listener(12575, lambda a, m, ack: got.append(m))
    resp = mllp_send("127.0.0.1", 12575, gen_oru()); L.stop()
    assert "MSA|AA" in resp and len(got) == 1
    print("OK loopback MLLP\n\n" + decode(got[0]))

if __name__ == "__main__":
    selftest() if "--selftest" in sys.argv else run_gui()
