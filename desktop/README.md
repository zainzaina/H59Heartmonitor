# H59 Monitor — Windows Desktop

Full-screen Windows desktop monitor for LIGE H59_F603 over Bluetooth Low Energy.

## Build without Android Studio

### Preferred: GitHub Actions
The repository workflow `.github/workflows/build-windows-exe.yml` builds `H59Monitor.exe` on a Windows runner. Open the repository's **Actions** tab, select **Build H59 Monitor Windows EXE**, run the workflow, then download the artifact `H59Monitor-Windows-x64`.

### Local build
Install Python 3.11 on Windows, then run `build_windows.bat`. The EXE is written to `dist/H59Monitor.exe`.

## Requirements
- Windows 10/11
- Bluetooth LE adapter
- H59_F603 nearby
- Disconnect the watch from QWatch Pro / Gadgetbridge before connecting from Windows.

## Features
- Full-screen dark dashboard (F11 toggles, Esc exits full-screen)
- BLE scan and device picker
- Direct UART GATT connection and candidate live heart-rate parser
- Optional Bluetooth SIG heart-rate, pulse-oximeter (SpO2), and blood-pressure profiles; values appear only when the watch actually exposes and transmits those characteristics
- Separate dashboard tiles for BPM, SpO2, and blood pressure; unsupported values remain blank rather than fabricated
- Trend graph from received BPM values (not an ECG trace)
- Configurable high/low limits and two-reading confirmation
- Sound alert, Windows tray notification
- Local SQLite history and CSV export

## Protocol
Uses captured H59/Yawell UART characteristics:
- Write `6e400002-b5a3-f393-e0a9-e50e24dcca9e`
- Notify `6e400003-b5a3-f393-e0a9-e50e24dcca9e`
- Realtime HRM enable commands `1E01000000000000000000000000001F` and `1E020000000000000000000000000020`
- Additional single-measurement request generated as 16-byte opcode `69 01` with checksum.

The attached Gadgetbridge capture confirms the two realtime-enable writes and UART characteristic UUIDs. The exact live BPM notification frame was not present in the capture. The parser therefore accepts the two packet layouts already present in the existing H59 app code, but actual live BPM delivery must be tested on the user's watch and Windows BLE adapter.

The supplied capture proves that historical SpO2 can be synchronized through a proprietary Yawell characteristic, but it does not establish a live SpO2 stream. It contains no confirmed blood-pressure protocol. The app therefore subscribes to the standard Bluetooth SIG SpO2 and blood-pressure characteristics when available, and displays only valid incoming measurements. If this H59 firmware does not expose those standard characteristics, the corresponding tile stays blank. Do not treat wrist-based blood-pressure estimates as clinical measurements. This app is not a medical device.
