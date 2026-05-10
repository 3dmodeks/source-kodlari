"""PNG logosundan .ico dosyası üretir (Inno Setup ve PyInstaller için)."""
from pathlib import Path
try:
    from PIL import Image
except ImportError:
    print("Pillow yok, kuruluyor...")
    import subprocess, sys
    subprocess.check_call([sys.executable, "-m", "pip", "install", "Pillow"])
    from PIL import Image

src = Path(__file__).parent / "assets" / "modeks_logo.png"
dst = Path(__file__).parent / "assets" / "modeks_logo.ico"

if not src.exists():
    print(f"HATA: {src} bulunamadı!")
    raise SystemExit(1)

img = Image.open(src).convert("RGBA")
sizes = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
icons = [img.resize(s, Image.LANCZOS) for s in sizes]
icons[0].save(dst, format="ICO", sizes=sizes, append_images=icons[1:])
print(f"✓ {dst} oluşturuldu")
