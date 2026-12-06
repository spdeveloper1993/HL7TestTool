# HL7 Test Tool

*Developed by SP* - open source under the [MIT License](LICENSE).

A small Windows desktop tool for testing HL7 v2 interfaces: generate realistic test messages, send them over MLLP,
receive messages with an automatic ACK, and decode any message field by field. Written in pure Python (standard
library only, Tkinter GUI) - a single file, [`hl7_tool.py`](hl7_tool.py).

> **Vibe-coded:** the HL7 Test Tool was developed through *vibe coding* - built in conversation with an AI
> coding assistant, with SP defining the features, testing and deciding every change. See
> [How it was built](#how-it-was-built).

![Worklist tab: scheduled imaging orders with their status, and the selected order's HL7 message and ACK](docs/screenshots/worklist.png)

## Screenshots

All data in the screenshots is randomly generated test data.

| | |
|---|---|
| **Worklist**: orders move Scheduled → Sending → ACK AA; failed ones turn red | **Message flow**: the HIS → RIS → Worklist → Modality → PACS picture shows the message and its ACK |
| ![Worklist tab](docs/screenshots/worklist.png) | ![Message flow tab](docs/screenshots/message-flow.png) |
| **Custom modality**: add your own modality code, name and procedures | **Receive (Listener)**: every incoming message and the ACK sent back |
| ![Adding a custom modality](docs/screenshots/custom-modality.png) | ![Receive tab](docs/screenshots/receive.png) |
| **Decode**: any HL7 v2 message, field by field with names | **Flow Dark theme** (Settings in the left rail) |
| ![Decode tab](docs/screenshots/decode.png) | ![Worklist tab in the dark theme](docs/screenshots/worklist-dark.png) |

## Features

| Tab | What it does |
|---|---|
| **Worklist** | A DICOM modality-worklist style queue of imaging orders. Add orders from the form (patient, modality including your custom ones, procedure, scheduled time, priority) or add 5 random ones; each row shows status, accession #, patient, MRN, modality, procedure, scheduled time and priority. Send the selected orders or all scheduled ones over MLLP and watch each status go Scheduled → Sending → ACK AA (or AE / AR / Not delivered); the selected order's message (editable) and ACK are shown below. Scheduled time goes in OBR-27 and OBR-36. |
| **Message flow** | A HIS → RIS → Worklist → Modality → PACS picture shows where the current message goes and its ACK; click a system to pick its message type. Fill in (or randomise) the **patient**, choose the **order**: modality, procedure and accession number, then send. Generates HL7 v2.5.1 test messages: **ADT** A01 admit, A02 transfer, A03 discharge, A04 register, A08 update; **ORM^O01** imaging order with the modality in **OBR-24**, procedure in OBR-4, accession # in OBR-18; **ORU^R01** result (LOINC codes, units, reference ranges, H/L/N flags). With modality *Random*, each order gets a different modality from the last. **+ Custom** adds your own modality code, name and procedures; they are saved with your settings. The message is editable and is sent over **MLLP** to any host/port. |
| **Receive (Listener)** | MLLP listener on a chosen port; logs every received message and answers with an **ACK** (AA, AE or AR, switchable while running). *Decode last* opens the last message in the decoder. |
| **Decode** | Paste any HL7 v2 message: shows message type, control ID, version and every segment / field with its name (MSH, EVN, PID, PV1, ORC, OBR, OBX, MSA). |

- Styled like Dicom Flow: navy navigation rail, page header, activity line and status bar, with the same 8 colour themes (Flow Light, Flow Dark, Ocean, Forest, Sunset, Graphite, Midnight, High Contrast) under **Settings** in the rail. Host, ports, ACK code, message type, theme and window size are remembered in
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
then run `build.bat`. Output: `installer_out\HL7TestTool-Setup-1.3.0.exe`.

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

## How it was built

The HL7 Test Tool was created by **vibe coding**: instead of writing the code by hand, SP described what the tool should
do in plain language and an AI coding assistant wrote the code in a conversation.

- **SP's part:** the idea and requirements (message types, MLLP send / receive with ACK, decoder, themes, Windows
  installer), testing and the decision on every change.
- **The AI assistant's part:** the Python code, the PyInstaller / Inno Setup packaging and the build workflow. Preparing
  the project for GitHub - README, licence, `.gitignore`, running the built-in self-test before publishing, and the
  first release - was done with [Claude Code](https://claude.com/claude-code), Anthropic's agentic coding tool.

What this means for you: the tool has a built-in self-test (`python hl7_tool.py --selftest`) and is meant for test
environments with synthetic data, but it has **not been through an independent code review**. Review it and test it
against your own interface engine before relying on it. Issues and contributions are welcome.

## License

MIT - see [LICENSE](LICENSE). The packaged Windows build also contains the Python runtime (PSF License), Tcl/Tk
(BSD-style), OpenSSL (Apache 2.0) and other components bundled by PyInstaller under their own licences.
