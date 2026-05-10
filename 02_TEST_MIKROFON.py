# -*- coding: utf-8 -*-
import sounddevice as sd

print("=====================================================")
print(" MODEKS MIKROFON TEST")
print("=====================================================")

try:
    print("DEFAULT:", sd.default.device)
except Exception as e:
    print("DEFAULT okunamadı:", repr(e))

print("")
print("INPUT CIHAZLARI:")

try:
    devices = sd.query_devices()
except Exception as e:
    print("Cihazlar okunamadı:", repr(e))
    raise SystemExit(1)

input_ids = []

for i, d in enumerate(devices):
    try:
        ch = int(d.get("max_input_channels", 0))
        if ch > 0:
            input_ids.append(i)
            print(f"id={i} input={ch} name={d.get('name')}")
    except Exception:
        pass

if not input_ids:
    print("")
    print("SONUC: HIC MIKROFON / INPUT CIHAZI YOK")
    raise SystemExit(2)

print("")
print("ACILABILIRLIK TESTI:")

ok_any = False

for idx in input_ids:
    name = devices[idx].get("name")
    opened = False
    last_error = ""

    # Cihazın kendi default sample rate'ini de listeye ekle
    try:
        dev_info = sd.query_devices(idx, "input")
        dev_sr = int(dev_info.get("default_samplerate", 0) or 0)
    except Exception:
        dev_sr = 0

    samplerates = [16000, 44100, 48000, 8000]
    if dev_sr > 0 and dev_sr not in samplerates:
        samplerates.insert(0, dev_sr)

    def _noop(_indata, _frames, _t, _st):
        pass

    for sr in samplerates:
        try:
            # Callback mode — WDM-KS "Blocking API not supported yet" hatasını önler
            with sd.RawInputStream(
                samplerate=sr,
                blocksize=800,
                device=idx,
                dtype="int16",
                channels=1,
                callback=_noop,
            ):
                pass

            print(f"OK   id={idx} sr={sr} name={name}")
            ok_any = True
            opened = True

            try:
                default_pair = sd.default.device
                output_id = default_pair[1] if isinstance(default_pair, (list, tuple)) and len(default_pair) > 1 else -1
                sd.default.device = (idx, output_id)
                print(f"     Default input ayarlandı: {idx}")
            except Exception:
                pass

            break

        except Exception as e:
            last_error = str(e).replace("\n", " ")[:240]

    if not opened:
        print(f"FAIL id={idx} name={name} => {last_error}")

print("")
print("=====================================================")

if ok_any:
    print("SONUC: MIKROFON HAZIR")
    print("Şimdi çalıştır:")
    print('python main.py')
else:
    print("SONUC: MIKROFON GORUNUYOR AMA WINDOWS ACAMIYOR")
    print("")
    print("RDP ayarı gerekli:")
    print("Uzak Masaüstü > Yerel Kaynaklar > Uzak ses > Ayarlar")
    print("Uzaktan ses kaydı: Bu bilgisayardan kaydet")
    print("")
    print("Sonra RDP oturumunu kapatıp tekrar bağlan.")
