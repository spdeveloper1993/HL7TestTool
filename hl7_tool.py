#!/usr/bin/env python3
"""HL7 v2 Test Tool - generate ADT/ORM/ORU, send/receive over MLLP, decode.
Pure standard library (Python 3.8+). Run:  python hl7_tool.py   (GUI)
                                           python hl7_tool.py --selftest
"""
import datetime as dt, json, os, queue, random, re, socket, socketserver, sys, threading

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
MODALITY_NAMES = {"CT": "Computed tomography", "MR": "Magnetic resonance", "US": "Ultrasound",
                  "CR": "Computed radiography", "DX": "Digital radiography", "MG": "Mammography",
                  "NM": "Nuclear medicine", "PT": "PET", "XA": "X-ray angiography", "RF": "Fluoroscopy"}
# User-defined modalities: code -> {"name": str, "procedures": [[code, description], ...]}
CUSTOM_MODALITIES = {}
_last_modality = [None]
ADT_EVENTS = {"A01": "Admit", "A02": "Transfer", "A03": "Discharge", "A04": "Register", "A08": "Update"}

def ts(): return dt.datetime.now().strftime("%Y%m%d%H%M%S")

def seg(name, d):
    f = [""] * (max(d) + 1)
    for k, v in d.items(): f[k] = v
    return "|".join([name] + f[1:])

def msh(mtype, ver="2.5.1"):
    return f"MSH|^~\\&|HL7GEN|TESTFAC|RECVAPP|RECVFAC|{ts()}||{mtype}|MSG{ts()}{random.randint(100,999)}|P|{ver}"

def random_patient():
    y = random.randint(1940, 2015)
    return {"mrn": str(random.randint(100000, 999999)), "name": f"{random.choice(LAST)}^{random.choice(FIRST)}",
            "dob": f"{y}{random.randint(1,12):02d}{random.randint(1,28):02d}", "sex": random.choice("MF")}

def _clean(v):
    """Remove characters that would break a segment (field separator, line breaks)."""
    return str(v).replace("|", "").replace("\r", "").replace("\n", "").strip()

def pid(patient=None):
    p = random_patient()
    p.update({k: _clean(v) for k, v in (patient or {}).items() if _clean(v)})
    return seg("PID", {1: "1", 3: f"{p['mrn']}^^^HOSP^MR", 5: p["name"], 7: p["dob"], 8: p["sex"],
                       11: "1 Test St^^Dubai^DU^00000^ARE", 13: f"0{random.randint(500000000,509999999)}"})

def pv1(cls="I", discharge=False):
    d = random.choice(DOCS)
    f = {1: "1", 2: cls, 3: f"{random.choice(WARDS)}^{random.randint(1,30)}^{random.choice('AB')}^HOSP",
         7: f"{d[0]}^{d[1]}^{d[2]}", 19: f"V{random.randint(10000,99999)}", 44: ts()}
    if discharge: f[45] = ts()
    return seg("PV1", f)

def gen_adt(trig="A01", patient=None):
    return "\r".join([msh(f"ADT^{trig}^ADT_{trig}"), seg("EVN", {1: trig, 2: ts()}), pid(patient),
                      pv1(discharge=(trig == "A03"))]) + "\r"

# ---------- modalities (built-in + custom) ----------
def all_modalities():
    return list(MODALITIES) + [k for k in CUSTOM_MODALITIES if k not in MODALITIES]

def modality_name(m):
    return MODALITY_NAMES.get(m) or CUSTOM_MODALITIES.get(m, {}).get("name") or m

def procedures(m):
    if m in MODALITIES: return MODALITIES[m]
    ps = [tuple(p) for p in CUSTOM_MODALITIES.get(m, {}).get("procedures", []) if len(p) == 2]
    return ps or [(f"{m}PROC", f"{modality_name(m)} procedure")]

_CODE_RE = re.compile(r"^[A-Z0-9_]{1,10}$")
_BAD = set("|^~\\&\r\n")

def add_custom_modality(code, name="", procedure=""):
    """Add or extend a user-defined modality. procedure is 'CODE^Description' or just 'Description'.
    Returns the normalised code; raises ValueError with a message for the user if the input can't be used."""
    code = str(code).strip().upper()
    if not _CODE_RE.match(code):
        raise ValueError("Use 1-10 capital letters, digits or _ for the modality code (it goes in OBR-24).")
    if code in MODALITIES: raise ValueError(f"{code} is already built in. Pick another code.")
    name = str(name).strip() or code
    if _BAD & set(name): raise ValueError("The name can't contain | ^ ~ \\ or &.")
    procedure = str(procedure).strip()
    pc, pd = procedure.split("^", 1) if "^" in procedure else ("", procedure)
    pc, pd = pc.strip().upper() or f"{code}PROC", pd.strip() or f"{name} procedure"
    if _BAD & set(pc + pd):
        raise ValueError("Write the procedure as CODE^Description, without any other | ^ ~ \\ or &.")
    entry = CUSTOM_MODALITIES.setdefault(code, {"name": name, "procedures": []})
    entry["name"] = name
    if procedure and [pc, pd] not in entry["procedures"]: entry["procedures"].append([pc, pd])
    return code

def remove_custom_modality(code):
    CUSTOM_MODALITIES.pop(code, None)
    if _last_modality[0] == code: _last_modality[0] = None

def load_custom_modalities(data):
    """Load saved custom modalities, skipping anything malformed."""
    CUSTOM_MODALITIES.clear()
    if not isinstance(data, dict): return
    for code, v in data.items():
        try:
            c = add_custom_modality(code, v.get("name", ""))
            for pc, pd in v.get("procedures", []): add_custom_modality(c, v.get("name", ""), f"{pc}^{pd}")
        except (ValueError, TypeError, AttributeError):
            CUSTOM_MODALITIES.pop(str(code).strip().upper(), None)

def pick_modality(modality=None):
    """Explicit modality if given, else a random one different from the previous order's."""
    if modality in MODALITIES or modality in CUSTOM_MODALITIES: m = modality
    else:
        ms = all_modalities()
        m = random.choice([k for k in ms if k != _last_modality[0]] or ms)
    _last_modality[0] = m
    return m

def gen_orm(modality=None, patient=None, procedure=None, accession=None, scheduled=None, priority="R"):
    """ORM^O01 imaging order. modality=None picks a random one (never the previous order's).
    procedure=(code, description) or None for a random procedure of that modality.
    scheduled=YYYYMMDDHHMM[SS] (default now); priority R routine, A asap, S stat."""
    m = pick_modality(modality)
    code, desc = procedure if procedure else random.choice(procedures(m))
    n = random.randint(100000, 999999); d = random.choice(DOCS); prov = f"{d[0]}^{d[1]}^{d[2]}"
    acc = _clean(accession or "") or f"ACC{random.randint(1000000, 9999999)}"
    when = _clean(scheduled or "") or ts()
    return "\r".join([msh("ORM^O01^ORM_O01"), pid(patient), pv1("O"),
                      seg("ORC", {1: "NW", 2: str(n), 5: "SC", 9: ts(), 12: prov}),
                      seg("OBR", {1: "1", 2: str(n), 4: f"{code}^{desc}^L", 7: ts(), 16: prov,
                                  18: acc, 19: f"RP{n}", 24: m, 27: f"^^^{when}^^{priority}",
                                  36: when})]) + "\r"

def gen_oru(patient=None):
    o = random.choice(ORDERS); n = random.randint(100000, 999999)
    segs = [msh("ORU^R01^ORU_R01"), pid(patient), pv1("O"), seg("ORC", {1: "RE", 2: str(n)}),
            seg("OBR", {1: "1", 2: str(n), 3: str(n + 1), 4: f"{o[0]}^{o[1]}^LN", 7: ts(), 22: ts(), 25: "F"})]
    for i, (code, name, unit, lo, hi) in enumerate(random.sample(RESULTS, 3), 1):
        v = round(random.uniform(lo * 0.8, hi * 1.2), 1)
        flag = "L" if v < lo else "H" if v > hi else "N"
        segs.append(seg("OBX", {1: str(i), 2: "NM", 3: f"{code}^{name}^LN", 5: str(v), 6: unit,
                                7: f"{lo}-{hi}", 8: flag, 11: "F", 14: ts()}))
    return "\r".join(segs) + "\r"

