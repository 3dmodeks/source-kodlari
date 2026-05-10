# -*- coding: utf-8 -*-
# main.py — MODEKS CRM Tkinter ana başlatıcı
# Python 3.11 önerilir.

from __future__ import annotations

import glob
import logging
import os
import sys
import time
import traceback
import tkinter as tk
from pathlib import Path

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")


def _is_project_root(path: Path) -> bool:
    required = [
        path / "ui" / "main_app.py",
        path / "ui" / "login_form.py",
        path / "core" / "db_manager.py",
    ]
    if not getattr(sys, "frozen", False):
        required.append(path / "logging_config.py")
    return all(item.exists() for item in required)


def _discover_project_root() -> Path:
    script_dir = Path(__file__).resolve().parent
    project_name = script_dir.name
    candidates: list[Path] = []

    def _add(pathlike) -> None:
        if not pathlike:
            return
        try:
            candidate = Path(pathlike).resolve()
        except Exception:
            return
        if candidate not in candidates:
            candidates.append(candidate)

    if getattr(sys, "frozen", False):
        _add(getattr(sys, "_MEIPASS", None))
        _add(Path(sys.executable).resolve().parent / "_internal")
        _add(Path(sys.executable).resolve().parent)

    _add(script_dir)
    _add(Path.cwd())
    _add(script_dir.parent)

    if not getattr(sys, "frozen", False):
        _add(Path.home() / "Desktop" / project_name)
        _add(Path.home() / "OneDrive" / "Desktop" / project_name)

    users_root = Path(os.environ.get("SystemDrive", "C:")) / "Users"
    if not getattr(sys, "frozen", False) and users_root.exists():
        patterns = (
            users_root / "*" / "Desktop" / project_name,
            users_root / "*" / "OneDrive" / "Desktop" / project_name,
        )
        for pattern in patterns:
            for match in glob.glob(str(pattern)):
                _add(match)

    for candidate in candidates:
        if _is_project_root(candidate):
            return candidate

    return script_dir


PROJECT_ROOT = _discover_project_root()

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    os.chdir(PROJECT_ROOT)
except Exception:
    pass


try:
    from logging_config import setup_logging
except ImportError:
    sys.stderr.write("Hata: logging_config.py bulunamıyor.\n")
    sys.exit(1)


setup_logging()


