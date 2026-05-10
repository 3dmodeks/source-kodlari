# -*- coding: utf-8 -*-
"""
MODEKS - personal_assistant_panel.py mikrofon güvenlik yaması

Ne yapar?
- ui/personal_assistant_panel.py dosyasını yedekler.
- Kişisel asistan dinlemeden önce gerçek açılabilir mikrofon var mı kontrol eder.
- Mikrofon yoksa RawInputStream / PaErrorCode -9999 hatasına düşmeden sessiz pasif kalır.
- Stack trace spam'ini azaltır.
"""

from __future__ import annotations

from pathlib import Path
from datetime import datetime
import re
import sys


ROOT = Path.cwd()
TARGET = ROOT / "ui" / "personal_assistant_panel.py"


HELPER_BLOCK = """
# === MODEKS PERSONAL ASSISTANT MIC GUARD START ===
def _modeks_env_enabled(name: str, default: str = "1") -> bool:
    try:
        import os
        val = str(os.getenv(name, default)).strip().lower()
        return val not in {"0", "false", "no", "off", "hayir", "hayır", "kapali", "kapalı"}
    except Exception:
        return True


def _modeks_personal_mic_ready():
    \"\"\"
    Kişisel asistan için güvenli mikrofon kontrolü.

    Windows/RDP ortamında cihaz listede görünse bile RawInputStream açılamayabilir:
        PaErrorCode -9999 / MME error 1 / DirectSound error

    Bu fonksiyon gerçek açılabilen input cihazı bulursa sounddevice.default.device ayarlar.
    Bulamazsa (False, mesaj) döndürür; böylece listen_once çağrılmadan çıkılır.
    \"\"\"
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
        ]
        return any(w in low for w in fake_words)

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
        return False, f"Mikrofon listesi okunamadı: {str(exc)[:180]}"

    if not candidates:
        return False, "Mikrofon/input cihazı bulunamadı. RDP ses kaydı açık değil olabilir."

    candidates.sort(key=lambda i: 1 if _is_fake(_name(i)) else 0)

    errors = []
    for idx in candidates:
        name = _name(idx)
        last_error = ""

        for sr in (16000, 44100, 48000, 8000):
            try:
                with sd.RawInputStream(
                    samplerate=sr,
                    blocksize=800,
                    device=int(idx),
                    dtype="int16",
                    channels=1,
                ):
                    pass

                try:
                    sd.default.device = (int(idx), default_output if default_output is not None else -1)
                except Exception:
                    pass

                return True, f"Mikrofon hazır: id={idx} name={name} sr={sr}"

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
"""


def main():
    if not TARGET.exists():
        print(f"HATA: Dosya bulunamadı: {TARGET}")
        print("Bu scripti proje ana klasöründe çalıştırmalısın.")
        print(r"Örnek: cd C:\Users\Administrator\Desktop\mdks2026_v3")
        return 1

    text = TARGET.read_text(encoding="utf-8", errors="replace")

    backup = TARGET.with_suffix(
        ".py.bak_" + datetime.now().strftime("%Y%m%d_%H%M%S")
    )
    backup.write_text(text, encoding="utf-8")

    changed = False

    if "MODEKS PERSONAL ASSISTANT MIC GUARD START" not in text:
        # logger tanımından sonra ekle; yoksa importlardan sonra ekle.
        m = re.search(r"^logger\s*=\s*logging\.getLogger\(__name__\)\s*$", text, flags=re.M)
        if m:
            insert_at = m.end()
            text = text[:insert_at] + "\n" + HELPER_BLOCK + text[insert_at:]
            changed = True
        else:
            # Son import satırından sonra ekle.
            imports = list(re.finditer(r"^(?:from\s+\S+\s+import\s+.*|import\s+.*)$", text, flags=re.M))
            if imports:
                insert_at = imports[-1].end()
                text = text[:insert_at] + "\n" + HELPER_BLOCK + text[insert_at:]
                changed = True
            else:
                text = HELPER_BLOCK + "\n" + text
                changed = True

    listen_line = "text = self._recognizer.listen_once(seconds=self._listen_seconds)"
    guarded = """_audio_ok, _audio_msg = _modeks_personal_mic_ready()
                if not _audio_ok:
                    try:
                        logger.warning("Kişisel asistan mikrofon pasif: %s", _audio_msg)
                    except Exception:
                        pass
                    try:
                        self._safe_ui(lambda m=_audio_msg: self.status_var.set(m))
                    except Exception:
                        pass
                    return
                text = self._recognizer.listen_once(seconds=self._listen_seconds)"""

    pos = text.find(listen_line)
    if pos != -1 and "_modeks_personal_mic_ready()" not in text[max(0, pos-500):pos+200]:
        text = text.replace(listen_line, guarded, 1)
        changed = True

    # Stack trace spam'ini azalt. Asıl hata yine result/status alanına yazılabilir.
    text2 = text.replace(
        'logger.exception("Kişisel asistan mikrofon dinleme hatası")',
        'logger.warning("Kişisel asistan mikrofon dinleme hatası: %s", exc)'
    )
    if text2 != text:
        text = text2
        changed = True

    text2 = text.replace(
        "logger.exception('Kişisel asistan mikrofon dinleme hatası')",
        "logger.warning('Kişisel asistan mikrofon dinleme hatası: %s', exc)"
    )
    if text2 != text:
        text = text2
        changed = True

    TARGET.write_text(text, encoding="utf-8")

    print("==============================================")
    print("MODEKS PERSONAL ASSISTANT MIC GUARD")
    print("==============================================")
    print(f"Dosya     : {TARGET}")
    print(f"Yedek     : {backup}")
    print(f"Değişiklik: {'YAPILDI' if changed else 'ZATEN VARDI / GEREK YOK'}")
    print("")
    print("Şimdi test:")
    print(r"python main.py")
    print("")
    print("Sesli asistanı komple kapatmak istersen:")
    print(r"setx MODEKS_VOICE_ENABLED 0")
    print("")
    print("Sadece kişisel asistan sesini kapatmak istersen:")
    print(r"setx MODEKS_PERSONAL_VOICE_ENABLED 0")
    print("==============================================")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