ORM_KEY, ORU_KEY = "ORM^O01 (Order)", "ORU^R01 (Result)"
GENERATORS = {f"ADT^{k} ({v})": (lambda k=k: gen_adt(k)) for k, v in ADT_EVENTS.items()}
GENERATORS.update({ORM_KEY: gen_orm, ORU_KEY: gen_oru})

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
         24: "Diagnostic Serv Sect ID (Modality)", 25: "Result Status", 27: "Quantity/Timing",
         36: "Scheduled Date/Time"}),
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

def field(text, name, n):
    """First value of NAME-n in a message, or '' (e.g. field(msg, 'OBR', 24) -> modality)."""
    try:
        for s, f in parse(text)[0]:
            if s == name: return f[n] if len(f) > n else ""
    except ValueError: pass
    return ""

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
APP_NAME, APP_VERSION, APP_AUTHOR = "HL7 Test Tool", "1.3.0", "SP"
DEFAULTS = {"host": "127.0.0.1", "port": "2575", "listen_port": "2575", "ack": "AA",
            "msg_type": ORM_KEY, "theme": "Flow Light", "size": "1280x820", "modality": "Random",
            "regen_on_send": False, "custom_modalities": {}}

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

# Colour themes: the same palettes as Dicom Flow (navy rail, teal accent, status tints), plus derived keys
# used by the flow picture and text panes.
_K = ("chrome", "chrome_dark", "header_text", "accent", "accent_soft", "on_accent", "accent_hover", "window",
      "window_text", "subtle", "surface", "input", "button", "button_hover", "border", "rail", "rail_hover",
      "rail_text", "rail_accent")
_LIGHT_STATUS = dict(good=0x15803D, bad=0xC0392B, changed=0xB45309, info=0x1D4ED8,
                     modified_back=0xFEF3C7, sent_back=0xDCFCE7, failed_back=0xFEE2E2)
_DARK_STATUS = dict(good=0x4ADE80, bad=0xF87171, changed=0xFBBF24, info=0x60A5FA,
                    modified_back=0x4D390F, sent_back=0x14462D, failed_back=0x5A1E1E)
_PALETTES = [  # name, dark, the _K colours in order, status overrides
    ("Flow Light", False, (0xEEF1F5, 0xD6DCE4, 0x102A43, 0x0F8B8D, 0xD6F0EE, 0xFFFFFF, 0x0C7678, 0xFFFFFF, 0x1F2933,
                           0x66788A, 0xF7F9FB, 0xFFFFFF, 0xFFFFFF, 0xE6EBF0, 0xC5CED8, 0x0B2540, 0x163658, 0xA9BCCF, 0x2EC4B6), {}),
    ("Flow Dark", True, (0x16191E, 0x2A3039, 0xE6EBF1, 0x2EC4B6, 0x134A48, 0x061E1E, 0x46D6C8, 0x1C2026, 0xE3E8EE,
                         0x8D9AA8, 0x20252C, 0x262C34, 0x2A3039, 0x343B45, 0x3A424D, 0x0D1014, 0x1E232A, 0x8D9AA8, 0x2EC4B6), {}),
    ("Ocean", False, (0xEDF2FA, 0xD3DDEC, 0x0B2A5B, 0x2563EB, 0xDBE7FE, 0xFFFFFF, 0x1D4FD0, 0xFFFFFF, 0x1E293B,
                      0x64748B, 0xF6F8FC, 0xFFFFFF, 0xFFFFFF, 0xE3EAF6, 0xC3CFE2, 0x0F2A5F, 0x1C3D7A, 0xA8BCE0, 0x60A5FA), {}),
    ("Forest", False, (0xEEF3EF, 0xD4DFD6, 0x12321F, 0x15803D, 0xDCF2E3, 0xFFFFFF, 0x116B33, 0xFFFFFF, 0x1C2A21,
                       0x5F7466, 0xF6F9F7, 0xFFFFFF, 0xFFFFFF, 0xE3ECE5, 0xBFD0C3, 0x13301F, 0x1F4630, 0xA9C6B2, 0x4ADE80),
     dict(good=0x0E7490)),
    ("Sunset", False, (0xF7F1EC, 0xE8DCD2, 0x4A1D1F, 0xC2410C, 0xFDE5D8, 0xFFFFFF, 0xA9380A, 0xFFFFFF, 0x2B1D1A,
                       0x806A62, 0xFBF7F4, 0xFFFFFF, 0xFFFFFF, 0xF1E6DE, 0xD9C6B9, 0x3B1418, 0x55222A, 0xD9B3AD, 0xFB923C),
     dict(changed=0x7C3AED)),
    ("Graphite", True, (0x1A1A1A, 0x333333, 0xEDEDED, 0xF59E0B, 0x4A3510, 0x1A1205, 0xFBB43C, 0x222222, 0xE8E8E8,
                        0x9A9A9A, 0x262626, 0x2D2D2D, 0x303030, 0x3A3A3A, 0x474747, 0x0F0F0F, 0x262626, 0x9A9A9A, 0xF59E0B),
     dict(changed=0xF472B6)),
    ("Midnight", True, (0x15131F, 0x2C2840, 0xECE9FA, 0xA78BFA, 0x362A63, 0x160F2E, 0xBBA5FC, 0x1C1929, 0xE6E3F3,
                        0x9590AE, 0x211D31, 0x27223A, 0x2C2840, 0x363150, 0x433C60, 0x0E0C17, 0x221E36, 0x9590AE, 0xA78BFA), {}),
    ("High Contrast", True, (0x050505, 0xBFBFBF, 0xFFFFFF, 0xFFD400, 0x4D4000, 0x000000, 0xFFE14D, 0x0B0B0B, 0xFFFFFF,
                             0xD0D0D0, 0x121212, 0x0B0B0B, 0x0B0B0B, 0x333333, 0xFFFFFF, 0x050505, 0x333333, 0xE0E0E0, 0xFFD400),
     dict(good=0x3FFF7F, bad=0xFF6B6B, changed=0xFF9F1C, info=0x66CCFF, modified_back=0x4D3A00, sent_back=0x00401A,
          failed_back=0x4D0000)),
]

def _theme(dark, cols, over):
    c = {k: f"#{v:06x}" for k, v in {**(_DARK_STATUS if dark else _LIGHT_STATUS), **dict(zip(_K, cols)), **over}.items()}
    c.update(dark=dark, bg=c["window"], fg=c["window_text"], tbg=c["input"], tfg=c["window_text"], sel=c["accent_soft"],
             btn=c["button"], box=c["window"], boxln=c["border"], boxsub=c["subtle"], act=c["accent_soft"],
             actln=c["accent"], actfg=c["header_text"], line=c["subtle"], ok=c["good"], busy=c["changed"], err=c["bad"])
    return c

THEMES = {name: _theme(dark, cols, over) for name, dark, cols, over in _PALETTES}
THEME_ALIASES = {"Light": "Flow Light", "Dark": "Flow Dark"}   # names saved by 1.2.0 and earlier

# Flow picture: (title, subtitle, message kind the box selects when clicked)
FLOW = [("HIS", "ADT patient", "ADT"), ("RIS", "ORM order", "ORM"), ("Worklist", "MWL broker", "ORM"),
        ("Modality", "Scanner", "ORM"), ("PACS", "ORU report", "ORU")]
FLOW_ARROW = {"ADT": 0, "ORM": 1, "ORU": 3}   # which arrow carries each message kind
FLOW_ACTIVE = {"ADT": (0, 1), "ORM": (1, 2), "ORU": (3, 4)}

