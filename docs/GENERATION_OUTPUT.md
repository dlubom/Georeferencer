# Generowanie według treści do osobnego katalogu (T04/T10)

Każde standardowe generowanie korzysta z tej samej obowiązkowej [walidacji T03](VALIDATION.md)
i [przypiętego źródła współrzędnych](COORDINATE_SOURCE.md). Czyta źródłowe
YAML-e i obrazy, ale niczego w nich nie zapisuje. Przykład z katalogu repozytorium:

```sh
python pipeline/02_generate_geotiff.py --cave 001131 \
  --output-dir /tmp/georeferencer-results
python pipeline/02_generate_geotiff.py --all \
  --output-dir /tmp/georeferencer-results
```

Referencyjne uruchomienie lokalne i CI używa tego samego pinu środowiska:

```sh
./scripts/build generate --changed
./scripts/build report --run-dir /build/geotiff/current --require-results
# Próba wydania, bez komunikacji z GitHub:
./scripts/build package --mode manual --run-dir /build/geotiff/current \
  --reports-dir /build/release-qa --wgs84 --archive /build/geotiff-tatry-local.zip
```

Wrapper montuje checkout readonly w `/workspace`, a ignorowane `build/` w
`/build`; kontener pracuje bez sieci. Bezpośredni Python domyślnie zapisuje
wyniki w `build/geotiff`, raporty w `build/qa`. Wymagane są zależności z
`pipeline/requirements.txt` oraz GDAL obsługujący
`gdal_translate -a_gt`; odbiór odbywa się w przypiętym środowisku
`./scripts/check`: GDAL 3.12.4, Linux/amd64. Jawny CSV, jeśli podany, musi
być zgodny z pinem T02; `--gps-kataster-strict` pozostaje opcją zgodności.

## Osobny eksport WGS84

Opcja `package --wgs84` tworzy drugie archiwum obok wskazanego ZIP-a,
np. `geotiff-tatry-local-wgs84.zip`. Workflow wydania włącza ją dla tagu
i ręcznego uruchomienia, o ile CLI wybranego tagu obsługuje tę opcję.
Ręczne wydanie wymaga zgodnych poleceń `scripts/build generate` i `package`.
Jeśli taki tag nie obsługuje `--wgs84` (np. v0.8.0), powstaje tylko ZIP EPSG:2180.

Po odbiorze ZIP-a EPSG:2180 skrypt czyta z niego każdy zadeklarowany TIFF
i sprawdza jego SHA-256. `gdalwarp` przelicza raster na siatkę z północą
u góry, w stopniach długości i szerokości geograficznej. Rozdzielczość
wynika ze skali w środku planu. Metoda najbliższego sąsiada zachowuje
dwukolorową paletę, ale po obrocie mogą zmienić się wymiary i piksele.
Obie wartości rastra są częścią planu. Eksport ignoruje źródłowy znacznik
NoData i usuwa go z wyniku, aby zachować rysunek także wtedy, gdy znacznik
wskazuje indeks czerni.
Narożniki poza planem otrzymują indeks bieli odczytany ze źródłowego TIFF-a.
`gdalinfo -checksum` odczytuje raster, sprawdzane są CRS, wymiary i transformacja.

Archiwum zawiera TIFF-y w korzeniu i odrębny `manifest.json` z identyfikatorem
przebiegu, SHA-256 paczki źródłowej, mapowaniem planów, hashami obu rastrów
i geometrią WGS84. Metryczne TFW i computed.json pozostają w paczce EPSG:2180.
Przed publikacją oba archiwa przechodzą kontrolny odczyt. Polecenie
`scripts/build accept` dotyczy tylko paczki źródłowej t11.

Pakowanie sprawdza, czy ścieżki ZIP-ów i raportów nie pokrywają się
z wejściami planów, w tym z nieistniejącymi celami dowiązań. Raporty QA
powstają w katalogu tymczasowym i są podmieniane pojedynczo, aby zapis
przez wcześniejsze dowiązanie nie zmienił zawartości archiwum.

