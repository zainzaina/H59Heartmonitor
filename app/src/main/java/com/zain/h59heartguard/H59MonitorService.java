// Developed by Zain Abuzaid
// H59 Heart Guard - direct H59 BLE monitoring
package com.zain.h59heartguard;

import android.Manifest;
import android.app.*;
import android.bluetooth.*;
import android.bluetooth.le.*;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.media.AudioAttributes;
import android.media.ToneGenerator;
import android.os.Build;
import android.os.IBinder;
import android.os.Handler;
import android.os.Looper;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.text.TextUtils;

import java.util.*;

public class H59MonitorService extends Service {
    public static final String ACTION_START = "com.zain.h59heartguard.START";
    public static final String ACTION_STOP = "com.zain.h59heartguard.STOP";
    public static final String EXTRA_LOW = "low";
    public static final String EXTRA_HIGH = "high";
    public static final String EXTRA_SOUND = "sound";
    public static final String EXTRA_VIBRATION = "vibration";

    private static final String DEVICE_NAME = "H59_F603";
    private static final String DEVICE_ADDRESS = "31:30:44:36:F6:03";
    private static final UUID SERVICE_UUID = UUID.fromString("6e40fff0-b5a3-f393-e0a9-e50e24dcca9e");
    private static final UUID WRITE_UUID = UUID.fromString("6e400002-b5a3-f393-e0a9-e50e24dcca9e");
    private static final UUID NOTIFY_UUID = UUID.fromString("6e400003-b5a3-f393-e0a9-e50e24dcca9e");

    private BluetoothGatt gatt;
    private BluetoothGattCharacteristic writeChar;
    private int low = 50, high = 110;
    private boolean soundEnabled = true, vibrationEnabled = true;
    private long lastValidReading = 0, lastAlert = 0;
    private boolean running = false;
    private final Handler main = new Handler(Looper.getMainLooper());
    private ToneGenerator tone;
    private Vibrator vibrator;
    private static final String CHANNEL = "hr_alerts";