# ZORUNLU DEBUG LOG:
# logging_config sorunlu olsa bile logs/application.log ve konsola yazsın.
try:
    Path("logs").mkdir(exist_ok=True)

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)

    file_handler_exists = False
    for handler in root_logger.handlers:
        base_filename = str(getattr(handler, "baseFilename", "") or "").lower()
        if base_filename.endswith("application.log"):
            file_handler_exists = True
            break

    if not file_handler_exists:
        file_handler = logging.FileHandler("logs/application.log", encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        root_logger.addHandler(file_handler)

    console_handler_exists = False
    for handler in root_logger.handlers:
        if isinstance(handler, logging.StreamHandler) and getattr(handler, "stream", None) is sys.stdout:
            console_handler_exists = True
            break

    if not console_handler_exists:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        root_logger.addHandler(console_handler)

except Exception as log_fix_error:
    print(f"Zorunlu log kurulamadı: {log_fix_error}", flush=True)


logger = logging.getLogger("mds_crm_main")
logger.info("Proje klasoru: %s", PROJECT_ROOT)
print(f"MAIN STARTED | PROJECT_ROOT={PROJECT_ROOT}", flush=True)
print("VOICE FIX ACTIVE | form-local-read-v3 | 2026-05-05", flush=True)


try:
    from ui.debug_tools import debug_steps_enabled, log_debug_step
except ImportError:
    def debug_steps_enabled() -> bool:
        return False

    def log_debug_step(_logger, _message):
        return None


if debug_steps_enabled():
    logger.setLevel(logging.DEBUG)
    logging.getLogger("ui.login_form").setLevel(logging.DEBUG)
    logging.getLogger("mds_crm").setLevel(logging.DEBUG)


def _print_step(msg: str) -> None:
    try:
        print(msg, flush=True)
    except Exception:
        pass

    try:
        logger.info(msg)
    except Exception:
        pass

    try:
        log_debug_step(logger, msg)
    except Exception:
        pass


def _install_root_exit_guard(root: tk.Tk) -> None:
    """
    root.quit/root.destroy yanlışlıkla çağrılırsa program sessiz kapanmasın.
    Sadece root._modeks_allow_exit=True olduğunda çıkışa izin verir.
    """
    original_quit = root.quit
    original_destroy = root.destroy

    root._modeks_allow_exit = False
    root._modeks_ready = False
    root._modeks_original_quit = original_quit
    root._modeks_original_destroy = original_destroy

    def _exit_allowed() -> bool:
        return bool(getattr(root, "_modeks_allow_exit", False))

    def guarded_quit(*args, **kwargs):
        if _exit_allowed():
            return original_quit(*args, **kwargs)

        logger.warning(
            "İzinsiz root.quit engellendi.\n%s",
            "".join(traceback.format_stack(limit=12)),
        )
        return None

    def guarded_destroy(*args, **kwargs):
        if _exit_allowed():
            return original_destroy(*args, **kwargs)

        logger.warning(
            "İzinsiz root.destroy engellendi.\n%s",
            "".join(traceback.format_stack(limit=12)),
        )
        return None

    def request_exit(reason="unknown", force=False):
        """
        Kontrollu program cikisi.
        Eski problem: root.request_modeks_exit() bos cagrilinca 20 saniye sonra
        gercek cikis kabul ediliyordu ve program kendi kendine kapaniyordu.

        Yeni kural:
        - X tusu / kullanici onayli cikis serbest.
        - manual_exit / user_exit gibi acik sebepler serbest.
        - Bos/unknown otomatik cagri her zaman engellenir.
        - Her cikis isteginde stack log yazilir; hangi dosyanin kapattigi bulunur.
        """
        try:
            elapsed = time.time() - float(getattr(root, "_modeks_start_ts", 0) or 0)
        except Exception:
            elapsed = 999.0

        try:
            reason_text = str(reason or "unknown").strip().lower()
        except Exception:
            reason_text = "unknown"

        confirmed = bool(getattr(root, "_modeks_confirmed_exit", False))

        allowed_reasons = {
            "manual",
            "manual_exit",
            "user_exit",
            "kullanici_cikis",
            "exit_button",
            "window_close",
            "wm_delete_window",
            "logout_and_exit",
            "confirmed_exit",
        }

        if not force and not confirmed and reason_text not in allowed_reasons:
            try:
                stack_text = "".join(traceback.format_stack(limit=20))
                root._modeks_last_exit_reason = reason_text
                root._modeks_last_exit_stack = stack_text
                logger.warning(
                    "MODEKS cikis istegi yakalandi. reason=%s force=%s confirmed=%s elapsed=%.1f",
                    reason_text,
                    bool(force),
                    confirmed,
                    elapsed,
                )
                logger.warning("MODEKS cikis istegi stack:\n%s", stack_text)
            except Exception:
                pass

            try:
                root._modeks_allow_exit = False
                root._modeks_confirmed_exit = False
            except Exception:
                pass

            try:
                print(
                    "MODEKS: Otomatik/hatalı çıkış engellendi. "
                    f"reason={reason_text!r}",
                    flush=True,
                )
            except Exception:
                pass

            try:
                logger.warning(
                    "MODEKS: Otomatik/hatalı çıkış engellendi. reason=%s",
                    reason_text,
                )
            except Exception:
                pass

            return False

        try:
            root._modeks_confirmed_exit = True
            root._modeks_allow_exit = True
        except Exception:
            pass

        try:
            original_destroy()
        finally:
            try:
                original_quit()
            except Exception:
                pass

        return True

    root.quit = guarded_quit
    root.destroy = guarded_destroy
    root.request_modeks_exit = request_exit

    def _on_root_destroy(event):
        if event.widget is root and not _exit_allowed():
            logger.warning("Kök pencere izinsiz Destroy event aldı.")

    try:
        root.bind("<Destroy>", _on_root_destroy, add="+")
    except Exception:
        pass


def _install_tk_exception_logger(root: tk.Tk) -> None:
    """
    Tkinter callback hataları konsola/log'a düşsün.
    Normalde Tk callback hataları bazen sessiz kaçabiliyor.
    """
    def _report_callback_exception(exc, val, tb):
        text = "".join(traceback.format_exception(exc, val, tb))
        logger.error("Tk callback hatası:\n%s", text)
        try:
            print("TK CALLBACK ERROR:", text, flush=True)
        except Exception:
            pass

    try:
        root.report_callback_exception = _report_callback_exception
    except Exception:
        pass


def _install_root_close_protocol(root: tk.Tk) -> None:
    """
    Ana pencerenin X tusu kontrollu kapatsin.
    Acilis sirasinda otomatik WM_DELETE gelirse kapatma engellenir.
    """
    def _root_close_request():
        try:
            elapsed = time.time() - float(getattr(root, "_modeks_start_ts", 0) or 0)
        except Exception:
            elapsed = 999.0

        if not getattr(root, "_modeks_ready", False):
            try:
                stack_text = "".join(traceback.format_stack(limit=20))
                logger.warning("ERKEN WM_DELETE_WINDOW engellendi (henuz hazir degil). elapsed=%.1f", elapsed)
                logger.warning("WM_DELETE cagiran stack:")
                logger.warning(stack_text)
            except Exception:
                pass
            return

        try:
            import tkinter.messagebox as mb

            answer = mb.askyesno(
                "Cikis",
                "MODEKS CRM kapatilsin mi?",
                parent=root,
            )
            if not answer:
                return
        except Exception:
            return

        try:
            root._modeks_confirmed_exit = True
        except Exception:
            pass

        request_exit = getattr(root, "request_modeks_exit", None)
        if callable(request_exit):
            request_exit("window_close")
            return

        try:
            root._modeks_allow_exit = True
        except Exception:
            pass

        try:
            root._modeks_original_destroy()
        except Exception:
            try:
                root.destroy()
            except Exception:
                pass

    try:
        root.protocol("WM_DELETE_WINDOW", _root_close_request)
    except Exception:
        pass


try:
    from ui.ui_helpers import install_global_toplevel_enhancements, install_modeks_icon_for_root
except ImportError:
    install_global_toplevel_enhancements = None
    install_modeks_icon_for_root = None


if install_global_toplevel_enhancements:
    try:
        install_global_toplevel_enhancements()
    except Exception as e:
        logger.warning("Global form iyilestirmeleri uygulanamadi: %s", e)


try:
    from ui.main_app import MDSCRMApp
except ImportError:
    logger.error("ui/main_app.py bulunamıyor. Proje klasoru: %s", PROJECT_ROOT, exc_info=True)
    sys.exit(1)


try:
    from ui.login_form import LoginForm
except ImportError:
    logger.error("ui/login_form.py bulunamıyor. Proje klasoru: %s", PROJECT_ROOT, exc_info=True)
    sys.exit(1)


try:
    from core.db_manager import DatabaseManager
except ImportError:
    logger.error("core/db_manager.py bulunamıyor. Proje klasoru: %s", PROJECT_ROOT, exc_info=True)
    sys.exit(1)


try:
    from core.setup import run_database_setup
    HAS_SETUP = True
except ImportError:
    logger.warning("core/setup.py bulunamıyor — migration atlandı")
    HAS_SETUP = False


try:
    from core.date_sync import run_safe_date_sync
    HAS_DATE_SYNC = True
except ImportError:
    HAS_DATE_SYNC = False


try:
    import telegram_bot_service as tg_bot
    HAS_TG_BOT = True
except ImportError:
    HAS_TG_BOT = False


AUTO_DATE_SYNC_ENABLED = str(os.getenv("MODEKS_AUTO_DATE_SYNC", "0")).strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}