Oba tryby pakowania blokują katalog docelowy przez `flock` na czas kontroli
i podmiany plików oraz ewentualnego wycofania. Generowanie archiwów może
działać równolegle. Jeśli istnieje już odpowiadający plik `-wgs84.zip`,
podmiana samego ZIP-a EPSG:2180 jest odrzucana. Użyj `--wgs84`, aby
odświeżyć oba archiwa, albo wskaż inną nazwę w `--archive`.
Przy podmianie istniejącego WGS84 skrypt zachowuje jego poprzednią wersję
przez dowiązanie twarde w tym samym katalogu. Jeśli podmiana EPSG:2180
zwróci błąd, skrypt przywraca poprzedni WGS84 lub usuwa nowy, gdy poprzedniego
nie było. Po zapisie obu plików błąd usuwania kopii powoduje ostrzeżenie
ze ścieżką kopii. Każda podmiana jest atomowa osobno. Awaria procesu między podmianami
może pozostawić niespójną parę. Do sprawdzenia zgodności służy
`source_archive_sha256` w manifeście WGS84.
Przed wysłaniem pary na GitHub workflow odrzuca kolizje z plikami wydania
lub szkicu dla tego samego tagu. Zobacz [procedurę wydania](../ci/README.md).

## Układ i publikacja

```text
/tmp/georeferencer-results/
  current -> runs/<id>
  runs/<id>/
    manifest.json
    001131/
      image.tfw
      image_georef.tif
      computed.json
```

`--all` i `--changed` budują **pełny aktualny katalog**. `--changed` nie
używa mtime: wykonuje pełny preflight i skan treści, a poprawne wyniki kopiuje
do nowego kompletnego przebiegu. Usunięte plany znikają z nowego manifestu.
Również katalog bez YAML jest wejściem do walidacji, zamiast cichego pominięcia.
Zbiór katalogów jest kontrolowany ponownie przed atomową publikacją.
`--cave` publikuje jawny podzbiór, bez dołączania do poprzedniej partii;
nie poświadcza całego katalogu w bramce QA. `--force` pomija cache.

## Zakres Git i cache T10

W CI `build_changes.py` działa na hoście z Git. Push używa `before..after`,
a PR `merge-base(base,head)..head`, z obu końców rename (delete + add).
Uwzględnia wszystkie commity, także dokumentację w ostatnim commicie,
obrazy, nowe/usunięte plany i lokalne rejestry. Kod, środowisko, pin i wspólny rejestr obejmują cały katalog kandydatów.
Przy znanym zakresie zgodny fingerprint nadal pozwala użyć cache, także przy
ponowieniu tego samego eventu; sama obecność pliku w diffie nie unieważnia
aktualnego wyniku. Nieznane wejście oznacza niepewność i pełne przeliczenie. Brak/niepoprawny ref,
zerowa baza, płytka historia, nieprzodkowy push lub nieznany rodzaj zdarzenia
wymusza pełne przeliczenie. Zakres jest zapisywany w `build/selection.json`
i `manifest.build.selection`; pole `uncertain` odróżnia brak pewnej bazy
od znanego szerokiego zakresu. Bezpośredni CLI przyjmuje `--selection-file`.
Lokalne wywołanie bez zakresu korzysta z pełnego skanu treści.

Zakres Git nigdy nie dowodzi aktualności. Fingerprint każdego planu obejmuje
surowy YAML i wszystkie obrazy, lokalny rejestr **albo jawny brak**, wspólny
rejestr, pin z hashem CSV i pełny wybrany pomiar, orientację, parametry,
źródła T02, kod pipeline/schemat, wymagania/lock/Dockerfile/wrapper oraz
wersje Python, GDAL (także build/PROJ), pyproj/PROJ i zainstalowanych pakietów.
Nie zależy od mtime, daty uruchomienia, ścieżek checkoutu ani SHA commitu.
Zmiana wspólnego wejścia unieważnia konserwatywnie wszystkie plany.

