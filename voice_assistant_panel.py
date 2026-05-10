"""Tkinter panel for the MODEKS voice command assistant.

Stable panel notes:
- Manual "Dinle" button is the default stable mode.
- Wake mode is optional and starts only when MODEKS_WAKE_AUTO_START=1 or the user presses the wake button.
- Manual "Dinle" button always works when VOSK model + microphone are available.
- If microphone/default input device is missing, CRM does NOT crash; audio buttons are disabled safely.
- Raw wake transcription is shown for debugging.
- Compatible with recognizers returning either bool or (bool, raw_text).
"""

from __future__ import annotations

import logging
import os
import re
import time
from threading import Event, Thread
import tkinter as tk
from tkinter import messagebox

from core.voice_assistant import (
    DEFAULT_LISTEN_SECONDS,
    DEFAULT_WAKE_WORDS,
    OfflineTurkishSpeechRecognizer,
    SilentAudioError,
    VoiceAssistantCommand,
    parse_voice_command,
)

logger = logging.getLogger(__name__)

_POST_COMMAND_COOLDOWN_SECS = 2.5
_DYNAMIC_WAKE_LISTEN_SECS = 3.0
_MAX_CONSECUTIVE_ERRORS = 5
_ERROR_RETRY_DELAY_SECS = 1.0
_SILENT_LOOP_PAUSE_SECS = 0.05
_MIC_CHECK_CACHE_SECS = 15.0
_LOG_FAILED_MIC_CANDIDATES = os.getenv("MODEKS_VOICE_MIC_DEBUG", "0").strip().lower() in {"1", "true", "yes", "on", "evet"}


def _env_enabled(name: str, default: str = "1") -> bool:
    """Return False for common off values: 0/false/no/off/hayır."""
    val = str(os.getenv(name, default)).strip().lower()
    return val not in {"0", "false", "no", "off", "hayir", "hayır", "kapali", "kapalı"}


def _voice_enabled_by_env() -> bool:
    """
    Sesli asistanı komple kapatmak için:
        setx MODEKS_VOICE_ENABLED 0

    Tekrar açmak için:
        setx MODEKS_VOICE_ENABLED 1

    Not: setx sonrası yeni PowerShell/CMD açmak gerekir.
    """
    return _env_enabled("MODEKS_VOICE_ENABLED", "1")


def _wake_auto_start_enabled() -> bool:
    """
    Otomatik uyandırmayı açmak için:
        setx MODEKS_WAKE_AUTO_START 1
    """
    return _env_enabled("MODEKS_WAKE_AUTO_START", "0")


def _sample_rate_from_message(message: str) -> int | None:
    match = re.search(r"\bsr=(\d+)\b", str(message or ""))
    if not match:
        return None
    try:
        sample_rate = int(match.group(1))
    except Exception:
        return None
    if 8000 <= sample_rate <= 192000:
        return sample_rate
    return None


