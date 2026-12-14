# Bacterial Genome Explorer

**Cross-platform Bioinformatics Desktop Application** — Windows 10/11, macOS (Apple Silicon & Intel) ve Linux (x64 & ARM64) üzerinde Python veya terminal gerektirmeden çalışan, 10 adımlı kurulum sihirbazlı masaüstü biyoinformatik yazılımı.

## İndirme (GitHub Releases — Terminal Gerektirmez)

**[Releases](../../releases/latest)** sayfasına gidin ve **Assets** listesinden kendi işletim sisteminize uygun derlenmiş kurulum dosyasını seçin:

| İşletim Sistemi | Seçilecek Dosya | Kurulum |
|---|---|---|
| **Windows 10 / 11 (x64)** | `BacterialGenomeExplorer-*-Windows-x64-Setup.exe` | Çift tıklayın → kurulum tamamlandığında 10 adımlı Setup Wizard otomatik açılır |
| **macOS (Apple Silicon M1/M2/M3/M4)** | `BacterialGenomeExplorer-*-macOS-AppleSilicon-arm64.dmg` | DMG'yi açın → `Applications` klasörüne sürükleyip başlatın |
| **macOS (Intel)** | `BacterialGenomeExplorer-*-macOS-Intel-x64.dmg` | DMG'yi açın → `Applications` klasörüne sürükleyip başlatın |
| **Linux (Ubuntu / Debian)** | `BacterialGenomeExplorer-*-Linux-amd64.deb` | Çift tıklayın (Yazılım Merkezi) veya `sudo apt install ./BacterialGenomeExplorer-*.deb` |
| **Linux (Tüm Dağıtımlar)** | `BacterialGenomeExplorer-*-Linux-x64.AppImage` | Dosyaya çalıştırma izni verip çift tıklayın |

## Yeni Sürüm Yayınlama (Otomatik Çoklu Platform Derleme)

Projeyi GitHub'a yükledikten sonra aşağıdaki komutla etiket (tag) oluşturduğunuzda `.github/workflows/release.yml` otomatik çalışır; Windows, macOS ve Linux kurulum dosyalarını bulut makinelerinde derler, `SHA256SUMS.txt` üretir ve doğrudan **GitHub Releases** altında yayınlar:

```bash
git init
git add .
git commit -m "Initial release v1.0.0"
git branch -M main
git remote add origin https://github.com/<KULLANICI_ADIN>/<REPO_ADIN>.git
git push -u origin main

# Otomatik Windows / macOS / Linux derlemesini ve Release yayınını tetikle:
git tag v1.0.0
git push origin v1.0.0
```

Alternatif olarak GitHub deposunda **Actions → Build & Publish GitHub Release → Run workflow** butonundan da sürüm numarası girerek yayın alabilirsiniz.

## Geliştiriciler İçin Kaynaktan Çalıştırma & Testler

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate  |  macOS / Linux: source .venv/bin/activate
pip install -r requirements/development.txt
python -m app.main

# Çevrimdışı birim & entegrasyon testleri
python -m unittest discover -s tests -p "test_*.py" -v

# Canlı NCBI testi (internet gerekir)
BGE_RUN_LIVE_NCBI=1 python -m unittest tests/test_live_ncbi.py -v
```