Cache odczytuje tylko raz rozwiązany `current`. Zgodny fingerprint nie zwalnia
z walidacji T03 ani rzeczywistego odczytu GeoTIFF. Brak, zły hash/JSON,
niekompletny/dodatkowy plik, duplikat albo stary manifest oznacza regenerację.
Kopie cache są zwykłymi plikami, niezależnymi od poprzednich przebiegów;
są ponownie odbierane po skopiowaniu do stagingu. Manifest `build` podaje
osobno `generated` i `reused`. Błąd późnego odbioru nie publikuje części partii.

Pin, CSV i rejestr obrazu są weryfikowane i odczytywane z prywatnych snapshotów
tych samych bajtów. Hash YAML-a i jego parsowanie korzystają z jednego odczytu.
GDAL oraz kontrola pikseli używają roboczej kopii TIFF-a sprawdzonej hashem
rejestru T03. Kopia jest usuwana przed publikacją. Dodatkowe hashe przed/po
wykrywają edycję źródeł w czasie generowania; zmiana A→B→A nie przypisuje
hasha A do obliczenia B.

Artefakty powstają w `.staging-<id>`. Dopiero po poprawnym odczycie wszystkich
TIFF-ów i ponownej kontroli hashy wejść powstaje manifest `status: complete`,
staging zostaje przeniesiony do `runs/<id>`, a dowiązanie `current` jest
atomowo podmieniane. Dla spójnego odczytu odbiorca raz rozwiązuje `current`
do konkretnego katalogu przebiegu i korzysta z tej ścieżki dla wszystkich plików.

Błąd GDAL, kontrolnego odczytu albo publikacji zwraca niezerowy status,
usuwa roboczy staging i zachowuje poprzedni poprawny przebieg oraz `current`.
Przy przerwaniu procesu mogą pozostać nieopublikowane katalogi; odbiorca
korzysta wyłącznie z `current`, nigdy ze znalezionego stagingu albo najnowszej
nazwy w `runs`. Poprzednie przebiegi nie są automatycznie usuwane. Mechanizm
opiera się na lokalnym filesystemie z atomowym rename i dowiązaniami; nie
deklaruje trwałości po awarii zasilania ani transakcji na zdalnym magazynie.
Równoległe poprawne przebiegi zachowują własne katalogi; `current` wskazuje
ostatnią udaną podmianę.

Katalog wyników nie może pokrywać się ze źródłowym katalogiem danych ani
zawierać go lub leżeć w nim (także przez dowiązanie). `runs` nie może być
dowiązaniem; istniejący zwykły plik/katalog `current` jest odrzucany.
Każdy krok łańcucha dowiązań plików wejściowych, CSV, pinu i rejestru również
musi leżeć poza katalogiem wyników. Dotyczy to także przejścia przez `current`
do pliku zewnętrznego: publikacja mogłaby wtedy zmienić wejście.

Kontrola ścieżek obejmuje także nieistniejące cele dowiązań rozpoznawanych
wejść oraz dowiązania potencjalnych katalogów planów. Nie polega na `exists`,
`is_file` ani `is_dir`: lokalny rejestr, JPEG lub katalog planu nie może
pojawić się w źródłach dopiero w wyniku podmiany `current`. Hashe nadal
opisują wyłącznie rzeczywiście odczytane pliki i jawny brak lokalnego rejestru.

## Co sprawdza odbiór

Generator zapisuje świeżo obliczony TFW z precyzją T03 i przekazuje GDAL
jawną geotransformację odpowiadającą odczytowi **tego** TFW. Stary TFW
obok źródłowego TIFF-a nie wybiera transformacji. T06 jawnie mapuje kliknięcia UI w układzie narożnika GDAL i C,F w układzie
środków TFW, z poprawką półpiksela. Modele północy, konwencje i tolerancje
opisuje [ORIENTATION.md](ORIENTATION.md). Historyczny `unknown` zachowuje wyłącznie
kąt T02; współrzędne i skala pozostają bieżące. Ustalony rodzaj
używa modelu T06 i nadal ma status `unverified`.

