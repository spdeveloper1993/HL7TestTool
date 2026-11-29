# HL7 Test Tool

*Developed by SP* - open source under the [MIT License](LICENSE).

A small Windows desktop tool for testing HL7 v2 interfaces: generate realistic test messages, send them over MLLP,
receive messages with an automatic ACK, and decode any message field by field. Written in pure Python (standard
library only, Tkinter GUI) - a single file, [`hl7_tool.py`](hl7_tool.py).

## Features

| Tab | What it does |
|---|---|
| **Generate & Send** | Generates HL7 v2.5.1 test messages with random synthetic patients: **ADT** A01 admit, A02 transfer, A03 discharge, A04 register, A08 update; **ORM^O01** order; **ORU^R01** result (LOINC codes, units, reference ranges, H/L/N flags). The message is editable and is sent over **MLLP** to any host/port; the ACK is shown. |
| **Receive (Listener)** | MLLP listener on a chosen port; logs every received message and answers with an **ACK** (AA, AE or AR, switchable while running). *Decode last* opens the last message in the decoder. |
| **Decode** | Paste any HL7 v2 message: shows message type, control ID, version and every segment / field with its name (MSH, EVN, PID, PV1, ORC, OBR, OBX, MSA). |

- Light and dark theme (View > Themes); host, ports, ACK code, message type, theme and window size are remembered in
  `%APPDATA%\HL7TestTool\settings.json`.
- Test data only: patients, IDs and phone numbers are randomly generated - never use the tool to send real patient
  data over unencrypted MLLP.

## Run from source

Python 3.8 or newer (Windows, Linux or macOS with Tk):

```
python hl7_tool.py              # GUI
python hl7_tool.py --selftest   # generate + parse every message type, MLLP loopback test
```

## Windows installer

**Download:** the latest installer is attached to each [GitHub Actions run](../../actions) of *build-windows-installer*
(artifact `HL7TestTool-Setup`) and to [Releases](../../releases) when published.

**Build it yourself** (Windows): install Python 3.8+ (64-bit) and [Inno Setup](https://jrsoftware.org/isdl.php) 6.3+,
then run `build.bat`. Output: `installer_out\HL7TestTool-Setup-1.0.0.exe`.

The installer (run as administrator):

- installs to `C:\Program Files\HL7 Test Tool` with Start menu entry and optional desktop shortcut;
- downloads and silently installs the Microsoft Visual C++ 2015-2022 x64 runtime only if it is missing (needs
  internet on the target PC);
- optionally adds a Windows Firewall rule for the HL7 listener (private / domain networks; removed on uninstall).

User settings survive uninstall. Unsigned installers trigger Windows SmartScreen (*More info > Run anyway*).

## Files

| File | Purpose |
|---|---|
| `hl7_tool.py` | The whole application |
| `HL7TestTool.spec` | PyInstaller build definition |
| `installer.iss` | Inno Setup installer script |
| `build.bat` | Local build: PyInstaller + Inno Setup |
| `.github/workflows/build.yml` | GitHub Actions: builds the installer on every push |

## License

MIT - see [LICENSE](LICENSE). The packaged Windows build also contains the Python runtime (PSF License), Tcl/Tk
(BSD-style), OpenSSL (Apache 2.0) and other components bundled by PyInstaller under their own licences.