# ---------- GUI ----------
def run_gui():
    import tkinter as tk
    from tkinter import ttk, messagebox
    S = load_settings()
    load_custom_modalities(S.get("custom_modalities"))
    if sys.platform == "win32":   # draw sharp at the Windows display scale, like Dicom Flow
        try: import ctypes; ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception: pass
    root = tk.Tk(); root.title(f"{APP_NAME} {APP_VERSION}")
    ui = max(1.0, root.winfo_fpixels("1i") / 96)      # display scale (1.0 at 100 %, 1.5 at 150 %)
    px = lambda v: int(v * ui)
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    default_size = f"{min(px(1280), int(sw * 0.92))}x{min(px(820), int(sh * 0.88))}"
    try: root.geometry(S.get("window_size") or default_size)   # 1.2.0 saved unscaled sizes as "size"; not reused
    except Exception: root.geometry(default_size)
    root.minsize(min(px(1060), int(sw * 0.9)), min(px(680), int(sh * 0.85)))
    q = queue.Queue(); mono = ("Consolas", 10); texts = []
    state = {"listener": None, "last": "", "label": "", "status": "", "level": "", "auto_acc": ""}
    saved_theme = THEME_ALIASES.get(S["theme"], S["theme"])
    theme_var = tk.StringVar(value=saved_theme if saved_theme in THEMES else "Flow Light")
    colors = lambda: THEMES.get(theme_var.get(), THEMES["Flow Light"])
    theme_hooks = []   # extra per-theme styling registered by the pages
    UI, SEMI = "Segoe UI", "Segoe UI Semibold"

    # ----- shell, laid out like Dicom Flow: navy rail | header / page / status bar -----
    rail = tk.Frame(root, width=86); rail.pack(side="left", fill="y"); rail.pack_propagate(False)
    logo = tk.Canvas(rail, width=48, height=48, highlightthickness=0); logo.pack(pady=(14, 18))
    rail_nav = tk.Frame(rail); rail_nav.pack(fill="x")
    rail_foot = tk.Frame(rail); rail_foot.pack(side="bottom", fill="x", pady=(0, 10))
    main = ttk.Frame(root, style="Chrome.TFrame"); main.pack(side="left", fill="both", expand=True)
    header = ttk.Frame(main, style="Head.TFrame", padding=(22, 12, 22, 10)); header.pack(fill="x")
    h_title = ttk.Label(header, style="HeadTitle.TLabel"); h_title.pack(anchor="w")
    h_sub = ttk.Label(header, style="HeadSub.TLabel"); h_sub.pack(anchor="w", pady=(2, 0))
    statusbar = ttk.Frame(main, style="Status.TFrame", padding=(14, 4)); statusbar.pack(side="bottom", fill="x")
    s_left = ttk.Label(statusbar, style="Status.TLabel"); s_left.pack(side="left")
    s_right = ttk.Label(statusbar, style="Status.TLabel"); s_right.pack(side="right")
    activity_bar = ttk.Frame(main, style="Head.TFrame", padding=(14, 5)); activity_bar.pack(side="bottom", fill="x")
    ttk.Label(activity_bar, text="Activity", style="Step.TLabel").pack(side="left", padx=(0, 14))
    s_activity = ttk.Label(activity_bar, text="Ready", style="Hint.TLabel"); s_activity.pack(side="left")
    pages = ttk.Frame(main, style="Chrome.TFrame"); pages.pack(fill="both", expand=True)
    rail_items = []

    def activity(msg):
        s_activity.config(text=f"{dt.datetime.now():%H:%M:%S}  {msg}")

    def rail_item(parent, icon, label, cmd):
        f = tk.Frame(parent, cursor="hand2"); bar = tk.Frame(f, width=3); bar.pack(side="left", fill="y")
        inner = tk.Frame(f); inner.pack(side="left", fill="both", expand=True, pady=7)
        ic = tk.Label(inner, text=icon, font=("Segoe UI Symbol", 15)); ic.pack()
        tx = tk.Label(inner, text=label, font=(UI, 8)); tx.pack()
        item = {"frame": f, "bar": bar, "parts": (f, inner, ic, tx), "labels": (ic, tx), "active": False, "hover": False}
        def hover(on): item["hover"] = on; paint_item(item)
        for w in item["parts"]:
            w.bind("<Button-1>", lambda e: cmd()); w.bind("<Enter>", lambda e: hover(True)); w.bind("<Leave>", lambda e: hover(False))
        f.pack(fill="x"); return item
    def paint_item(it):
        c = colors(); bg = c["rail_hover"] if it["active"] or it["hover"] else c["rail"]
        for w in it["parts"]: w.config(bg=bg)
        it["bar"].config(bg=c["rail_accent"] if it["active"] else bg)
        for w in it["labels"]: w.config(fg="#ffffff" if it["active"] else c["rail_text"])
    def paint_rail():
        c = colors(); rail.config(bg=c["rail"]); rail_nav.config(bg=c["rail"]); rail_foot.config(bg=c["rail"])
        logo.config(bg=c["rail"]); logo.delete("all"); r, w = 10, 48
        pts = [r, 0, w - r, 0, w, 0, w, r, w, w - r, w, w, w - r, w, r, w, 0, w, 0, w - r, 0, r, 0, 0]
        logo.create_polygon(pts, smooth=True, fill=c["rail_accent"])
        logo.create_text(w / 2, w / 2, text="HL7", fill=c["rail"], font=(SEMI, 12))
        for it in rail_items: paint_item(it)

    class Nav:
        """Rail navigation that switches pages (keeps the small part of the Notebook API the app uses)."""
        def __init__(self): self.pages, self.cur = [], None
        def insert(self, i, frame, text, icon="", rail_label="", title="", sub=""):
            self.pages.insert(i, dict(frame=frame, text=text, icon=icon, rail=rail_label or text, title=title or text, sub=sub))
            for it in [it for it in rail_items if it.get("page") is not None]:   # rebuild page items, keep the footer
                it["frame"].destroy(); rail_items.remove(it)
            for p in self.pages:
                it = rail_item(rail_nav, p["icon"], p["rail"], lambda f=p["frame"]: self.select(f)); it["page"] = p["frame"]
                rail_items.append(it)
            paint_rail()
        def add(self, frame, text, **kw): self.insert(len(self.pages), frame, text, **kw)
        def tabs(self): return [p["frame"] for p in self.pages]
        def tab(self, frame, key): return next(p for p in self.pages if p["frame"] is frame)[key]
        def select(self, frame=None):
            if frame is None: return self.cur
            for p in self.pages: p["frame"].pack_forget()
            frame.pack(fill="both", expand=True, padx=16, pady=(12, 10)); self.cur = frame
            p = next(p for p in self.pages if p["frame"] is frame)
            h_title.config(text=p["title"]); h_sub.config(text=p["sub"])
            for it in rail_items: it["active"] = it["page"] is frame
            paint_rail()
    nb = Nav()

    def apply_theme(name):
        c = THEMES.get(name, THEMES["Flow Light"]); st = ttk.Style(); st.theme_use("clam")
        win, txt, sub, bd = c["window"], c["window_text"], c["subtle"], c["border"]
        st.configure(".", background=win, foreground=txt, fieldbackground=c["input"], bordercolor=bd, lightcolor=bd,
                     darkcolor=bd, troughcolor=c["surface"], focuscolor=c["accent"], font=(UI, 9),
                     selectbackground=c["accent_soft"], selectforeground=txt, insertcolor=txt)
        for s_, bg_ in (("TFrame", win), ("Chrome.TFrame", c["chrome"]), ("Head.TFrame", win), ("Status.TFrame", c["chrome"])):
            st.configure(s_, background=bg_)
        st.configure("TLabel", background=win, foreground=txt)
        st.configure("HeadTitle.TLabel", background=win, foreground=c["header_text"], font=(SEMI, 16))
        st.configure("HeadSub.TLabel", background=win, foreground=sub, font=(UI, 9))
        st.configure("Status.TLabel", background=c["chrome"], foreground=sub, font=(UI, 8))
        st.configure("Step.TLabel", background=win, foreground=c["header_text"], font=(SEMI, 9))
        st.configure("Section.TLabel", background=win, foreground=c["accent"], font=(SEMI, 8))
        st.configure("Hint.TLabel", background=win, foreground=sub)
        st.configure("Err.TLabel", background=win, foreground=c["bad"])
        st.configure("TButton", background=c["button"], foreground=txt, bordercolor=bd, lightcolor=c["button"],
                     darkcolor=c["button"], padding=(12, 5), focusthickness=0)
        st.map("TButton", background=[("pressed", c["chrome_dark"]), ("active", c["button_hover"])],
               bordercolor=[("focus", c["accent"])])
        st.configure("Accent.TButton", background=c["accent"], foreground=c["on_accent"], bordercolor=c["accent"],
                     lightcolor=c["accent"], darkcolor=c["accent"], font=(SEMI, 9))
        st.map("Accent.TButton", background=[("pressed", c["accent_hover"]), ("active", c["accent_hover"])],
               foreground=[("active", c["on_accent"])], bordercolor=[("focus", c["accent_hover"])])
        st.configure("TEntry", fieldbackground=c["input"], foreground=txt, insertcolor=txt, bordercolor=bd,
                     lightcolor=c["input"], darkcolor=c["input"], padding=(5, 3))
        st.map("TEntry", bordercolor=[("focus", c["accent"])], lightcolor=[("focus", c["accent"])])
        st.configure("TCombobox", fieldbackground=c["input"], foreground=txt, background=c["button"], arrowcolor=sub,
                     bordercolor=bd, lightcolor=c["input"], darkcolor=c["input"], padding=(5, 3))
        st.map("TCombobox", fieldbackground=[("readonly", c["input"])], foreground=[("readonly", txt)],
               selectbackground=[("readonly", c["input"])], selectforeground=[("readonly", txt)],
               bordercolor=[("focus", c["accent"])], background=[("active", c["button_hover"])])
        st.configure("TScrollbar", background=c["chrome"], troughcolor=c["surface"], bordercolor=c["surface"],
                     lightcolor=c["chrome"], darkcolor=c["chrome"], arrowcolor=sub, gripcount=0)
        st.map("TScrollbar", background=[("active", c["chrome_dark"])])
        st.configure("TLabelframe", background=win, bordercolor=bd, lightcolor=bd, darkcolor=bd)
        st.configure("TLabelframe.Label", background=win, foreground=sub, font=(SEMI, 8))
        st.configure("TCheckbutton", background=win, foreground=txt, indicatorbackground=c["input"],
                     indicatorforeground=c["on_accent"], upperbordercolor=bd, lowerbordercolor=bd)
        st.map("TCheckbutton", background=[("active", win)], indicatorbackground=[("selected", c["accent"])])
        st.configure("TPanedwindow", background=c["chrome"]); st.configure("Sash", sashthickness=8, gripcount=0)
        st.configure("Treeview", background=win, fieldbackground=win, foreground=txt, rowheight=26, bordercolor=bd)
        st.map("Treeview", background=[("selected", c["accent_soft"])], foreground=[("selected", c["header_text"])])
        st.configure("Treeview.Heading", background=c["chrome"], foreground=sub, font=(SEMI, 9), relief="flat",
                     bordercolor=bd, padding=(6, 5))
        st.map("Treeview.Heading", background=[("active", c["chrome_dark"])])
        root.configure(bg=c["chrome"])
        for k, v in (("background", c["input"]), ("foreground", txt), ("selectBackground", c["accent_soft"]), ("selectForeground", txt)):
            root.option_add(f"*TCombobox*Listbox.{k}", v)
        for t in texts:
            t.config(bg=c["input"], fg=txt, insertbackground=txt, selectbackground=c["accent_soft"], selectforeground=txt,
                     highlightthickness=1, highlightbackground=bd, highlightcolor=c["accent"], relief="flat", bd=0)
        for hook in theme_hooks: hook(c)
        paint_rail(); draw_flow(); status_tick()

    def box(parent, h=10):
        f = ttk.Frame(parent); t = tk.Text(f, font=mono, wrap="none", height=h, padx=6, pady=4); texts.append(t)
        sb = ttk.Scrollbar(f, command=t.yview); t.config(yscrollcommand=sb.set)
        t.pack(side="left", fill="both", expand=True); sb.pack(side="right", fill="y"); return f, t
    def put(t, s): t.delete("1.0", "end"); t.insert("1.0", s.replace("\r", "\n"))

    # ===== Message flow tab: one message at a time, with the system flow picture =====
    t1 = ttk.Frame(pages, padding=(16, 12)); nb.add(t1, "Message flow", icon="⇄", rail_label="Messages",
                                                title="Message Flow",
                                                sub="Build one ADT, ORM or ORU message for a patient and follow it from HIS to PACS")

    # -- flow picture: HIS -> RIS -> Worklist -> Modality -> PACS
    cv = tk.Canvas(t1, height=114, highlightthickness=0); cv.pack(fill="x", pady=(0, 6))
    def kind():
        g = typ.get()
        return "ORM" if g.startswith("ORM") else "ORU" if g.startswith("ORU") else "ADT"
    def draw_flow(*_):
        c = colors(); cv.delete("all"); cv.config(bg=c["bg"])
        w = max(cv.winfo_width(), 700); n = len(FLOW); gap = 34; bw = (w - 8 - gap * (n - 1)) / n
        y0, bh = 30, 46; k = kind(); act = FLOW_ACTIVE[k]; arrow = FLOW_ARROW[k]
        for i, (title, sub, target) in enumerate(FLOW):
            x0 = 4 + i * (bw + gap); on = i in act; tag = f"node{i}"
            cv.create_rectangle(x0, y0, x0 + bw, y0 + bh, fill=c["act"] if on else c["box"],
                                outline=c["actln"] if on else c["boxln"], width=2 if on else 1, tags=tag)
            cv.create_text(x0 + bw / 2, y0 + 16, text=title, font=("Segoe UI", 10, "bold"),
                           fill=c["actfg"] if on else c["fg"], tags=tag)
            room = max(8, int(bw / 7))
            sub = sub if len(sub) <= room else sub[:room - 1] + "…"
            cv.create_text(x0 + bw / 2, y0 + 33, text=sub, font=("Segoe UI", 9),
                           fill=c["actfg"] if on else c["boxsub"], tags=tag)
            cv.tag_bind(tag, "<Button-1>", lambda e, t=target: select_kind(t))
            cv.tag_bind(tag, "<Enter>", lambda e: cv.config(cursor="hand2"))
            cv.tag_bind(tag, "<Leave>", lambda e: cv.config(cursor=""))
            if i < n - 1:
                ax0, ax1, ay = x0 + bw + 2, x0 + bw + gap - 2, y0 + bh / 2
                hot = i == arrow
                cv.create_line(ax0, ay, ax1, ay, arrow="last", width=2 if hot else 1,
                               fill=c["actln"] if hot else c["line"])
                if hot:
                    mid = (ax0 + ax1) / 2
                    cv.create_text(mid, y0 - 12, text=state["label"], font=("Segoe UI", 9, "bold"), fill=c["actfg"]
                                   if c["dark"] else c["actln"])
                    if state["status"]:
                        cv.create_text(mid, y0 + bh + 14, text=state["status"], font=("Segoe UI", 9, "bold"),
                                       fill=c.get(state["level"], c["fg"]))
        cv.create_text(w - 4, 104, text="Click a system to pick its message type", anchor="e",
                       font=("Segoe UI", 8), fill=c["boxsub"])
    cv.bind("<Configure>", draw_flow)

    # -- step 1 (patient) and step 2 (order), side by side
    panels = ttk.Frame(t1); panels.pack(fill="x")
    panels.columnconfigure(0, weight=1, uniform="p"); panels.columnconfigure(1, weight=1, uniform="p")
    pf = ttk.LabelFrame(panels, text="PATIENT", padding=(10, 6)); pf.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
    of = ttk.LabelFrame(panels, text="ORDER", padding=(10, 6)); of.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
    pv = {k: tk.StringVar() for k in ("mrn", "name", "dob", "sex")}
    for r_, (lbl, key, wdg) in enumerate((("MRN", "mrn", "e"), ("Name (Last^First)", "name", "e"),
                                          ("DOB (YYYYMMDD)", "dob", "e"), ("Sex", "sex", "c"))):
        ttk.Label(pf, text=lbl).grid(row=r_, column=0, sticky="w", pady=2)
        w_ = (ttk.Entry(pf, textvariable=pv[key]) if wdg == "e" else
              ttk.Combobox(pf, textvariable=pv[key], values=["M", "F", "O", "U"], state="readonly", width=4))
        w_.grid(row=r_, column=1, sticky="ew" if wdg == "e" else "w", pady=2, padx=(8, 0))
    pf.columnconfigure(1, weight=1)
    def random_pat():
        for k, v in random_patient().items(): pv[k].set(v)
    ttk.Button(pf, text="Random patient", command=random_pat).grid(row=4, column=1, sticky="w", pady=(6, 0), padx=(8, 0))
    random_pat()

    def mod_label(m): return f"{m} - {modality_name(m)}" + ("  (custom)" if m in CUSTOM_MODALITIES else "")
    def mod_values(): return ["Random"] + [mod_label(m) for m in all_modalities()]
    def mod_code():
        v = mod.get().split(" ")[0]
        return None if v == "Random" else v
    ttk.Label(of, text="Modality").grid(row=0, column=0, sticky="w", pady=2)
    mrow = ttk.Frame(of); mrow.grid(row=0, column=1, sticky="ew", pady=2, padx=(8, 0)); mrow.columnconfigure(0, weight=1)
    mod = ttk.Combobox(mrow, values=mod_values(), state="readonly"); mod.grid(row=0, column=0, sticky="ew")
    saved = S.get("modality")
    mod.set(mod_label(saved) if saved in all_modalities() else "Random")
    ttk.Button(mrow, text="+ Custom", width=9, command=lambda: toggle_custom(True)).grid(row=0, column=1, padx=(6, 0))
    ttk.Label(of, text="Procedure").grid(row=1, column=0, sticky="w", pady=2)
    proc = ttk.Combobox(of, state="readonly"); proc.grid(row=1, column=1, sticky="ew", pady=2, padx=(8, 0))
    acc_var = tk.StringVar()
    ttk.Label(of, text="Accession #").grid(row=2, column=0, sticky="w", pady=2)
    ttk.Entry(of, textvariable=acc_var).grid(row=2, column=1, sticky="ew", pady=2, padx=(8, 0))
    ttk.Label(of, text="Leave blank or as generated for a new number on each order", style="Hint.TLabel"
              ).grid(row=3, column=1, sticky="w", padx=(8, 0))
    of.columnconfigure(1, weight=1)
    def refresh_procs(*_):
        m = mod_code()
        proc.config(values=["Random procedure"] + ([f"{c} - {d}" for c, d in procedures(m)] if m else []))
        proc.set("Random procedure")
        state["label"] = f"ORM^O01 · {m}" if (m and kind() == "ORM") else state["label"]; draw_flow()
    def order_changed(*_):
        if kind() == "ORM": generate()
    mod.bind("<<ComboboxSelected>>", lambda e: (refresh_procs(), order_changed()))
    proc.bind("<<ComboboxSelected>>", order_changed)
    def proc_choice():
        m = mod_code(); v = proc.get()
        if not m or v == "Random procedure": return None
        return next(((c, d) for c, d in procedures(m) if v == f"{c} - {d}"), None)

    # -- custom modality editor (shown by "+ Custom")
    cust_holder = ttk.Frame(t1); cust_holder.pack(fill="x")
    cf = ttk.LabelFrame(cust_holder, text="CUSTOM MODALITY", padding=(10, 6))
    cv_code, cv_name, cv_proc = tk.StringVar(), tk.StringVar(), tk.StringVar()
    crow = ttk.Frame(cf); crow.pack(fill="x")
    for lbl, var, wd in (("Code", cv_code, 8), ("Name", cv_name, 24), ("Procedure (CODE^Description)", cv_proc, 30)):
        ttk.Label(crow, text=lbl).pack(side="left", padx=(0, 4))
        ttk.Entry(crow, textvariable=var, width=wd).pack(side="left", padx=(0, 12))
    ttk.Button(crow, text="Save", command=lambda: save_custom()).pack(side="left")
    ttk.Button(crow, text="Close", command=lambda: toggle_custom(False)).pack(side="left", padx=4)
    crow2 = ttk.Frame(cf); crow2.pack(fill="x", pady=(6, 0))
    cerr = ttk.Label(crow2, text="", style="Hint.TLabel"); cerr.pack(side="left")
    ttk.Button(crow2, text="Delete selected custom modality", command=lambda: delete_custom()).pack(side="right")
    for var in (cv_code, cv_name, cv_proc):
        var.trace_add("write", lambda *_: cerr.config(text="", style="Hint.TLabel"))
    def toggle_custom(show):
        if show: cf.pack(fill="x", pady=(6, 0)); cerr.config(
            text="Saved custom modalities appear in the Modality list and are kept with your settings.", style="Hint.TLabel")
        else: cf.pack_forget(); cust_holder.configure(height=1)
    def save_custom():
        try: code = add_custom_modality(cv_code.get(), cv_name.get(), cv_proc.get())
        except ValueError as e: cerr.config(text=str(e), style="Err.TLabel"); return
        mod.config(values=mod_values()); mod.set(mod_label(code)); refresh_procs(); persist()
        cv_proc.set(""); order_changed()
        n = len(CUSTOM_MODALITIES[code]["procedures"])
        cerr.config(text=f"Saved {code}. It has {n} procedure{'s' if n != 1 else ''}; save again with another "
                         "procedure to add more.", style="Hint.TLabel")
    def delete_custom():
        m = mod_code()
        if m not in CUSTOM_MODALITIES:
            cerr.config(text="Pick a custom modality in the Modality list first. Built-in ones can't be deleted.",
                        style="Err.TLabel"); return
        if not messagebox.askyesno("Delete custom modality", f"Delete {m} ({modality_name(m)}) and its procedures?"):
            return
        remove_custom_modality(m); mod.config(values=mod_values()); mod.set("Random"); refresh_procs(); persist()
        order_changed()
        cerr.config(text=f"Deleted {m}.", style="Hint.TLabel")

    # -- step 3: send bar
    sb_ = ttk.Frame(t1, padding=(0, 8, 0, 4)); sb_.pack(fill="x")
    ttk.Label(sb_, text="SEND", style="Section.TLabel").pack(side="left", padx=(0, 10))
    typ = ttk.Combobox(sb_, values=list(GENERATORS), state="readonly", width=20)
    typ.set(S["msg_type"] if S["msg_type"] in GENERATORS else ORM_KEY); typ.pack(side="left")
    host = tk.StringVar(value=S["host"]); port = tk.StringVar(value=S["port"])
    ttk.Label(sb_, text="Host").pack(side="left", padx=(10, 4)); ttk.Entry(sb_, textvariable=host, width=15).pack(side="left")
    ttk.Label(sb_, text="Port").pack(side="left", padx=(8, 4)); ttk.Entry(sb_, textvariable=port, width=6).pack(side="left")
    ttk.Button(sb_, text="Generate", command=lambda: generate()).pack(side="left", padx=(10, 0))
    ttk.Button(sb_, text="Send", style="Accent.TButton", command=lambda: send()).pack(side="left", padx=4)
    regen = tk.BooleanVar(value=bool(S["regen_on_send"]))
    ttk.Checkbutton(sb_, text="New message on each Send", variable=regen).pack(side="left", padx=6)
    ttk.Button(sb_, text="Decode", command=lambda: (put(din, ed.get("1.0", "end")), do_decode(), nb.select(t3))
               ).pack(side="left")
    def set_status(text, level=""):   # shown under the active arrow in the flow picture
        state["status"], state["level"] = text, level; draw_flow()

    # -- message and ACK, side by side
    pw = ttk.PanedWindow(t1, orient="horizontal"); pw.pack(fill="both", expand=True)
    lf = ttk.Frame(pw); rf = ttk.Frame(pw); pw.add(lf, weight=3); pw.add(rf, weight=2)
    ttk.Label(lf, text="HL7 message (editable)").pack(anchor="w"); f, ed = box(lf, 12); f.pack(fill="both", expand=True)
    ttk.Label(rf, text="Response / ACK").pack(anchor="w"); f, resp = box(rf, 12); f.pack(fill="both", expand=True, padx=(6, 0))

    def select_kind(k):
        if k == kind(): return
        typ.set(ORM_KEY if k == "ORM" else ORU_KEY if k == "ORU" else list(GENERATORS)[0]); generate()
    def generate():
        g = typ.get(); p = {k: v.get() for k, v in pv.items()}
        if not p["mrn"].strip() or not p["name"].strip(): random_pat(); p = {k: v.get() for k, v in pv.items()}
        if g.startswith("ORM"):
            typed = acc_var.get().strip()
            acc = typed if typed and typed != state["auto_acc"] else f"ACC{random.randint(1000000, 9999999)}"
            if acc != typed: state["auto_acc"] = acc; acc_var.set(acc)
            msg = gen_orm(mod_code(), p, proc_choice(), acc)
            m = _last_modality[0]; state["label"] = f"ORM^O01 · {m}"
            FLOW[3] = ("Modality", f"{m} - {modality_name(m)}"[:26], "ORM")
        elif g.startswith("ORU"): msg = gen_oru(p); state["label"] = "ORU^R01"
        else:
            trig = g.split("^")[1].split(" ")[0]; msg = gen_adt(trig, p); state["label"] = f"ADT^{trig}"
        put(ed, msg); resp.delete("1.0", "end"); set_status("Ready", "")
        return msg
    typ.bind("<<ComboboxSelected>>", lambda e: generate())

    def send():
        persist()
        if regen.get(): generate()
        msg = ed.get("1.0", "end")
        try: h, p = host.get().strip(), int(port.get())
        except ValueError: set_status("Invalid port", "err"); return
        m = field(msg, "OBR", 24) if kind() == "ORM" else ""
        if m: state["label"] = f"ORM^O01 · {m}"
        set_status("Sending…", "busy")
        def work():
            try:
                r = mllp_send(h, p, msg); code = field(r, "MSA", 1) or "?"
                ok = code in ("AA", "CA")
                q.put(lambda: (put(resp, r), set_status(f"ACK {code}", "ok" if ok else "err"),
                               activity(f"{field(msg, 'MSH', 9).split('^')[0]} sent to {h}:{p}: ACK {code}")))
            except Exception as e:
                q.put(lambda e=e: (put(resp, f"ERROR: {e}"), set_status("Not delivered", "err"),
                                   activity(f"Not delivered to {h}:{p}: {e}")))
        threading.Thread(target=work, daemon=True).start()

    # ===== Worklist tab: DICOM modality-worklist style queue of scheduled orders =====
    tw = ttk.Frame(pages, padding=(16, 12)); nb.insert(0, tw, "Worklist", icon="☰", title="HL7 Worklist",
                                                    sub="Schedule imaging orders, send them to the RIS / worklist broker over MLLP and track each ACK")
    PRIORITY = {"Routine": "R", "ASAP": "A", "Stat": "S"}
    PRIO_NAME = {v: k for k, v in PRIORITY.items()}
    orders = {}            # tree item id -> order dict
    wl = {"sel": None}

    tb = ttk.Frame(tw); tb.pack(fill="x", pady=(0, 4))
    ttk.Button(tb, text="Send selected", command=lambda: send_orders(list(tree.selection()), "Select one or more orders first.")
               ).pack(side="left")
    ttk.Button(tb, text="Send all scheduled", style="Accent.TButton", command=lambda: send_orders(
        [i for i in tree.get_children() if orders[i]["status"] == "Scheduled"], "There are no scheduled orders to send.")
               ).pack(side="left", padx=4)
    ttk.Button(tb, text="Remove", command=lambda: remove_sel()).pack(side="left")
    ttk.Button(tb, text="Decode", command=lambda: decode_sel()).pack(side="left", padx=4)
    ttk.Label(tb, text="Host").pack(side="left", padx=(16, 4)); ttk.Entry(tb, textvariable=host, width=15).pack(side="left")
    ttk.Label(tb, text="Port").pack(side="left", padx=(8, 4)); ttk.Entry(tb, textvariable=port, width=6).pack(side="left")
    wl_note = ttk.Label(tw, text="", style="Hint.TLabel"); wl_note.pack(fill="x", pady=(0, 6))

    wpw = ttk.PanedWindow(tw, orient="horizontal"); wpw.pack(fill="both", expand=True)
    # -- left: new order form
    nf = ttk.LabelFrame(wpw, text="NEW ORDER", padding=(10, 6)); wpw.add(nf, weight=0)
    wp = {k: tk.StringVar() for k in ("mrn", "name", "dob", "sex")}
    def wrandom_pat():
        for k, v in random_patient().items(): wp[k].set(v)
    rows_ = [("Patient", None), ("MRN", "mrn"), ("Name (Last^First)", "name"), ("DOB (YYYYMMDD)", "dob"), ("Sex", "sex")]
    for i, (lbl, key) in enumerate(rows_):
        if key is None: ttk.Label(nf, text=lbl.upper(), style="Section.TLabel").grid(row=i, column=0, columnspan=2, sticky="w"); continue
        ttk.Label(nf, text=lbl).grid(row=i, column=0, sticky="w", pady=2)
        (ttk.Combobox(nf, textvariable=wp[key], values=["M", "F", "O", "U"], state="readonly", width=4) if key == "sex"
         else ttk.Entry(nf, textvariable=wp[key], width=24)).grid(row=i, column=1, sticky="w" if key == "sex" else "ew",
                                                                  pady=2, padx=(8, 0))
    ttk.Button(nf, text="Random patient", command=wrandom_pat).grid(row=5, column=1, sticky="w", pady=(4, 8), padx=(8, 0))
    ttk.Label(nf, text="ORDER", style="Section.TLabel").grid(row=6, column=0, columnspan=2, sticky="w")
    ttk.Label(nf, text="Modality").grid(row=7, column=0, sticky="w", pady=2)
    wmod = ttk.Combobox(nf, state="readonly", postcommand=lambda: wmod.config(values=mod_values()))
    wmod.grid(row=7, column=1, sticky="ew", pady=2, padx=(8, 0)); wmod.set("Random")
    ttk.Label(nf, text="Procedure").grid(row=8, column=0, sticky="w", pady=2)
    wproc = ttk.Combobox(nf, state="readonly"); wproc.grid(row=8, column=1, sticky="ew", pady=2, padx=(8, 0))
    ttk.Label(nf, text="Scheduled").grid(row=9, column=0, sticky="w", pady=2)
    wsched = tk.StringVar(); ttk.Entry(nf, textvariable=wsched).grid(row=9, column=1, sticky="ew", pady=2, padx=(8, 0))
    ttk.Label(nf, text="YYYYMMDDHHMM", style="Hint.TLabel").grid(row=10, column=1, sticky="w", padx=(8, 0))
    ttk.Label(nf, text="Priority").grid(row=11, column=0, sticky="w", pady=2)
    wprio = ttk.Combobox(nf, values=list(PRIORITY), state="readonly", width=10); wprio.set("Routine")
    wprio.grid(row=11, column=1, sticky="w", pady=2, padx=(8, 0))
    ttk.Button(nf, text="+ Custom modality", command=lambda: (nb.select(t1), toggle_custom(True))
               ).grid(row=12, column=1, sticky="w", pady=(4, 0), padx=(8, 0))
    ttk.Button(nf, text="Add to worklist", style="Accent.TButton", command=lambda: add_from_form()).grid(row=13, column=0, columnspan=2, sticky="ew", pady=(12, 4))
    ttk.Button(nf, text="Add 5 random orders", command=lambda: add_random(5)).grid(row=14, column=0, columnspan=2, sticky="ew")
    werr = ttk.Label(nf, text="", style="Err.TLabel", wraplength=260); werr.grid(row=15, column=0, columnspan=2, sticky="w", pady=(6, 0))
    nf.columnconfigure(1, weight=1)
    for v_ in list(wp.values()) + [wsched]: v_.trace_add("write", lambda *_: werr.config(text=""))
    def wmod_code():
        v = wmod.get().split(" ")[0]
        return None if v in ("", "Random") else v
    def wrefresh_procs(*_):
        m = wmod_code()
        wproc.config(values=["Random procedure"] + ([f"{c} - {d}" for c, d in procedures(m)] if m else []))
        wproc.set("Random procedure")
    wmod.bind("<<ComboboxSelected>>", wrefresh_procs)
    def next_slot(minutes_ahead=0):
        t = dt.datetime.now() + dt.timedelta(minutes=minutes_ahead)
        t = t.replace(second=0, microsecond=0) + dt.timedelta(minutes=(30 - t.minute % 30) or 30)
        return t.strftime("%Y%m%d%H%M")

    # -- right: worklist table, then the selected order's message and ACK
    rpw = ttk.PanedWindow(wpw, orient="vertical"); wpw.add(rpw, weight=1)
    tf = ttk.Frame(rpw); rpw.add(tf, weight=3)
    cols = (("status", "Status", 78), ("acc", "Accession #", 92), ("patient", "Patient", 120), ("mrn", "MRN", 58),
            ("mod", "Modality", 66), ("proc", "Procedure", 170), ("sched", "Scheduled", 112), ("prio", "Priority", 62))
    tree = ttk.Treeview(tf, columns=[c_[0] for c_ in cols], show="headings", selectmode="extended")
    for key, title, width in cols:
        tree.heading(key, text=title); tree.column(key, width=px(width), minwidth=px(50), stretch=key in ("patient", "proc"))
    tsb = ttk.Scrollbar(tf, command=tree.yview); tree.config(yscrollcommand=tsb.set)
    tree.pack(side="left", fill="both", expand=True); tsb.pack(side="right", fill="y")
    df = ttk.Frame(rpw); rpw.add(df, weight=2)
    df.columnconfigure(0, weight=3, uniform="d"); df.columnconfigure(1, weight=2, uniform="d"); df.rowconfigure(1, weight=1)
    wtitle = ttk.Label(df, text="Selected order: none", style="Step.TLabel")   # the message below is editable
    wtitle.grid(row=0, column=0, sticky="w", pady=(6, 2))
    ttk.Label(df, text="ACK").grid(row=0, column=1, sticky="w", pady=(6, 2), padx=(6, 0))
    f, wmsg = box(df, 7); f.grid(row=1, column=0, sticky="nsew")
    f, wack = box(df, 7); f.grid(row=1, column=1, sticky="nsew", padx=(6, 0))
    theme_hooks.append(lambda c: [tree.tag_configure(t_, background=c[b_], foreground=c["window_text"])
                                  for t_, b_ in (("busy", "modified_back"), ("ok", "sent_back"), ("err", "failed_back"))])

    def fmt_sched(s): return f"{s[0:4]}-{s[4:6]}-{s[6:8]} {s[8:10]}:{s[10:12]}" if len(s) >= 12 else s
    def row(o): return (o["status"], o["acc"], o["patient"].replace("^", ", "), o["mrn"], o["mod"], o["proc"],
                        fmt_sched(o["sched"]), PRIO_NAME.get(o["prio"], o["prio"]))
    def refresh_row(iid):
        o = orders[iid]; tree.item(iid, values=row(o), tags=(o["tag"],))
        if wl["sel"] == iid: put(wack, o["ack"])
    def update_note(extra=""):
        os_ = list(orders.values())
        if not os_: text = "No orders yet. Fill in a new order on the left, or add 5 random ones."
        else:
            n = lambda pred: sum(1 for o in os_ if pred(o))
            text = (f"{len(os_)} orders  ·  {n(lambda o: o['status'] == 'Scheduled')} scheduled  ·  "
                    f"{n(lambda o: o['tag'] == 'ok')} acknowledged  ·  {n(lambda o: o['tag'] == 'err')} failed"
                    "      Scheduled → Sending → ACK AA (or AE / AR / Not delivered)")
        wl_note.config(text=(extra + "   " if extra else "") + text, style="Err.TLabel" if extra else "Hint.TLabel")

    def add_order(p, m, pr, sched, prio):
        acc = f"ACC{random.randint(1000000, 9999999)}"
        msg = gen_orm(m, p, pr, acc, sched, prio)
        pc = field(msg, "OBR", 4).split("^")
        o = dict(status="Scheduled", tag="", acc=acc, patient=field(msg, "PID", 5), mrn=field(msg, "PID", 3).split("^")[0],
                 mod=field(msg, "OBR", 24), proc=pc[1] if len(pc) > 1 else pc[0], sched=sched, prio=prio, msg=msg, ack="")
        iid = tree.insert("", "end", values=row(o)); orders[iid] = o
        return iid
    def add_from_form():
        p = {k: v.get().strip() for k, v in wp.items()}
        if not p["mrn"] or not p["name"]:
            werr.config(text="Enter an MRN and a name, or press Random patient."); return
        s = wsched.get().strip()
        try: dt.datetime.strptime(s, "%Y%m%d%H%M")
        except ValueError: werr.config(text="Enter the scheduled time as YYYYMMDDHHMM, e.g. " + next_slot() + "."); return
        m = wmod_code(); v = wproc.get()
        pr = next(((c, d) for c, d in procedures(m) if v == f"{c} - {d}"), None) if m else None
        iid = add_order(p, m, pr, s, PRIORITY[wprio.get()])
        tree.selection_set(iid); tree.see(iid); update_note()
        wsched.set(next_slot(30 * len(orders)))   # next free slot for the following order
    def add_random(n):
        last = None
        for i in range(n):
            last = add_order(random_patient(), None, None, next_slot(30 * (len(orders) + i)), random.choice("RRRAS"))
        tree.selection_set(last); tree.see(last); update_note()

    def save_edit():
        iid = wl["sel"]
        if iid in orders and orders[iid]["tag"] != "busy":
            text = wmsg.get("1.0", "end").strip()
            if text and text != orders[iid]["msg"].replace("\r", "\n").strip():
                orders[iid]["msg"] = text.replace("\n", "\r") + "\r"
    def on_select(_=None):
        save_edit(); sel = tree.selection()
        wl["sel"] = sel[0] if sel else None
        if wl["sel"]:
            o = orders[wl["sel"]]
            wtitle.config(text=f"Selected order: {o['acc']}  ·  {o['mod']} - {modality_name(o['mod'])}  ·  "
                               f"{o['patient'].replace('^', ', ')}")
            put(wmsg, o["msg"]); put(wack, o["ack"])
        else: wtitle.config(text="Selected order: none"); put(wmsg, ""); put(wack, "")
    tree.bind("<<TreeviewSelect>>", on_select)
    tree.bind("<Double-1>", lambda e: decode_sel())
    tree.bind("<Delete>", lambda e: remove_sel())
    def decode_sel():
        if not wl["sel"]: update_note("Select an order first."); return
        save_edit(); put(din, orders[wl["sel"]]["msg"]); do_decode(); nb.select(t3)
    def remove_sel():
        ids = [i for i in tree.selection() if orders[i]["tag"] != "busy"]
        for i in ids: tree.delete(i); orders.pop(i, None)
        wl["sel"] = None; on_select(); update_note()

    def send_orders(ids, empty_msg):
        save_edit()
        ids = [i for i in ids if orders[i]["tag"] != "busy"]
        if not ids: update_note(empty_msg); return
        try: h, p = host.get().strip(), int(port.get())
        except ValueError: update_note("The port must be a number."); return
        persist()
        for i in ids: orders[i].update(status="Sending…", tag="busy"); refresh_row(i)
        update_note()
        activity(f"Sending {len(ids)} order{'s' if len(ids) != 1 else ''} to {h}:{p}")
        def finish(i, status, tag, ack_text):
            orders[i].update(status=status, tag=tag, ack=ack_text); refresh_row(i); update_note()
            activity(f"{orders[i]['acc']} ({orders[i]['mod']}) to {h}:{p}: {status}")
        def work():
            for i in ids:
                try:
                    r = mllp_send(h, p, orders[i]["msg"]); code = field(r, "MSA", 1) or "?"
                    q.put(lambda i=i, r=r, code=code: finish(i, f"ACK {code}", "ok" if code in ("AA", "CA") else "err", r))
                except Exception as e:
                    q.put(lambda i=i, e=e: finish(i, "Not delivered", "err", f"ERROR: {e}"))
        threading.Thread(target=work, daemon=True).start()

    wrandom_pat(); wrefresh_procs(); wsched.set(next_slot()); update_note()

    # ===== Tab 2: listener =====
    t2 = ttk.Frame(pages, padding=(16, 12)); nb.add(t2, "Receive (Listener)", icon="⭳", rail_label="Receive",
                                              title="Receive",
                                              sub="Listen for HL7 messages over MLLP and answer each one with an ACK")
    r = ttk.Frame(t2); r.pack(fill="x", pady=4)
    lport = tk.StringVar(value=S["listen_port"]); ack = tk.StringVar(value=S["ack"])
    ttk.Label(r, text="Port").pack(side="left", padx=4); ttk.Entry(r, textvariable=lport, width=7).pack(side="left")
    ttk.Label(r, text="ACK").pack(side="left", padx=4); ttk.Combobox(r, textvariable=ack, values=["AA", "AE", "AR"], width=4, state="readonly").pack(side="left")
    lstat = ttk.Label(r, text="Stopped"); lstat.pack(side="right", padx=6)
    def on_msg(addr, msg, a):
        state["last"] = msg
        m = field(msg, "OBR", 24); extra = f" (modality {m})" if m and field(msg, "MSH", 9).startswith("ORM") else ""
        q.put(lambda: (log.insert("end", f"=== {dt.datetime.now():%H:%M:%S} from {addr}{extra} ===\n{msg.replace(chr(13), chr(10))}\n--- ACK sent ---\n{a.replace(chr(13), chr(10))}\n"), log.see("end"), activity(f"Received {field(msg, 'MSH', 9).split('^')[0] or 'message'} from {addr}{extra}, ACK {a.split('MSA|')[-1][:2]} sent")))
    def toggle():
        if state["listener"]:
            state["listener"].stop(); state["listener"] = None; btn.config(text="Start"); lstat.config(text="Stopped")
            activity("Listener stopped")
        else:
            try: persist(); state["listener"] = Listener(int(lport.get()), on_msg, ack.get())
            except (OSError, ValueError) as e: lstat.config(text=f"Error: {e}"); return
            btn.config(text="Stop"); lstat.config(text=f"Listening on {lport.get()}"); activity(f"Listening on port {lport.get()}")
    btn = ttk.Button(r, text="Start", style="Accent.TButton", command=toggle); btn.pack(side="left", padx=8)
    ack.trace_add("write", lambda *_: state["listener"] and setattr(state["listener"], "ack_code", ack.get()))
    ttk.Button(r, text="Decode last", command=lambda: (put(din, state["last"]), do_decode(), nb.select(t3))).pack(side="left")
    ttk.Button(r, text="Clear", command=lambda: log.delete("1.0", "end")).pack(side="left", padx=4)
    f, log = box(t2, 30); f.pack(fill="both", expand=True)

    # ===== Tab 3: decode =====
    t3 = ttk.Frame(pages, padding=(16, 12)); nb.add(t3, "Decode", icon="⌕", title="Decode",
                                              sub="Paste any HL7 v2 message to see every segment and field by name")
    ttk.Label(t3, text="Paste HL7 message").pack(anchor="w"); f, din = box(t3, 10); f.pack(fill="both", expand=True)
    def do_decode(): put(dout, decode(din.get("1.0", "end")))
    ttk.Button(t3, text="Decode", style="Accent.TButton", command=do_decode).pack(anchor="w", pady=4)
    f, dout = box(t3, 20); f.pack(fill="both", expand=True)

    def status_tick():
        lst = f"Listening on {lport.get()}" if state["listener"] else "Listener stopped"
        s_left.config(text=f"{APP_NAME} {APP_VERSION}  \u00b7  Developed by {APP_AUTHOR}")
        s_right.config(text=f"Send to {host.get().strip()}:{port.get().strip()}     {lst}     Theme: {theme_var.get()}")
    def poll():
        while not q.empty(): q.get()()
        status_tick(); root.after(250, poll)
    def persist():
        save_settings({"host": host.get().strip(), "port": port.get().strip(), "listen_port": lport.get().strip(),
                       "ack": ack.get(), "msg_type": typ.get(), "theme": theme_var.get(),
                       "modality": mod_code() or "Random", "regen_on_send": regen.get(),
                       "custom_modalities": CUSTOM_MODALITIES,
                       "window_size": f"{root.winfo_width()}x{root.winfo_height()}"})
    def on_close():
        persist()
        if state["listener"]:
            try: state["listener"].stop()
            except Exception: pass
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", on_close)

    # Rail footer: Settings (theme menu) and About, as in Dicom Flow
    tm = tk.Menu(root, tearoff=0)
    for n in THEMES:
        tm.add_radiobutton(label=n, variable=theme_var, value=n, command=lambda: (apply_theme(theme_var.get()), persist()))
    tm.add_separator(); tm.add_command(label="Exit", command=on_close)
    def show_about():
        messagebox.showinfo(f"About {APP_NAME}", f"{APP_NAME}\nVersion {APP_VERSION}\nDeveloped by {APP_AUTHOR}")
    foot = [rail_item(rail_foot, "\u2699", "Settings", lambda: tm.tk_popup(root.winfo_pointerx(), root.winfo_pointery())),
            rail_item(rail_foot, "\u24d8", "About", show_about)]
    for it in foot: it["page"] = None
    rail_items.extend(foot)

    refresh_procs(); generate(); apply_theme(theme_var.get()); nb.select(tw)
    if "--demo-custom" in sys.argv: toggle_custom(True)
    poll(); root.mainloop()