Sukces procesu `gdal_translate` nie wystarcza. `gdalinfo` i Pillow niezależnie
odczytują rzeczywisty wynik: GTiff, EPSG:2180, jeden kanał 1-bit, CCITTFAX4,
wymiary, skończona i nieosobliwa transformacja zgodna z obliczoną oraz
zdekodowane piksele zgodne ze źródłem. Porównanie pikseli uwzględnia paletę
jednobitowego TIFF-a. Obrazy źródłowe nadal podlegają rejestrowi SHA-256 T03.

## Manifest v1

T11 dodaje `code.commit/dirty` jako proweniencję hostowego Git (poza
fingerprintem). Manifest ZIP ma dodatkową sekcję `release` z konkretnymi,
ponownie egzekwowanymi wyjątkami QA i powiązaniem z manifestem przebiegu.
Gotowy ZIP podlega rzeczywistemu odbiorowi przed atomową podmianą.
[Pełne komendy odtworzenia i kontrakt T11](RELEASE_ACCEPTANCE.md).

T10 rozszerza v1 o `content_version: t10-content-v1`, `environment`,
`plans[].fingerprint` oraz `build.generated/reused/selection`. Stary przebieg
bez tych dowodów jest nieaktualny i wymaga regeneracji; historia pozostaje
czytelna. `implementation` używa ścieżek względem repozytorium.

Manifest wiąże każdy plan z hashami surowego `meta.yaml` i źródłowych obrazów,
pełnym rekordem wybranego pomiaru CSV (w tym object_id i measurement_id),
parametrami obliczenia, wynikami kontrolnego odczytu i hashami trzech artefaktów.
Zawiera pin release/asset/SHA-256 CSV, hash opisu pinu, rejestru obrazów i kodu
generatora/walidacji/schematu. `computed.json` zawiera tę samą sekcję, którą
stary tryb zapisywał do YAML-a; pełna precyzja obliczeń jest w `parameters`.
Bieżący TFW obok obrazu i poprzedni GeoTIFF nie są wejściami obliczenia.
T05 dodaje snapshoty katalogu historycznego T02 i archiwum oryginalnych YAML-i
(`orientation_sources`), hash modułu `orientation.py` oraz sekcję `orientation`
każdego planu i `computed.json`: rodzaj północy, pochodzenie kąta, status,
powód niepewności, historyczne odniesienie i decyzje. T06 dodaje sekcję `geometry` w manifeście/computed i pełne źródłowe sekcje
`north`/`declination` oraz `declination_deg` w `orientation`. Są to addytywne
rozszerzenia manifestu v1.

Przy tych samych wejściach i środowisku oczekujemy identycznego TFW oraz
zgodnej geometrii i zdekodowanych pikseli. Identyfikatory przebiegu, ścieżki,
manifest i binarny TIFF nie muszą być identyczne. Zgodność z T03 jest osobnym
testem bieżącego kodu na kopiach danych. Integralność historii T02 i jej
przeliczenie są nadal sprawdzane oddzielnie, z zamrożonym kodem i hashami.

## Migracja odbiorców i bramka wydania T10

Produkcja zapisuje wyłącznie osobny przebieg. Usunięto mutujący zapis
`computed` i TFW do źródeł; historyczne YAML/TFW nadal są zachowane.
`computed.json` zastępuje zapis wyliczonej sekcji do YAML. Modele T06,
precyzja TFW, źródło historycznego kąta i assumed_grid T08 są niezmienione.

Workflow generacji działa dla całego pusha i PR, bez filtrów plików,
w przypiętym środowisku. Publikuje manifest, komplet wyników i raporty jako
artefakty (14 dni), przy uprawnieniu contents:read. Cache Actions jest
niewiążącą optymalizacją; nie zastępuje odbioru. Nie ma commitu/pusha bota.

`package_release.py` jest jedyną wspólną bramką workflow tag/manual.
Raz rozwiązuje current, wykonuje pełne QA T09 **ze wskazanym przebiegiem**,
sprawdza aktualność kodu/środowiska/źródeł i dokładny komplet wyników.
Raporty powstają poza przebiegiem. Nowa lub stara niedopuszczona niepewność,
stary wyjątek oraz błąd techniczny/wyniku blokują ZIP. Rejestr wyjątków
pozostaje niezmieniony; narzędzie nie ma automatycznego odświeżania podstaw.