def _safe_select_input_device() -> tuple[int | None, str]:
    """
    sounddevice tarafında Windows/RDP ortamında default input -1 olabiliyor.
    Bazı makinelerde "Microsoft Ses Eşleştiricisi - Input" cihaz gibi görünür ama açılmaz:
        Error opening RawInputStream ... [PaErrorCode -9999] [MME error 1]

    Bu fonksiyon artık sadece cihazı listelemekle kalmaz:
    - sahte/mapper cihazları geri plana atar,
    - her input cihazını gerçekten RawInputStream ile açmayı dener,
    - açılabilen ilk gerçek mikrofonu default input yapar,
    - hiçbiri açılamazsa None döner ve sesli asistan CRM'i bozmadan pasif kalır.
    """
    try:
        import sounddevice as sd
    except Exception as exc:
        return None, f"sounddevice modülü yüklenemedi: {str(exc)[:180]}"

    try:
        devices = sd.query_devices()
    except Exception as exc:
        return None, f"Mikrofon cihazları sorgulanamadı: {str(exc)[:180]}"

    try:
        default_pair = sd.default.device
    except Exception:
        default_pair = (-1, -1)

    default_input = None
    default_output = None
    if isinstance(default_pair, (list, tuple)):
        if len(default_pair) >= 1:
            default_input = default_pair[0]
        if len(default_pair) >= 2:
            default_output = default_pair[1]
    elif isinstance(default_pair, int):
        default_input = default_pair

    if default_output is None:
        default_output = -1

    def _device_name(idx: int) -> str:
        try:
            return str(devices[int(idx)].get("name") or f"Input {idx}")
        except Exception:
            return f"Input {idx}"

    def _is_mapper_or_fake(name: str) -> bool:
        low = str(name or "").lower()
        fake_words = [
            "microsoft ses eşleştiricisi",
            "microsoft sound mapper",
            "primary sound capture",
            "birincil ses yakalama",
            "mapper",
            "eşleştiricisi",
            "cable output",   # VB-Audio loopback — ses kaydı için değil
            "virtual cable output",
        ]
        return any(w in low for w in fake_words)

    def _has_input_channels(idx: int) -> bool:
        try:
            info = sd.query_devices(int(idx), "input")
            return int(info.get("max_input_channels", 0)) > 0
        except Exception:
            return False

    def _probe_open(idx: int) -> tuple[bool, str]:
        """
        Cihaz gerçekten açılabiliyor mu test eder.
        En kritik fark burada: query_devices pozitif olsa bile RawInputStream patlayabilir.
        """
        idx = int(idx)
        name = _device_name(idx)

        # Cihazın kendi default sample rate'ini öne al — WASAPI "Invalid sample rate" önlenir.
        samplerates = [16000, 44100, 48000, 8000]
        try:
            dev_sr = int((sd.query_devices(idx, "input") or {}).get("default_samplerate", 0) or 0)
            if dev_sr > 0:
                samplerates = [dev_sr] + [sr for sr in samplerates if sr != dev_sr]
        except Exception:
            pass

        last_error = ""
        for sr in samplerates:
            try:
                # Callback mode kullanılır — WDM-KS "Blocking API not supported yet"
                # hatasını önlemek için blocking mode yerine non-blocking callback açılışı.
                def _noop(_indata, _frames, _t, _st):
                    pass

                with sd.RawInputStream(
                    samplerate=sr,
                    blocksize=800,
                    device=idx,
                    dtype="int16",
                    channels=1,
                    callback=_noop,
                ):
                    pass
                return True, f"Mikrofon hazır: id={idx} name={name} sr={sr}"
            except Exception as exc:
                last_error = str(exc)[:180]

        return False, f"id={idx} name={name} açılamadı: {last_error}"

    # WASAPI host API index'i bul — WDM-KS/MME'den önce denenecek.
    wasapi_idx: int | None = None
    try:
        for _ha_i, _ha in enumerate(sd.query_hostapis()):
            if "wasapi" in (_ha.get("name") or "").lower():
                wasapi_idx = _ha_i
                break
    except Exception:
        pass

    def _is_wasapi(idx: int) -> bool:
        try:
            return wasapi_idx is not None and int(devices[int(idx)].get("hostapi", -1)) == wasapi_idx
        except Exception:
            return False

    all_input_ids: list[int] = []

    # Önce gerçek default input geçerli mi diye ekle.
    try:
        if default_input is not None and int(default_input) >= 0 and _has_input_channels(int(default_input)):
            all_input_ids.append(int(default_input))
    except Exception:
        pass

    # Sonra tüm input cihazlarını ekle.
    try:
        for idx, dev in enumerate(devices):
            try:
                if int(dev.get("max_input_channels", 0)) > 0 and idx not in all_input_ids:
                    all_input_ids.append(idx)
            except Exception:
                continue
    except Exception as exc:
        return None, f"Mikrofon listesi okunamadı: {str(exc)[:180]}"

    if not all_input_ids:
        return (
            None,
            "Mikrofon/input cihazı bulunamadı. RDP kullanıyorsanız uzak ses kaydını 'Bu bilgisayardan kaydet' yapın.",
        )

    # Sıralama: WASAPI gerçek → diğer gerçek → fake/mapper
    # WDM-KS "Blocking API not supported yet" (-9999) hatasını önlemek için WASAPI önce denenir.
    def _sort_key(i: int) -> int:
        fake = 1 if _is_mapper_or_fake(_device_name(i)) else 0
        non_wasapi = 0 if _is_wasapi(i) else 1
        return fake * 10 + non_wasapi

    candidate_ids = sorted(all_input_ids, key=_sort_key)

    probe_errors: list[str] = []
    for idx in candidate_ids:
        ok, msg = _probe_open(idx)
        if not ok:
            probe_errors.append(msg)
            if _LOG_FAILED_MIC_CANDIDATES:
                logger.warning("Mikrofon adayı açılamadı: %s", msg)
            else:
                logger.debug("Mikrofon adayı açılamadı: %s", msg)
            continue

        try:
            sd.default.device = (int(idx), default_output if default_output is not None else -1)
            logger.warning("Kullanılabilir mikrofon seçildi: %s", msg)
        except Exception as exc:
            logger.warning("Mikrofon bulundu ama default atanamadı. id=%s hata=%s", idx, exc)

        return int(idx), msg

    detail = " | ".join(probe_errors[-3:])
    return (
        None,
        "Mikrofon görünüyor ama Windows/PortAudio cihazı açamıyor. "
        "RDP ses kaydı kapalı olabilir veya server üzerinde gerçek kayıt cihazı yok. "
        f"Detay: {detail[:420]}",
    )


