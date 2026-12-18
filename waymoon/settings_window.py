"""Waymoon preferences: providers, models, speech, capture and activity."""

from __future__ import annotations

import copy
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

import blur  # noqa: E402
import desktop  # noqa: E402
import keyring  # noqa: E402
from mistral_stt import STT_PROVIDERS, stt_provider  # noqa: E402
from providers import PROVIDERS, load_models, provider  # noqa: E402
from settings import (  # noqa: E402
    SettingsStore,
    ensure_provider,
    key_scope_is_active,
    planner_spec,
    provider_state,
    stt_state,
)
from urls import validate_http_url  # noqa: E402


EFFORT_LABELS = {"": "Provider default", "none": "None", "low": "Low", "medium": "Medium", "high": "High"}


def _string_list(values: list[str]) -> Gtk.StringList:
    return Gtk.StringList.new(values)


def _capabilities(model: object) -> str:
    labels = []
    for field, label in (("vision", "vision"), ("tools", "tools"), ("audio", "audio"), ("reasoning", "reasoning")):
        value = getattr(model, field, None)
        labels.append(f"{label}={('yes' if value else 'no') if value is not None else '?'}")
    return ", ".join(labels)


class SettingsWindow(Adw.PreferencesWindow):
    def __init__(
        self,
        store: SettingsStore,
        output_buffer: Gtk.TextBuffer,
        *,
        layer_shell_available: bool,
        on_saved: object = None,
    ) -> None:
        super().__init__()
        self.store = store
        self.data = copy.deepcopy(store.data)
        self.output_buffer = output_buffer
        self.layer_shell_available = layer_shell_available
        self.on_saved = on_saved
        self.dirty = False
        self._loading = False
        self._locked = False
        self._confirm_dialogs: set[Gtk.MessageDialog] = set()
        self._fetch_generation = 0
        self._catalog_models: list[object] = []
        self._effort_touched = False
        self.set_title("Waymoon Settings")
        self.set_default_size(780, 720)
        self.set_modal(False)
        self.set_hide_on_close(True)

        self.pages: list[Adw.PreferencesPage] = []
        self._build_provider_page()
        self._build_speech_page()
        self._build_capture_page()
        self._build_activity_page()
        self._build_about_page()
        self._load_provider_widgets()
        self._load_speech_widgets()
        self._load_capture_widgets()
        self._update_blur_status()

        # Adw.PreferencesWindow does not support Gtk.Window.set_titlebar().
        # Page-level actions are safe on every supported Adwaita version.
        self.save_buttons: list[Gtk.Button] = []
        for page in self.pages[:3]:
            group = self._group(page, "Apply")
            save = self._button(group, "Save Settings", lambda *_: self.save())
            save.add_css_class("suggested-action")
            save.set_halign(Gtk.Align.END)
            self.save_buttons.append(save)
        self.connect("close-request", self._close_request)

    def set_locked(self, locked: bool) -> None:
        """Prevent settings and key changes while a voice request is active."""
        self._locked = locked
        if locked:
            dialogs = tuple(self._confirm_dialogs)
            self._confirm_dialogs.clear()
            for dialog in dialogs:
                dialog.destroy()
        for page in self.pages:
            page.set_sensitive(not locked)
        for button in self.save_buttons:
            button.set_sensitive(not locked)

    def _page(self, title: str, icon: str) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(title=title, icon_name=icon)
        self.add(page)
        self.pages.append(page)
        return page

    def _group(self, page: Adw.PreferencesPage, title: str, description: str = "") -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title=title, description=description)
        page.add(group)
        return group

    def _mark_dirty(self, *_args: object) -> None:
        if not self._loading:
            self.dirty = True

    def _entry(self, group: Adw.PreferencesGroup, title: str, subtitle: str = "") -> Adw.EntryRow:
        row = Adw.EntryRow(title=title)
        row.set_tooltip_text(subtitle)
        row.connect("changed", self._mark_dirty)
        group.add(row)
        return row

    def _combo(self, group: Adw.PreferencesGroup, title: str, values: list[str]) -> Adw.ComboRow:
        row = Adw.ComboRow(title=title, model=_string_list(values))
        row.connect("notify::selected", self._mark_dirty)
        group.add(row)
        return row

    def _switch(self, group: Adw.PreferencesGroup, title: str, subtitle: str = "") -> Adw.SwitchRow:
        row = Adw.SwitchRow(title=title, subtitle=subtitle)
        row.connect("notify::active", self._mark_dirty)
        group.add(row)
        return row

    def _spin(
        self,
        group: Adw.PreferencesGroup,
        title: str,
        value: float,
        minimum: float,
        maximum: float,
        step: float,
        digits: int = 0,
    ) -> Adw.SpinRow:
        adjustment = Gtk.Adjustment(
            value=value,
            lower=minimum,
            upper=maximum,
            step_increment=step,
            page_increment=step * 5,
            page_size=0,
        )
        row = Adw.SpinRow(title=title, adjustment=adjustment, digits=digits)
        row.connect("notify::value", self._mark_dirty)
        group.add(row)
        return row

    def _button(self, group: Adw.PreferencesGroup, label: str, callback: object) -> Gtk.Button:
        button = Gtk.Button.new_with_label(label)
        button.set_margin_top(8)
        button.set_margin_bottom(8)
        button.set_margin_start(12)
        button.set_margin_end(12)
        button.connect("clicked", callback)
        group.add(button)
        return button

    def _build_provider_page(self) -> None:
        page = self._page("Provider", "applications-system-symbolic")
        group = self._group(page, "Planner", "Any supported vendor or an OpenAI-compatible custom endpoint.")
        names = [item.name for item in PROVIDERS]
        self.provider_combo = self._combo(group, "Provider", names)
        self.provider_combo.connect("notify::selected", self._provider_changed)
        self.model_entry = self._entry(
            group, "Model ID", "Editable; fetched models are suggestions, not a restriction."
        )
        self.model_entry.connect("changed", self._model_text_changed)
        self.model_combo = self._combo(group, "Fetched models", ["No catalog loaded"])
        self.model_combo.connect("notify::selected", self._model_selected)
        self.base_url_entry = self._entry(group, "Base URL", "Chat endpoint; used for model fetch when supported.")
        self.key_env_entry = self._entry(
            group, "API key environment variable", "Variable name only, never the secret value."
        )
        self.effort_combo = self._combo(group, "Reasoning effort", ["Provider default"])
        self.effort_combo.connect("notify::selected", self._effort_changed)
        self.decider_combo = self._combo(group, "Safety decider", ["Local (offline)", "Same planner (structured)"])
        self.auto_fetch_row = self._switch(
            group, "Fetch models automatically", "Uses a 24-hour cache and stale cache offline."
        )
        self.model_status = Adw.ActionRow(title="Model cache", subtitle="Not loaded")
        self.model_status.set_subtitle_selectable(True)
        group.add(self.model_status)
        self.refresh_button = self._button(group, "Fetch models now", lambda *_: self.refresh_models(refresh=True))

        key_group = self._group(
            page, "Planner API key", "Stored in GNOME Keyring, never in settings.json or backend.toml."
        )
        self.planner_key_entry = Adw.PasswordEntryRow(title="New API key")
        key_group.add(self.planner_key_entry)
        self.planner_key_status = Adw.ActionRow(title="Key storage", subtitle="Environment variable or GNOME Keyring")
        key_group.add(self.planner_key_status)
        self._button(key_group, "Save key to GNOME Keyring", self._save_planner_key)
        self._button(key_group, "Remove saved planner key", self._remove_planner_key)

        privacy = self._group(page, "Privacy", "Consent is reset when the recipient changes.")
        self.screen_consent_row = self._switch(privacy, "Share screen and text with the selected planner")
        self.recipient_row = Adw.ActionRow(title="Current recipient", subtitle="")
        self.recipient_row.set_subtitle_selectable(True)
        privacy.add(self.recipient_row)

    def _build_speech_page(self) -> None:
        page = self._page("Speech", "audio-input-microphone-symbolic")
        group = self._group(page, "Transcription", "Audio is sent only after you enable the consent below.")
        self.stt_provider_combo = self._combo(group, "Speech provider", [item.name for item in STT_PROVIDERS])
        self.stt_provider_combo.connect("notify::selected", self._stt_provider_changed)
        self.stt_model_entry = self._entry(group, "Speech model")
        self.stt_base_url_entry = self._entry(group, "Transcription base URL")
        self.stt_key_env_entry = self._entry(group, "Speech key environment variable")
        self.language_entry = self._entry(group, "Language", "ISO code such as en or cs; blank detects automatically.")
        self.audio_consent_row = self._switch(group, "Allow audio to be sent to this transcription provider")
        key_group = self._group(
            page, "Speech API key", "Uses the same GNOME Keyring as the planner, with a separate account."
        )
        self.stt_key_entry = Adw.PasswordEntryRow(title="New speech API key")
        key_group.add(self.stt_key_entry)
        self.stt_key_status = Adw.ActionRow(title="Key storage", subtitle="Environment variable or GNOME Keyring")
        key_group.add(self.stt_key_status)
        self._button(key_group, "Save speech key to GNOME Keyring", self._save_stt_key)
        self._button(key_group, "Remove saved speech key", self._remove_stt_key)

    def _build_capture_page(self) -> None:
        page = self._page("Capture", "camera-web-symbolic")
        group = self._group(page, "Computer use", "Dry-run never injects input. Background requires a target app.")
        self.mode_combo = self._combo(group, "Default mode", ["Dry run", "Background", "Guide"])
        self.target_entry = self._entry(group, "Background app name")
        capture = self.data["capture"]
        self.fps_spin = self._spin(group, "Frames per second", capture["fps"], 0.5, 30.0, 0.5, 1)
        self.quality_spin = self._spin(group, "JPEG quality", capture["jpeg_quality"], 20, 100, 5)
        self.width_spin = self._spin(group, "Maximum screenshot width", capture["max_edge"], 320, 7680, 40)
        self.frames_spin = self._spin(group, "Frames per turn", capture["frames_per_turn"], 1, 8, 1)
        self.tokens_spin = self._spin(group, "Maximum output tokens", capture["max_tokens"], 128, 32768, 64)
        self.multimedia_row = Adw.ActionRow(
            title="Multimedia capabilities",
            subtitle="Fetch a catalog to see advertised vision, tools, audio and reasoning capabilities.",
        )
        self.multimedia_row.set_subtitle_selectable(True)
        group.add(self.multimedia_row)

    def _build_activity_page(self) -> None:
        page = self._page("Activity", "utilities-system-monitor-symbolic")
        group = self._group(page, "Backend output", "Kept for this Waymoon process; not written to the settings file.")
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(360)
        scroll.set_vexpand(True)
        view = Gtk.TextView(buffer=self.output_buffer)
        view.set_editable(False)
        view.set_cursor_visible(False)
        view.set_monospace(True)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        scroll.set_child(view)
        group.add(scroll)
        self._button(group, "Clear activity", self._clear_activity)

    def _build_about_page(self) -> None:
        page = self._page("About", "help-about-symbolic")
        group = self._group(page, "Waymoon", "An independently branded GNOME frontend based on Freefall v0.3.0.")
        row = Adw.ActionRow(title="Desktop integration", subtitle="")
        row.set_subtitle_selectable(True)
        group.add(row)
        self.integration_row = row
        self.blur_row = Adw.ActionRow(title="Background blur", subtitle="Checking…")
        group.add(self.blur_row)
        self._button(group, "Set up blur for Waymoon", self._confirm_blur)
        paths = Adw.ActionRow(
            title="Configuration and cache",
            subtitle=f"{self.store.config_dir}\n{self.store.cache_dir}",
        )
        paths.set_subtitle_selectable(True)
        group.add(paths)
        license_row = Adw.ActionRow(
            title="License", subtitle="MIT; Freefall copyright and upstream notices are preserved."
        )
        license_row.set_subtitle_selectable(True)
        group.add(license_row)

    def _load_provider_widgets(self) -> None:
        self._loading = True
        try:
            provider_id = self.data["provider"]
            item = provider(provider_id)
            state = provider_state(self.data, provider_id)
            self._effort_touched = state["effort"] != item.default_effort
            ids = [entry.id for entry in PROVIDERS]
            self.provider_combo.set_selected(ids.index(provider_id))
            self.model_entry.set_text(state["model"])
            self.base_url_entry.set_text(state["base_url"])
            self.key_env_entry.set_text(state["key_env"])
            efforts = list(item.efforts)
            self.effort_combo.set_model(_string_list([EFFORT_LABELS.get(value, value) for value in efforts]))
            self.effort_combo.set_selected(efforts.index(state["effort"]) if state["effort"] in efforts else 0)
            self.effort_combo.set_sensitive(bool(item.effort_field))
            self.effort_combo.set_subtitle(
                "Sent using the backend's supported setting"
                if item.effort_field
                else "Managed automatically by the backend"
            )
            self.decider_combo.set_selected(1 if self.data["decider"] == "structured" else 0)
            self.auto_fetch_row.set_active(self.data["auto_fetch"])
            self.screen_consent_row.set_active(self.data["screen_consent"])
            self.recipient_row.set_subtitle(planner_spec(self.data))
            self.planner_key_entry.set_text("")
            self.model_status.set_subtitle("Use Fetch models now or wait for automatic loading")
        finally:
            self._loading = False

    def _load_speech_widgets(self) -> None:
        self._loading = True
        try:
            state = stt_state(self.data)
            ids = [item.id for item in STT_PROVIDERS]
            self.stt_provider_combo.set_selected(ids.index(state["provider"]))
            self.stt_model_entry.set_text(state["model"])
            self.stt_base_url_entry.set_text(state["base_url"])
            self.stt_key_env_entry.set_text(state["key_env"])
            self.language_entry.set_text(state["language"])
            self.audio_consent_row.set_active(self.data["audio_consent"])
            self.stt_key_entry.set_text("")
            editable = state["provider"] != "off"
            for widget in (
                self.stt_model_entry,
                self.stt_base_url_entry,
                self.stt_key_env_entry,
                self.language_entry,
                self.audio_consent_row,
            ):
                widget.set_sensitive(editable)
        finally:
            self._loading = False

    def _load_capture_widgets(self) -> None:
        self._loading = True
        try:
            self.mode_combo.set_selected(("dry-run", "background", "guide").index(self.data["mode"]))
            self.target_entry.set_text(self.data["background_target"])
            capture = self.data["capture"]
            self.fps_spin.set_value(capture["fps"])
            self.quality_spin.set_value(capture["jpeg_quality"])
            self.width_spin.set_value(capture["max_edge"])
            self.frames_spin.set_value(capture["frames_per_turn"])
            self.tokens_spin.set_value(capture["max_tokens"])
        finally:
            self._loading = False

    def _provider_changed(self, *_args: object) -> None:
        if self._loading:
            return
        provider_id = PROVIDERS[self.provider_combo.get_selected()].id
        self.data["provider"] = provider_id
        ensure_provider(self.data, provider_id)
        self.data["screen_consent"] = False
        self._catalog_models = []
        self._loading = True
        try:
            self.model_combo.set_model(_string_list(["No catalog loaded"]))
        finally:
            self._loading = False
        self.dirty = True
        self._load_provider_widgets()
        if self.data["auto_fetch"]:
            self.refresh_models()

    def _stt_provider_changed(self, *_args: object) -> None:
        if self._loading:
            return
        provider_id = STT_PROVIDERS[self.stt_provider_combo.get_selected()].id
        self.data["stt"] = {
            "provider": provider_id,
            "model": stt_provider(provider_id).model,
            "base_url": stt_provider(provider_id).base_url,
            "key_env": stt_provider(provider_id).key_env,
            "language": "",
        }
        self.data["audio_consent"] = False
        self.dirty = True
        self._load_speech_widgets()

    def _model_selected(self, *_args: object) -> None:
        if self._loading or not self._catalog_models:
            return
        selected = self.model_combo.get_selected()
        if selected < len(self._catalog_models):
            self.model_entry.set_text(self._catalog_models[selected].id)
            self.dirty = True

    def _effort_changed(self, *_args: object) -> None:
        if not self._loading:
            self._effort_touched = True
            self._mark_dirty()

    def _model_text_changed(self, *_args: object) -> None:
        if self._loading:
            return
        self._mark_dirty()
        model_id = self.model_entry.get_text().strip()
        selected = next((model for model in self._catalog_models if model.id == model_id), None)
        self._apply_model_metadata(selected)

    def _apply_model_metadata(self, model: object | None) -> None:
        if model is None:
            self.multimedia_row.set_subtitle("Manual model ID; fetch a catalog to inspect its advertised capabilities.")
            return
        capabilities = []
        for field, label in (("vision", "vision"), ("tools", "tools"), ("audio", "audio")):
            value = getattr(model, field, None)
            capabilities.append(f"{label}={('yes' if value else 'no') if value is not None else '?'}")
        warning = ""
        if model.vision is False:
            warning += " Screen tasks may fail because vision is not advertised."
        if model.tools is False:
            warning += " Computer-use tools may fail because tools are not advertised."
        self.multimedia_row.set_subtitle(", ".join(capabilities) + "." + warning)

        item = provider(PROVIDERS[self.provider_combo.get_selected()].id)
        if not item.effort_field:
            self.effort_combo.set_subtitle("Managed automatically by the backend")
            return
        if not self._effort_touched:
            efforts = list(item.efforts)
            if model.reasoning is True and "low" in efforts:
                target = "low"
            elif model.reasoning is False and "" in efforts:
                target = ""
            else:
                target = item.default_effort
            if target in efforts:
                previous = self.effort_combo.get_selected()
                self._loading = True
                try:
                    self.effort_combo.set_selected(efforts.index(target))
                finally:
                    self._loading = False
                if previous != efforts.index(target):
                    self.dirty = True
        if self._effort_touched:
            detail = "Manual effort is preserved for this model"
        elif model.reasoning is True:
            detail = "Reasoning advertised; low effort is selected unless you change it"
        elif model.reasoning is False:
            detail = "Reasoning not advertised; no effort override is sent"
        else:
            detail = "Reasoning capability unknown; provider default is retained"
        self.effort_combo.set_subtitle(detail)

    def _collect(self) -> None:
        provider_id = PROVIDERS[self.provider_combo.get_selected()].id
        previous_spec = planner_spec(self.data)
        previous_base = provider_state(self.data, provider_id)["base_url"]
        previous_stt = stt_state(self.data)
        self.data["provider"] = provider_id
        state = ensure_provider(self.data, provider_id)
        base_url = self.base_url_entry.get_text().strip().rstrip("/")
        state.update(
            model=self.model_entry.get_text().strip(),
            base_url=base_url,
            key_env=self.key_env_entry.get_text().strip(),
            effort=list(provider(provider_id).efforts)[self.effort_combo.get_selected()],
        )
        self.data["decider"] = "structured" if self.decider_combo.get_selected() == 1 else "local"
        self.data["auto_fetch"] = self.auto_fetch_row.get_active()
        current_spec = planner_spec(self.data)
        if (previous_spec, previous_base) != (current_spec, base_url):
            self.data["screen_consent"] = False
            self.screen_consent_row.set_active(False)
        else:
            self.data["screen_consent"] = self.screen_consent_row.get_active()
        self.data["mode"] = ("dry-run", "background", "guide")[self.mode_combo.get_selected()]
        self.data["background_target"] = self.target_entry.get_text().strip()
        self.data["capture"] = {
            "fps": self.fps_spin.get_value(),
            "jpeg_quality": int(self.quality_spin.get_value()),
            "max_edge": int(self.width_spin.get_value()),
            "frames_per_turn": int(self.frames_spin.get_value()),
            "max_tokens": int(self.tokens_spin.get_value()),
        }
        stt_id = STT_PROVIDERS[self.stt_provider_combo.get_selected()].id
        speech = {
            "provider": stt_id,
            "model": self.stt_model_entry.get_text().strip(),
            "base_url": self.stt_base_url_entry.get_text().strip().rstrip("/"),
            "key_env": self.stt_key_env_entry.get_text().strip(),
            "language": self.language_entry.get_text().strip(),
        }
        if any(previous_stt.get(key) != speech[key] for key in ("provider", "model", "base_url")):
            self.data["audio_consent"] = False
            self.audio_consent_row.set_active(False)
        else:
            self.data["audio_consent"] = self.audio_consent_row.get_active()
        self.data["stt"] = speech
        self.recipient_row.set_subtitle(f"{current_spec}\n{base_url}")

    def save(self) -> bool:
        if self._locked:
            self.model_status.set_subtitle("Settings are locked while Waymoon is recording or transcribing")
            return False
        try:
            self._collect()
            self.store.save(self.data)
        except (ValueError, OSError) as exc:
            self.model_status.set_subtitle(f"Not saved: {exc}")
            return False
        self.data = copy.deepcopy(self.store.data)
        self.dirty = False
        self.model_status.set_subtitle("Settings saved")
        if self.on_saved:
            self.on_saved()
        return True

    def _close_request(self, *_args: object) -> bool:
        if self._locked:
            return True
        if not self.dirty:
            return False
        return not self.save()

    def open_page(self, index: int) -> None:
        if self._locked:
            return
        self.set_visible_page(self.pages[index])
        self.present()
        if index == 0 and self.data["auto_fetch"] and self.data["provider"] != "fake":
            self.refresh_models()

    def refresh_models(self, *, refresh: bool = False) -> None:
        if self._locked:
            return
        try:
            self._collect()
        except (ValueError, IndexError) as exc:
            self.model_status.set_subtitle(str(exc))
            return
        provider_id = self.data["provider"]
        if provider_id == "fake":
            self.model_status.set_subtitle("Offline demo needs no model catalog")
            return
        state = provider_state(self.data, provider_id)
        generation = self._fetch_generation + 1
        self._fetch_generation = generation
        self.model_status.set_subtitle("Loading models…")
        self.refresh_button.set_sensitive(False)

        def worker() -> None:
            try:
                secret, _ = keyring.resolve("planner", provider_id, state["key_env"], scope=state["base_url"])
                catalog = load_models(
                    provider_id,
                    base_url=state["base_url"],
                    api_key=secret,
                    cache_dir=self.store.cache_dir,
                    refresh=refresh,
                )
            except Exception as exc:
                GLib.idle_add(self._models_failed, generation, provider_id, str(exc)[:240])
            else:
                GLib.idle_add(self._models_loaded, generation, provider_id, catalog)

        threading.Thread(target=worker, name="waymoon-model-catalog", daemon=True).start()

    def _models_failed(self, generation: int, provider_id: str, error: str) -> bool:
        if generation != self._fetch_generation or provider_id != self.data["provider"]:
            return False
        self.refresh_button.set_sensitive(True)
        self.model_status.set_subtitle(f"Model fetch failed: {error}")
        return False

    def _models_loaded(self, generation: int, provider_id: str, catalog: object) -> bool:
        if generation != self._fetch_generation or provider_id != self.data["provider"]:
            return False
        self.refresh_button.set_sensitive(True)
        default_model = provider(provider_id).default_model
        models = sorted(
            catalog.models,
            key=lambda model: (model.id != default_model, not (model.vision and model.tools), model.id),
        )
        self._catalog_models = models
        self._loading = True
        try:
            self.model_combo.set_model(
                _string_list([f"{model.id} — {_capabilities(model)}" for model in models] or ["No models returned"])
            )
            self.model_combo.set_selected(0)
        finally:
            self._loading = False
        model_id = self.model_entry.get_text().strip()
        selected = next((model for model in models if model.id == model_id), None)
        self._apply_model_metadata(selected)
        self.model_status.set_subtitle(f"{len(models)} models · {catalog.source} · {catalog.date}")
        return False

    def _collect_key_action(self, status_row: Adw.ActionRow) -> bool:
        if self._locked:
            status_row.set_subtitle("Keys are locked while Waymoon is recording or transcribing")
            return False
        try:
            self._collect()
        except (ValueError, IndexError) as exc:
            status_row.set_subtitle(str(exc))
            return False
        return True

    def _save_planner_key(self, *_args: object) -> None:
        if not self._collect_key_action(self.planner_key_status):
            return
        provider_id = self.data["provider"]
        state = provider_state(self.data, provider_id)
        self._store_key(
            "planner", provider_id, self.planner_key_entry, self.planner_key_status, scope=state["base_url"]
        )

    def _save_stt_key(self, *_args: object) -> None:
        if not self._collect_key_action(self.stt_key_status):
            return
        provider_id = self.data["stt"]["provider"]
        self._store_key("stt", provider_id, self.stt_key_entry, self.stt_key_status, scope=self.data["stt"]["base_url"])

    def _store_key(
        self, kind: str, provider_id: str, entry: Adw.PasswordEntryRow, status_row: object, *, scope: str
    ) -> None:
        if self._locked:
            if status_row:
                status_row.set_subtitle("Keys are locked while Waymoon is recording or transcribing")
            return
        secret = entry.get_text()
        try:
            validate_http_url(scope, "API key endpoint")
            keyring.set_secret(kind, provider_id, secret, scope=scope)
        except (ValueError, keyring.KeyringError) as exc:
            if status_row:
                status_row.set_subtitle(str(exc))
            return
        entry.set_text("")
        if status_row:
            if key_scope_is_active(self.store.data, kind, provider_id, scope):
                status_row.set_subtitle(f"Saved in GNOME Keyring for {scope}; never written to Waymoon config files")
            else:
                status_row.set_subtitle(
                    f"Saved in GNOME Keyring for {scope}. Save Settings to use this provider/endpoint."
                )

    def _remove_planner_key(self, *_args: object) -> None:
        if not self._collect_key_action(self.planner_key_status):
            return
        provider_id = self.data["provider"]
        scope = provider_state(self.data, provider_id)["base_url"]
        self._confirm(
            "Remove planner key?",
            f"This removes the key saved for {scope} from GNOME Keyring.",
            lambda: self._clear_key("planner", provider_id, scope, self.planner_key_status),
        )

    def _remove_stt_key(self, *_args: object) -> None:
        if not self._collect_key_action(self.stt_key_status):
            return
        provider_id = self.data["stt"]["provider"]
        scope = self.data["stt"]["base_url"]
        self._confirm(
            "Remove speech key?",
            f"This removes the key saved for {scope} from GNOME Keyring.",
            lambda: self._clear_key("stt", provider_id, scope, self.stt_key_status),
        )

    def _clear_key(self, kind: str, provider_id: str, scope: str, status_row: Adw.ActionRow) -> None:
        if self._locked:
            status_row.set_subtitle("Keys are locked while Waymoon is recording or transcribing")
            return
        try:
            validate_http_url(scope, "API key endpoint")
            keyring.clear(kind, provider_id, scope=scope)
            status_row.set_subtitle(f"Saved key removed for {scope}; environment variables are unchanged")
        except (ValueError, keyring.KeyringError) as exc:
            status_row.set_subtitle(str(exc))

    def _confirm(self, title: str, body: str, callback: object) -> Gtk.MessageDialog | None:
        if self._locked:
            return None
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.OK_CANCEL,
            text=title,
            secondary_text=body,
        )
        self._confirm_dialogs.add(dialog)
        dialog.connect("response", self._confirm_response, callback)
        dialog.present()
        return dialog

    def _confirm_response(self, dialog: Gtk.MessageDialog, response: int, callback: object) -> None:
        if dialog not in self._confirm_dialogs:
            return
        self._confirm_dialogs.discard(dialog)
        dialog.destroy()
        if response == Gtk.ResponseType.OK and not self._locked:
            callback()

    def _clear_activity(self, *_args: object) -> None:
        self.output_buffer.set_text("")

    def _update_blur_status(self) -> None:
        current = blur.status()
        layer = "available" if self.layer_shell_available else "missing (bottom anchoring unavailable)"
        self.integration_row.set_subtitle(f"{desktop.extension_status()}\ngtk4-layer-shell: {layer}")
        self.blur_row.set_subtitle(current.detail)

    def _confirm_blur(self, *_args: object) -> None:
        self._confirm(
            "Enable blur only for Waymoon?",
            "Waymoon backs up Blur My Shell settings, adds title:Waymoon to the whitelist and enables application blur. It does not change enable-all or other app rules.",
            self._apply_blur,
        )

    def _apply_blur(self) -> None:
        try:
            _, backup = blur.configure()
        except (blur.BlurError, OSError) as exc:
            self.blur_row.set_subtitle(str(exc))
            return
        self._update_blur_status()
        if backup:
            self.blur_row.set_subtitle(f"Enabled; backup: {backup}")

    def show_error(self, message: str) -> None:
        self.model_status.set_subtitle(message)
        self.open_page(0)
