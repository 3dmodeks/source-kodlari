# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import random
import shutil
import threading
import time
from pathlib import Path

PLAYLIST_PREFIX = "MODEKS_PLAYLIST_JSON_V5:"
_INSTALL_MARK = "MODEKS_PLAYLIST_MUSIC_HELPER_INSTALL_V5"

_G = {}
_OLD_START = None
_OLD_STOP = None
_STOP_EVENT = threading.Event()
_PLAY_LOCK = threading.RLock()


def _g(name, default=None):
    return _G.get(name, default)


def _log(msg, exc=False):
    try:
        lg = _G.get("logger")
        if lg is not None:
            if exc:
                lg.exception(msg)
            else:
                lg.info(msg)
    except Exception:
        pass


def _project_root():
    try:
        fn = _g("_mds_project_root")
        if callable(fn):
            return Path(fn())
    except Exception:
        pass
    return Path.cwd()


def music_folder():
    try:
        fn = _g("_mds_music_folder")
        if callable(fn):
            p = Path(fn())
        else:
            p = _project_root() / "assets" / "music"
    except Exception:
        p = _project_root() / "assets" / "music"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _safe_filename(path):
    name = Path(str(path or "")).name.strip()
    for ch in '<>:"/\\|?*':
        name = name.replace(ch, "_")
    return name or ("music_" + str(int(time.time())) + ".mp3")


def copy_to_music_folder(src):
    src_path = Path(str(src or "").strip().strip('"'))
    if not src_path.exists() or not src_path.is_file():
        return ""

    dst_dir = music_folder()
    dst = dst_dir / _safe_filename(str(src_path))

    try:
        if src_path.resolve() == dst.resolve():
            return dst.name
    except Exception:
        pass

    base = dst.stem
    suffix = dst.suffix
    i = 1
    while dst.exists():
        try:
            if dst.stat().st_size == src_path.stat().st_size:
                return dst.name
        except Exception:
            pass
        dst = dst_dir / f"{base}_{i}{suffix}"
        i += 1

    shutil.copy2(str(src_path), str(dst))
    return dst.name


def list_music_files():
    folder = music_folder()
    exts = {".mp3", ".wav", ".m4a", ".wma", ".aac", ".flac", ".ogg"}
    out = []
    try:
        for p in sorted(folder.iterdir(), key=lambda x: x.name.lower()):
            if p.is_file() and p.suffix.lower() in exts:
                out.append(p.name)
    except Exception:
        pass
    return out


def resolve_music_file(item):
    raw = str(item or "").strip().strip('"')
    if not raw:
        return ""

    p = Path(raw)
    if p.is_absolute() and p.exists():
        return str(p)

    p2 = music_folder() / raw
    if p2.exists():
        return str(p2)

    p3 = music_folder() / Path(raw).name
    if p3.exists():
        return str(p3)

    return ""


def encode_playlist(files, mode="sequence"):
    clean = []
    for f in files or []:
        item = str(f or "").strip()
        if "\\" in item or "/" in item:
            item = _safe_filename(item)
        if item and item not in clean:
            clean.append(item)

    payload = {
        "mode": "random" if str(mode or "").lower() == "random" else "sequence",
        "files": clean,
    }
    return PLAYLIST_PREFIX + json.dumps(payload, ensure_ascii=False)


def decode_playlist(payload):
    raw = str(payload or "").strip()
    if not raw:
        return {"mode": "sequence", "files": []}

    if not raw.startswith(PLAYLIST_PREFIX):
        return {"mode": "sequence", "files": [Path(raw).name if Path(raw).is_absolute() else raw]}

    try:
        data = json.loads(raw[len(PLAYLIST_PREFIX):])
        files = [str(x or "").strip() for x in data.get("files", []) if str(x or "").strip()]
        mode = "random" if str(data.get("mode", "")).lower() == "random" else "sequence"
        return {"mode": mode, "files": files}
    except Exception:
        return {"mode": "sequence", "files": []}


def stop_music_local():
    _STOP_EVENT.set()
    try:
        import pygame
        if pygame.mixer.get_init():
            try:
                pygame.mixer.music.stop()
            except Exception:
                pass
    except Exception:
        pass

    try:
        if callable(_OLD_STOP):
            _OLD_STOP()
    except Exception:
        pass