def main() -> int:
    logger.debug("=" * 50)
    logger.debug("MODEKS Sipariş Yönetim Sistemi Başlatılıyor...")
    logger.debug("=" * 50)

    root = tk.Tk()
    try:
        root.withdraw()   # Hemen gizle — tk.Tk() sonraki satıra geçmeden
    except Exception:
        pass
    try:
        if install_modeks_icon_for_root:
            install_modeks_icon_for_root(root)
    except Exception as e:
        logger.debug("Root icon uygulanamadi: %s", e)
    try:
        root._modeks_start_ts = time.time()
        root._modeks_confirmed_exit = False
    except Exception:
        pass
    _install_root_exit_guard(root)
    _install_tk_exception_logger(root)
    _install_root_close_protocol(root)

    logger.debug("Veritabanına bağlanılıyor...")

    try:
        db_manager = DatabaseManager()
        db_manager.get_sql_conn()
        logger.debug("✓ SQL Server bağlantısı kuruldu")
    except Exception as e:
        logger.error("SQL Server bağlantısı kurulamadı: %s", e, exc_info=True)
        try:
            import tkinter.messagebox as mb
            root.deiconify()
            mb.showerror(
                "Bağlantı Hatası",
                f"SQL Server'a bağlanılamadı:\n{e}\n\nProgram kapatılıyor.",
                parent=root,
            )
        except Exception:
            pass
        return 1

    try:
        db_manager.get_firebird_conn()
        logger.debug("✓ Firebird bağlantısı kuruldu")
    except FileNotFoundError as e:
        logger.warning("Firebird veritabanı dosyası bulunamadı (opsiyonel): %s", e)
    except Exception as e:
        logger.warning("Firebird bağlantısı kurulamadı (opsiyonel): %s", e)

    if HAS_SETUP:
        logger.debug("Veritabanı kurulumu kontrol ediliyor...")
        try:
            run_database_setup(db_manager)
        except Exception as e:
            logger.warning("DB setup kısmen başarısız: %s", e, exc_info=True)

    # Tarih senkronizasyonu varsayılan kapalı.
    # Büyük tablolarda açılışta timeout yapmasın diye sadece env ile açılır.
    if HAS_DATE_SYNC and AUTO_DATE_SYNC_ENABLED:
        import threading

        def _sync_dates():
            time.sleep(90)
            try:
                logger.debug("Tarih senkronizasyonu başlatılıyor...")
                result = run_safe_date_sync(db_manager)
                logger.debug(
                    "✓ Tarih sync: dt=%s varchar=%s",
                    result.get("dt_updates", 0),
                    result.get("varchar_updates", 0),
                )
            except Exception as e:
                logger.warning("Tarih sync hatası: %s", e)

        threading.Thread(target=_sync_dates, daemon=True).start()

    elif HAS_DATE_SYNC:
        logger.info(
            "Otomatik tarih senkronizasyonu kapalı. "
            "Gerekirse MODEKS_AUTO_DATE_SYNC=1 ile açılabilir."
        )

    # Telegram bot servisini başlat
    if HAS_TG_BOT:
        try:
            tg_bot.baslat(db_manager)
            logger.debug("✓ Telegram bot servisi başlatıldı")
        except Exception as e:
            logger.warning("Telegram bot başlatılamadı: %s", e)

    logger.debug("Login formu açılıyor...")
    _print_step("STEP 1 - Login formu hazırlaniyor")

    def _show_login():
        """Login ekranını göster — hem ilk açılış hem oturum kapatma için."""
        # Önce gizle, widget yıkım + form inşası görünmez
        try:
            root.withdraw()
        except Exception:
            pass

        try:
            for widget in list(root.winfo_children()):
                try:
                    widget.destroy()
                except Exception:
                    pass
        except Exception:
            pass

        LoginForm(root, db_manager, on_login)

        # Form hazır, şimdi göster
        try:
            root.update_idletasks()
        except Exception:
            pass
        try:
            root.state("normal")
        except Exception:
            pass
        try:
            root.deiconify()
        except Exception:
            pass

    def on_logout():
        logger.debug("Oturum kapatıldı — login ekranına dönülüyor")
        _show_login()

    def on_login(rol, kullanici_adi, ad_soyad):
        logger.debug("Giriş: %s / %s / %s", kullanici_adi, rol, ad_soyad)

        # Pencereyi gizle — widget yıkımı + yeniden inşa sırasında siyah görünmez
        try:
            root.withdraw()
        except Exception:
            pass

        try:
            for widget in list(root.winfo_children()):
                try:
                    widget.destroy()
                except Exception:
                    pass
        except Exception:
            pass

        MDSCRMApp(
            root,
            db_manager=db_manager,
            rol=rol,
            kullanici=kullanici_adi,
            ad_soyad=ad_soyad,
            on_logout=on_logout,
        )

        # Tüm widgetlar hazır, şimdi göster
        try:
            root.update_idletasks()
        except Exception:
            pass
        try:
            root.state("zoomed")
        except Exception:
            pass
        try:
            root.deiconify()
        except Exception:
            pass

    try:
        # LoginForm önce oluşturulsun, sonra pencere açılsın → siyah flash yok
        logger.debug("Root penceresi hazır, LoginForm baslatiliyor")
        login_form = LoginForm(root, db_manager, on_login)
        _print_step(f"STEP 2 - LoginForm olusturuldu: {type(login_form).__name__}")

        root.update_idletasks()   # widget'lar render edilsin ama pencere henüz görünmez
        root.deiconify()
        _print_step("STEP 3 - root.deiconify tamam")
        root._modeks_ready = True

    except Exception as e:
        _print_step(f"STEP 4 ERROR - LoginForm olusturulamadi: {e}")
        root._modeks_ready = True
        traceback.print_exc()
        logger.exception("LoginForm oluşturulamadı")

        try:
            import tkinter.messagebox as mb
            mb.showerror(
                "LoginForm Hatası",
                f"LoginForm oluşturulamadı:\n{e}\n\n{traceback.format_exc()}",
                parent=root,
            )
        except Exception:
            pass

        return 2

    try:
        _print_step("STEP 5 - mainloop basliyor")
        unexpected_loop_exits = 0

        while True:
            root.mainloop()

            allow_exit = bool(getattr(root, "_modeks_allow_exit", False))

            try:
                exists = bool(root.winfo_exists())
            except Exception:
                exists = False

            _print_step(
                f"STEP 6 - mainloop bitti | exists={exists} | allow_exit={allow_exit}"
            )

            if allow_exit:
                _print_step(
                    "STEP 6A - Program normal şekilde kapatıldı."
                )
                break

            if not exists:
                _print_step("STEP 6B - Kök pencere yok olmuş. root destroy edilmiş.")
                logger.warning("Tk mainloop bitti ve kök pencere artık yok.")
                break

            unexpected_loop_exits += 1
            logger.warning(
                "Tk mainloop beklenmedik şekilde bitti; döngü yeniden başlatılıyor. count=%s",
                unexpected_loop_exits,
            )

            if unexpected_loop_exits >= 5:
                logger.error("Tk mainloop çok sık bitti; güvenlik nedeniyle çıkılıyor.")
                break

            # Pencere duruyorsa loop'u yeniden başlat.
            time.sleep(0.3)

    except SystemExit as e:
        code = getattr(e, "code", None)

        try:
            print(f"SYSTEMEXIT YAKALANDI AMA PROGRAM OLDURULMEDI | code={code}", flush=True)
        except Exception:
            pass

        try:
            logger.warning("SystemExit yakalandi ama program oldurulmedi. Kod: %s", code)
            logger.warning("SystemExit stack:")
            logger.warning("".join(traceback.format_stack(limit=25)))
        except Exception:
            pass

        try:
            root._modeks_allow_exit = False
            root._modeks_confirmed_exit = False
        except Exception:
            pass

        # Root hala yasiyorsa mainloop'u birkac kez yeniden baslat.
        for _recover_i in range(5):
            try:
                exists = bool(root.winfo_exists())
            except Exception:
                exists = False

            if not exists:
                try:
                    print("SYSTEMEXIT SONRASI ROOT YOK, CIKILIYOR.", flush=True)
                    logger.warning("SystemExit sonrasi root yok, cikiliyor.")
                except Exception:
                    pass
                return 0

            try:
                _print_step(f"SYSTEMEXIT yakalandi; mainloop yeniden baslatiliyor #{_recover_i + 1}")
                root.mainloop()
                _print_step(f"SYSTEMEXIT recovery mainloop bitti #{_recover_i + 1}")

                if bool(getattr(root, "_modeks_allow_exit", False)):
                    break

            except SystemExit as e2:
                try:
                    print(f"TEKRAR SYSTEMEXIT ENGELLENDI | code={getattr(e2, 'code', None)}", flush=True)
                    logger.warning("Tekrar SystemExit engellendi. Kod: %s", getattr(e2, "code", None))
                except Exception:
                    pass
                continue

            except KeyboardInterrupt:
                raise

            except Exception:
                logger.exception("SystemExit recovery mainloop hatasi.")
                return 3

        return 0

    except KeyboardInterrupt:
        logger.debug("Kullanıcı tarafından kesildi.")

    except Exception:
        logger.exception("Ana döngü hatası.")
        return 3

    logger.debug("Uygulama sona erdi.")
    return 0


if __name__ == "__main__":
    try:
        code = main()
    except SystemExit as e:
        try:
            print(f"FATAL SYSTEMEXIT ENGELLENDI | code={getattr(e, 'code', None)}", flush=True)
            logger.error("Fatal SystemExit engellendi. Kod: %s", getattr(e, "code", None))
            logger.error("Fatal SystemExit stack:")
            logger.error("".join(traceback.format_stack(limit=25)))
        except Exception:
            pass
        code = 0

    except Exception:
        logger.exception("Fatal ana başlatma hatası")
        code = 99

    sys.exit(code)
