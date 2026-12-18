import sys
import asyncio
import csv
import sqlite3
import time
import logging
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal, QTimer, QRectF, QPointF
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QLinearGradient, QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QLabel, QPushButton, QVBoxLayout,
    QHBoxLayout, QGridLayout, QFrame, QComboBox, QSpinBox, QCheckBox,
    QTableWidget, QTableWidgetItem, QHeaderView, QMessageBox, QFileDialog,
    QSystemTrayIcon, QMenu
)
from bleak import BleakClient, BleakScanner

APP_NAME = "H59 Monitor"
UART_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
UART_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
# Bluetooth SIG standard health services. These are optional; many H59 firmware
# versions expose only the proprietary UART service.
HR_MEASUREMENT = "00002a37-0000-1000-8000-00805f9b34fb"
PLX_CONTINUOUS = "00002a5f-0000-1000-8000-00805f9b34fb"
PLX_SPOT_CHECK = "00002a5e-0000-1000-8000-00805f9b34fb"
BP_MEASUREMENT = "00002a35-0000-1000-8000-00805f9b34fb"
KNOWN_NAMES = ("H59", "LIGE", "F603")
APP_DIR = Path.home() / "H59Monitor"
DB_PATH = APP_DIR / "readings.db"
APP_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    filename=str(APP_DIR / "ble-diagnostic.log"),
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    encoding="utf-8",
)
LOG = logging.getLogger("H59Monitor")


def command16(opcode: int, argument: int) -> bytes:
    packet = bytearray(16)
    packet[0], packet[1] = opcode & 0xFF, argument & 0xFF
    packet[15] = sum(packet[:15]) & 0xFF
    return bytes(packet)


def parse_sfloat(raw: bytes):
    """Decode Bluetooth IEEE-11073 16-bit SFLOAT; return None for sentinels."""
    if len(raw) != 2:
        return None
    value = int.from_bytes(raw, "little")
    mantissa = value & 0x0FFF
    if mantissa >= 0x0800:
        mantissa -= 0x1000
    exponent = (value >> 12) & 0x000F
    if exponent >= 0x08:
        exponent -= 0x10
    # Reserved SFLOAT values: NaN, NRes, +Inf, -Inf, reserved.
    if mantissa in (2047, -2048, -2047, -2046, -2045, -2044):
        return None
    return mantissa * (10 ** exponent)


def parse_standard_hr(data: bytes):
    if len(data) < 2:
        return None
    flags = data[0]
    bpm = int.from_bytes(data[1:3], "little") if flags & 0x01 else data[1]
    return bpm if 30 <= bpm <= 240 else None


def parse_spo2(data: bytes):
    # PLX Continuous Measurement / Spot-check: flags + SpO2 SFLOAT + pulse SFLOAT.
    if len(data) < 5:
        return None
    value = parse_sfloat(data[1:3])
    if value is None or not 50 <= value <= 100:
        return None
    return round(value, 1)


def parse_blood_pressure(data: bytes):
    # Blood Pressure Measurement: flags, systolic, diastolic, MAP as SFLOAT.
    if len(data) < 7:
        return None
    systolic = parse_sfloat(data[1:3])
    diastolic = parse_sfloat(data[3:5])
    mean = parse_sfloat(data[5:7])
    if systolic is None or diastolic is None or mean is None:
        return None
    if not (50 <= systolic <= 260 and 25 <= diastolic <= 160 and 30 <= mean <= 200):
        return None
    return round(systolic), round(diastolic), round(mean)


def parse_hr_packet(data: bytes):
    """Parse only captured/known 16-byte H59 UART HR response formats."""
    if len(data) != 16:
        return None
    if (sum(data[:15]) & 0xFF) != data[15]:
        return None
    opcode = data[0]
    if opcode == 0x69 and data[1] == 0x01:
        if data[2] != 0:
            return None
        bpm = data[3]
    elif opcode == 0x1E:
        # Realtime mode packet layout used by the earlier H59 implementation.
        bpm = data[2] if data[1] == 0 else data[1]
    else:
        return None
    return bpm if 30 <= bpm <= 220 else None