class VoiceAssistantPanel(tk.Toplevel):
    """Push-to-talk + wake-word assistant window."""

    def __init__(
        self,
        parent,
        *,
        model_path: str = "",
        on_command=None,
        speak_callback=None,
        listen_seconds: float = DEFAULT_LISTEN_SECONDS,
    ):
        super().__init__(parent)
        try:
            self.withdraw()
        except Exception:
            pass
        self.title("Sesli Asistan")
        self.geometry("700x660")
        self.minsize(620, 540)
        self.configure(bg="#0f172a")

        self._on_command = on_command
        self._speak_callback = speak_callback
        self._listen_seconds = listen_seconds
        self._recognizer = OfflineTurkishSpeechRecognizer(model_path=model_path)

        self._listening = False
        self._wake_enabled = False
        self._wake_thread_running = False
        self._wake_activation_pending = False
        self._wake_stop = Event()
        self._wake_cooldown_until: float = 0.0
        self._wake_error_count: int = 0

        self._last_input_device_id: int | None = None
        self._last_audio_message: str = ""
        self._last_audio_ok: bool | None = None
        self._last_audio_check_at: float = 0.0

        self._pulse_step = 0
        self._pulse_job = None

        try:
            self.transient(parent)
            self.lift()
            self.focus_force()
        except Exception:
            pass

        self._build_ui()
        self._refresh_availability()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.after(10, self._show_no_flash)

        # Varsayılan: otomatik uyandırma kapalı.
        # Sebep: ofis/fan/klavye gürültüsü VOSK tarafında yanlış kelimelere dönüşebiliyor.
        # İstersen .env / sistem env içine MODEKS_WAKE_AUTO_START=1 yaz.
        if _wake_auto_start_enabled():
            self.after(300, self._start_wake_mode)
        else:
            self.after(
                300,
                lambda: self.status_var.set(
                    "Hazır. En sağlam kullanım: Dinle butonuna basıp komutu söyle."
                )
                if self._audio_ready(update_ui=False)
                else None,
            )

    def _build_ui(self):
        header = tk.Frame(self, bg="#111827")
        header.pack(fill="x")
        tk.Label(
            header,
            text="Sesli Komut Asistanı",
            bg="#111827",
            fg="#ffffff",
            font=("Segoe UI", 16, "bold"),
            anchor="w",
            padx=16,
            pady=12,
        ).pack(fill="x")

        body = tk.Frame(self, bg="#0f172a")
        body.pack(fill="both", expand=True, padx=16, pady=14)

        self.status_var = tk.StringVar(value="Hazırlanıyor...")
        self.wake_raw_var = tk.StringVar(value="-")
        self.heard_var = tk.StringVar(value="-")
        self.command_var = tk.StringVar(value="-")
        self.result_var = tk.StringVar(value="-")
        self.chat_var = tk.StringVar(value="")

        self.btn_listen = tk.Button(
            body,
            text=f"🎙 Dinle ({int(self._listen_seconds)} sn)",
            command=self._start_listening,
            bg="#2563eb",
            fg="#ffffff",
            activebackground="#1d4ed8",
            activeforeground="#ffffff",
            relief="flat",
            padx=20,
            pady=10,
            font=("Segoe UI", 12, "bold"),
            cursor="hand2",
        )
        self.btn_listen.pack(fill="x", pady=(0, 8))

        self.btn_wake = tk.Button(
            body,
            text="▶ Uyandırmayı Başlat",
            command=self._toggle_wake_mode,
            bg="#0f766e",
            fg="#ffffff",
            activebackground="#115e59",
            activeforeground="#ffffff",
            relief="flat",
            padx=20,
            pady=9,
            font=("Segoe UI", 11, "bold"),
            cursor="hand2",
        )
        self.btn_wake.pack(fill="x", pady=(0, 12))

        self._info_row(body, "Durum", self.status_var, "#93c5fd")
        self._info_row(body, "Ham Ses", self.wake_raw_var, "#64748b")
        self._info_row(body, "Duyulan", self.heard_var, "#e5e7eb")
        self._info_row(body, "Komut", self.command_var, "#fbbf24")
        self._info_row(body, "Sonuç", self.result_var, "#bbf7d0")

        chat_row = tk.Frame(body, bg="#0f172a")
        chat_row.pack(fill="x", pady=(10, 2))
        self.chat_entry = tk.Entry(
            chat_row,
            textvariable=self.chat_var,
            bg="#020617",
            fg="#e5e7eb",
            insertbackground="#e5e7eb",
            relief="flat",
            font=("Segoe UI", 10),
        )
        self.chat_entry.pack(side="left", fill="x", expand=True, ipady=8, padx=(0, 8))
        self.chat_entry.bind("<Return>", lambda _event: self._run_typed_command())
        tk.Button(
            chat_row,
            text="Yaz ve Çalıştır",
            command=self._run_typed_command,
            bg="#7c3aed",
            fg="#ffffff",
            activebackground="#6d28d9",
            activeforeground="#ffffff",
            relief="flat",
            padx=12,
            pady=8,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        ).pack(side="right")

        commands = (
            "Örnekler:\n"
            "Önce 'asistan' deyin, sonra komutu söyleyin. Manuel için üstteki Dinle butonuna basın.\n"
            "Sipariş takibini aç  |  Sipariş takibini kapat\n"
            "Yeni sipariş aç  |  CNC ekranını kapat\n"
            "Stok takibi aç  |  Hepsini kapat\n"
            "CNC ekranını aç\n"
            "Sipariş 12345 ara\n"
            "148525 hangi aşamada\n"
            "CNC'de ne var  |  Stok nasıl\n"
            "Müşteri Ahmet ara\n"
            "Limitleri aç  |  Sağlık kontrolü aç\n"
            "Programı anlat  |  Sipariş nasıl aranır\n"
            "İnternette MDF fiyatları araştır\n"
            "Bunu hatırla: Ahmet bey hızlı teslim ister\n"
            "Ne hatırlıyorsun  |  Hafızayı temizle\n"
            "Detayını aç  |  Yenile\n"
            "Bugünkü durumu oku  |  Darboğaz var mı"
        )
        tk.Label(
            body,
            text=commands,
            bg="#111827",
            fg="#cbd5e1",
            justify="left",
            anchor="w",
            font=("Segoe UI", 9),
            padx=12,
            pady=10,
        ).pack(fill="x", pady=(12, 0), ipady=2)

        bottom = tk.Frame(self, bg="#0f172a")
        bottom.pack(fill="x", padx=16, pady=(0, 14))

        tk.Button(
            bottom,
            text="Yeniden Kontrol",
            command=self._refresh_availability,
            bg="#1d4ed8",
            fg="#ffffff",
            activebackground="#1e40af",
            activeforeground="#ffffff",
            relief="flat",
            padx=14,
            pady=7,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        ).pack(side="left", padx=(0, 8))

        tk.Button(
            bottom,
            text="Yardımı Oku",
            command=self._run_help,
            bg="#475569",
            fg="#ffffff",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            padx=14,
            pady=7,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        ).pack(side="left")

        tk.Button(
            bottom,
            text="Kapat",
            command=self.destroy,
            bg="#374151",
            fg="#e5e7eb",
            activebackground="#4b5563",
            activeforeground="#ffffff",
            relief="flat",
            padx=14,
            pady=7,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        ).pack(side="right")

    def _info_row(self, parent, label, variable, fg):
        frame = tk.Frame(parent, bg="#0f172a")
        frame.pack(fill="x", pady=4)
        tk.Label(
            frame,
            text=label + ":",
            width=10,
            bg="#0f172a",
            fg="#94a3b8",
            font=("Segoe UI", 10, "bold"),
            anchor="w",
        ).pack(side="left")
        tk.Label(
            frame,
            textvariable=variable,
            bg="#0f172a",
            fg=fg,
            font=("Segoe UI", 10),
            anchor="w",
            justify="left",
            wraplength=500,
        ).pack(side="left", fill="x", expand=True)

    def _safe_ui(self, callback):
        try:
            if self.winfo_exists():
                self.after(0, callback)
        except Exception:
            pass

    def _show_no_flash(self):
        try:
            self.update_idletasks()
        except Exception:
            pass
        try:
            self.deiconify()
        except Exception:
            pass
        try:
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def _audio_ready(self, *, update_ui: bool = True, force: bool = False) -> bool:
        """
        VOSK + mikrofon hazır mı kontrol eder.
        Ana amaç: Error querying device -1 hatasını CRM açılışında patlatmamak.

        Not:
        - Mikrofon yoksa aynı cihazları tekrar tekrar denememek için kısa süreli cache kullanır.
        - Yeniden Kontrol butonu force=True ile gerçekten tekrar tarar.
        """
        now = time.monotonic()
        if (
            not force
            and self._last_audio_ok is not None
            and (now - self._last_audio_check_at) < _MIC_CHECK_CACHE_SECS
        ):
            if update_ui and self._last_audio_message:
                if self._last_audio_ok:
                    self.status_var.set(self._last_audio_message)
                else:
                    self.status_var.set("Mikrofon bulunamadı. Sesli komut pasif.")
                    self.result_var.set(self._last_audio_message)
            return bool(self._last_audio_ok)

        self._last_audio_check_at = now

        if not _voice_enabled_by_env():
            self._last_input_device_id = None
            self._last_audio_message = "Sesli asistan MODEKS_VOICE_ENABLED=0 olduğu için kapalı."
            self._last_audio_ok = False
            if update_ui:
                self.status_var.set(self._last_audio_message)
                self.result_var.set("Sesli komut kapalı. Yaz ve Çalıştır bölümü kullanılabilir.")
            return False

        try:
            availability = self._recognizer.availability()
        except Exception as exc:
            self._last_input_device_id = None
            self._last_audio_message = f"VOSK kontrolü yapılamadı: {str(exc)[:180]}"
            self._last_audio_ok = False
            if update_ui:
                self.status_var.set("Sesli asistan hazır değil.")
                self.result_var.set(self._last_audio_message)
            return False

        if not availability.ok:
            self._last_input_device_id = None
            self._last_audio_message = availability.message
            self._last_audio_ok = False
            if update_ui:
                self.status_var.set(availability.message)
                self.result_var.set("VOSK modeli veya ses tanıma altyapısı hazır değil.")
            return False

        device_id, message = _safe_select_input_device()
        self._last_input_device_id = device_id
        self._last_audio_message = message
        try:
            self._recognizer.input_device = device_id if (device_id is not None and device_id >= 0) else None
            sample_rate = _sample_rate_from_message(message)
            if sample_rate:
                self._recognizer.sample_rate = sample_rate
        except Exception:
            pass

        if device_id is None:
            self._last_audio_ok = False
            if update_ui:
                self.status_var.set("Mikrofon bulunamadı. Sesli komut pasif.")
                self.result_var.set(message)
            return False

        self._last_audio_ok = True
        if update_ui:
            self.status_var.set("Hazır. Dinle butonuna basın.")
        return True

    def _refresh_availability(self):
        audio_ok = self._audio_ready(update_ui=True, force=True)

        if not audio_ok:
            self._wake_enabled = False
            self._wake_stop.set()
            self._stop_pulse()
            self.btn_listen.configure(state="disabled", bg="#4b5563")
            self.btn_wake.configure(state="disabled", bg="#4b5563")
            return

        self.btn_listen.configure(state="normal", bg="#2563eb")
        self.btn_wake.configure(state="normal", bg="#16a34a" if self._wake_enabled else "#0f766e")

    def _set_listening(self, active: bool):
        self._listening = active
        self.btn_listen.configure(
            state="disabled" if active else "normal",
            text="🎙 Dinleniyor..." if active else f"🎙 Dinle ({int(self._listen_seconds)} sn)",
            bg="#b45309" if active else "#2563eb",
        )
        if hasattr(self, "btn_wake"):
            self.btn_wake.configure(state="disabled" if active else "normal")

    def _toggle_wake_mode(self):
        if self._wake_enabled:
            self._pause_wake_mode()
        else:
            self._resume_wake_mode()

    def _start_wake_mode(self):
        self._resume_wake_mode()

    def _pause_wake_mode(self):
        self._wake_enabled = False
        self._wake_stop.set()
        self._apply_wake_ui(enabled=False)
        if not self._listening:
            self.status_var.set("Uyandırma duraklatıldı. Manuel dinleme kullanabilirsiniz.")
        self._stop_pulse()

    def _resume_wake_mode(self):
        if not self._audio_ready(update_ui=True):
            self._wake_enabled = False
            self._apply_wake_ui(enabled=False)
            try:
                self.btn_listen.configure(state="disabled", bg="#4b5563")
                self.btn_wake.configure(state="disabled", bg="#4b5563")
            except Exception:
                pass
            return

        self._wake_enabled = True
        self._wake_error_count = 0
        self._wake_stop.clear()
        self._wake_cooldown_until = 0.0
        self._apply_wake_ui(enabled=True)
        if not self._wake_thread_running:
            Thread(target=self._wake_loop, daemon=True).start()

    def _apply_wake_ui(self, enabled: bool):
        if not hasattr(self, "btn_wake"):
            return
        if enabled:
            self.btn_wake.configure(text="⏸ Uyandırmayı Duraklat", bg="#16a34a", state="normal")
        else:
            self.btn_wake.configure(text="▶ Uyandırmayı Başlat", bg="#0f766e", state="normal")
        if not self._listening and self._audio_ready(update_ui=False):
            self.btn_listen.configure(state="normal")

    def _wake_loop(self):
        self._wake_thread_running = True
        try:
            while not self._wake_stop.is_set():
                if not self._wake_enabled:
                    break

                if self._listening:
                    time.sleep(0.15)
                    continue

                remaining_cooldown = self._wake_cooldown_until - time.monotonic()
                if remaining_cooldown > 0:
                    self._safe_ui(self._show_cooldown_status)
                    time.sleep(min(0.1, remaining_cooldown))
                    continue

                try:
                    result = self._recognizer.listen_for_wake(seconds=_DYNAMIC_WAKE_LISTEN_SECS)
                    if isinstance(result, tuple):
                        detected, raw_text = bool(result[0]), str(result[1] or "")
                    else:
                        detected, raw_text = bool(result), ""
                    self._wake_error_count = 0
                except Exception as exc:
                    self._wake_error_count += 1
                    logger.warning(
                        "Uyandırma dinleme hatası (%d/%d): %s",
                        self._wake_error_count,
                        _MAX_CONSECUTIVE_ERRORS,
                        exc,
                    )
                    if self._wake_error_count >= _MAX_CONSECUTIVE_ERRORS:
                        msg = self._friendly_audio_error(str(exc)[:220])
                        self._safe_ui(lambda m=msg: self._handle_wake_error(m))
                        break
                    time.sleep(_ERROR_RETRY_DELAY_SECS)
                    continue

                if raw_text:
                    self._safe_ui(lambda t=raw_text: self.wake_raw_var.set(t))

                if detected:
                    self._wake_activation_pending = True
                    self._safe_ui(lambda h=raw_text: self._wake_detected(h))
                    while (self._wake_activation_pending or self._listening) and not self._wake_stop.is_set():
                        time.sleep(0.15)
                else:
                    self._safe_ui(self._mark_wake_waiting)
                    time.sleep(_SILENT_LOOP_PAUSE_SECS)
        finally:
            self._wake_thread_running = False
            self._stop_pulse()

    def _friendly_audio_error(self, message: str) -> str:
        low = str(message or "").lower()
        if (
            "device -1" in low
            or "querying device" in low
            or "input device" in low
            or "rawinputstream" in low
            or "paerrorcode -9999" in low
            or "mme error" in low
            or "unanticipated host error" in low
        ):
            return (
                "Mikrofon/input cihazı Windows tarafından açılamadı. RDP kullanıyorsanız: "
                "Uzak Masaüstü > Yerel Kaynaklar > Uzak ses ayarları > "
                "Uzaktan ses kaydı: 'Bu bilgisayardan kaydet' seçin. "
                "Server üzerinde Ses > Giriş bölümünde gerçek mikrofon göründüğünden emin olun. "
                f"Teknik hata: {message}"
            )
        return message

    def _show_cooldown_status(self):
        if not self._wake_enabled or self._listening:
            return
        remaining = max(0.0, self._wake_cooldown_until - time.monotonic())
        if remaining > 0:
            self.status_var.set(f"Hazırlanıyor... ({remaining:.0f} sn)")

    def _mark_wake_waiting(self):
        if self._wake_enabled and not self._listening:
            self.status_var.set(f"🎙 Dinliyorum... '{DEFAULT_WAKE_WORDS[0]}' deyin. Manuel için Dinle butonuna basın.")
            self._start_pulse()

    def _start_pulse(self):
        if self._pulse_job is not None:
            return
        self._do_pulse()

    def _do_pulse(self):
        if not self._wake_enabled or self._listening or self._wake_cooldown_until > time.monotonic():
            self._pulse_job = None
            return
        try:
            if not self.winfo_exists():
                self._pulse_job = None
                return
        except Exception:
            self._pulse_job = None
            return
        dots = "." * (self._pulse_step % 4)
        spaces = " " * (3 - len(dots))
        try:
            self.status_var.set(f"🎙 Dinliyorum{dots}{spaces}  '{DEFAULT_WAKE_WORDS[0]}' deyin.")
        except Exception:
            self._pulse_job = None
            return
        self._pulse_step += 1
        try:
            self._pulse_job = self.after(600, self._do_pulse)
        except Exception:
            self._pulse_job = None

    def _stop_pulse(self):
        if self._pulse_job is not None:
            try:
                self.after_cancel(self._pulse_job)
            except Exception:
                pass
            self._pulse_job = None

    def _wake_detected(self, heard: str):
        if not self._wake_enabled or self._listening:
            self._wake_activation_pending = False
            return
        self._stop_pulse()
        self.heard_var.set(heard or "asistan")
        self.command_var.set("Uyandırma")
        self.result_var.set("Asistan uyandı — komutunuzu söyleyin.")
        self.status_var.set("Asistan uyandı. Komutunuzu söyleyin...")
        self._start_listening(auto_started=True)
        self._wake_activation_pending = False

    def _handle_wake_error(self, message: str):
        self._wake_enabled = False
        self._wake_stop.set()
        self._stop_pulse()
        self._apply_wake_ui(enabled=False)
        self.status_var.set("Uyandırma hatası — mikrofonu kontrol edin.")
        self.result_var.set(message)
        try:
            self.btn_wake.configure(state="disabled", bg="#4b5563")
            self.btn_listen.configure(state="disabled", bg="#4b5563")
        except Exception:
            pass

    def _start_listening(self, auto_started: bool = False):
        if self._listening:
            return

        if not self._audio_ready(update_ui=True):
            try:
                self.btn_listen.configure(state="disabled", bg="#4b5563")
                self.btn_wake.configure(state="disabled", bg="#4b5563")
            except Exception:
                pass
            return

        self._stop_pulse()
        self._set_listening(True)
        self.status_var.set("Konuşabilirsiniz...")
        if not auto_started:
            self.heard_var.set("-")
        self.command_var.set("-")
        self.result_var.set("-")

        def _worker():
            try:
                text = self._recognizer.listen_once(seconds=self._listen_seconds)
                command = parse_voice_command(text)
                self._safe_ui(lambda: self._handle_command(command, text))
            except SilentAudioError as exc:
                msg = str(exc)[:300]
                self._safe_ui(lambda m=msg: self._handle_silent_audio(m))
            except Exception as exc:
                logger.exception("Sesli asistan dinleme hatası")
                msg = self._friendly_audio_error(str(exc)[:220])
                self._safe_ui(lambda m=msg: self._handle_error(m))

        Thread(target=_worker, daemon=True).start()

    def _handle_silent_audio(self, message: str):
        self._set_listening(False)
        self.heard_var.set("(ses yok)")
        self.status_var.set("Ses sinyali alınamadı")
        self.result_var.set(message)
        if self._wake_enabled:
            self._wake_cooldown_until = time.monotonic() + _ERROR_RETRY_DELAY_SECS

    def _handle_error(self, message: str):
        self._set_listening(False)
        self.status_var.set("Dinleme hatası")
        self.result_var.set(message)
        if self._wake_enabled:
            self._wake_cooldown_until = time.monotonic() + _ERROR_RETRY_DELAY_SECS
        try:
            messagebox.showwarning("Sesli Asistan", message, parent=self)
        except Exception:
            pass

    def _handle_command(self, command: VoiceAssistantCommand, heard_text: str):
        self._set_listening(False)
        self.heard_var.set(heard_text or "(ses algılanmadı)")
        self.command_var.set(command.display_name or command.intent or "-")

        result_message = command.response or "Komut alındı."
        ok = False
        if callable(self._on_command):
            try:
                ok, result_message = self._on_command(command)
            except Exception as exc:
                logger.exception("Sesli asistan komutu çalıştırılamadı")
                ok = False
                result_message = f"Komut çalıştırılamadı: {str(exc)[:160]}"

        self.result_var.set(result_message)
        self._speak(result_message)

        if self._wake_enabled:
            self._wake_cooldown_until = time.monotonic() + _POST_COMMAND_COOLDOWN_SECS
            self.status_var.set(("✅ Tamam" if ok else "⚠ İşlem yapılmadı") + " — yeniden dinliyorum...")
        else:
            self.status_var.set("Tamamlandı" if ok else "İşlem yapılmadı")

    def _run_typed_command(self):
        text = self.chat_var.get().strip()
        if not text:
            return
        self.chat_var.set("")
        command = parse_voice_command(text)
        self._handle_command(command, text)

    def _run_help(self):
        command = parse_voice_command("yardım")
        self.heard_var.set("yardım")
        self.command_var.set(command.display_name)
        self.status_var.set("Yardım")
        self.result_var.set(command.response)
        self._speak(command.response)

    def _speak(self, text: str):
        if not text or not callable(self._speak_callback):
            return
        try:
            self._speak_callback(text)
        except Exception:
            logger.debug("Sesli asistan cevap okutamadı", exc_info=True)

    def destroy(self):
        try:
            self._wake_enabled = False
            self._wake_stop.set()
            self._stop_pulse()
        except Exception:
            pass
        try:
            super().destroy()
        except Exception:
            pass
