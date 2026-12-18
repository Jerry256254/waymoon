from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from bubble import BubbleApplication, BubbleWindow, Gdk
from settings import default_settings


class BubbleControlTests(unittest.TestCase):
    def test_submit_uses_the_saved_settings_mode(self) -> None:
        data = default_settings()
        data["mode"] = "guide"
        data["screen_consent"] = True
        store = SimpleNamespace(data=data, backend_environment=Mock(return_value={}))
        window = SimpleNamespace(
            _process=None,
            store=store,
            fake=True,
            app_run="/bin/false",
            set_status=Mock(),
            open_settings=Mock(),
            start_backend=Mock(),
        )

        BubbleWindow.submit(window, "hello")

        command = window.start_backend.call_args.args[0]
        self.assertEqual(command[command.index("--mode") + 1], "guide")
        self.assertEqual(window.start_backend.call_args.kwargs["mode"], "guide")
        window.open_settings.assert_not_called()

    @patch("bubble.Gdk.Toplevel.begin_move")
    def test_drag_handle_uses_the_native_toplevel_move(self, begin_move: Mock) -> None:
        surface = Mock()
        device = Mock()
        gesture = Mock()
        gesture.get_current_event_device.return_value = device
        gesture.get_current_button.return_value = 1
        gesture.get_current_event_time.return_value = 1234
        window = SimpleNamespace(get_surface=Mock(return_value=surface))

        BubbleWindow._start_window_move(window, gesture, 1, 12.0, 34.0)

        gesture.set_state.assert_called_once()
        begin_move.assert_called_once_with(surface, device, 1, 12.0, 34.0, 1234)

    @patch("bubble.Gdk.Toplevel.begin_move")
    def test_drag_without_a_device_does_nothing(self, begin_move: Mock) -> None:
        gesture = Mock()
        gesture.get_current_event_device.return_value = None
        window = SimpleNamespace(get_surface=Mock(return_value=Mock()))

        BubbleWindow._start_window_move(window, gesture, 1, 0.0, 0.0)

        begin_move.assert_not_called()
        gesture.set_state.assert_not_called()

    def test_minimize_button_hides_to_the_background(self) -> None:
        window = SimpleNamespace(set_status=Mock(), hide=Mock())

        BubbleWindow.on_minimize(window)

        window.set_status.assert_called_once_with("")
        window.hide.assert_called_once_with()

    def test_shortcut_restores_a_minimized_window(self) -> None:
        bubble = Mock()
        bubble.get_visible.return_value = True
        bubble.get_mapped.return_value = True
        bubble.get_surface.return_value.get_state.return_value = Gdk.ToplevelState.MINIMIZED
        app = SimpleNamespace(bubble=bubble)

        BubbleApplication.do_activate(app)

        bubble.unminimize.assert_called_once_with()
        bubble.present.assert_called_once_with()
        bubble.hide.assert_not_called()
        bubble.entry.grab_focus.assert_called_once_with()

    def test_shortcut_restores_a_hidden_window(self) -> None:
        bubble = Mock()
        bubble.get_visible.return_value = False
        bubble.get_mapped.return_value = False
        bubble.get_surface.return_value.get_state.return_value = 0
        app = SimpleNamespace(bubble=bubble)

        BubbleApplication.do_activate(app)

        bubble.unminimize.assert_called_once_with()
        bubble.present.assert_called_once_with()
        bubble.hide.assert_not_called()

    @patch("bubble.GLib.source_remove")
    def test_cleanup_cancels_the_status_timer(self, source_remove: Mock) -> None:
        window = SimpleNamespace(_status_timer=42, _recorder=None, _process=None)

        BubbleWindow.cleanup(window)

        source_remove.assert_called_once_with(42)
        self.assertIsNone(window._status_timer)

    def test_shortcut_hides_a_mapped_window(self) -> None:
        bubble = Mock()
        bubble.get_visible.return_value = True
        bubble.get_mapped.return_value = True
        bubble.get_surface.return_value.get_state.return_value = 0
        app = SimpleNamespace(bubble=bubble)

        BubbleApplication.do_activate(app)

        bubble.hide.assert_called_once_with()
        bubble.present.assert_not_called()


if __name__ == "__main__":
    unittest.main()
