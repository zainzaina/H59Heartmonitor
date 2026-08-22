# H59 Heart Guard

Professional Android background monitor for the LIGE / H59_F603 wearable.

**Developed by Zain Abuzaid.**

The app connects directly to `H59_F603` over Bluetooth Low Energy and monitors heart-rate data in the background. It can trigger Android notification alerts with sound and vibration when a configurable high or low BPM threshold is crossed.

## Features

- Direct BLE connection to H59_F603
- Background monitoring with Android Foreground Service
- Current BPM display
- Configurable LOW and HIGH limits
- High-heart-rate alert: notification + sound + two short vibrations
- Low-heart-rate alert: notification + sound + one long vibration
- Alerts continue while the app UI is not open, while the monitoring service is running and Android permits the service
- Automatic BLE reconnect after disconnect
- Notification shows the measured BPM
- No QWatch Pro required for the monitoring path
- No cloud service required

## Important limitation

The app receives heart-rate data. It does **not** receive an electrical ECG waveform and does not diagnose medical conditions. Threshold alerts are configurable reminders based on BPM and are not medical advice.

## Requirements

- Android 8.0 (API 26) or newer
- Bluetooth Low Energy
- H59_F603 wearable
- Android 12+: Bluetooth Scan and Connect permissions
- Android 13+: notification permission

## Build an APK in Android Studio

1. Install Android Studio.
2. Extract this ZIP.
3. In Android Studio choose **Open** and select the extracted `H59HeartGuard` folder.
4. Let Gradle sync and install the Android SDK requested by the project (API 35).
5. Connect your Android phone with USB debugging enabled or use an emulator. BLE hardware testing requires a real phone.
6. Select **Build → Build Bundle(s) / APK(s) → Build APK(s)**.
7. Android Studio will show a link to the generated APK. The debug APK is normally at:

`app/build/outputs/apk/debug/app-debug.apk`

## Command line build

From the project folder, with Gradle available:

```text
gradle assembleDebug
```

Output:

```text
app/build/outputs/apk/debug/app-debug.apk
```

## Install the APK with ADB

```text
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

## GitHub automatic APK build

The repository includes:

`.github/workflows/build-apk.yml`

Push the project to GitHub, open **Actions**, run **Build H59 Heart Guard APK**, and download the `H59HeartGuard-debug` artifact from the completed workflow.

## First run

1. Turn on Bluetooth.
2. Keep H59_F603 near the phone.
3. Grant Bluetooth permissions.
4. Grant notification permission.
5. Set LOW and HIGH limits.
6. Enable sound and/or phone vibration.
7. Press **CONNECT & MONITOR**.
8. Keep the monitoring service active if you want background alerts.

## Project identity

Application: H59 Heart Guard  
Developer: Zain Abuzaid  
Application ID: `com.zain.h59heartguard`  
Version: `1.1.0`

## Open source

This project is intended to be published as an open-source Android project. Review the licenses of any external protocol references or dependencies before redistributing copied source code.
