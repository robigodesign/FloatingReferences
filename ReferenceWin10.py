import sys
import os
import json
import math
import ctypes
from pathlib import Path

from PySide6.QtCore import (
    Qt, QEvent, QPoint, QPointF, QRect, QRectF, QTimer, Signal, QObject,
    QPropertyAnimation, QEasingCurve, QUrl
)
from PySide6.QtGui import (
    QColor, QPainter, QPen, QBrush, QPixmap, QImage, QCursor, QAction,
    QTransform, QGuiApplication, QKeySequence, QDesktopServices
)
from PySide6.QtWidgets import (
    QApplication, QWidget, QMenu, QRubberBand, QPushButton, QToolTip,
    QGraphicsOpacityEffect, QMessageBox
)

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent


def resource_path(filename):
    if hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / filename
    return APP_DIR / filename


PRESETS_DIR = APP_DIR / "Presets"
SETTINGS_FILE = APP_DIR / "settings.ini"
MAX_PRESETS = 7
ACCENT = QColor(95, 190, 255)
MOON = QColor(220, 226, 239)
PANEL = QColor(28, 32, 43, 178)
TILE = QColor(120, 130, 150, 115)


def ensure_presets():
    PRESETS_DIR.mkdir(exist_ok=True)
    for i in range(1, MAX_PRESETS + 1):
        (PRESETS_DIR / f"{i:02d}").mkdir(exist_ok=True)


def load_settings():
    if not SETTINGS_FILE.exists():
        return {
            "current_preset": 1,
            "references": {},
            "tutorial_completed": False
        }

    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))

        if not isinstance(data, dict):
            raise ValueError("Некорректный формат настроек")

        if not isinstance(data.get("references", {}), dict):
            raise ValueError("Раздел references повреждён")

        data.setdefault("current_preset", 1)
        data.setdefault("references", {})
        data.setdefault("tutorial_completed", False)

        return data

    except Exception as exc:
        raise RuntimeError(
            f"Не удалось прочитать настройки: {exc}"
        ) from exc


def save_settings(data):
    temp_file = SETTINGS_FILE.with_name("settings.ini.tmp")
    backup_file = SETTINGS_FILE.with_name("settings.ini.bak")
    backup_temp = SETTINGS_FILE.with_name("settings.ini.bak.tmp")

    content = json.dumps(data, ensure_ascii=False, indent=2)

    try:
        if SETTINGS_FILE.exists():
            old_content = SETTINGS_FILE.read_bytes()
            old_data = json.loads(old_content.decode("utf-8"))

            if not isinstance(old_data, dict):
                raise ValueError("Существующий settings.ini повреждён")

            backup_temp.write_bytes(old_content)
            os.replace(backup_temp, backup_file)

        with open(temp_file, "w", encoding="utf-8") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())

        os.replace(temp_file, SETTINGS_FILE)

    except Exception:
        if temp_file.exists():
            temp_file.unlink()
        if backup_temp.exists():
            backup_temp.unlink()
        raise
def save_clipboard_image(preset, image):
    folder = PRESETS_DIR / f"{preset:02d}"
    folder.mkdir(parents=True, exist_ok=True)
    existing = sorted(folder.glob("reference_*.jpg"))
    number = len(existing) + 1
    path = folder / f"reference_{number:03d}.jpg"
    image.convertToFormat(QImage.Format_RGB32).save(str(path), "JPEG", 70)
    return path