class BleWorker(QThread):
    devices_found = Signal(list)
    status = Signal(str)
    heart_rate = Signal(int, str)
    oxygen = Signal(float, str)
    blood_pressure = Signal(int, int, int, str)
    raw_packet = Signal(str)
    error = Signal(str)

    def __init__(self):
        super().__init__()
        self.loop = None
        self.client = None
        self._queue = None
        self._stop = False

    def run(self):
        asyncio.run(self._main())

    async def _main(self):
        self.loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue()
        await asyncio.sleep(0)
        while not self._stop:
            try:
                item = await asyncio.wait_for(self._queue.get(), timeout=0.25)
            except asyncio.TimeoutError:
                continue
            try:
                action, payload = item
                if action == "scan":
                    await self._scan()
                elif action == "identify":
                    await self._identify()
                elif action == "connect":
                    await self._connect(payload)
                elif action == "disconnect":
                    await self._disconnect()
                elif action == "write":
                    await self._write(payload)
                elif action == "quit":
                    self._stop = True
            except Exception as exc:
                LOG.exception("BLE worker action %s failed", action)
                self.status.emit("فشل الاتصال: " + str(exc)[:90])
                self.error.emit(str(exc))
            finally:
                self._queue.task_done()
        await self._disconnect()

    def submit(self, action, payload=None):
        if self.loop and self._queue:
            asyncio.run_coroutine_threadsafe(self._queue.put((action, payload)), self.loop)

    async def _scan(self):
        self.status.emit("جار البحث عن أجهزة Bluetooth LE...")
        LOG.info("Starting BLE scan")
        found = await BleakScanner.discover(timeout=10.0, return_adv=True)
        rows = []
        for key, value in found.items():
            device, adv = value
            name = device.name or adv.local_name or "جهاز غير مسمى"
            rssi = getattr(adv, "rssi", -127)
            service_uuids = [str(x).lower() for x in (adv.service_uuids or [])]
            manufacturer_ids = list((adv.manufacturer_data or {}).keys())
            LOG.info(
                "SCAN name=%r address=%s rssi=%s services=%s manufacturer_ids=%s",
                name, device.address, rssi, service_uuids, manufacturer_ids
            )
            rows.append((name, device.address, rssi, device))
        rows.sort(key=lambda x: (0 if any(k in x[0].upper() for k in KNOWN_NAMES) else 1, -x[2]))
        self.devices_found.emit(rows)
        self.status.emit(f"اكتمل البحث: {len(rows)} جهاز • الأقرب أولا")
        LOG.info("BLE scan finished: %d devices", len(rows))

    async def _identify(self):
        await self._disconnect()
        self.status.emit("جار البحث عن H59 وفحص أجهزة BLE...")
        LOG.info("Starting automatic H59 identification")
        found = await BleakScanner.discover(timeout=10.0, return_adv=True)
        candidates = []
        rows = []
        for _, (device, adv) in found.items():
            name = device.name or adv.local_name or "جهاز غير مسمى"
            rssi = getattr(adv, "rssi", -127)
            rows.append((name, device.address, rssi, device))
            candidates.append((rssi, name, device))
        rows.sort(key=lambda x: -x[2])
        self.devices_found.emit(rows)
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)

        for rssi, name, device in candidates[:10]:
            address = device.address
            self.status.emit(f"فحص {name} • {rssi} dBm")
            LOG.info("Probing BLE candidate name=%r address=%s rssi=%s", name, address, rssi)
            probe = BleakClient(device, timeout=15.0, winrt={"use_cached_services": False})
            try:
                await asyncio.wait_for(probe.connect(), timeout=10.0)
                if not probe.is_connected:
                    continue
                chars = {
                    c.uuid.lower()
                    for service in probe.services
                    for c in service.characteristics
                }
                LOG.info("Probe GATT %s: %s", address, sorted(chars))
                if UART_WRITE in chars and UART_NOTIFY in chars:
                    self.client = probe
                    await asyncio.wait_for(
                        self.client.start_notify(UART_NOTIFY, self._notification), timeout=8.0
                    )
                    for characteristic in (HR_MEASUREMENT, PLX_CONTINUOUS, PLX_SPOT_CHECK, BP_MEASUREMENT):
                        if characteristic in chars:
                            await asyncio.wait_for(
                                self.client.start_notify(characteristic, self._standard_notification),
                                timeout=8.0
                            )
                    for command in (
                        bytes.fromhex("1E01000000000000000000000000001F"),
                        bytes.fromhex("1E020000000000000000000000000020"),
                    ):
                        await asyncio.wait_for(
                            self.client.write_gatt_char(UART_WRITE, command, response=False),
                            timeout=5.0
                        )
                        await asyncio.sleep(0.35)
                    self.status.emit(f"تم تحديد H59 والاتصال به • {address}")
                    LOG.info("H59 identified and initialized at %s", address)
                    return
            except Exception as exc:
                LOG.warning("Candidate %s (%s) rejected: %s", address, name, exc)
            try:
                if probe.is_connected:
                    await probe.disconnect()
            except Exception:
                pass

        self.status.emit("لم يتم تحديد H59 • قرّب الساعة وافصل QWatch Pro ثم أعد الفحص")
        LOG.warning("No H59-compatible UART device found in scan")

    async def _connect(self, address):
        await self._disconnect()
        self.status.emit("جار الاتصال بالساعة...")
        device = address
        address_text = getattr(device, "address", str(device))
        LOG.info("Connecting to selected BLE device %s", address_text)
        # Pass the BLEDevice object returned by the same scan. On Windows,
        # passing only its address triggers a second discovery and can fail.
        # Force uncached GATT discovery because Windows may retain an old
        # attribute table that hides the H59 proprietary services.
        self.client = BleakClient(
            device, timeout=20.0, winrt={"use_cached_services": False}
        )
        try:
            await asyncio.wait_for(self.client.connect(), timeout=14.0)
            if not self.client.is_connected:
                raise RuntimeError("انتهت محاولة الاتصال دون إنشاء اتصال BLE.")
            self.status.emit("تم الاتصال • جار فحص خدمات الساعة...")
            LOG.info("BLE connected to %s; discovering fresh GATT services", address_text)

            # Bleak populates services during connect on Windows. Read them only
            # after the connection has completed.
            services = self.client.services
            available = {
                c.uuid.lower()
                for service in services
                for c in service.characteristics
            }
            LOG.info("GATT services: %s", sorted(service.uuid.lower() for service in services))
            LOG.info("GATT characteristics: %s", sorted(available))
            if UART_WRITE not in available or UART_NOTIFY not in available:
                found = ", ".join(sorted(available)) or "لا توجد خصائص"
                raise RuntimeError(
                    "اتصل الكمبيوتر بالجهاز، لكنه لا يطابق بروتوكول H59. "
                    "خصائص GATT المكتشفة: " + found
                )

            await asyncio.wait_for(
                self.client.start_notify(UART_NOTIFY, self._notification), timeout=8.0
            )
            for characteristic in (HR_MEASUREMENT, PLX_CONTINUOUS, PLX_SPOT_CHECK, BP_MEASUREMENT):
                if characteristic in available:
                    await asyncio.wait_for(
                        self.client.start_notify(characteristic, self._standard_notification),
                        timeout=8.0
                    )
                    LOG.info("Subscribed to standard health characteristic %s", characteristic)

            self.status.emit("متصل بالساعة • تفعيل قياس النبض")
            LOG.info("H59 UART notifications enabled")

            # Commands confirmed in the user's Gadgetbridge capture for H59.
            for command in (
                bytes.fromhex("1E01000000000000000000000000001F"),
                bytes.fromhex("1E020000000000000000000000000020"),
            ):
                await asyncio.wait_for(
                    self.client.write_gatt_char(UART_WRITE, command, response=False),
                    timeout=5.0
                )
                await asyncio.sleep(0.35)

            # Do not issue guessed measurement commands. The UART capture
            # confirms the HR-history request format, but not live BP/respiration.
            LOG.info("H59 connection initialized; waiting for incoming UART notifications")
            standard = [x for x in (HR_MEASUREMENT, PLX_CONTINUOUS, PLX_SPOT_CHECK, BP_MEASUREMENT) if x in available]
            if not standard:
                self.status.emit("متصل • بروتوكول H59 نشط • بانتظار بيانات الساعة")
            else:
                self.status.emit("متصل • ملفات BLE الصحية القياسية المكتشفة")
        except Exception:
            LOG.exception("BLE connection/initialization failed for %s", address_text)
            try:
                if self.client and self.client.is_connected:
                    await self.client.disconnect()
            finally:
                self.client = None
            raise

    def _notification(self, sender, data: bytearray):
        packet = bytes(data)
        self.raw_packet.emit(packet.hex(" ").upper())
        LOG.info("UART RX %s", packet.hex().upper())
        bpm = parse_hr_packet(packet)
        if bpm is not None:
            self.heart_rate.emit(bpm, datetime.now().strftime("%H:%M:%S"))

    def _standard_notification(self, sender, data: bytearray):
        packet = bytes(data)
        stamp = datetime.now().strftime("%H:%M:%S")
        characteristic = str(getattr(sender, "uuid", sender)).lower()
        self.raw_packet.emit(f"{characteristic[-8:]}: {packet.hex(' ').upper()}")
        if characteristic == HR_MEASUREMENT:
            bpm = parse_standard_hr(packet)
            if bpm is not None:
                self.heart_rate.emit(bpm, stamp)
        elif characteristic in (PLX_CONTINUOUS, PLX_SPOT_CHECK):
            spo2 = parse_spo2(packet)
            if spo2 is not None:
                self.oxygen.emit(spo2, stamp)
        elif characteristic == BP_MEASUREMENT:
            bp = parse_blood_pressure(packet)
            if bp is not None:
                self.blood_pressure.emit(bp[0], bp[1], bp[2], stamp)

    async def _write(self, data):
        if self.client and self.client.is_connected:
            await self.client.write_gatt_char(UART_WRITE, data, response=False)

    async def _disconnect(self):
        if self.client:
            try:
                if self.client.is_connected:
                    await self.client.disconnect()
            finally:
                self.client = None
        self.status.emit("غير متصل")

    def stop_worker(self):
        self.submit("quit")


