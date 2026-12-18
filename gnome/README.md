# Freefall GNOME Bubble

Vlastní GNOME rozhraní pro Freefall v0.3.0. Bublina nabízí textové pole a
mikrofon; oba vstupy použijí stejný Freefall brain a Linux klienta.

## Spuštění z vývoje

```bash
python3 gnome/bubble.py --app-run "$HOME/.local/bin/freefall"
```

Pro offline test bez reálné obrazovky lze přidat `--fake` a nastavit
`FREEFALL_PROVIDER=fake:demo`.

## GNOME AppImage

```bash
clients/linux/packaging/build-appimage.sh --gnome
```

Výsledek je `.scratch/appimage/Freefall-GNOME-x86_64.AppImage`. Spustí se
bublina argumentem `bubble`:

```bash
.scratch/appimage/Freefall-GNOME-x86_64.AppImage bubble
```

AppImage používá systémový Python s PyGObject, GTK4 a libadwaita. Pro
nahrávání mikrofonu je potřeba `parec` z PulseAudio/PipeWire kompatibility.
Automaticky se vybere první zdroj, který není `.monitor`; při samotném monitoru
se nahrávání odmítne. Zdroj lze explicitně nastavit pomocí
`FREEFALL_AUDIO_SOURCE`.
Backend používá existující Freefall brain a Linux klienta; dry-run je výchozí
režim. Společný headless klient režim Drive odmítá.

## Klávesová zkratka v GNOME

Instalační skript nainstaluje AppImage, desktop soubor a zaregistruje
`Ctrl+Alt+Space` jako vlastní GNOME zkratku. Mění uživatelské nastavení GNOME:

```bash
bash gnome/packaging/install-gnome.sh .scratch/appimage/Freefall-GNOME-x86_64.AppImage
```

Ručně lze použít desktop soubor `gnome/packaging/freefall-gnome.desktop` a
vlastní zkratku v **Nastavení GNOME → Klávesové zkratky → Vlastní klávesové
zkratky**.

Před prvním odesláním bublina vyžaduje samostatný souhlas se sdílením obrazovky
a textu; pro mikrofon i souhlas s odesláním zvuku k transkripci do Mistral API.
API klíč se čte z `MISTRAL_API_KEY` a neukládá se do konfigurace.

## Testy

```bash
PYTHONPATH=gnome python3 -m unittest discover -s gnome/tests -v
uvx --from ruff ruff check gnome
```

## Licence

MIT, viz kořenový `LICENSE` repozitáře.
