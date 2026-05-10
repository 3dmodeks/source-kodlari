"""Kisisel Asistan paneli — Google Gemini (Google Search grounding ile gercek zamanli internet).

Groq yerine Gemini 2.0 Flash kullanir; ucretsiz ve guncel internet verisine erisir.
GEMINI_API_KEY .env dosyasina eklenmezse Groq'a fallback yapar.
"""

from __future__ import annotations

import logging
import re
from threading import Thread
import tkinter as tk
from tkinter import messagebox

# Backend secimi: once Groq+WebSearch dene, calismiyorsa Gemini fallback
from core.groq_personal_assistant import ask_groq_personal_assistant as _ask_fn, groq_chat_available as _chat_available_fn
_BACKEND = "Groq + Web"

from core.voice_assistant import DEFAULT_LISTEN_SECONDS, OfflineTurkishSpeechRecognizer, SilentAudioError


logger = logging.getLogger(__name__)



# === MODEKS PERSONAL ASSISTANT MIC GUARD START ===
def _modeks_env_enabled(name: str, default: str = "1") -> bool:
    try:
        import os
        val = str(os.getenv(name, default)).strip().lower()
        return val not in {"0", "false", "no", "off", "hayir", "hayır", "kapali", "kapalı"}
    except Exception:
        return True


def _modeks_sample_rate_from_message(message: str) -> int | None:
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


def _modeks_personal_mic_ready():
    """
    Kişisel asistan için güvenli mikrofon kontrolü.

    Windows/RDP ortamında cihaz listede görünse bile RawInputStream açılamayabilir:
        PaErrorCode -9999 / MME error 1 / DirectSound error

    Bu fonksiyon gerçek açılabilen input cihazı bulursa sounddevice.default.device ayarlar.
    Bulamazsa (False, mesaj) döndürür; böylece listen_once çağrılmadan çıkılır.
    """
    if not _modeks_env_enabled("MODEKS_VOICE_ENABLED", "1"):
        return False, "Sesli asistan MODEKS_VOICE_ENABLED=0 olduğu için kapalı."

    if not _modeks_env_enabled("MODEKS_PERSONAL_VOICE_ENABLED", "1"):
        return False, "Kişisel asistan sesi MODEKS_PERSONAL_VOICE_ENABLED=0 olduğu için kapalı."

    try:
        import sounddevice as sd
    except Exception as exc:
        return False, f"sounddevice yüklenemedi: {str(exc)[:180]}"

    try:
        devices = sd.query_devices()
    except Exception as exc:
        return False, f"Mikrofon cihazları sorgulanamadı: {str(exc)[:180]}"

    try:
        default_pair = sd.default.device
    except Exception:
        default_pair = (-1, -1)

    default_input = None
    default_output = -1

    try:
        if isinstance(default_pair, (list, tuple)):
            if len(default_pair) >= 1:
                default_input = default_pair[0]
            if len(default_pair) >= 2:
                default_output = default_pair[1]
        elif isinstance(default_pair, int):
            default_input = default_pair
    except Exception:
        default_input = None
        default_output = -1

    def _name(idx):
        try:
            return str(devices[int(idx)].get("name") or f"Input {idx}")
        except Exception:
            return f"Input {idx}"

    def _is_fake(name: str) -> bool:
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

    candidates = []

    try:
        if default_input is not None and int(default_input) >= 0:
            info = sd.query_devices(int(default_input), "input")
            if int(info.get("max_input_channels", 0)) > 0:
                candidates.append(int(default_input))
    except Exception:
        pass

    try:
        for idx, dev in enumerate(devices):
            try:
                if int(dev.get("max_input_channels", 0)) > 0 and idx not in candidates:
                    candidates.append(idx)
            except Exception:
                continue
    except Exception as exc:
        return None, f"Mikrofon listesi okunamadı: {str(exc)[:180]}"

    if not candidates:
        return None, "Mikrofon/input cihazı bulunamadı. RDP ses kaydı açık değil olabilir."

    # Sıralama: WASAPI gerçek → diğer gerçek → fake/mapper
    def _sort_key(i: int) -> int:
        fake = 1 if _is_fake(_name(i)) else 0
        non_wasapi = 0 if _is_wasapi(i) else 1
        return fake * 10 + non_wasapi

    candidates.sort(key=_sort_key)

    errors = []
    for idx in candidates:
        name = _name(idx)
        last_error = ""

        samplerates_p = [16000, 44100, 48000, 8000]
        try:
            dev_sr = int((sd.query_devices(int(idx), "input") or {}).get("default_samplerate", 0) or 0)
            if dev_sr > 0:
                samplerates_p = [dev_sr] + [sr for sr in samplerates_p if sr != dev_sr]
        except Exception:
            pass

        for sr in samplerates_p:
            try:
                def _noop(_indata, _frames, _t, _st):
                    pass

                with sd.RawInputStream(
                    samplerate=sr,
                    blocksize=800,
                    device=int(idx),
                    dtype="int16",
                    channels=1,
                    callback=_noop,
                ):
                    pass

                try:
                    sd.default.device = (int(idx), default_output if default_output is not None else -1)
                except Exception:
                    pass

                return int(idx), f"Mikrofon hazır: id={idx} name={name} sr={sr}"

            except Exception as exc:
                last_error = str(exc)[:180]

        errors.append(f"id={idx} name={name}: {last_error}")

    return (
        False,
        "Mikrofon görünüyor ama Windows/PortAudio açamıyor. "
        "RDP > Yerel Kaynaklar > Uzak ses > Uzaktan ses kaydı: 'Bu bilgisayardan kaydet' seçilmeli. "
        f"Detay: {' | '.join(errors[-3:])[:420]}"
    )