class Trend(QWidget):
    def __init__(self):
        super().__init__()
        self.values = []
        self.setMinimumHeight(190)

    def add_value(self, value):
        self.values.append(value)
        self.values = self.values[-80:]
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(12, 12, -12, -12)
        p.fillRect(self.rect(), QColor("#101923"))
        for i in range(1, 5):
            y = r.top() + r.height() * i / 5
            p.setPen(QPen(QColor("#253442"), 1, Qt.DashLine))
            p.drawLine(int(r.left()), int(y), int(r.right()), int(y))
        if len(self.values) < 2:
            p.setPen(QColor("#718293"))
            p.drawText(r, Qt.AlignCenter, "سيظهر منحنى النبض بعد استقبال القراءات")
            return
        lo, hi = 35, 180
        points = []
        for i, val in enumerate(self.values):
            x = r.left() + (r.width() * i / max(1, len(self.values)-1))
            y = r.bottom() - ((max(lo, min(hi, val))-lo)/(hi-lo))*r.height()
            points.append(QPointF(x, y))
        pen = QPen(QColor("#FF6655"), 3)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        for a, b in zip(points, points[1:]):
            p.drawLine(a, b)
        p.setBrush(QColor("#FF6655"))
        p.setPen(Qt.NoPen)
        p.drawEllipse(points[-1], 4, 4)


class MonitorWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(1080, 680)
        self.setStyleSheet("""
            QMainWindow, QWidget { background:#080D13; color:#E8EEF4; font-family:'Segoe UI'; }
            QFrame#panel { background:#111A24; border:1px solid #202D3A; border-radius:16px; }
            QLabel#muted { color:#91A0AE; }
            QLabel#big { color:#FFFFFF; font-size:76px; font-weight:700; }
            QLabel#unit { color:#8FA0AF; font-size:16px; letter-spacing:2px; }
            QPushButton { background:#263645; color:white; border:0; border-radius:10px; padding:12px 18px; font-size:14px; font-weight:600; }
            QPushButton#primary { background:#E65349; }
            QPushButton#danger { background:#6C3035; }
            QComboBox, QSpinBox { background:#0B121A; border:1px solid #2A3948; border-radius:8px; padding:9px; min-height:22px; color:#F0F4F8; }
            QCheckBox { color:#DCE5ED; spacing:8px; }
            QTableWidget { background:#0D151E; border:1px solid #263442; border-radius:8px; gridline-color:#24313D; }
            QHeaderView::section { background:#1A2632; color:#B8C6D2; border:0; padding:8px; }
        """)
        self.worker = BleWorker()
        self.worker.devices_found.connect(self.populate_devices)
        self.worker.status.connect(self.set_status)
        self.worker.heart_rate.connect(self.on_bpm)
        self.worker.oxygen.connect(self.on_oxygen)
        self.worker.blood_pressure.connect(self.on_blood_pressure)
        self.worker.raw_packet.connect(self.on_raw)
        self.worker.error.connect(self.on_error)
        self.worker.start()

        self._alert_times = []
        self._last_alert = 0
        self._high_count = self._low_count = 0
        self._last_bpm = None
        self._build_ui()
        self._init_db()
        self._load_history()
        self.showFullScreen()

    def _panel(self):
        f = QFrame()
        f.setObjectName("panel")
        return f

    def _metric_value(self, value, title, unit, color):
        label = QLabel(value)
        label.setAlignment(Qt.AlignCenter)
        label.setStyleSheet(f"font-size:48px;font-weight:700;color:{color};")
        return label

    def _metric_tile(self, title, value_label, unit, state_label):
        tile = QFrame()
        tile.setStyleSheet("QFrame{background:#0B131C;border:1px solid #263442;border-radius:14px;}")
        layout = QVBoxLayout(tile)
        layout.setContentsMargins(10, 16, 10, 16)
        name = self._label(title, 15, "#A9B7C4", True)
        name.setAlignment(Qt.AlignCenter)
        unit_label = self._label(unit, 11, "#718293", True)
        unit_label.setAlignment(Qt.AlignCenter)
        state_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(name)
        layout.addStretch(1)
        layout.addWidget(value_label)
        layout.addWidget(unit_label)
        layout.addWidget(state_label)
        layout.addStretch(1)
        return tile

    def _label(self, text, size=13, color="#E8EEF4", bold=False):
        l = QLabel(text)
        l.setStyleSheet(f"font-size:{size}px;color:{color};" + ("font-weight:700;" if bold else ""))
        return l

    def _build_ui(self):
        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(26, 20, 26, 20)
        outer.setSpacing(14)

        header = QHBoxLayout()
        branding = QVBoxLayout()
        branding.addWidget(self._label("H59 MONITOR", 25, "#FFFFFF", True))
        branding.addWidget(self._label("نظام مراقبة نبض القلب عبر Bluetooth LE", 12, "#91A0AE"))
        header.addLayout(branding)
        header.addStretch()
        self.status_label = self._label("غير متصل", 14, "#F4B45E", True)
        header.addWidget(self.status_label)
        fs_btn = QPushButton("ملء الشاشة  F11")
        fs_btn.clicked.connect(self.toggle_fullscreen)
        header.addWidget(fs_btn)
        outer.addLayout(header)

        top = QHBoxLayout()
        left = self._panel()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(20, 16, 20, 16)
        metrics = QGridLayout()
        metrics.setSpacing(12)
        self.bpm = self._metric_value("--", "معدل النبض", "BPM", "#FFFFFF")
        self.spo2 = self._metric_value("--", "الأكسجين في الدم", "SpO2 %", "#62C7FF")
        self.bp = self._metric_value("-- / --", "ضغط الدم", "mmHg", "#D8A7FF")
        self.bp.setStyleSheet("font-size:34px;font-weight:700;color:#D8A7FF;")
        self.hr_state = self._label("بانتظار الاتصال بالساعة", 13, "#8FA0AF", True)
        self.spo2_state = self._label("لا توجد قراءة أكسجين مؤكدة", 11, "#778897")
        self.bp_state = self._label("لا توجد قراءة ضغط مؤكدة", 11, "#778897")
        metrics.addWidget(self._metric_tile("معدل ضربات القلب", self.bpm, "BPM", self.hr_state), 0, 0)
        metrics.addWidget(self._metric_tile("تشبع الأكسجين", self.spo2, "SpO2 %", self.spo2_state), 0, 1)
        metrics.addWidget(self._metric_tile("ضغط الدم", self.bp, "mmHg", self.bp_state), 0, 2)
        ll.addLayout(metrics, 1)
        self.last_update = self._label("آخر تحديث: --", 11, "#778897")
        ll.addWidget(self.last_update)
        top.addWidget(left, 3)

        right = self._panel()
        rr = QVBoxLayout(right)
        rr.setContentsMargins(18, 18, 18, 18)
        rr.addWidget(self._label("إعدادات المراقبة", 17, "#FFFFFF", True))
        rr.addWidget(self._label("حد النبض المنخفض (BPM)", 12, "#9DABB8"))
        self.low = QSpinBox(); self.low.setRange(30, 219); self.low.setValue(50)
        rr.addWidget(self.low)
        rr.addWidget(self._label("حد النبض المرتفع (BPM)", 12, "#9DABB8"))
        self.high = QSpinBox(); self.high.setRange(31, 220); self.high.setValue(110)
        rr.addWidget(self.high)
        self.sound_check = QCheckBox("صوت تنبيه مزدوج")
        self.sound_check.setChecked(True)
        rr.addWidget(self.sound_check)
        rr.addSpacing(10)
        rr.addWidget(self._label("أجهزة Bluetooth المكتشفة", 12, "#9DABB8"))
        self.device_combo = QComboBox()
        self.device_combo.addItem("ابحث عن الأجهزة أولا")
        rr.addWidget(self.device_combo)
        scan = QPushButton("بحث عن الساعة")
        scan.clicked.connect(lambda: self.worker.submit("scan"))
        rr.addWidget(scan)
        identify = QPushButton("تحديد H59 تلقائيا")
        identify.clicked.connect(lambda: self.worker.submit("identify"))
        rr.addWidget(identify)
        connect = QPushButton("اتصال ومراقبة")
        connect.setObjectName("primary")
        connect.clicked.connect(self.connect_device)
        rr.addWidget(connect)
        disconnect = QPushButton("قطع الاتصال")
        disconnect.setObjectName("danger")
        disconnect.clicked.connect(lambda: self.worker.submit("disconnect"))
        rr.addWidget(disconnect)
        rr.addStretch()
        top.addWidget(right, 2)
        outer.addLayout(top, 5)

        graph_panel = self._panel()
        gl = QVBoxLayout(graph_panel)
        gl.setContentsMargins(16, 12, 16, 12)
        gl.addWidget(self._label("اتجاه معدل النبض — قراءات مستلمة فقط", 14, "#DCE5ED", True))
        self.graph = Trend()
        gl.addWidget(self.graph)
        outer.addWidget(graph_panel, 2)

        bottom = QHBoxLayout()
        history_panel = self._panel()
        hl = QVBoxLayout(history_panel)
        hl.setContentsMargins(12, 10, 12, 10)
        hrow = QHBoxLayout()
        hrow.addWidget(self._label("سجل القراءات والتنبيهات", 14, "#DCE5ED", True))
        hrow.addStretch()
        export_btn = QPushButton("تصدير CSV")
        export_btn.clicked.connect(self.export_csv)
        hrow.addWidget(export_btn)
        hl.addLayout(hrow)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["الوقت", "النبض", "الحالة"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setMaximumHeight(145)
        hl.addWidget(self.table)
        bottom.addWidget(history_panel, 1)
        outer.addLayout(bottom, 2)

        footer = QHBoxLayout()
        self.raw_label = self._label("BLE: لا توجد حزم بعد", 10, "#657786")
        footer.addWidget(self.raw_label)
        footer.addStretch()
        footer.addWidget(self._label("H59 ليس جهازا طبيا • لا تستخدمه للتشخيص أو الطوارئ", 10, "#657786"))
        outer.addLayout(footer)

        self.setCentralWidget(central)
        self.tray = QSystemTrayIcon(self)
        self.tray.setToolTip(APP_NAME)
        self.tray.setVisible(True)

        exit_action = QAction("إغلاق", self)
        exit_action.triggered.connect(self.close)
        self.addAction(exit_action)
        exit_action.setShortcut(QKeySequence("Ctrl+Q"))

    def _init_db(self):
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(DB_PATH) as con:
            con.execute("""CREATE TABLE IF NOT EXISTS readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL, bpm INTEGER NOT NULL, state TEXT NOT NULL
            )""")

    def _load_history(self):
        with sqlite3.connect(DB_PATH) as con:
            rows = con.execute("SELECT timestamp,bpm,state FROM readings ORDER BY id DESC LIMIT 8").fetchall()
        for row in reversed(rows):
            self._add_row(*row)

    def _add_row(self, timestamp, bpm, state):
        self.table.insertRow(0)
        for col, value in enumerate((timestamp, str(bpm), state)):
            item = QTableWidgetItem(value)
            item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(0, col, item)
        while self.table.rowCount() > 8:
            self.table.removeRow(self.table.rowCount()-1)

    def populate_devices(self, rows):
        self.device_combo.clear()
        for name, address, rssi, device in rows:
            self.device_combo.addItem(f"{name}  |  {address}  |  {rssi} dBm", device)
        if not rows:
            self.device_combo.addItem("لم يتم العثور على أجهزة")

    def connect_device(self):
        device = self.device_combo.currentData()
        if not device:
            QMessageBox.warning(self, "اختيار الجهاز", "ابحث عن أجهزة Bluetooth واختر ساعة H59.")
            return
        if self.low.value() >= self.high.value():
            QMessageBox.warning(self, "إعدادات غير صحيحة", "يجب أن يكون الحد الأدنى أقل من الحد الأعلى.")
            return
        self.worker.submit("connect", device)

    def set_status(self, value):
        self.status_label.setText(value)
        self.status_label.setStyleSheet("font-size:14px;font-weight:700;color:" +
            ("#49D69B" if "متصل" in value and "غير متصل" not in value else "#F4B45E"))

    def on_raw(self, packet):
        self.raw_label.setText("BLE RX: " + packet[:58])

    def on_bpm(self, bpm, timestamp):
        self._last_bpm = bpm
        self.bpm.setText(str(bpm))
        state = "طبيعي ضمن الحدود"
        color = "#49D69B"
        if bpm >= self.high.value():
            state, color = "أعلى من الحد المحدد", "#FF6655"
            self._high_count += 1
            self._low_count = 0
        elif bpm <= self.low.value():
            state, color = "أقل من الحد المحدد", "#F4B45E"
            self._low_count += 1
            self._high_count = 0
        else:
            self._high_count = self._low_count = 0
        self.hr_state.setText(state)
        self.hr_state.setStyleSheet(f"font-size:13px;font-weight:700;color:{color}")
        self.last_update.setText("آخر تحديث للنبض: " + timestamp)
        self.graph.add_value(bpm)
        with sqlite3.connect(DB_PATH) as con:
            con.execute("INSERT INTO readings(timestamp,bpm,state) VALUES(?,?,?)", (timestamp, bpm, state))
        self._add_row(timestamp, bpm, state)
        if (self._high_count >= 2 or self._low_count >= 2) and time.time() - self._last_alert > 60:
            self._last_alert = time.time()
            self._high_count = self._low_count = 0
            self.alert(bpm, state)


    def on_oxygen(self, value, timestamp):
        self.spo2.setText(f"{value:g}")
        self.spo2_state.setText("قراءة مستلمة من مستشعر BLE")
        self.spo2_state.setStyleSheet("font-size:11px;color:#49D69B")
        self.last_update.setText("آخر تحديث للأكسجين: " + timestamp)

    def on_blood_pressure(self, systolic, diastolic, mean, timestamp):
        self.bp.setText(f"{systolic} / {diastolic}")
        self.bp_state.setText(f"MAP {mean} mmHg • قراءة BLE")
        self.bp_state.setStyleSheet("font-size:11px;color:#49D69B")
        self.last_update.setText("آخر تحديث للضغط: " + timestamp)

    def alert(self, bpm, state):
        self.tray.showMessage("H59 Monitor — تنبيه نبض", f"{state}: {bpm} BPM", QSystemTrayIcon.Warning, 8000)
        if self.sound_check.isChecked():
            try:
                import winsound
                winsound.Beep(880 if bpm >= self.high.value() else 520, 170)
                winsound.Beep(660 if bpm >= self.high.value() else 420, 240)
            except Exception:
                QApplication.beep()

    def on_error(self, message):
        self.set_status("خطأ في الاتصال")
        LOG.error("UI BLE error: %s", message)
        QMessageBox.warning(
            self, "Bluetooth",
            message + "\\n\\nملف التشخيص: " + str(APP_DIR / "ble-diagnostic.log")
        )

    def export_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, "تصدير سجل القراءات", "H59_readings.csv", "CSV (*.csv)")
        if not path:
            return
        with sqlite3.connect(DB_PATH) as con:
            rows = con.execute("SELECT timestamp,bpm,state FROM readings ORDER BY id").fetchall()
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["Time", "BPM", "State"])
            writer.writerows(rows)
        QMessageBox.information(self, "تم التصدير", f"تم حفظ {len(rows)} قراءة.")

    def toggle_fullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F11:
            self.toggle_fullscreen()
        elif event.key() == Qt.Key_Escape and self.isFullScreen():
            self.showNormal()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        try:
            self.worker.submit("disconnect")
            self.worker.stop_worker()
            self.worker.wait(2500)
        except Exception:
            pass
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    window = MonitorWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
