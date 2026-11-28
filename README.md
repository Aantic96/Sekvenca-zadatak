# Recept

Lokalna aplikacija koja od Instagram profila brenda u pet koraka izradi tri gotove Instagram objave: slike, video, opise i obrazloženje svake objave.

- **Tekst i odluke:** piše ih Claude (model Sonnet) preko Claude Codea instaliranog na tvom računalu, s tvojom prijavom.
- **Slike:** ne generira ih AI. Aplikacija slaže stvarne fotografije, logo i tekst u HTML predloške i snima ih u Chromiumu.
- **Reel:** nastaje iz stvarnog videa, uz pomoć ffmpega.

Primjer je Apipet ([@apipet.eu](https://www.instagram.com/apipet.eu/)). Ništa o tom brendu nije upisano u kod: drugi brend dobiva se novim projektom i drugim materijalima.

## Što treba

- **macOS ili Linux.** Na Windowsu aplikacija nije isprobana; ondje je pokreni u [WSL-u](https://learn.microsoft.com/hr-hr/windows/wsl/install) (Ubuntu) i postavi je kao na Linuxu.
- **[uv](https://docs.astral.sh/uv/getting-started/installation/).** Sam preuzme Python 3.13 ako ga nemaš.
- **[Claude Code](https://code.claude.com/docs/en/setup), prijavljen Claude računom** s planom Pro ili višim. Za prijavu u terminalu pokreni `claude` pa upiši `/login`.
- **Internetska veza.**

Aplikacija ne traži i ne sprema API ključ. Ako je u okruženju postavljen `ANTHROPIC_API_KEY`, Claude Code troškove naplaćuje tom ključu umjesto planu, pa aplikacija prije svakog koraka traži potvrdu.

## Instalacija

```bash
cd recept                          # mapa s ovim kodom
uv sync                            # Python i paketi
uv run playwright install chromium # preglednik koji slaže slike
uv run pytest                      # neobavezno: testovi koriste lažnog Claudea i ne troše plan
```

Na Linuxu i u WSL-u umjesto trećeg retka pokreni `uv run playwright install --with-deps chromium`. Tako se instaliraju i sistemske biblioteke koje Chromium treba, a za to je potreban `sudo`.

ffmpeg dolazi s paketom `imageio-ffmpeg`, pa ga ne treba posebno instalirati.

## Pokretanje

```bash
uv run recept
```

Otvori <http://127.0.0.1:8000>, a aplikaciju zaustavi s Ctrl+C. Sve što napraviš sprema se u mapu `projects/<projekt>/`, pa rad možeš prekinuti i nastaviti kad god želiš.

### Postavke (neobavezno)

Kopiraj `config.example.toml` u `config.toml` i promijeni što trebaš. Bez te datoteke vrijede zadane vrijednosti.

| Postavka | Zadano | Značenje |
|---|---|---|
| `model` | `sonnet` | Model koji Claude Code koristi u svakom koraku |
| `timeout_s` | `240` | Koliko sekundi aplikacija čeka odgovor |
| `max_image_px` | `1200` | Najveća stranica slike koja se šalje na analizu |
| `port` | `8000` | Port aplikacije |
| `projects_dir` | `projects` | Gdje se spremaju projekti |
| `disease_stems` | popis | Počeci riječi koji upućuju na tvrdnje o bolesti ili liječenju |

## Kako se koristi

Na početnoj stranici upiši naziv brenda i klikni **Započni**. Projekt ima pet koraka. Svaki korak spremaš i odobravaš prije sljedećeg, a sljedeći korak koristi samo odobrene rezultate.

### 1. Brief i ulazi

Ovaj korak ne poziva Claudea.

- **Podaci o brendu:**
  - naziv, Instagram profil, web-stranica i publika;
  - zašto baš ovaj brend;
  - ciljevi objava, odnosno što tri objave trebaju postići (npr. više spremanja, interes za kupnju), i proizvodi koje promoviramo;
  - do tri ideje za objave (prazna mjesta osmislit će AI);
  - uzori, izrazi koje izbjegavamo i fontovi.
- **Materijali,** svaki u svoju skupinu:

  | Skupina | Što staviti |
  |---|---|
  | Snimke zaslona Instagram objava | Barem 8: različite objave, karuseli, naslovne slike reelova, nekoliko s opisom i komentarima. Uz svaku snimku upiši poveznicu na objavu. |
  | Logo | PNG ili JPG |
  | Fotografije proizvoda i etiketa | Pakiranja i proizvodi. Upiši kojem proizvodu slika pripada. Označi **etiketa** ako Claude treba pročitati tekst sa slike. |
  | Reference i uzori | Objave koje ti se sviđaju, ne nužno od istog brenda |
  | Ostali materijali | Na primjer fotografija psa ili stock video za reel |

  - Podržane slike: JPG, PNG, WebP i AVIF, do 15 MB. HEIC treba prvo spremiti kao JPG.
  - Podržani videozapisi: MP4, MOV, M4V i WebM, do 100 MB.
  - Za proizvode i ostale materijale, odnosno sve što može ući u objavu, upiši izvor i licencu.
- **Uvoz iz Shopify trgovine:** ako je web-stranica brenda Shopify trgovina, klikni **Dohvati proizvode**, odaberi proizvode i klikni **Uvezi odabrane**. Uvoz stvara činjenice (naziv, opis, cijena, dostupnost) i preuzima do 6 fotografija po proizvodu. Katalog se sprema 24 sata.
- **Fontovi:** dodaj ih po nazivu s Google Fontsa ili kao TTF/OTF datoteku. Ako naziv u briefu ne odgovara nijednom dodanom fontu, stranica upozori, a objave koriste zamjenski font.
- **Činjenice:** samo potvrđene činjenice s izvorom smiju se koristiti u objavama. Svoje činjenice dodaj s poveznicom na izvor.

Na kraju klikni **Spremi sve i odobri** u traci na dnu stranice. Gumb sprema i odabrane datoteke koje još nisu dodane.

### 2. Analiza brenda (1 poziv Claudeu)

Klikni **Analiziraj brend**.

- Claude pregleda snimke zaslona, logo, reference, etikete i činjenice.
- Vrati ton, vizualni stil, boje i pravila brenda, a za svaku tvrdnju navede na čemu se temelji. Tvrdnja bez dokaza označena je kao pretpostavka.
- Činjenice koje je pročitao sa slika čekaju tvoju potvrdu, uz sličicu izvora. Potvrdi samo one koje su točne.

Po potrebi ispravi boje i pravila, a zatim klikni **Spremi i odobri**.

### 3. Plan triju objava (1 poziv)

Klikni **Napravi plan**. Za svaku objavu dobiješ:

- cilj i format;
- koncept i udicu;
- zašto objava odgovara brendu;
- materijale koji su potrebni.

Tvoje ideje iz briefa razrađuju se prve. Uredi plan i odobri ga.

### 4. Izrada objava (1 poziv po objavi)

Svaku objavu pokreni zasebno gumbom **Izradi**.

- **Što radi Claude:** piše tekst slajdova, opis, oznake i alternativni tekst te bira materijale.
- **Što slaže aplikacija:**
  - slike za feed, 1080 × 1350 px;
  - reel, 1080 × 1920 px, najviše 15 sekundi i 4 natpisa, s naslovnom slikom.
- **Izmjene:** promijeni tekst ili raspored, ili dodaj fotografiju na slajd s **Nova slika za slajd**. Zatim klikni **Spremi**. Slike se ponovno slože na tvom računalu, bez Claudea.

Svaku objavu odobri gumbom **Odobri**.

### 5. Provjera i izvoz (1 poziv)

Klikni **Pokreni provjeru**.

- **Što provjerava kod:**
  - koriste li se samo potvrđene činjenice;
  - odgovaraju li brojke i cijene činjenicama;
  - ima li riječi koje upućuju na tvrdnje o bolesti;
  - kontrast, veličinu slika i teksta, fontove te izvore i licence materijala.
- **Što provjerava Claude:** ton, skrivene tvrdnje, sličnost triju objava i jezik.

Greške su na vrhu popisa, a uz svaku možeš upisati napomenu. Nalazi ne blokiraju izvoz: odluka je tvoja, a izvještaj ide u ZIP. Logo, pakiranje i osobe na fotografijama pregledaj ručno, u punoj veličini. Na kraju klikni **Odobri i izvezi ZIP**.

Cijeli recept ima 6 poziva Claudeu. U primjeru Apipet čekanje je ukupno trajalo oko 2,5 minute.

### Verzije i zastarjeli koraci

- **AI odgovori:** svaki se čuva (`ai-1.json`, `ai-2.json` …).
- **Tvoja trenutačna verzija:** sprema se kao `current.json`.
- **Ranije izmjene:** čuvaju se kao `user-1.json`, `user-2.json` …

Ponovno pokretanje koraka nikad ne briše tvoju verziju.

Kad promijeniš raniji korak, prompt ili predložak, koraci koji o njemu ovise postanu **zastarjeli**. Tada ih ponovno pokreni, ili ih pregledaj i odobri ako i dalje vrijede.

## Što je u izvezenom ZIP-u

| Datoteka ili mapa | Sadržaj |
|---|---|
| `objave.md` | Kako objaviti, odnosno koja je datoteka koji slajd. Za svaku objavu još cilj, obrazloženje, opis, oznake, alternativni tekst i korištene činjenice. |
| `objava-1/`, `objava-2/`, `objava-3/` | Gotove slike i video |
| `izvori.md` | Izvor i licenca svakog materijala te izvor svake činjenice |
| `brief.json`, `analiza.json`, `plan.json`, `provjera.json`, `cinjenice.json` | Odobreni rezultati koraka |
| `ai-verzije/`, `tvoje-verzije/` | Svaki AI odgovor i svaka tvoja izmjena |
| `promptovi/` | Promptovi korišteni u izradi |
| `ulazi/` | Svi ulazni materijali i `manifest.json` s izvorom i licencom svakog od njih |
| `pozivi.jsonl`, `vrijeme.md` | Svaki poziv Claudeu (trajanje i tokeni) te ukupno vrijeme čekanja po koraku |

## Primjer: Apipet

Gotov primjer dolazi zasebno, kao `apipet-<datum>.zip`. Najbolje je početi od `objave.md`.

Ako želiš ponoviti recept s istim ulazima, napravi novi projekt i dodaj datoteke iz ZIP-a u ove skupine:

| Mapa u ZIP-u | Skupina u koraku 1 |
|---|---|
| `ulazi/instagram/` | Snimke zaslona Instagram objava |
| `ulazi/logo/` | Logo |
| `ulazi/products/` | Fotografije proizvoda i etiketa, ili ih ponovno uvezi iz trgovine |
| `ulazi/references/` | Reference i uzori |
| `ulazi/media/` | Ostali materijali |
| `ulazi/fonts/` | Fontovi |

- **Podaci za brief:** nalaze se u `brief.json`.
- **Izvor, licenca i proizvod svake datoteke:** zapisani su u `ulazi/manifest.json`, kao i oznaka je li slika etiketa.

Rezultat neće biti potpuno isti, jer Claude svaki put odgovori malo drukčije.

## Što ostaje na računalu, a što se šalje

Svi projekti ostaju u mapi `projects/` na tvom računalu.

**Claudeu (Anthropicu) šalje se:**

- tekst briefa, potvrđene činjenice i odobreni rezultati prethodnih koraka;
- u analizi snimke zaslona, logo, reference i etikete, smanjeni na najviše 1200 px;
- pri izradi objava mali pregledi (512 px) materijala koje plan predviđa.

Plan i provjera šalju samo tekst.

Za uvoz proizvoda aplikacija čita javni katalog trgovine, a za fontove Google Fonts.

## Struktura koda

| Putanja | Uloga |
|---|---|
| `recept/web/` | Web-sučelje (FastAPI, Jinja predlošci) |
| `recept/steps/` | Pet koraka: što ide Claudeu i što se sprema |
| `recept/claude.py` | Poziv `claude -p` s JSON shemom; neispravan odgovor ponovi se jednom |
| `recept/project.py` | Mapa projekta, verzije, odobrenja i zastarjeli koraci |
| `recept/render.py`, `layouts/` | Slaganje slajdova u Chromiumu iz HTML predložaka |
| `recept/video.py` | Izrada reela (ffmpeg) |
| `recept/checks.py` | Provjere koje radi kod |
| `recept/shopify.py` | Uvoz proizvoda iz Shopify trgovine |
| `recept/export.py` | Izvoz ZIP-a |
| `prompts/` | Promptovi za Claudea |
| `tests/` | Testovi (`uv run pytest`) |

## Poznata ograničenja

- **Instagram:** aplikacija ga ne dohvaća sama. Snimke zaslona dodaješ ručno.
- **Fotografije:** AI ih ne izrađuje. Ako fotografija nedostaje, objava ostaje bez nje, a provjera na to upozori.
- **Uvoz proizvoda:** radi samo za Shopify trgovine. Za druge trgovine fotografije i činjenice dodaješ ručno.
- **Windows:** aplikacija nije isprobana na Windowsu.
