# TTS Voice Maker

Lokalny generator narracji z własną próbką głosu. Nagraj próbkę lub wczytaj
plik WAV, wpisz tekst i zapisz gotową narrację jako WAV. Interfejs działa
w natywnym oknie na macOS, Windows i Linux; model syntezy uruchamia się
lokalnie na komputerze.

> **Uwaga:** pierwszy start syntezy pobiera model XTTS-v2 (kilka gigabajtów)
> i może potrwać kilka minut. Przed generowaniem przeczytaj warunki CPML
> modelu i potwierdź zgodę w aplikacji. Używaj tylko głosu własnego albo
> próbek, na których użycie masz zgodę.

## Funkcje

- Nagrywanie głosu z mikrofonu albo wczytywanie plików WAV.
- Konwersja dokumentów PDF na audiobooki WAV; tekst jest odczytywany
  lokalnie, dzielony na fragmenty i łączony w jeden plik audio.
- Generowanie mowy na podstawie próbki referencyjnej w 13 językach, w tym
  po polsku.
- Odsłuch i pobieranie wyniku w formacie WAV.
- Przetwarzanie lokalne: tekst i próbka głosu nie są wysyłane do usługi TTS.
- Natywne okno aplikacji oraz paczki budowane oddzielnie dla trzech systemów.

## Pobranie gotowej aplikacji

Otwórz zakładkę [Releases](../../releases) i pobierz paczkę dla swojego systemu:

- **macOS:** `tts-voice-maker-macos.zip` — rozpakuj i uruchom `TTSVoiceMaker.app`.
- **Windows:** `tts-voice-maker-windows.zip` — rozpakuj i uruchom
  `TTSVoiceMaker/TTSVoiceMaker.exe`.
- **Linux:** `tts-voice-maker-linux.tar.gz` — rozpakuj i uruchom
  `TTSVoiceMaker/TTSVoiceMaker`.

Wydania są tworzone przez GitHub Actions po opublikowaniu tagu `v*`.
Na Linuxie wymagany jest GTK 3, WebKit2GTK 4.0 i FFmpeg. Na macOS aplikacja
korzysta z systemowego WebKit i wymaga FFmpeg 8 zainstalowanego przez Homebrew:

```bash
brew install ffmpeg@8
```

Na Windows wymagany jest WebView2 Runtime i FFmpeg z bibliotekami współdzielonymi
(np. `choco install ffmpeg-shared -y`).

Wydania nie są podpisane ani notaryzowane. macOS lub Windows może wyświetlić
ostrzeżenie o aplikacji pobranej z internetu; uruchamiaj ją tylko po pobraniu
z oficjalnej strony projektu.

## Uruchomienie ze źródeł

Wymagany jest Python 3.10–3.12. Na macOS zainstaluj też FFmpeg 8:

```bash
brew install ffmpeg@8
```

Następnie utwórz środowisko i uruchom wersję z natywnym oknem:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-desktop.txt
python desktop.py
```

Na Windows aktywuj środowisko poleceniem `.venv\Scripts\activate` zamiast
`source`. Do samego interfejsu w przeglądarce wystarczy `requirements.txt`
i `python app.py`; aplikacja otwiera się pod `http://127.0.0.1:8765`.

Próbka powinna być nieskompresowanym WAV, 16–48 kHz, 1–2 kanały, 3–60 sekund
i maksymalnie 200 MB. Nagranie z mikrofonu jest konwertowane automatycznie.
PDF może mieć maksymalnie 20 MB, 500 stron i 100 000 znaków zaznaczalnego
tekstu. Zeskanowane strony nie są automatycznie rozpoznawane — wymagają OCR.

### Audiobook z PDF

1. Nagraj lub wczytaj próbkę głosu i wybierz język narracji.
2. Zaznacz zgodę na wykorzystanie głosu i warunki licencji modelu.
3. Wybierz PDF i naciśnij **Wygeneruj audiobook z PDF**.
4. Obserwuj liczbę ukończonych fragmentów i procent na pasku postępu; po
   zakończeniu odsłuchaj wynik lub pobierz scalony plik `audiobook.wav`.

Audiobook jest generowany w tle, a aplikacja odświeża postęp po każdym
fragmencie tekstu. Pierwsze uruchomienie może dłużej przygotowywać model;
czas syntezy zależy od długości tekstu i wydajności komputera.

PDF i próbka są wysyłane wyłącznie do lokalnego procesu aplikacji. Ekstrakcja
tekstu oraz synteza działają na komputerze użytkownika; skany bez warstwy
tekstowej trzeba wcześniej poddać OCR narzędziem do rozpoznawania tekstu.

## Budowanie aplikacji

Workflow `.github/workflows/build-desktop.yml` kompiluje natywne paczki
macOS, Windows i Linux po wypchnięciu tagu wersji. Ręczne budowanie można
uruchomić w zakładce **Actions → Build desktop applications → Run workflow**.
Gotowe paczki są dostępne jako artefakty workflow; tag wersji publikuje je
także w GitHub Releases.

## Prywatność i licencje

Serwer aplikacji nasłuchuje wyłącznie na `127.0.0.1`. Głos i tekst są
przetwarzane lokalnie, a pliki robocze są usuwane po wygenerowaniu wyniku.
Internet jest potrzebny do pobrania modelu przy pierwszym użyciu.

Kod projektu jest udostępniony na licencji MIT (zobacz [LICENSE](LICENSE)).
Model XTTS-v2 jest objęty osobną licencją CPML Coqui; licencja modelu nie
jest zastępowana licencją kodu. Przeczytaj aktualne warunki przed użyciem:
[Coqui Public Model License](https://coqui.ai/cpml). Dla użycia komercyjnego
może być wymagana oddzielna licencja komercyjna Coqui.