def _play_worker(files, mode, seconds, volume):
    try:
        import pygame
    except Exception:
        try:
            subprocess = __import__("subprocess")
            sys = __import__("sys")
            subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "pygame"], timeout=120)
            import pygame
        except Exception:
            _log("pygame kurulamadı / import edilemedi", exc=True)
            return

    resolved = [resolve_music_file(f) for f in files]
    resolved = [x for x in resolved if x and Path(x).exists()]

    if not resolved:
        _log("Playlist içinde çalınacak dosya bulunamadı: " + repr(files))
        return

    try:
        seconds = max(5, min(int(seconds or 600), 10800))
    except Exception:
        seconds = 600

    try:
        volume_float = max(0.0, min(float(volume or 70) / 100.0, 1.0))
    except Exception:
        volume_float = 0.70

    try:
        if not pygame.mixer.get_init():
            pygame.mixer.init()
        if not pygame.mixer.get_init():
            _log("pygame.mixer başlatılamadı — ses çıkışı yok (RDP/sanal ortam). Müzik devre dışı.")
            return
        pygame.mixer.music.set_volume(volume_float)

        end_time = time.time() + seconds
        idx = 0

        while not _STOP_EVENT.is_set() and time.time() < end_time:
            if mode == "random":
                path = random.choice(resolved)
            else:
                path = resolved[idx % len(resolved)]
                idx += 1

            if not pygame.mixer.get_init():
                _log("pygame.mixer kapandı — müzik durduruluyor.")
                return
            try:
                pygame.mixer.music.load(path)
                pygame.mixer.music.play()
            except pygame.error as _pe:
                _pe_s = str(_pe).lower()
                if "mixer not initialized" in _pe_s or "audio device" in _pe_s or "not opened" in _pe_s:
                    _log("pygame ses cihazı açılamadı — müzik devre dışı: " + str(_pe))
                    return
                _log("Müzik yüklenemedi/çalınamadı: " + path, exc=True)
                time.sleep(0.5)
                continue
            except Exception:
                _log("Müzik yüklenemedi/çalınamadı: " + path, exc=True)
                time.sleep(0.5)
                continue

            while not _STOP_EVENT.is_set() and time.time() < end_time:
                try:
                    busy = pygame.mixer.music.get_busy()
                except Exception:
                    busy = False
                if not busy:
                    break
                time.sleep(0.20)

            try:
                pygame.mixer.music.stop()
            except Exception:
                pass

        try:
            pygame.mixer.music.stop()
        except Exception:
            pass

    except Exception:
        _log("Playlist müzik worker hatası", exc=True)


def start_music_local(file_path, seconds=600, volume=70):
    try:
        info = decode_playlist(file_path)
        files = info.get("files", [])
        mode = info.get("mode", "sequence")

        if not files:
            return False

        with _PLAY_LOCK:
            stop_music_local()
            _STOP_EVENT.clear()
            th = threading.Thread(
                target=_play_worker,
                args=(files, mode, seconds, volume),
                daemon=True,
            )
            th.start()

        return True

    except Exception:
        _log("start_music_local hata", exc=True)
        try:
            if callable(_OLD_START):
                return bool(_OLD_START(file_path, seconds=seconds, volume=volume))
        except Exception:
            pass
        return False


def _target_items():
    fn = _g("_mds_admin_warning_targets")
    if callable(fn):
        return fn()
    return [("all", "Tüm Birimler")]


def _target_label(key):
    fn = _g("_mds_admin_target_label")
    if callable(fn):
        return fn(key)
    return key


def _should_receive(rol, target):
    fn = _g("_mds_should_receive_music")
    if callable(fn):
        return bool(fn(rol, target))
    return True