def selftest():
    for k, g in GENERATORS.items():
        m = g(); parse(m); print(f"OK generate+parse {k}")
    mods = [field(gen_orm(), "OBR", 24) for _ in range(20)]
    assert all(a != b for a, b in zip(mods, mods[1:])), "consecutive random orders repeated a modality"
    print("OK random modality differs between consecutive orders")
    saved = dict(CUSTOM_MODALITIES)
    try:
        c = add_custom_modality("zz9", "Test modality", "ZZPROC^Test procedure")
        msg = gen_orm(c, {"mrn": "123456", "name": "Test^Pat", "dob": "19800101", "sex": "F"}, accession="ACC1")
        assert field(msg, "OBR", 24) == "ZZ9" and field(msg, "OBR", 4) == "ZZPROC^Test procedure^L"
        assert field(msg, "OBR", 18) == "ACC1" and field(msg, "PID", 5) == "Test^Pat"
        for bad in ("CT", "A|B", "WAYTOOLONGCODE"):
            try: add_custom_modality(bad); raise AssertionError(f"accepted bad code {bad}")
            except ValueError: pass
        print("OK custom modality")
        msg = gen_orm("CT", scheduled="202612021030", priority="S")
        assert field(msg, "OBR", 27) == "^^^202612021030^^S" and field(msg, "OBR", 36) == "202612021030"
        print("OK scheduled time and priority")
    finally: CUSTOM_MODALITIES.clear(); CUSTOM_MODALITIES.update(saved)
    got = []; L = Listener(12575, lambda a, m, ack: got.append(m))
    resp = mllp_send("127.0.0.1", 12575, gen_oru()); L.stop()
    assert "MSA|AA" in resp and len(got) == 1
    print("OK loopback MLLP\n\n" + decode(got[0]))

if __name__ == "__main__":
    selftest() if "--selftest" in sys.argv else run_gui()
