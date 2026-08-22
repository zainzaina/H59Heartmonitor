// Developed by Zain Abuzaid
// H59 Heart Guard - direct H59 BLE monitoring
package com.zain.h59heartguard;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.TextView;

public class MainActivity extends Activity {
    private static final int REQ_PERMS = 100;
    private TextView status, hr, alertState;
    private EditText lowLimit, highLimit;
    private CheckBox sound, vibration;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        setContentView(R.layout.activity_main);
        status = findViewById(R.id.status);
        hr = findViewById(R.id.hr);
        alertState = findViewById(R.id.alertState);
        lowLimit = findViewById(R.id.lowLimit);
        highLimit = findViewById(R.id.highLimit);
        sound = findViewById(R.id.sound);
        vibration = findViewById(R.id.vibration);

        Button connect = findViewById(R.id.connect);
        Button stop = findViewById(R.id.stop);
        connect.setOnClickListener(v -> startMonitoring());
        stop.setOnClickListener(v -> stopMonitoring());

        requestPermissionsIfNeeded();
    }

    private void requestPermissionsIfNeeded() {
        if (Build.VERSION.SDK_INT >= 31) {
            requestPermissions(new String[]{Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.POST_NOTIFICATIONS}, REQ_PERMS);
        } else if (Build.VERSION.SDK_INT >= 23) {
            requestPermissions(new String[]{Manifest.permission.BLUETOOTH, Manifest.permission.BLUETOOTH_ADMIN}, REQ_PERMS);
        }
    }

    private int intValue(EditText e, int fallback) {
        try { return Integer.parseInt(e.getText().toString().trim()); }
        catch (Exception ex) { return fallback; }
    }

    private void startMonitoring() {
        Intent i = new Intent(this, H59MonitorService.class);
        i.setAction(H59MonitorService.ACTION_START);
        i.putExtra(H59MonitorService.EXTRA_LOW, Math.max(20, Math.min(220, intValue(lowLimit, 50))));
        i.putExtra(H59MonitorService.EXTRA_HIGH, Math.max(30, Math.min(240, intValue(highLimit, 110))));
        i.putExtra(H59MonitorService.EXTRA_SOUND, sound.isChecked());
        i.putExtra(H59MonitorService.EXTRA_VIBRATION, vibration.isChecked());
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(i); else startService(i);
        status.setText("Starting H59 connection...");
    }

    private void stopMonitoring() {
        Intent i = new Intent(this, H59MonitorService.class);
        i.setAction(H59MonitorService.ACTION_STOP);
        startService(i);
        status.setText("Stopped");
        hr.setText("--");
        alertState.setText("NORMAL");
    }
}