    @Override public void onCreate() {
        super.onCreate();
        vibrator = (Vibrator) getSystemService(VIBRATOR_SERVICE);
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel c = new NotificationChannel(CHANNEL, "Heart alerts", NotificationManager.IMPORTANCE_HIGH);
            c.setDescription("High and low heart-rate alerts from H59");
            ((NotificationManager)getSystemService(NOTIFICATION_SERVICE)).createNotificationChannel(c);
        }
        tone = new ToneGenerator(android.media.AudioManager.STREAM_NOTIFICATION, 90);
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null) {
            String action = intent.getAction();
            if (ACTION_START.equals(action)) {
                low = intent.getIntExtra(EXTRA_LOW, 50);
                high = intent.getIntExtra(EXTRA_HIGH, 110);
                soundEnabled = intent.getBooleanExtra(EXTRA_SOUND, true);
                vibrationEnabled = intent.getBooleanExtra(EXTRA_VIBRATION, true);
                running = true;
                lastAlert = 0;
                startForegroundNow("Connecting to H59_F603...");
                startScan();
            } else if (ACTION_STOP.equals(action)) {
                stopMonitoring();
            }
        }
        return START_STICKY;
    }

    private void startForegroundNow(String text) {
        Intent open = new Intent(this, MainActivity.class);
        PendingIntent pi = PendingIntent.getActivity(this, 0, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        Notification n = new Notification.Builder(this, CHANNEL)
                .setSmallIcon(android.R.drawable.ic_menu_info_details)
                .setContentTitle("H59 Heart Guard")
                .setContentText(text)
                .setOngoing(true)
                .setContentIntent(pi)
                .build();
        startForeground(42, n);
    }

    private boolean hasBlePermissions() {
        if (Build.VERSION.SDK_INT >= 31) {
            return checkSelfPermission(Manifest.permission.BLUETOOTH_SCAN) == PackageManager.PERMISSION_GRANTED &&
                    checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED;
        }
        return true;
    }

    private void startScan() {
        if (!hasBlePermissions()) return;
        BluetoothManager manager = (BluetoothManager)getSystemService(BLUETOOTH_SERVICE);
        BluetoothAdapter adapter = manager.getAdapter();
        if (adapter == null || !adapter.isEnabled()) {
            updateNotification("Bluetooth is disabled");
            return;
        }
        BluetoothLeScanner scanner = adapter.getBluetoothLeScanner();
        if (scanner == null) return;
        ScanCallback cb = new ScanCallback() {
            @Override public void onScanResult(int type, ScanResult result) {
                BluetoothDevice d = result.getDevice();
                String name = null;
                try { name = d.getName(); } catch (SecurityException ignored) {}
                if (DEVICE_ADDRESS.equalsIgnoreCase(d.getAddress()) || (name != null && name.toUpperCase(Locale.US).startsWith("H59"))) {
                    scanner.stopScan(this);
                    connect(d);
                }
            }
        };
        scanner.startScan(cb);
        main.postDelayed(() -> {
            try { scanner.stopScan(cb); } catch (Exception ignored) {}
        }, 10000);
    }

    private void connect(BluetoothDevice device) {
        if (!hasBlePermissions()) return;
        updateNotification("Connecting to " + DEVICE_NAME + "...");
        gatt = device.connectGatt(this, false, gattCallback, BluetoothDevice.TRANSPORT_LE);
    }

    private final BluetoothGattCallback gattCallback = new BluetoothGattCallback() {
        @Override public void onConnectionStateChange(BluetoothGatt g, int status, int newState) {
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                updateNotification("H59 connected — measuring");
                try { g.discoverServices(); } catch (SecurityException ignored) {}
            } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                writeChar = null;
                updateNotification("H59 disconnected — reconnecting");
                closeGatt();
                if (running) main.postDelayed(H59MonitorService.this::startScan, 3000);
            }
        }

        @Override public void onServicesDiscovered(BluetoothGatt g, int status) {
            BluetoothGattService s = g.getService(SERVICE_UUID);
            if (s == null) {
                updateNotification("H59 service not found");
                return;
            }
            writeChar = s.getCharacteristic(WRITE_UUID);
            BluetoothGattCharacteristic notify = s.getCharacteristic(NOTIFY_UUID);
            if (writeChar == null || notify == null) {
                updateNotification("H59 characteristics not found");
                return;
            }
            try {
                g.setCharacteristicNotification(notify, true);
                BluetoothGattDescriptor d = findDescriptor(notify);
                if (d != null) {
                    d.setValue(BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE);
                    g.writeDescriptor(d);
                }
            } catch (SecurityException ignored) {}
            // Start on-demand HR measurement, then realtime if needed.
            main.postDelayed(() -> sendCommand((byte)0x69, (byte)0x01), 600);
            main.postDelayed(() -> sendCommand((byte)0x1E, (byte)0x01), 13000);
        }

        @Override public void onCharacteristicChanged(BluetoothGatt g, BluetoothGattCharacteristic c) {
            parsePacket(c.getValue());
        }

        @Override public void onCharacteristicChanged(BluetoothGatt g, BluetoothGattCharacteristic c, byte[] value) {
            parsePacket(value);
        }
    };

    private BluetoothGattDescriptor findDescriptor(BluetoothGattCharacteristic c) {
        UUID uuid = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb");
        return c.getDescriptor(uuid);
    }

    private void sendCommand(byte opcode, byte payload) {
        if (gatt == null || writeChar == null) return;
        byte[] p = new byte[16];
        p[0] = opcode; p[1] = payload;
        int sum = 0;
        for (int i = 0; i < 15; i++) sum = (sum + (p[i] & 0xFF)) & 0xFF;
        p[15] = (byte)sum;
        try {
            writeChar.setWriteType(BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE);
            writeChar.setValue(p);
            gatt.writeCharacteristic(writeChar);
        } catch (SecurityException ignored) {}
    }

    private void parsePacket(byte[] d) {
        if (d == null || d.length != 16) return;
        int sum = 0;
        for (int i=0;i<15;i++) sum = (sum + (d[i]&0xFF)) & 0xFF;
        if ((d[15]&0xFF) != sum) return;
        int op = d[0] & 0xFF;
        if (op == 0x69 && d.length >= 4) {
            int code = d[2]&0xFF;
            int bpm = d[3]&0xFF;
            if (code == 0 && bpm >= 30 && bpm <= 220) handleHeartRate(bpm);
        } else if (op == 0x1E && d.length >= 3) {
            int bpm = (d[1]&0xFF)==0 ? (d[2]&0xFF) : (d[1]&0xFF);
            if (bpm >= 30 && bpm <= 220) handleHeartRate(bpm);
        }
    }

    private void handleHeartRate(int bpm) {
        lastValidReading = System.currentTimeMillis();
        String state = "Normal";
        if (bpm >= high) state = "High HR";
        else if (bpm <= low) state = "Low HR";
        updateNotification("H59 " + bpm + " BPM — " + state);
        if ((bpm >= high || bpm <= low) && System.currentTimeMillis() - lastAlert > 60000L) {
            lastAlert = System.currentTimeMillis();
            fireAlert(bpm >= high ? "HIGH HEART RATE" : "LOW HEART RATE", bpm);
        }
    }

    private void fireAlert(String title, int bpm) {
        String message = title + " — " + bpm + " BPM";
        if (soundEnabled && tone != null) {
            tone.startTone(ToneGenerator.TONE_PROP_BEEP2, 220);
            main.postDelayed(() -> tone.startTone(ToneGenerator.TONE_PROP_BEEP2, 220), 340);
        }
        if (vibrationEnabled && vibrator != null && (Build.VERSION.SDK_INT < 31 || checkSelfPermission(Manifest.permission.VIBRATE) == PackageManager.PERMISSION_GRANTED)) {
            long[] pattern = title.startsWith("HIGH") ? new long[]{0, 120, 100, 120} : new long[]{0, 500};
            if (Build.VERSION.SDK_INT >= 26) vibrator.vibrate(VibrationEffect.createWaveform(pattern, -1));
            else vibrator.vibrate(pattern, -1);
        }
        Intent open = new Intent(this, MainActivity.class);
        PendingIntent pi = PendingIntent.getActivity(this, 0, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        Notification.Builder n = new Notification.Builder(this, CHANNEL)
                .setSmallIcon(android.R.drawable.ic_dialog_alert)
                .setContentTitle(title)
                .setContentText(message)
                .setStyle(new Notification.BigTextStyle().bigText(message))
                .setAutoCancel(true)
                .setPriority(Notification.PRIORITY_MAX)
                .setContentIntent(pi);
        ((NotificationManager)getSystemService(NOTIFICATION_SERVICE)).notify((int)(System.currentTimeMillis()/1000), n.build());
    }

    private void updateNotification(String text) {
        Intent open = new Intent(this, MainActivity.class);
        PendingIntent pi = PendingIntent.getActivity(this, 0, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        Notification n = new Notification.Builder(this, CHANNEL)
                .setSmallIcon(android.R.drawable.ic_menu_compass)
                .setContentTitle("H59 Heart Guard")
                .setContentText(text)
                .setOngoing(true)
                .setContentIntent(pi)
                .build();
        try { ((NotificationManager)getSystemService(NOTIFICATION_SERVICE)).notify(42, n); } catch (Exception ignored) {}
    }

    private void stopMonitoring() {
        running = false;
        if (gatt != null) closeGatt();
        stopForeground(true);
        stopSelf();
    }

    private void closeGatt() {
        if (gatt != null) {
            try { gatt.disconnect(); } catch (Exception ignored) {}
            try { gatt.close(); } catch (Exception ignored) {}
            gatt = null;
        }
    }

    @Override public void onDestroy() {
        running = false;
        closeGatt();
        if (tone != null) tone.release();
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }
}
