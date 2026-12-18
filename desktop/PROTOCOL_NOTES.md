# H59 desktop protocol notes

## Proprietary H59/Yawell UART

UART write: `6e400002-b5a3-f393-e0a9-e50e24dcca9e`  
UART notify: `6e400003-b5a3-f393-e0a9-e50e24dcca9e`

Captured realtime heart-rate enable commands:
- `1E01000000000000000000000000001F`
- `1E020000000000000000000000000020`

The supplied Gadgetbridge log confirms these writes and the UART UUIDs. It does not contain a clearly identified live BPM notification response. The UART BPM parser is therefore a candidate parser and must be validated against live packets from the user's exact firmware.

The log also shows historical SpO2 synchronization over:
- Write: `de5bf72a-d711-4e47-af26-65e3012a5dc7`
- Notify: `de5bf729-d711-4e47-af26-65e3012a5dc7`
- Request observed: `BC2A0100FF00FF`

That proves the firmware stores historical SpO2 samples, not that it exposes a live SpO2 stream. The historical response decoder and its timestamps have not yet been independently validated in this Windows app.

No blood-pressure packet or blood-pressure characteristic was identified in the supplied capture. Do not infer blood pressure from heart rate or SpO2.

## Optional Bluetooth SIG standard profiles

The Windows app now subscribes to these characteristics only if the device advertises them:
- Heart Rate Measurement: `00002a37-0000-1000-8000-00805f9b34fb`
- PLX Continuous Measurement: `00002a5f-0000-1000-8000-00805f9b34fb`
- PLX Spot-check Measurement: `00002a5e-0000-1000-8000-00805f9b34fb`
- Blood Pressure Measurement: `00002a35-0000-1000-8000-00805f9b34fb`

These use Bluetooth SIG standard packet formats. The app displays SpO2 or blood pressure only after receiving a valid notification on the matching standard characteristic. If the H59 firmware exposes only its proprietary UART, those tiles remain blank; they are not populated with estimates, demo values, or copied historical values.

Consumer wrist blood-pressure estimates are not a substitute for a validated upper-arm cuff or clinical assessment. This software is not a medical device and must not be used for diagnosis or treatment decisions.