ZIP `t11-v2` zawiera czytelne GeoTIFF-y w korzeniu i sidecary w `metadane/`:

```text
001094_T.D-08.07_Jaskinia_Mroźna.tif
manifest.json
metadane/001094/image.tfw
metadane/001094/computed.json
```

Jeden TIFF na plan, dokładnie trzy zadeklarowane wyniki na plan, bez kopii
TIFF-a pod nazwą wewnętrzną. Przebieg generatora nadal używa
`plan_id/{image_georef.tif,image.tfw,computed.json}`. Manifest przebiegu
pozostaje niezmienny. Manifest ZIP dodaje `release.files` z relacjami
`plan_id`, `output`, `archive_path`, `sha256`, sprawdzanymi względem
wejściowego YAML-a, jego hasha i wyników. Nazwy pochodzą z wersjonowanych
`cave.inventory_number` i `cave.name`, z prefiksem ID katalogu planu.
Historyczna normalizacja v0.6.2 zamienia ASCII spacje i `/` na `_`, usuwa
ASCII apostrofy i cudzysłowy; zachowuje polskie znaki, wielkość liter,
kropki, myślniki i powtarzające się `_`. Brak tekstu, pusta nazwa po
normalizacji, niebezpieczna ścieżka lub kolizja (także NFC/casefold)
blokują paczkę. Nie ma fallbacków, pomijania ani sufiksów.

Zmiana wersji kontraktu wydania jest konieczna, ponieważ zmieniają się
ścieżki konsumenckie w ZIP i dochodzi obowiązkowe mapowanie wszystkich
wyników; nie jest to zmiana georeferencji ani manifestu przebiegu v1.
Odbiornik nadal rozpoznaje `t11-v1` i wykonuje jego pełną walidację,
łącznie z aktualnością; nieznane wersje odrzuca. Stare dowody i archiwa
pozostają historyczne, a zmiana kodu nie zwalnia ich z kontroli aktualności.

Nie ma globu po TIFF-ach. Bajty plików są sprawdzane przy zapisie ZIP,
komplet i źródła ponownie po QA; niezależny odbiór gotowego ZIP poprzedza
atomową podmianę. Workflow tworzy wydanie dopiero po sukcesie tej samej
komendy dla obu zdarzeń. Schemat `geotiff-tatry-${RELEASE_TAG}.zip`
pozostaje bez zmian. Próby lokalne nigdy nie publikują.

Testy regresji znajdują się w `tests/test_geotiff_output.py` i uruchamiają
się przez wspólne `./scripts/check` bez nowych zależności.


T08 dodaje wejście `image-identity.json` dla nowych ręcznych planów. Hash,
parsowanie i początkowa decyzja korzystają z tego samego snapshotu; plik
uczestniczy w `plans[].inputs`, kontroli dowiązań i zmian przed publikacją.
Brak tego wejścia jest także snapshotowany, bez późniejszego ukrytego odczytu.
Nowy unknown bez T02 używa wyłącznie jawnie przyjętego obrotu `assumed_grid`,
z EPSG:2180, konwencją i powodem zachowanymi w orientation manifestu/computed.
Nie otrzymuje statusu grid ani verified. [Kontrakt T08](ORIENTATION.md).

## Odbiór istniejącego przebiegu T09

`python pipeline/03_report.py --run-dir /tmp/georeferencer-results/current
--require-results --reports-dir /tmp/georeferencer-qa` sprawdza dokładny
komplet bieżącego katalogu, manifest, hashe i zgodność istotnych wejść oraz
ponownie odczytuje rzeczywisty GeoTIFF. Brak wyników bez wskazania przebiegu
nie oznacza błędu źródeł. Stary TFW w danych nie jest dowodem aktualności.
[Reguły, stany i wyjątki](QA.md). Workflow i pakowanie wymagają tego odbioru już w T10.
