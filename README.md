# Energa Obrót eBOK (ENERGA24) – saldo, faktury, wpłaty

Integracja Home Assistant pobierająca dane z serwisu ENERGA24 sprzedawcy
prądu Energa Obrót (https://24.energa.pl): saldo, faktury z terminami
płatności, wpłaty, zużycie i rzeczywistą cenę kWh z faktur oraz dane umowy.

Uzupełnia integracje Mój Licznik, które czytają licznik u dystrybutora
(Energa-Operator), dokładając stronę sprzedawcy: ile naliczono i ile trzeba
zapłacić. Obsługiwane:

- [Energa My Meter API (Mój Licznik API)](https://github.com/ergo5/hass-energa-my-meter-api) (`energa_mobile`),
- [Energa My Meter API – net-metering/net-billing](https://github.com/lkusinski/hass-energa-my-meter-api-net) (fork powyższej, też `energa_mobile`),
- [Mój licznik - Energa Operator](https://github.com/thedeemling/hass-energa-my-meter) (`energa_my_meter`).

Urządzenie licznika jest wyszukiwane po numerze PPE (nie zmienia się przy
wymianie licznika), a gdy się nie uda – po numerze licznika. Gdy się znajdzie,
encje punktu poboru trafiają do tego urządzenia, a urządzenie konta dostaje
jego identyfikator, więc HA pokazuje oba w sekcji *Połączone urządzenia*.

## Logowanie

E-mail i hasło do ENERGA24. To konto Energa Obrót, inne niż Mój Licznik,
choć e-mail może być ten sam. Integracja loguje się jak przeglądarka
(Keycloak, bez captchy), trzyma 30-dniowy token odświeżania, a gdy ten
wygaśnie, loguje się ponownie zapisanym hasłem. Gdy hasło przestanie
działać, HA pokaże *Wymagane ponowne uwierzytelnienie*.

## Instalacja

[![Otwórz Home Assistanta i to repozytorium w Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=KifKick&repository=ha-energa-ebok&category=integration)

Albo ręcznie: *Ustawienia → Marketplace* → menu ⋮ → *Dodaj z linku* → `https://github.com/KifKick/ha-energa-ebok`, kategoria *Integracja*. Dodanie własnego repozytorium wymaga połączonego konta GitHub w Marketplace. Zainstaluj **Energa Obrót eBOK (ENERGA24)** i zrestartuj Home Assistanta.

Home Assistant starszy niż 2026.11 nie ma Marketplace: dodaj repozytorium w HACS (*Integracje* → menu ⋮ → *Własne repozytoria*, typ *Integracja*).

Bez Marketplace i HACS: skopiuj `custom_components/energa_ebok` do `config/custom_components/` i zrestartuj Home Assistanta.

[![Otwórz Home Assistanta i zacznij dodawać integrację Energa Obrót eBOK.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=energa_ebok)

Albo ręcznie: *Ustawienia → Urządzenia i usługi → Dodaj integrację → Energa Obrót eBOK*.

## Opcje

- *Interwał odświeżania*: 15–720 min, domyślnie 60. Umowy i rachunek do
  wpłat są pobierane co 6 h.
- *Kalendarz*: domyślnie włączony; wyłączenie usuwa encję.
- *Pokazuj opłacone faktury*: domyślnie wyłączone.
- *Zmień konfigurację* (menu ⋮): nowe hasło bez usuwania integracji.

## Encje

Identyfikatory nadaje integracja: `energa_obrot_<numer konta rozliczeniowego>_…`
dla konta i `energa_obrot_<numer licznika>_…` dla punktu poboru (numer
licznika jak w encjach Mój Licznik; gdy go brak, numer PPE).

### Konto rozliczeniowe (urządzenie „Energa Obrót <numer konta>”)

| Encja | Opis |
|---|---|
| `sensor.…_do_zaplaty` | saldo z ENERGA24 (PLN), atrybuty: numery konta i klienta, `bank_account` (indywidualny rachunek do wpłat) |
| `sensor.…_termin_platnosci` | najbliższy termin nieopłaconej faktury, atrybuty `amount`, `invoice`, `total` |
| `sensor.…_zaleglosci` | suma nieopłaconych kwot po terminie, atrybut `since` |
| `binary_sensor.…_zalegla_platnosc` | problem: jakaś faktura jest po terminie |
| `sensor.…_czeka_na_zaksiegowanie` | faktury zapłacone, ale jeszcze nie zaksięgowane (status „Księgowanie”) |
| `sensor.…_ostatnia_faktura` | kwota najnowszej faktury za prąd, atrybuty: numer, daty, okres, zużycie, lista ostatnich dokumentów |
| `sensor.…_ostatnia_wplata` | kwota ostatniej zaksięgowanej wpłaty, atrybuty: data, rodzaj, lista wpłat |
| `sensor.…_nieprzeczytane_wiadomosci` | nieprzeczytane wiadomości w ENERGA24 |
| `calendar.…_faktury` | wydarzenia całodniowe w terminach płatności |

Tytuł wydarzenia zawiera „do zapłaty” tylko dla faktur do zapłaty, więc
przypomnienia filtrujące po tym tekście pomijają faktury opłacone
i czekające na zaksięgowanie.

### Punkt poboru (urządzenie licznika z Mój Licznik albo własne)

| Encja | Opis |
|---|---|
| `sensor.…_zuzycie_z_faktury` | kWh z ostatniej faktury, atrybuty: okres, strefy, średnio dziennie, historia |
| `sensor.…_cena_z_faktury` | brutto zł/kWh z ostatniej faktury (kwota ÷ zużycie, z opłatami stałymi) |
| `sensor.…_srednia_cena_12_miesiecy` | to samo dla faktur z okresami kończącymi się w ostatnich 12 miesiącach |
| `sensor.…_umowa` | produkt/taryfa, atrybuty: numer i rodzaj umowy, moc umowna, okres rozliczeniowy, licznik |

Ceny obejmują wszystko, co jest na fakturze (energia, dystrybucja, opłaty
stałe, VAT), więc da się ich użyć jako ceny w panelu *Energia* dla
zużycia z Mój Licznik. Wtedy koszt w HA zgadza się z faktycznymi
rachunkami. Przy bardzo małym zużyciu opłaty stałe mocno podbijają cenę
jednej faktury, dlatego do panelu lepiej nadaje się średnia z 12 miesięcy.

Zużycie na fakturze (`consumption`) nie zawsze równa się sumie stref.
Integracja pokazuje obie wartości tak, jak podaje je ENERGA24.