class ReferenceWindow(QWidget):
    changed = Signal()

    def __init__(self, path, record, on_delete):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

        self.path = str(path)
        self.pixmap = QPixmap(self.path)
        self.on_delete = on_delete
        self.angle = float(record.get("angle", 0))
        self.scale = float(record.get("scale", 1))
        self.opacity = float(record.get("opacity", 1.0))
        self.opacity = max(0.1, min(1.0, self.opacity))
        self.setWindowOpacity(self.opacity)

        self.preset = int(record.get("preset", 1))
        self.ref_id = record.get("id", self.path)

        self.selected = False
        self.drag_mode = None
        self.manipulated = False
        self.drag_start = QPoint()
        self.start_size = None
        self.start_angle = 0
        self.start_center = QPoint()

        base_w = max(1, self.pixmap.width())
        base_h = max(1, self.pixmap.height())

        screen = QGuiApplication.primaryScreen().availableGeometry()
        max_w, max_h = screen.width() * .30, screen.height() * .30
        factor = min(1.0, max_w / base_w, max_h / base_h)

        self.base_w = max(1, int(base_w * factor))
        self.base_h = max(1, int(base_h * factor))

        self.scale = max(.05, self.scale)
        self.image_w = max(30, int(self.base_w * self.scale))
        self.image_h = max(30, int(self.base_h * self.scale))

        # Сохраняем старые координаты как левый верхний угол картинки.
        image_x = int(record.get("x", 80))
        image_y = int(record.get("y", 130))

        self.resize_bounds()
        self.move(
            image_x + self.image_w // 2 - self.width() // 2,
            image_y + self.image_h // 2 - self.height() // 2
        )

        self.setMouseTracking(True)
        self.show()

    def resize_bounds(self):
        # Квадратная рамка по диагонали изображения.
        # Она вмещает картинку при любом угле поворота.
        center = self.geometry().center() if self.width() else None

        diagonal = math.ceil(math.hypot(self.image_w, self.image_h)) + 16
        self.resize(diagonal, diagonal)

        if center is not None:
            self.move(
                center.x() - self.width() // 2,
                center.y() - self.height() // 2
            )

    def center_global(self):
        return self.geometry().center()

    def image_rect(self):
        cx = self.width() / 2
        cy = self.height() / 2
        return QRectF(
            cx - self.image_w / 2,
            cy - self.image_h / 2,
            self.image_w,
            self.image_h
        )

    def local_unrotated(self, point):
        c = QPointF(self.width() / 2, self.height() / 2)
        p = QPointF(point)

        a = math.radians(-self.angle)
        dx = p.x() - c.x()
        dy = p.y() - c.y()

        return QPointF(
            c.x() + dx * math.cos(a) - dy * math.sin(a),
            c.y() + dx * math.sin(a) + dy * math.cos(a)
        )

    def handle_points(self):
        r = self.image_rect()
        return [
            QPointF(r.left(), r.top()),
            QPointF(r.right(), r.top()),
            QPointF(r.right(), r.bottom()),
            QPointF(r.left(), r.bottom())
        ]

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        cx = self.width() / 2
        cy = self.height() / 2

        p.translate(cx, cy)
        p.rotate(self.angle)

        target = QRectF(
            -self.image_w / 2,
            -self.image_h / 2,
            self.image_w,
            self.image_h
        )

        p.drawPixmap(target, self.pixmap, QRectF(self.pixmap.rect()))

        if self.selected:
            p.setPen(QPen(ACCENT, 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(target)

            p.setBrush(QBrush(ACCENT))
            p.setPen(QPen(ACCENT, 1))

            r = 4
            corners = [
                QPointF(-self.image_w / 2, -self.image_h / 2),
                QPointF(self.image_w / 2, -self.image_h / 2),
                QPointF(self.image_w / 2, self.image_h / 2),
                QPointF(-self.image_w / 2, self.image_h / 2)
            ]

            for pt in corners:
                p.drawEllipse(pt, r, r)

    def hit_handle(self, point):
        q = self.local_unrotated(point)

        for i, c in enumerate(self.handle_points()):
            if math.hypot(q.x() - c.x(), q.y() - c.y()) <= 12:
                return i

        return None

    def cursor_for(self, pos):
        h = self.hit_handle(pos)

        if h is not None:
            self.setCursor(
                Qt.CursorShape.SizeFDiagCursor if h in (0, 2)
                else Qt.CursorShape.SizeBDiagCursor
            )
            return

        self.setCursor(Qt.CursorShape.ArrowCursor)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.on_delete(self)
            return

        if e.button() != Qt.MouseButton.LeftButton:
            return

        for widget in QApplication.topLevelWidgets():
            if isinstance(widget, ReferenceWindow) and widget is not self:
                widget.deselect()

        self.selected = True
        self.manipulated = False
        self.press_start = e.globalPosition().toPoint()

        self.raise_()

        self.drag_start = e.globalPosition().toPoint()
        self.start_size = (self.image_w, self.image_h)
        self.start_angle = self.angle
        self.start_center = self.geometry().center()

        if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.drag_mode = "rotate"
        else:
            handle = self.hit_handle(e.position())

            if handle is not None:
                self.drag_mode = ("resize", handle)
            else:
                self.drag_mode = "move"

        self.changed.emit()
        self.update()

    def mouseMoveEvent(self, e):
        if not self.drag_mode:
            self.cursor_for(e.position())
            return

        now = e.globalPosition().toPoint()
        dx = now.x() - self.drag_start.x()
        dy = now.y() - self.drag_start.y()

        if (abs(now.x() - self.press_start.x()) > 3 or
                abs(now.y() - self.press_start.y()) > 3):
            self.manipulated = True

        if self.drag_mode == "move":
            self.move(self.pos() + QPoint(dx, dy))
            self.drag_start = now

        elif isinstance(self.drag_mode, tuple) and self.drag_mode[0] == "resize":
            idx = self.drag_mode[1]
            sign = 1 if idx in (1, 2) else -1

            local_dx = (
                dx * math.cos(math.radians(self.angle)) +
                dy * math.sin(math.radians(self.angle))
            )
            local_dy = (
                -dx * math.sin(math.radians(self.angle)) +
                dy * math.cos(math.radians(self.angle))
            )

            change = (local_dx * sign + local_dy * sign) / 2

            start_w, start_h = self.start_size
            new_w = max(40, start_w + int(change * 2))
            ratio = start_h / max(1, start_w)
            new_h = max(30, int(new_w * ratio))

            self.image_w = new_w
            self.image_h = new_h
            self.scale = new_w / self.base_w

            self.resize_bounds()

        elif self.drag_mode == "rotate":
            # Вверх — против часовой стрелки, вниз — по часовой.
            vertical_delta = now.y() - self.press_start.y()
            self.angle = self.start_angle + vertical_delta * 0.5

        self.update()

    def mouseReleaseEvent(self, e):
        if self.drag_mode:
            self.drag_mode = None
            self.changed.emit()
            self.manipulated = False

        self.cursor_for(e.position())
    def wheelEvent(self, e):
        if not self.selected:
            e.ignore()
            return

        steps = e.angleDelta().y() / 120
        self.opacity = max(0.1, min(1.0, self.opacity + steps * 0.05))

        self.setWindowOpacity(self.opacity)
        self.changed.emit()
        e.accept()

    def deselect(self):
        self.selected = False
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def record(self):
        # Сохраняем координаты картинки, а не увеличенной рамки.
        return {
            "id": self.ref_id,
            "path": self.path,
            "preset": self.preset,
            "x": round(self.x() + (self.width() - self.image_w) / 2),
            "y": round(self.y() + (self.height() - self.image_h) / 2),
            "scale": self.scale,
            "angle": self.angle,
            "opacity": self.opacity
        }

class ScreenSelect(QWidget):
    captured = Signal(QImage)
    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setGeometry(QGuiApplication.primaryScreen().geometry())
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.origin = QPoint()
        self.current = QPoint()
        self.selecting = False
        self.rect = QRect()
        self.ok_button = QPushButton("OK", self)
        self.ok_button.setFixedSize(44, 28)
        self.ok_button.hide()
        self.ok_button.clicked.connect(self.accept)
        self.show()
        self.raise_()
        self.activateWindow()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 65))
        if not self.rect.isNull():
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            p.fillRect(self.rect, Qt.GlobalColor.transparent)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            p.setPen(QPen(ACCENT, 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(self.rect.normalized())

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.origin = e.position().toPoint()
            self.current = self.origin
            self.selecting = True
            self.ok_button.hide()
            self.update()

    def mouseMoveEvent(self, e):
        if self.selecting:
            self.current = e.position().toPoint()
            self.rect = QRect(self.origin, self.current).normalized()
            self.update()

    def mouseReleaseEvent(self, e):
        if self.selecting:
            self.selecting = False
            self.current = e.position().toPoint()
            self.rect = QRect(self.origin, self.current).normalized()
            if self.rect.width() > 4 and self.rect.height() > 4:
                self.ok_button.move(min(self.rect.right()-44, self.width()-48),
                                    min(self.rect.bottom()+5, self.height()-34))
                self.ok_button.show()
                self.update()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()

    def accept(self):
        rect = QRect(self.rect)
        self.hide()
        QTimer.singleShot(180, lambda: self.finish_capture(rect))

    def finish_capture(self, rect):
        screen = QGuiApplication.primaryScreen()
        pix = screen.grabWindow(0, rect.x(), rect.y(), rect.width(), rect.height())
        self.captured.emit(pix.toImage())
        self.close()


class HotkeyBridge(QObject):
    screen_capture = Signal()


class LocalPasteFilter(QObject):
    def __init__(self, overlay):
        super().__init__()
        self.overlay = overlay

    def eventFilter(self, watched, event):
        if event.type() != QEvent.Type.KeyPress:
            return False

        if not (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            return False

        active = QApplication.activeWindow()
        app_windows = [self.overlay, *self.overlay.references]

        if active not in app_windows:
            return False

        # Ctrl+C / Ctrl+X — копирование или немедленное вырезание
        if event.key() in (Qt.Key.Key_C, Qt.Key.Key_X):
            if not isinstance(active, ReferenceWindow) or not active.selected:
                return False

            image = active.pixmap.toImage()
            if image.isNull():
                return False

            # Сначала помещаем изображение в буфер обмена.
            QGuiApplication.clipboard().setImage(image)

            if event.key() == Qt.Key.Key_X:
                # Ctrl+X сразу удаляет исходный референс.
                self.overlay.pending_cut_ref = None
                self.overlay.pending_cut_image = None
                self.overlay.delete_reference(active)
            else:
                # Обычное копирование ничего не удаляет.
                self.overlay.pending_cut_ref = None
                self.overlay.pending_cut_image = None

            event.accept()
            return True

        # Ctrl+V — вставка изображения из буфера
        if event.key() == Qt.Key.Key_V:
            image = QGuiApplication.clipboard().image()
            if image.isNull():
                return False

            new_ref = self.overlay.add_image(image)
            if new_ref is None:
                return False

            event.accept()
            return True

        return False


class MainOverlay(QWidget):
    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Reference Presets")
        self.setFixedSize(232, 65)
        self.logo = QPixmap(str(resource_path("logo.png")))
        self.settings = load_settings()
        self.current_preset = int(self.settings.get("current_preset", 1))
        self.references = []

        # Временное хранение референса, вырезанного через Ctrl+X
        self.pending_cut_ref = None
        self.pending_cut_image = None

        self.dragging = False
        self.drag_offset = QPoint()
        self.setMouseTracking(True)
        QApplication.instance().installEventFilter(self)
        self.restore_references()
        self.update_preset_visibility()
        self.show()
        self.update()

    def restore_references(self):
        for rec in self.settings.get("references", {}).values():
            path = Path(rec.get("path", ""))
            if path.exists():
                self.add_reference(path, rec, save=False)

    def update_preset_visibility(self):
        for ref in self.references:
            if ref.preset == self.current_preset:
                ref.show()
            else:
                ref.hide()
                ref.deselect()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.MouseButtonPress:
            window = watched.window() if isinstance(watched, QWidget) else None

            if not isinstance(window, ReferenceWindow):
                for ref in self.references:
                    ref.deselect()

        elif event.type() in (
                QEvent.Type.WindowDeactivate,
                QEvent.Type.ApplicationDeactivate
        ):
            for ref in self.references:
                ref.deselect()

        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        # Фон панели
        p.setBrush(QBrush(PANEL))
        p.setPen(QPen(
            ACCENT if self.isActiveWindow() else QColor(0, 0, 0, 0), 1
        ))
        p.drawRoundedRect(QRectF(.5, .5, 231, 64), 9, 9)

        # Логотип
        if not self.logo.isNull():
            p.drawPixmap(8, 2, 216, 24, self.logo)

        # Кнопки пресетов
        gap, tile_w, tile_h = 7, 26, 29
        start_x, y = 5, 26

        for i in range(1, 8):
            x = start_x + (i - 1) * (tile_w + gap)
            active = i == self.current_preset

            p.setPen(QPen(QColor(0, 0, 0, 0), 0))
            p.setBrush(QBrush(MOON if active else TILE))
            p.drawRoundedRect(QRectF(x, y, tile_w, tile_h), 4, 4)

            p.setPen(QColor(20, 23, 30) if active else MOON)

            font = p.font()
            font.setBold(True)
            font.setPointSize(14)
            p.setFont(font)

            p.drawText(
                QRect(x, y, tile_w, tile_h),
                Qt.AlignmentFlag.AlignCenter,
                str(i)
            )

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.close()
            return

        if e.button() == Qt.MouseButton.LeftButton:
            x = e.position().x()
            y = e.position().y()

            # Клик по логотипу открывает X


            # Клик по кнопкам пресетов
            if 26 <= y <= 55 and 5 <= x <= 236:
                relative_x = x - 5
                i = int(relative_x // 33) + 1

                if 0 <= relative_x < 231 and relative_x % 33 < 26:
                    self.current_preset = i
                    self.settings["current_preset"] = i
                    self.update_preset_visibility()
                    self.save_all()
                    self.update()
                    return

            # Перетаскивание панели
            self.dragging = True
            self.drag_offset = e.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, e):
        if self.dragging:
            self.move(e.globalPosition().toPoint() - self.drag_offset)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.dragging = False

    def add_reference(self, path, record=None, save=True):
        record = dict(record or {})
        record.setdefault("preset", self.current_preset)
        record.setdefault("id", str(path))
        ref = ReferenceWindow(path, record, self.delete_reference)
        ref.changed.connect(self.save_all)
        self.references.append(ref)
        ref.show()
        if save:
            self.save_all()
        return ref

    def add_image(self, image):
        if image.isNull():
            return None

        path = save_clipboard_image(self.current_preset, image)
        return self.add_reference(
            path,
            {"preset": self.current_preset}
        )

    def delete_reference(self, ref):
        if ref in self.references:
            self.references.remove(ref)

        ref.close()

        try:
            path = Path(ref.path)
            if path.exists():
                path.unlink()
        except Exception as exc:
            print(f"Не удалось удалить файл референса: {exc}")

        self.save_all()
    def save_all(self):
        refs = {}
        for r in self.references:
            refs[r.ref_id] = r.record()
        self.settings["current_preset"] = self.current_preset
        self.settings["references"] = refs
        save_settings(self.settings)

    def start_screen_select(self):
        self.hide()
        selector = ScreenSelect()
        selector.captured.connect(self.add_image)
        selector.destroyed.connect(lambda: self.show())
        self._selector = selector

    def closeEvent(self, e):
        self.save_all()
        for r in self.references:
            r.close()
        QApplication.quit()

class TutorialOverlay(QWidget):
    def __init__(self, on_finished, settings):
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint
        )

        self.on_finished = on_finished
        self.settings = settings
        self.slide_number = 1
        self.pixmap = QPixmap()
        self.transitioning = True

        self.opacity_effect = QGraphicsOpacityEffect(self)
        self.opacity_effect.setOpacity(0)
        self.setGraphicsEffect(self.opacity_effect)

        self.setGeometry(QGuiApplication.primaryScreen().geometry())

        if not self.load_slide(1):
            print("Не найден первый слайд обучения: 01.jpg")
            QTimer.singleShot(0, self.finish_without_mark)
            return

        self.showFullScreen()
        self.animate(0, 1, self.ready)

    def load_slide(self, number):
        path = resource_path(f"{number:02d}.jpg")

        if not path.exists():
            return False

        pixmap = QPixmap(str(path))

        if pixmap.isNull():
            return False

        self.pixmap = pixmap
        self.update()
        return True

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0))

        if self.pixmap.isNull():
            return

        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        x = (self.width() - self.pixmap.width()) // 2
        y = (self.height() - self.pixmap.height()) // 2

        painter.drawPixmap(x, y, self.pixmap)

    def animate(self, start, end, callback):
        self.animation = QPropertyAnimation(
            self.opacity_effect,
            b"opacity",
            self
        )
        self.animation.setDuration(300)
        self.animation.setStartValue(start)
        self.animation.setEndValue(end)
        self.animation.setEasingCurve(
            QEasingCurve.Type.InOutCubic
        )
        self.animation.finished.connect(callback)
        self.animation.start()

    def ready(self):
        self.transitioning = False

    def mousePressEvent(self, event):
        if self.transitioning:
            return

        self.transitioning = True

        self.animate(
            self.opacity_effect.opacity(),
            0,
            self.show_next_slide
        )

    def show_next_slide(self):
        next_number = self.slide_number + 1

        if not self.load_slide(next_number):
            self.settings["tutorial_completed"] = True

            try:
                save_settings(self.settings)
            except Exception as exc:
                print(f"Ошибка сохранения настроек: {exc}")

            self.close()
            self.on_finished()
            return

        self.slide_number = next_number
        self.opacity_effect.setOpacity(0)
        self.animate(0, 1, self.ready)

    def finish_without_mark(self):
        self.close()
        self.on_finished()
def main():
    ensure_presets()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    def launch_main_overlay():
        overlay = MainOverlay()
        app.overlay = overlay

        try:
            import keyboard

            bridge = HotkeyBridge()
            bridge.screen_capture.connect(overlay.start_screen_select)

            paste_filter = LocalPasteFilter(overlay)
            app.installEventFilter(paste_filter)

            keyboard.add_hotkey(
                "ctrl+windows+c",
                bridge.screen_capture.emit,
                suppress=True
            )

            app.bridge = bridge
            app.paste_filter = paste_filter

            app.aboutToQuit.connect(
                lambda: keyboard.unhook_all()
            )

        except Exception as exc:
            print("Global hotkeys unavailable:", exc)
            print("Install keyboard and run the app with appropriate permissions.")

    try:
        settings = load_settings()
    except Exception as exc:
        QMessageBox.critical(None, "Ошибка настроек", str(exc))
        sys.exit(1)

    if settings.get("tutorial_completed", False):
        launch_main_overlay()
    else:
        tutorial = TutorialOverlay(launch_main_overlay, settings)
        app.tutorial = tutorial

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
