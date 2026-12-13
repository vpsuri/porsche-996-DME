"""Repeatable source and packaged-app checks using synthetic responses only."""
from __future__ import annotations

import json
from pathlib import Path
import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from . import gui
from .desktop_session import DesktopSession
from .me72 import VALUES
from .safety import ME72_READ_ONLY, require_read_only_exact


class FastDemoSession(DesktopSession):
    def _exchange(self, command):
        if not self.demo or self.stop.is_set():
            raise InterruptedError()
        require_read_only_exact(command)
        time.sleep(0.01)
        return self.adapter.transact_exact(command, ME72_READ_ONLY, timeout=8)


def start_smoke_test(window, output: Path):
    output.mkdir(parents=True, exist_ok=True)
    original = gui.DesktopSession
    gui.DesktopSession = FastDemoSession
    state = {"stage": "read", "start": time.monotonic(), "error": None}
    timer = QTimer(window)

    def snapshot(name):
        QApplication.processEvents()
        window.grab().save(str(output / f"{name}.png"))

    def tick():
        try:
            if time.monotonic() - state["start"] > 40:
                raise AssertionError(f"GUI test timeout in stage {state['stage']}: {window.status.text()}")
            if state["stage"] == "read":
                if not window.is_ready or any(len(window.history[d.identifier]) < 2 for d in VALUES):
                    return
                assert window.values.rowCount() == 89
                assert window.info_entries["dme_type_id"]["value"] == "996US02"
                snapshot("live-data")
                default_size = window.size()
                state["visible_rows"] = window.values.viewport().height() // window.values.verticalHeader().defaultSectionSize()
                window.resize(window.minimumSize())
                snapshot("minimum-window")
                window.resize(default_size)
                QApplication.processEvents()
                window.value_search.setText("Misfire counter")
                assert sum(not window.values.isRowHidden(i) for i in range(89)) == 6
                snapshot("misfire-filter")
                window.value_search.clear()
                window.pause_button.click()
                assert not window.polling
                window.tabs.setCurrentIndex(1)
                window.fault_button.click()
                state["stage"] = "faults"
            elif state["stage"] == "faults":
                if window.faults.rowCount() != 1:
                    return
                assert window.faults.item(0, 1).text() == "115"
                snapshot("faults")
                window.raw_toggle.click()
                assert window.fault_raw.isVisible()
                snapshot("raw-response")
                window.raw_toggle.click()
                window.fault_tabs.setCurrentIndex(1)
                window.fault_search.setText("Mass air flow")
                assert any(not window.fault_catalogue.isRowHidden(i) for i in range(150))
                snapshot("fault-definitions")
                window.tabs.setCurrentIndex(2)
                snapshot("dme-information")
                window.disconnect_button.click()
                state["stage"] = "disconnect"
            elif state["stage"] == "disconnect":
                if window.engine or (window.worker and window.worker.is_alive()):
                    return
                path = window.current_path
                assert (path / "measurements.csv").is_file()
                assert (path / "traffic.jsonl").is_file()
                assert (path / "events.jsonl").is_file()
                metadata = json.loads((path / "session.json").read_text())
                assert metadata["read_only"] and metadata["status"] == "closed"
                window.tabs.setCurrentIndex(3)
                window.session_list.selectRow(0)
                snapshot("sessions")
                window.open_session_button.click()
                assert window.replay
                assert "Recorded demo" in window.session_mode.text()
                assert all(window.history[d.identifier] for d in VALUES)
                assert not window.fault_button.isEnabled()
                snapshot("recorded-session")
                state["stage"] = "done"
                (output / "result.json").write_text(json.dumps({
                    "passed": True, "measurements": 89, "requests": 7,
                    "fault_definitions": 150, "fault_read": True,
                    "search": True, "pause": True, "recording": True,
                    "reopen_session": True, "session": str(path),
                    "fully_visible_measurement_rows": state["visible_rows"],
                    "raw_response_toggle": True,
                }, indent=2), encoding="utf-8")
                timer.stop()
                gui.DesktopSession = original
                window.close()
        except Exception as exc:
            state["error"] = repr(exc)
            (output / "result.json").write_text(json.dumps({"passed": False, "error": repr(exc), "stage": state["stage"]}), encoding="utf-8")
            snapshot("failure")
            timer.stop()
            gui.DesktopSession = original
            window.close()

    window.select_all()
    window.demo_button.click()
    timer.timeout.connect(tick)
    timer.start(100)
    window._smoke_timer = timer