def open_dialog(app):
    tk = _g("tk")
    ttk = _g("ttk")
    messagebox = _g("messagebox")

    if tk is None or ttk is None or messagebox is None:
        return

    if str(getattr(app, "rol", "")).lower() != "admin":
        messagebox.showwarning("Yetki", "Müzik yayını sadece admin yetkisindedir.", parent=getattr(app, "root", None))
        return

    try:
        from tkinter import filedialog
    except Exception:
        filedialog = None

    playlist = []

    win = tk.Toplevel(app.root)
    win.title("Ödül Müziği Yayını")
    win.configure(bg="#111827")
    win.geometry("820x630")
    win.resizable(False, False)

    try:
        win.transient(app.root)
        win.grab_set()
        win.lift()
        win.focus_force()
    except Exception:
        pass

    tk.Label(
        win,
        text="Ödül Müziği Yayını",
        font=("Segoe UI", 17, "bold"),
        fg="#ffffff",
        bg="#111827",
        anchor="w",
    ).pack(fill="x", padx=18, pady=(16, 6))

    tk.Label(
        win,
        text="Dosya Ekle seçilen müzikleri otomatik assets/music klasörüne kopyalar.",
        font=("Segoe UI", 9, "bold"),
        fg="#fbbf24",
        bg="#111827",
        wraplength=760,
        justify="left",
        anchor="w",
    ).pack(fill="x", padx=18, pady=(0, 12))

    target_items = _target_items()
    label_to_key = {label: key for key, label in target_items}
    target_var = tk.StringVar(value="Tüm Birimler")

    row_target = tk.Frame(win, bg="#111827")
    row_target.pack(fill="x", padx=18, pady=(0, 10))

    tk.Label(row_target, text="Hedef:", font=("Segoe UI", 10, "bold"),
             fg="#cbd5e1", bg="#111827", width=12, anchor="w").pack(side="left")

    ttk.Combobox(
        row_target,
        textvariable=target_var,
        values=[label for _key, label in target_items],
        state="readonly",
        font=("Segoe UI", 11),
        width=54,
    ).pack(side="left", fill="x", expand=True)

    list_wrap = tk.Frame(win, bg="#111827")
    list_wrap.pack(fill="both", expand=True, padx=18, pady=(0, 8))

    tk.Label(list_wrap, text="Müzikler:", font=("Segoe UI", 10, "bold"),
             fg="#cbd5e1", bg="#111827", anchor="w").pack(fill="x", pady=(0, 4))

    list_host = tk.Frame(list_wrap, bg="#111827")
    list_host.pack(fill="both", expand=True)

    listbox = tk.Listbox(
        list_host,
        height=12,
        bg="#1f2937",
        fg="#e5e7eb",
        selectbackground="#2563eb",
        selectforeground="#ffffff",
        font=("Segoe UI", 10),
        activestyle="none",
        relief="flat",
        selectmode=tk.EXTENDED,
    )
    listbox.pack(side="left", fill="both", expand=True)

    sb = tk.Scrollbar(list_host, command=listbox.yview)
    sb.pack(side="right", fill="y")
    listbox.config(yscrollcommand=sb.set)

    status_var = tk.StringVar(value="Liste boş. Dosya Ekle veya Klasörden Al kullan.")

    def _refresh():
        listbox.delete(0, tk.END)
        for i, f in enumerate(playlist, start=1):
            listbox.insert(tk.END, f"{i}. {f}")
        status_var.set(f"{len(playlist)} müzik listede.")

    def _add_names(names):
        added = 0
        for name in names:
            item = str(name or "").strip()
            if item and item not in playlist:
                playlist.append(item)
                added += 1
        _refresh()
        if added:
            status_var.set(f"{added} müzik eklendi. Toplam: {len(playlist)}")
        elif names:
            status_var.set("Seçilen dosyalar zaten listede.")

    def _choose_files():
        if filedialog is None:
            messagebox.showerror("Hata", "Dosya seçici açılamadı.", parent=win)
            return

        files = filedialog.askopenfilenames(
            parent=win,
            title="Bir veya daha fazla ödül müziği seç",
            initialdir=str(music_folder()),
            filetypes=[
                ("Müzik Dosyaları", "*.mp3 *.wav *.m4a *.wma *.aac *.flac *.ogg"),
                ("MP3", "*.mp3"),
                ("WAV", "*.wav"),
                ("Tüm Dosyalar", "*.*"),
            ],
        )

        copied = []
        failed = []

        for f in files or []:
            try:
                name = copy_to_music_folder(f)
                if name:
                    copied.append(name)
                else:
                    failed.append(str(f))
            except Exception:
                failed.append(str(f))

        _add_names(copied)

        if failed:
            messagebox.showwarning(
                "Kopyalanamayan Dosya",
                "Bazı dosyalar assets/music klasörüne kopyalanamadı:\n" + "\n".join(failed[:5]),
                parent=win,
            )

    def _scan_folder():
        files = list_music_files()
        if not files:
            messagebox.showinfo("Müzik", "assets/music klasöründe müzik dosyası bulunamadı.", parent=win)
            return
        _add_names(files)

    def _remove_selected():
        sel = list(listbox.curselection())
        if not sel:
            return
        for idx in reversed(sel):
            try:
                playlist.pop(idx)
            except Exception:
                pass
        _refresh()

    def _clear():
        playlist.clear()
        _refresh()

    def _move(delta):
        sel = list(listbox.curselection())
        if len(sel) != 1:
            status_var.set("Sıralama için tek müzik seç.")
            return
        i = sel[0]
        j = i + delta
        if j < 0 or j >= len(playlist):
            return
        playlist[i], playlist[j] = playlist[j], playlist[i]
        _refresh()
        listbox.selection_set(j)
        listbox.see(j)

    tool = tk.Frame(win, bg="#111827")
    tool.pack(fill="x", padx=18, pady=(0, 10))

    tk.Button(tool, text="Dosya Ekle", command=_choose_files, font=("Segoe UI", 9, "bold"),
              bg="#2563eb", fg="white", relief="flat", padx=10, pady=6, cursor="hand2").pack(side="left", padx=(0, 6))
    tk.Button(tool, text="Klasörden Al", command=_scan_folder, font=("Segoe UI", 9, "bold"),
              bg="#0f766e", fg="white", relief="flat", padx=10, pady=6, cursor="hand2").pack(side="left", padx=(0, 6))
    tk.Button(tool, text="↑", command=lambda: _move(-1), font=("Segoe UI", 9, "bold"),
              bg="#374151", fg="white", relief="flat", padx=10, pady=6, cursor="hand2").pack(side="left", padx=(0, 4))
    tk.Button(tool, text="↓", command=lambda: _move(1), font=("Segoe UI", 9, "bold"),
              bg="#374151", fg="white", relief="flat", padx=10, pady=6, cursor="hand2").pack(side="left", padx=(0, 6))
    tk.Button(tool, text="Seçileni Sil", command=_remove_selected, font=("Segoe UI", 9, "bold"),
              bg="#dc2626", fg="white", relief="flat", padx=10, pady=6, cursor="hand2").pack(side="left", padx=(0, 6))
    tk.Button(tool, text="Temizle", command=_clear, font=("Segoe UI", 9, "bold"),
              bg="#4b5563", fg="white", relief="flat", padx=10, pady=6, cursor="hand2").pack(side="left")

    opts = tk.Frame(win, bg="#111827")
    opts.pack(fill="x", padx=18, pady=(0, 10))

    duration_map = {
        "10 dk": 10 * 60,
        "30 dk": 30 * 60,
        "60 dk": 60 * 60,
        "180 dk": 180 * 60,
    }

    duration_var = tk.StringVar(value="10 dk")
    mode_var = tk.StringVar(value="Sırayla")

    tk.Label(opts, text="Süre:", font=("Segoe UI", 10, "bold"),
             fg="#cbd5e1", bg="#111827", width=12, anchor="w").pack(side="left")
    ttk.Combobox(opts, textvariable=duration_var, values=list(duration_map.keys()),
                 state="readonly", font=("Segoe UI", 11), width=14).pack(side="left", padx=(0, 12))

    tk.Label(opts, text="Çalma:", font=("Segoe UI", 10, "bold"),
             fg="#cbd5e1", bg="#111827", width=10, anchor="w").pack(side="left")
    ttk.Combobox(opts, textvariable=mode_var, values=["Sırayla", "Rastgele"],
                 state="readonly", font=("Segoe UI", 11), width=14).pack(side="left")

    tk.Label(win, textvariable=status_var, font=("Segoe UI", 9, "bold"),
             fg="#93c5fd", bg="#111827", anchor="w").pack(fill="x", padx=18, pady=(0, 8))

    bottom = tk.Frame(win, bg="#111827")
    bottom.pack(fill="x", padx=18, pady=(0, 16))

    def _selected_target():
        return label_to_key.get(target_var.get(), "all")

    def _play():
        if not playlist:
            messagebox.showwarning("Müzik seçilmedi", "Listeye en az bir müzik ekle kral.", parent=win)
            return

        try:
            target = _selected_target()
            seconds = duration_map.get(duration_var.get(), 600)
            mode = "random" if mode_var.get() == "Rastgele" else "sequence"
            payload = encode_playlist(playlist, mode=mode)

            sender = app._get_sidebar_user_name() if hasattr(app, "_get_sidebar_user_name") else "Admin"
            send_music = _g("_mds_send_admin_music")
            if callable(send_music):
                try:
                    msg_id = send_music(app.db_manager, target, "start", payload, seconds, sender=sender)
                    app._last_admin_music_id = msg_id
                except Exception:
                    pass

            if _should_receive(getattr(app, "rol", ""), target):
                start_music_local(payload, seconds=seconds, volume=70)

            try:
                if getattr(app, "lbl_status_bottom", None) is not None:
                    app.lbl_status_bottom.config(text=f"Ödül playlist gönderildi: {_target_label(target)} | {len(playlist)} müzik")
            except Exception:
                pass

            status_var.set(f"▶ Çalıyor: {len(playlist)} müzik | {duration_var.get()} | {mode_var.get()}")
        except Exception as _e:
            status_var.set(f"Hata: {str(_e)[:80]}")

    def _stop():
        try:
            target = _selected_target()
            sender = app._get_sidebar_user_name() if hasattr(app, "_get_sidebar_user_name") else "Admin"
            send_music = _g("_mds_send_admin_music")
            if callable(send_music):
                try:
                    msg_id = send_music(app.db_manager, target, "stop", "", 0, sender=sender)
                    app._last_admin_music_id = msg_id
                except Exception:
                    pass

            if _should_receive(getattr(app, "rol", ""), target):
                stop_music_local()

            try:
                if getattr(app, "lbl_status_bottom", None) is not None:
                    app.lbl_status_bottom.config(text=f"Müzik durdurma gönderildi: {_target_label(target)}")
            except Exception:
                pass

            status_var.set("⏹ Durduruldu.")
        except Exception as _e:
            status_var.set(f"Hata: {str(_e)[:80]}")

    tk.Button(bottom, text="Müziği Durdur", command=_stop, font=("Segoe UI", 10, "bold"),
              bg="#4b5563", fg="#ffffff", activebackground="#374151", activeforeground="#ffffff",
              relief="flat", padx=16, pady=8, cursor="hand2").pack(side="left")

    tk.Button(bottom, text="Playlist Çal", command=_play, font=("Segoe UI", 11, "bold"),
              bg="#0f766e", fg="white", activebackground="#0d9488", activeforeground="white",
              relief="flat", padx=22, pady=8, cursor="hand2").pack(side="right")

    tk.Button(bottom, text="Vazgeç", command=win.destroy, font=("Segoe UI", 10, "bold"),
              bg="#374151", fg="#e5e7eb", activebackground="#4b5563", activeforeground="#ffffff",
              relief="flat", padx=16, pady=8, cursor="hand2").pack(side="right", padx=(0, 8))

    _scan_folder()


def install(main_globals):
    global _G, _OLD_START, _OLD_STOP

    _G = main_globals

    if main_globals.get(_INSTALL_MARK):
        return True

    _OLD_START = main_globals.get("_mds_start_music_local")
    _OLD_STOP = main_globals.get("_mds_stop_music_local")

    main_globals["_mds_start_music_local"] = start_music_local
    main_globals["_mds_stop_music_local"] = stop_music_local

    cls = main_globals.get("MDSCRMApp")
    if cls is not None:
        cls._open_admin_music_dialog = open_dialog

    main_globals[_INSTALL_MARK] = True
    return True
