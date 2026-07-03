import sys
import serial
import serial.tools.list_ports
from PySide6.QtWidgets import *
from PySide6.QtCore import *
from PySide6.QtGui import *
import pyqtgraph as pg
import re
from collections import deque


# ---------- Класс для работы с последовательным портом в отдельном потоке ----------
class SerialWorker(QThread):
    data_received = Signal(str)
    error_occurred = Signal(str)

    def __init__(self, port, baudrate=9600):
        super().__init__()
        self.port = port
        self.baudrate = baudrate
        self.serial = None
        self.running = False

    def run(self):
        try:
            self.serial = serial.Serial(self.port, self.baudrate, timeout=1)
            self.running = True
            while self.running:
                if self.serial.in_waiting > 0:
                    line = self.serial.readline().decode('utf-8', errors='ignore').strip()
                    if line:
                        self.data_received.emit(line)
                self.msleep(10)
        except serial.SerialException as e:
            self.error_occurred.emit(f"Ошибка порта: {str(e)}")
        except Exception as e:
            self.error_occurred.emit(f"Ошибка: {str(e)}")
        finally:
            if self.serial and self.serial.is_open:
                self.serial.close()

    def stop(self):
        self.running = False
        if self.serial and self.serial.is_open:
            self.serial.close()
        self.quit()
        self.wait()

    def send_command(self, cmd):
        if self.serial and self.serial.is_open:
            self.serial.write((cmd + "\n").encode())