# === MODEKS PERSONAL ASSISTANT MIC GUARD END ===

class PersonalAssistantPanel(tk.Toplevel):
    def __init__(
        self,
        parent,
        *,
        memory_provider=None,
        context_provider=None,
        speak_callback=None,
        model_path: str = "",
        listen_seconds: float = DEFAULT_LISTEN_SECONDS,
        user: str = "",
        role: str = "",
    ):
        super().__init__(parent)
        try:
            self.withdraw()
        except Exception:
            pass
        self.title("Kişisel Asistan")
        self._mds_close_button_installed = True
        self._mds_has_own_close = True
        self.geometry("760x640")
        self.minsize(660, 520)
        self.configure(bg="#0f172a")

        self._memory_provider = memory_provider
        self._context_provider = context_provider
        self._speak_callback = speak_callback
        self._listen_seconds = float(listen_seconds or DEFAULT_LISTEN_SECONDS)
        self._recognizer = OfflineTurkishSpeechRecognizer(model_path=model_path)
        self._user = str(user or "")
        self._role = str(role or "")
        self._busy = False

        try:
            self.transient(parent)
            self.lift()
            self.focus_force()
        except Exception:
            pass

        self._build_ui()
        self._check_status()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.after(10, self._show_no_flash)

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

    def _build_ui(self):
        header = tk.Frame(self, bg="#111827")
        header.pack(fill="x")
        _title = f"Kişisel Asistan  •  {_BACKEND}"
        tk.Label(
            header,
            text=_title,
            bg="#111827",
            fg="#ffffff",
            font=("Segoe UI", 16, "bold"),
            anchor="w",
            padx=18,
            pady=14,
        ).pack(side="left", fill="x", expand=True)
        tk.Button(
            header,
            text="Kapat",
            command=self.destroy,
            bg="#dc2626",
            fg="#ffffff",
            relief="flat",
            padx=14,
            pady=6,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        ).pack(side="right", padx=12)

        body = tk.Frame(self, bg="#0f172a")
        body.pack(fill="both", expand=True, padx=16, pady=14)

        self.status_var = tk.StringVar(value="Hazır")
        tk.Label(
            body,
            textvariable=self.status_var,
            bg="#0f172a",
            fg="#93c5fd",
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        self.chat = tk.Text(
            body,
            bg="#020617",
            fg="#e5e7eb",
            insertbackground="#ffffff",
            relief="flat",
            wrap="word",
            height=18,
            padx=12,
            pady=10,
            font=("Segoe UI", 10),
        )
        self.chat.pack(fill="both", expand=True)
        self.chat.tag_configure("user", foreground="#bfdbfe", font=("Segoe UI", 10, "bold"))
        self.chat.tag_configure("assistant", foreground="#bbf7d0")
        self.chat.tag_configure("system", foreground="#fbbf24")
        self.chat.configure(state="disabled")

        input_row = tk.Frame(body, bg="#0f172a")
        input_row.pack(fill="x", pady=(10, 0))
        self.entry = tk.Entry(
            input_row,
            bg="#020617",
            fg="#ffffff",
            insertbackground="#ffffff",
            relief="flat",
            font=("Segoe UI", 11),
        )
        self.entry.pack(side="left", fill="x", expand=True, ipady=9)
        self.entry.bind("<Return>", lambda event: self._ask())

        self.btn_ask = tk.Button(
            input_row,
            text="Sor",
            command=self._ask,
            bg="#2563eb",
            fg="#ffffff",
            activebackground="#1d4ed8",
            activeforeground="#ffffff",
            relief="flat",
            padx=18,
            pady=8,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        )
        self.btn_ask.pack(side="right", padx=(8, 0))

        self.btn_mic = tk.Button(
            input_row,
            text="Mikrofon",
            command=self._listen_and_ask,
            bg="#0f766e",
            fg="#ffffff",
            activebackground="#0d9488",
            activeforeground="#ffffff",
            relief="flat",
            padx=14,
            pady=8,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        )
        self.btn_mic.pack(side="right", padx=(8, 0))

        quick = tk.Frame(body, bg="#0f172a")
        quick.pack(fill="x", pady=(10, 0))
        for label, prompt in (
            ("Gecikme mesajı", "Müşteriye gecikme için kısa ve nazik mesaj yaz."),
            ("Plan yap", "Bugünkü işleri daha verimli nasıl planlayayım?"),
            ("Fikir ver", "MODEKS için bugün neyi iyileştirebiliriz?"),
        ):
            tk.Button(
                quick,
                text=label,
                command=lambda p=prompt: self._ask(p),
                bg="#334155",
                fg="#e5e7eb",
                activebackground="#475569",
                activeforeground="#ffffff",
                relief="flat",
                padx=10,
                pady=5,
                font=("Segoe UI", 9, "bold"),
                cursor="hand2",
            ).pack(side="left", padx=(0, 6))

        self._append(
            "system",
            f"Bu pencere serbest sorular içindir ({_BACKEND} motoru). "
            "Program ekranlarını açmak için ayrı Sesli Asistanı kullan."
        )

    def _check_status(self):
        ok, msg = _chat_available_fn()
        if ok:
            suffix = " · Google Search aktif" if _BACKEND == "Gemini" else ""
            self.status_var.set(f"{_BACKEND} hazır{suffix}.")
        else:
            self.status_var.set(msg)

    def _append(self, tag: str, text: str):
        clean = str(text or "").strip()
        if not clean:
            return
        self.chat.configure(state="normal")
        prefix = {"user": "Sen: ", "assistant": "Asistan: ", "system": ""}.get(tag, "")
        self.chat.insert("end", prefix, tag)
        self.chat.insert("end", clean + "\n\n", tag)
        self.chat.configure(state="disabled")
        self.chat.see("end")

    def _set_busy(self, busy: bool):
        self._busy = bool(busy)
        state = "disabled" if self._busy else "normal"
        try:
            self.btn_ask.configure(state=state)
            self.btn_mic.configure(state=state)
            self.entry.configure(state=state)
        except Exception:
            pass

    def _listen_and_ask(self):
        if self._busy:
            return
        availability = self._recognizer.availability()
        if not availability.ok:
            self.status_var.set(availability.message)
            try:
                messagebox.showwarning("Kişisel Asistan Mikrofon", availability.message, parent=self)
            except Exception:
                pass
            return

        self._set_busy(True)
        self.status_var.set(f"Mikrofon dinliyor ({int(self._listen_seconds)} sn)...")

        def _worker():
            try:
                _audio_ok, _audio_msg = _modeks_personal_mic_ready()
                if _audio_ok is None or _audio_ok is False:
                    try:
                        logger.warning("Kişisel asistan mikrofon pasif: %s", _audio_msg)
                    except Exception:
                        pass
                    try:
                        self._safe_ui(lambda m=_audio_msg: self.status_var.set(m))
                    except Exception:
                        pass
                    return
                try:
                    self._recognizer.input_device = int(_audio_ok) if isinstance(_audio_ok, int) else None
                    sample_rate = _modeks_sample_rate_from_message(_audio_msg)
                    if sample_rate:
                        self._recognizer.sample_rate = sample_rate
                except Exception:
                    pass
                text = self._recognizer.listen_once(seconds=self._listen_seconds)
                text = str(text or "").strip()
            except SilentAudioError as exc:
                msg = str(exc)[:240]
                logger.warning("Kişisel asistan sessiz ses: %s", msg)
                self.after(0, lambda m=msg: (self._set_busy(False), self.status_var.set(m)))
                return
            except Exception as exc:
                logger.warning("Kişisel asistan mikrofon dinleme hatası: %s", exc)
                msg = str(exc)[:180]
                self.after(0, lambda m=msg: (self._set_busy(False), self.status_var.set(f"Mikrofon hatası: {m}")))
                return

            def _done():
                self._set_busy(False)
                if not text:
                    self.status_var.set("Ses algılanmadı.")
                    self._append("system", "Ses algılanmadı. Biraz daha yakından ve net konuşmayı dene.")
                    return
                self.entry.delete(0, "end")
                self.entry.insert(0, text)
                self.status_var.set("Ses yazıya çevrildi, Groq'a soruluyor...")
                self._ask(text)

            self.after(0, _done)

        Thread(target=_worker, daemon=True).start()

    def _memory_summary(self, question: str) -> str:
        if not callable(self._memory_provider):
            return ""
        try:
            store = self._memory_provider()
            if store is not None:
                return store.summary(question, limit=6)
        except Exception:
            logger.debug("Kişisel asistan hafıza okuyamadı", exc_info=True)
        return ""

    def _program_context(self) -> str:
        if callable(self._context_provider):
            try:
                return str(self._context_provider() or "")
            except Exception:
                logger.debug("Kişisel asistan bağlam okuyamadı", exc_info=True)
        return ""

    def _remember(self, question: str, answer: str, ok: bool, model: str = ""):
        if not callable(self._memory_provider):
            return
        try:
            store = self._memory_provider()
            if store is not None:
                store.add(
                    "personal_assistant",
                    f"Kullanıcı: {question}. Asistan: {answer}",
                    user=self._user,
                    role=self._role,
                    ok=bool(ok),
                    model=model,
                )
        except Exception:
            logger.debug("Kişisel asistan hafızaya yazamadı", exc_info=True)

    def _ask(self, preset: str = ""):
        if self._busy:
            return
        question = str(preset or self.entry.get() or "").strip()
        if not question:
            return
        self.entry.delete(0, "end")
        self._append("user", question)
        self._set_busy(True)
        self.status_var.set(f"{_BACKEND} düşünüyor...")

        def _worker():
            memory = self._memory_summary(question)
            context = self._program_context()
            answer = _ask_fn(
                question,
                memory=memory,
                user=self._user,
                role=self._role,
                program_context=context,
            )

            def _done():
                self._set_busy(False)
                # Gemini: internet araması yapıldıysa bunu göster
                used_search = getattr(answer, "used_search", False)
                if answer.ok:
                    suffix = " · Google Search kullanıldı" if used_search else ""
                    self.status_var.set(f"Tamamlandı{suffix}")
                else:
                    self.status_var.set("Cevap alınamadı")
                self._append("assistant", answer.answer)
                self._remember(question, answer.answer, answer.ok, getattr(answer, "model", ""))
                if answer.ok and callable(self._speak_callback):
                    try:
                        self._speak_callback(str(answer.answer)[:550])
                    except Exception:
                        logger.debug("Kişisel asistan cevabı okutamadı", exc_info=True)
                if not answer.ok and answer.error:
                    try:
                        messagebox.showwarning("Kişisel Asistan", answer.error[:300], parent=self)
                    except Exception:
                        pass

            try:
                self.after(0, _done)
            except Exception:
                pass

        Thread(target=_worker, daemon=True).start()