# ---------- Главное окно приложения ----------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Калибровка перчаточного контроллера")
        self.setMinimumSize(900, 700)

        # Переменные состояния
        self.sensor_values = [0.0] * 5
        self.sensor_raw = [0] * 5
        self.sensor_history = [deque(maxlen=100) for _ in range(5)]
        self.raw_mode = False
        self.cal_min = [0] * 5
        self.cal_max = [1023] * 5
        self.is_connected = False
        self.worker = None

        # Инициализация интерфейса
        self.init_ui()

        # Таймер для обновления графика
        self.plot_timer = QTimer()
        self.plot_timer.timeout.connect(self.update_plot)
        self.plot_timer.start(100)  # 10 раз в секунду

    def init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)

        # ---------- Панель управления ----------
        control_panel = QHBoxLayout()

        # Выбор порта
        self.port_combo = QComboBox()
        self.port_combo.setMinimumWidth(150)
        self.refresh_ports()

        # Кнопка обновления списка портов
        self.refresh_btn = QPushButton("Обновить")
        self.refresh_btn.clicked.connect(self.refresh_ports)

        # Кнопка подключения
        self.connect_btn = QPushButton("Подключиться")
        self.connect_btn.setStyleSheet("background-color: #4CAF50; color: white; font-weight: bold;")
        self.connect_btn.clicked.connect(self.toggle_connection)

        # Индикатор статуса
        self.status_label = QLabel("Отключено")
        self.status_label.setStyleSheet("color: red; font-weight: bold;")

        # Кнопка режима
        self.raw_mode_btn = QPushButton("Режим: Калибр.")
        self.raw_mode_btn.setCheckable(True)
        self.raw_mode_btn.clicked.connect(self.toggle_raw_mode)
        self.raw_mode_btn.setEnabled(False)

        control_panel.addWidget(QLabel("Порт:"))
        control_panel.addWidget(self.port_combo)
        control_panel.addWidget(self.refresh_btn)
        control_panel.addWidget(self.connect_btn)
        control_panel.addWidget(self.status_label)
        control_panel.addStretch()
        control_panel.addWidget(self.raw_mode_btn)

        main_layout.addLayout(control_panel)

        # ---------- Панель датчиков (5 штук) ----------
        sensors_widget = QWidget()
        sensors_layout = QGridLayout(sensors_widget)
        sensors_layout.setSpacing(10)

        # Заголовки
        sensors_layout.addWidget(QLabel("<b>Датчик</b>"), 0, 0)
        sensors_layout.addWidget(QLabel("<b>Значение</b>"), 0, 1)
        sensors_layout.addWidget(QLabel("<b>Индикатор</b>"), 0, 2)
        sensors_layout.addWidget(QLabel("<b>MIN</b>"), 0, 3)
        sensors_layout.addWidget(QLabel("<b>MAX</b>"), 0, 4)

        self.progress_bars = []
        self.value_labels = []
        self.min_labels = []
        self.max_labels = []
        self.calibrate_min_btns = []
        self.calibrate_max_btns = []

        # Цвета для датчиков
        colors = ['#FF6B6B', '#4ECDC4', '#45B7D1', '#96CEB4', '#FFEAA7']

        for i in range(5):
            row = i + 1
            # Название датчика
            sensors_layout.addWidget(QLabel(f"S{i + 1}"), row, 0)

            # Текущее значение
            val_label = QLabel("0.0 %")
            val_label.setFont(QFont("Arial", 12, QFont.Bold))
            val_label.setAlignment(Qt.AlignCenter)
            val_label.setMinimumWidth(80)
            sensors_layout.addWidget(val_label, row, 1)
            self.value_labels.append(val_label)

            # Прогресс-бар
            progress = QProgressBar()
            progress.setRange(0, 100)
            progress.setValue(0)
            progress.setStyleSheet(f"""
                QProgressBar {{
                    border: 2px solid grey;
                    border-radius: 7px;
                    text-align: center;
                }}
                QProgressBar::chunk {{
                    background-color: {colors[i]};
                    border-radius: 5px;
                }}
            """)
            progress.setMinimumHeight(30)
            sensors_layout.addWidget(progress, row, 2)
            self.progress_bars.append(progress)

            # MIN
            min_label = QLabel("0")
            min_label.setAlignment(Qt.AlignCenter)
            min_label.setStyleSheet("color: blue; font-weight: bold;")
            sensors_layout.addWidget(min_label, row, 3)
            self.min_labels.append(min_label)

            # MAX
            max_label = QLabel("1023")
            max_label.setAlignment(Qt.AlignCenter)
            max_label.setStyleSheet("color: red; font-weight: bold;")
            sensors_layout.addWidget(max_label, row, 4)
            self.max_labels.append(max_label)

        main_layout.addWidget(sensors_widget)

        # ---------- График ----------
        plot_widget = pg.GraphicsLayoutWidget()
        self.plot = plot_widget.addPlot(title="Динамика сигналов датчиков")
        self.plot.setLabel('left', 'Значение', units='%')
        self.plot.setLabel('bottom', 'Время', units='кадры')
        self.plot.setXRange(0, 100)
        self.plot.setYRange(0, 110)
        self.plot.showGrid(x=True, y=True)
        self.plot_curves = []
        plot_colors = ['#FF6B6B', '#4ECDC4', '#45B7D1', '#96CEB4', '#FFEAA7']
        for i in range(5):
            curve = self.plot.plot([], [], pen=pg.mkPen(color=plot_colors[i], width=2))
            self.plot_curves.append(curve)

        main_layout.addWidget(plot_widget, stretch=1)

        # ---------- Лог-панель ----------
        log_group = QGroupBox("Лог")
        log_layout = QVBoxLayout(log_group)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setMaximumHeight(80)
        log_layout.addWidget(self.log_text)
        main_layout.addWidget(log_group)

        # ---------- Калибровочные кнопки ----------
        cal_panel = QHBoxLayout()

        self.cal_min_all_btn = QPushButton("Запомнить MIN (разжать)")
        self.cal_min_all_btn.setStyleSheet("background-color: #2196F3; color: white; font-weight: bold;")
        self.cal_min_all_btn.clicked.connect(self.save_all_min)
        self.cal_min_all_btn.setEnabled(False)

        self.cal_max_all_btn = QPushButton("Запомнить MAX (сжать)")
        self.cal_max_all_btn.setStyleSheet("background-color: #FF5722; color: white; font-weight: bold;")
        self.cal_max_all_btn.clicked.connect(self.save_all_max)
        self.cal_max_all_btn.setEnabled(False)

        self.save_cal_btn = QPushButton("Сохранить калибровку")
        self.save_cal_btn.setStyleSheet("background-color: #4CAF50; color: white; font-weight: bold;")
        self.save_cal_btn.clicked.connect(self.save_calibration)
        self.save_cal_btn.setEnabled(False)

        self.reset_cal_btn = QPushButton("Сбросить")
        self.reset_cal_btn.clicked.connect(self.reset_calibration)
        self.reset_cal_btn.setEnabled(False)

        cal_panel.addStretch()
        cal_panel.addWidget(self.cal_min_all_btn)
        cal_panel.addWidget(self.cal_max_all_btn)
        cal_panel.addWidget(self.save_cal_btn)
        cal_panel.addWidget(self.reset_cal_btn)

        main_layout.addLayout(cal_panel)

    def refresh_ports(self):
        self.port_combo.clear()
        ports = serial.tools.list_ports.comports()
        for port in ports:
            self.port_combo.addItem(port.device)
        if self.port_combo.count() == 0:
            self.port_combo.addItem("Нет доступных портов")

    def toggle_connection(self):
        if self.is_connected:
            self.disconnect()
        else:
            self.connect()

    def connect(self):
        port = self.port_combo.currentText()
        if not port or port == "Нет доступных портов":
            QMessageBox.warning(self, "Ошибка", "Выберите COM-порт")
            return

        self.worker = SerialWorker(port)
        self.worker.data_received.connect(self.process_data)
        self.worker.error_occurred.connect(self.on_error)
        self.worker.start()

        self.is_connected = True
        self.connect_btn.setText("Отключиться")
        self.connect_btn.setStyleSheet("background-color: #f44336; color: white; font-weight: bold;")
        self.status_label.setText("Подключено")
        self.status_label.setStyleSheet("color: green; font-weight: bold;")
        self.raw_mode_btn.setEnabled(True)
        self.cal_min_all_btn.setEnabled(True)
        self.cal_max_all_btn.setEnabled(True)
        self.save_cal_btn.setEnabled(True)
        self.reset_cal_btn.setEnabled(True)
        self.log("Подключено к " + port)

        # Запрос текущих коэффициентов
        QTimer.singleShot(500, lambda: self.send_command("CAL?"))

    def disconnect(self):
        if self.worker:
            self.worker.stop()
            self.worker = None
        self.is_connected = False
        self.connect_btn.setText("Подключиться")
        self.connect_btn.setStyleSheet("background-color: #4CAF50; color: white; font-weight: bold;")
        self.status_label.setText("Отключено")
        self.status_label.setStyleSheet("color: red; font-weight: bold;")
        self.raw_mode_btn.setEnabled(False)
        self.cal_min_all_btn.setEnabled(False)
        self.cal_max_all_btn.setEnabled(False)
        self.save_cal_btn.setEnabled(False)
        self.reset_cal_btn.setEnabled(False)
        self.log("Отключено")

    def on_error(self, msg):
        self.log("ОШИБКА: " + msg)
        self.disconnect()
        QMessageBox.critical(self, "Ошибка", msg)

    def send_command(self, cmd):
        if self.worker:
            self.worker.send_command(cmd)

    def process_data(self, line):
        """Парсинг входящей строки и обновление интерфейса"""
        # Проверка на статусные сообщения
        if line.startswith("STATUS:"):
            self.log(line)
            return
        if line.startswith("READY"):
            self.log("Микроконтроллер готов")
            return
        if line.startswith("OK:"):
            self.log("✓ " + line)
            if "CALIBRATION_SAVED" in line:
                QMessageBox.information(self, "Успех", "Калибровка сохранена в память микроконтроллера!")
            return
        if line.startswith("ERROR:"):
            self.log("✗ " + line)
            QMessageBox.warning(self, "Ошибка", line)
            return
        if line.startswith("CMD:"):
            return
        if line.startswith("CAL:"):
            # Парсинг коэффициентов: CAL:min1,max1,min2,max2,...
            self.parse_calibration(line)
            return

        # Парсинг данных датчиков
        if line.startswith("S"):
            # Калиброванные данные: S1:45.2 S2:78.5 ...
            self.raw_mode = False
            self.raw_mode_btn.setChecked(False)
            self.raw_mode_btn.setText("Режим: Калибр.")
            pattern = r"S(\d+):([\d.]+)"
            matches = re.findall(pattern, line)
            for idx, val in matches:
                i = int(idx) - 1
                if 0 <= i < 5:
                    value = float(val)
                    self.sensor_values[i] = value
                    self.sensor_history[i].append(value)
                    self.progress_bars[i].setValue(int(value))
                    self.value_labels[i].setText(f"{value:.1f} %")

        elif line.startswith("R"):
            # Сырые данные: R1:523 R2:487 ...
            self.raw_mode = True
            self.raw_mode_btn.setChecked(True)
            self.raw_mode_btn.setText("Режим: Сырые")
            pattern = r"R(\d+):(\d+)"
            matches = re.findall(pattern, line)
            for idx, val in matches:
                i = int(idx) - 1
                if 0 <= i < 5:
                    value = int(val)
                    self.sensor_raw[i] = value
                    # Для сырых данных показываем прогресс относительно 1023
                    percent = int(value / 1023 * 100)
                    self.progress_bars[i].setValue(percent)
                    self.value_labels[i].setText(f"{value}")

    def parse_calibration(self, line):
        """Парсинг строки с коэффициентами: CAL:min1,max1,min2,max2,..."""
        try:
            payload = line[4:]  # Убираем "CAL:"
            parts = payload.split(',')
            if len(parts) == 10:
                for i in range(5):
                    min_val = int(parts[i * 2])
                    max_val = int(parts[i * 2 + 1])
                    self.cal_min[i] = min_val
                    self.cal_max[i] = max_val
                    self.min_labels[i].setText(str(min_val))
                    self.max_labels[i].setText(str(max_val))
                self.log("Коэффициенты загружены")
        except Exception as e:
            self.log("Ошибка парсинга CAL: " + str(e))

    def toggle_raw_mode(self):
        if not self.is_connected:
            return
        if self.raw_mode_btn.isChecked():
            self.send_command("RAW")
            self.log("Переключение в режим сырых данных")
        else:
            # Возврат в калиброванный режим - нужно пересохранить калибровку
            self.send_command("CAL?")
            QTimer.singleShot(300, lambda: self.log("Возврат в калиброванный режим"))

    def save_all_min(self):
        """Запомнить минимальные значения (пальцы разжаты)"""
        if self.raw_mode:
            # В режиме сырых данных используем текущие raw значения
            for i in range(5):
                if hasattr(self, 'sensor_raw') and i < len(self.sensor_raw):
                    self.cal_min[i] = self.sensor_raw[i]
                    self.min_labels[i].setText(str(self.cal_min[i]))
                    self.cal_max_labels[i] = self.max_labels[i]  # сохраняем для проверки
        else:
            # В калиброванном режиме нужно отправить запрос на сырые данные
            QMessageBox.information(self, "Информация",
                                    "Для калибровки MIN переключитесь в режим сырых данных (RAW)\n"
                                    "Затем разожмите пальцы и нажмите 'Запомнить MIN'")
            return
        self.log("MIN запомнены для всех датчиков")
        self.check_calibration_ready()

    def save_all_max(self):
        """Запомнить максимальные значения (пальцы сжаты в кулак)"""
        if self.raw_mode:
            for i in range(5):
                if hasattr(self, 'sensor_raw') and i < len(self.sensor_raw):
                    self.cal_max[i] = self.sensor_raw[i]
                    self.max_labels[i].setText(str(self.cal_max[i]))
        else:
            QMessageBox.information(self, "Информация",
                                    "Для калибровки MAX переключитесь в режим сырых данных (RAW)\n"
                                    "Затем сожмите пальцы в кулак и нажмите 'Запомнить MAX'")
            return
        self.log("MAX запомнены для всех датчиков")
        self.check_calibration_ready()

    def check_calibration_ready(self):
        """Проверка, что для всех датчиков заданы MIN и MAX"""
        for i in range(5):
            if self.cal_min[i] >= self.cal_max[i]:
                self.log("ВНИМАНИЕ: Для датчика S{} MIN({}) >= MAX({})".format(
                    i + 1, self.cal_min[i], self.cal_max[i]))
                self.save_cal_btn.setEnabled(False)
                return
        self.save_cal_btn.setEnabled(True)
        self.log("Калибровка готова к сохранению")

    def save_calibration(self):
        """Отправка коэффициентов на микроконтроллер"""
        if not self.is_connected:
            return

        # Формируем команду: CAL:min1,max1,min2,max2,...
        cmd = "CAL:"
        for i in range(5):
            if i > 0:
                cmd += ","
            cmd += f"{self.cal_min[i]},{self.cal_max[i]}"

        self.send_command(cmd)
        self.log("Отправка калибровки: " + cmd)
        self.save_cal_btn.setEnabled(False)

    def reset_calibration(self):
        reply = QMessageBox.question(self, "Подтверждение",
                                     "Сбросить калибровку к значениям по умолчанию?",
                                     QMessageBox.Yes | QMessageBox.No)
        if reply == QMessageBox.Yes:
            self.send_command("RESET")
            for i in range(5):
                self.cal_min[i] = 0
                self.cal_max[i] = 1023
                self.min_labels[i].setText("0")
                self.max_labels[i].setText("1023")
            self.log("Калибровка сброшена")
            self.save_cal_btn.setEnabled(False)

    def update_plot(self):
        """Обновление графика"""
        for i in range(5):
            if len(self.sensor_history[i]) > 1:
                self.plot_curves[i].setData(list(range(len(self.sensor_history[i]))),
                                            list(self.sensor_history[i]))

    def log(self, msg):
        timestamp = QDateTime.currentDateTime().toString("hh:mm:ss")
        self.log_text.append(f"[{timestamp}] {msg}")
        # Автопрокрутка вниз
        self.log_text.verticalScrollBar().setValue(
            self.log_text.verticalScrollBar().maximum()
        )


# ---------- Запуск приложения ----------
def main():
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    window = MainWindow()
    window.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()