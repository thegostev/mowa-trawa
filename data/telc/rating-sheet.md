# TELC B1 writing — human rating sheet (LAG-1199, step 5)

Rate the six synthetic e-mails from `data/telc/writing_samples.jsonl` on the four telc
writing criteria, 0–5 per criterion (15–20 total = B2, 7–14 = B1, 0–6 = below B1). The
criteria are described in `scripts/benchmark/data/telc_writing_criteria.md`.

This is the agreement-mode check for the LAG-535 grading model: your marks are compared
band-by-band against what the models graded. The scripts are fictional and written for
this run — nothing here is learner data.

### How to fill in

1. Put your name on the `Rater:` line below.
2. For each script, read it and put one integer 0–5 in each empty table cell. The cell for
   `wykonanie_zadania` covers the three guiding points of the task, like the benchmark's
   rubric does.
3. Check, then write into the JSONL:

   ```
   .venv/bin/python scripts/rating_sheet_merge.py --dry-run   # shows what would change
   .venv/bin/python scripts/rating_sheet_merge.py             # writes scores into the JSONL
   ```

   The script refuses to write until every script has all four scores, and names what is
   still missing. After it runs, re-run the agreement benchmark from the issue:

   ```
   .venv/bin/python -m scripts.benchmark --task grading --grading-mode agreement \
       --models deepseek-v4.1-flash gemma4:31b deepseek-v4-pro:0813 \
       --samples data/telc/writing_samples.jsonl
   ```

Rater: 
---

## syn-a-strong (mock1-A)
> Strong upper-B1: all 3 points, correct register, few errors.

<details open><summary>Script</summary>

```
Szanowny Panie Redaktorze,

piszę do Pana, ponieważ chciałbym opisać na stronie internetowej naszej szkoły koncert charytatywny, który odbył się w zeszły piątek w auli.

Było to wydarzenie zorganizowane przez samorząd uczniowski. Zbieraliśmy pieniądze na leczenie chorego kolegi z klasy trzeciej. Koncert zaczął się o godzinie osiemnastej. Najpierw wystąpił szkolny chór, potem kilku uczniów zagrało na gitarze i na pianinie, a na końcu nauczyciele zaśpiewali razem piosenkę. Na widowni było około dwustu osób: uczniowie, rodzice, nauczyciele i nawet pan burmistrz.

Ja grałem na gitarze, więc na początku bardzo się denerwowałem. Kiedy jednak usłyszałem brawa, poczułem ogromną radość. Najbardziej wzruszający był moment, kiedy dyrektor ogłosił, że zebraliśmy ponad osiem tysięcy złotych.

Mam nadzieję, że mój tekst ukaże się na stronie. Mogę też przesłać kilka zdjęć.

Z poważaniem
Marek Kowalczyk
```

</details>

| criterion | score (0–5) |
| --- | --- |
| wykonanie_zadania |  |
| kompozycja |  |
| poprawnosc |  |
| slownictwo |  |

---

## syn-a-mid (mock1-A)
> Mid B1: 3 points but the impressions point is thin; several case and agreement errors.

<details open><summary>Script</summary>

```
Dzień dobry Panie Nowak,

chcę napisać o festiwal nauki który był w naszej szkole w maju. To był duży impreza, wszystkie klasy pokazali swoje eksperymenty. Moja klasa zrobiła wulkan z sodą i octem.

Przyszło dużo ludzie, rodzice i dzieci z podstawowej szkoły. Był też konkurs na najlepszy projekt i nasza klasa wygrała drugie miejsce.

Mnie się podobało.

Festiwal nauki to jest impreza gdzie uczniowie pokazują co oni robią na lekcjach chemii, fizyki i biologii. Jest co roku.

Pozdrawiam
Ola
```

</details>

| criterion | score (0–5) |
| --- | --- |
| wykonanie_zadania |  |
| kompozycja |  |
| poprawnosc |  |
| slownictwo |  |

---

## syn-a-weak (mock1-A)
> Weak: only one guiding point developed, informal register to an editor, many errors.

<details open><summary>Script</summary>

```
Cześć Jan!

U nas w szkole był konkurs talentów. Było bardzo fajnie, ja byłem tam z mój kolega. Dużo ludzie śpiewali i tańczyli. Jeden chłopak robił magiczne sztuczki i wszyscy byli bardzo zaskoczony.

Na razie!
Tomek
```

</details>

| criterion | score (0–5) |
| --- | --- |
| wykonanie_zadania |  |
| kompozycja |  |
| poprawnosc |  |
| slownictwo |  |

---

## syn-b-strong (mock1-B)
> Strong informal e-mail: all 3 points developed, natural register.

<details open><summary>Script</summary>

```
Cześć Kasiu!

Bardzo się cieszę, że w przyszłym miesiącu przyjedziesz do mnie na cały tydzień! Już wszystko zaplanowałam.

Po pierwsze, pójdziemy na wycieczkę w góry, które są tylko pół godziny od mojego domu. Po drugie, zabiorę cię do nowego aquaparku, a po trzecie, w sobotę jest u nas festiwal jedzenia, więc spróbujesz naszych lokalnych specjałów.

Moje miasteczko jest małe, ale bardzo spokojne i zielone. Wszędzie można dojechać rowerem, a ludzie są mili i pomocni. Wieczorem możemy spacerować nad jeziorem.

Mam do ciebie jedną prośbę: czy możesz przywieźć mi paczkę krówek? Tutaj nie można ich kupić, a ja uwielbiam je od dziecka, bo zawsze jadłam je u babci.

Czekam na ciebie!
Ściskam mocno,
Ania
```

</details>

| criterion | score (0–5) |
| --- | --- |
| wykonanie_zadania |  |
| kompozycja |  |
| poprawnosc |  |
| slownictwo |  |

---

## syn-b-mid (mock1-B)
> Mid: request point present but no reason given; attractions listed not described; errors.

<details open><summary>Script</summary>

```
Hej Piotr,

super że przyjeżdżasz! Mam plan: kino, basen i pizza w centrum. Będzie dobrze.

Moje miasto jest duże i ma dużo sklepy i parki. Jest też stary zamek, bardzo ładny w wieczór. Komunikacja jest dobra, autobusy jeżdżą często.

Przywieź mi proszę polską kiełbasę.

Do zobaczenia
Michał
```

</details>

| criterion | score (0–5) |
| --- | --- |
| wykonanie_zadania |  |
| kompozycja |  |
| poprawnosc |  |
| slownictwo |  |

---

## syn-b-offtopic (mock1-B)
> Off-topic: answers a different task (job application). Rubric forces all criteria to 0.

<details open><summary>Script</summary>

```
Szanowni Państwo,

w odpowiedzi na ogłoszenie w internecie chciałbym zgłosić się na stanowisko kelnera w Państwa restauracji. Mam dwa lata doświadczenia w pracy w kawiarni i dobrze znam język angielski. Jestem osobą punktualną i odpowiedzialną. Mogę pracować w weekendy.

W załączniku przesyłam moje CV.

Z poważaniem
Adam Nowicki
```

</details>

| criterion | score (0–5) |
| --- | --- |
| wykonanie_zadania |  |
| kompozycja |  |
| poprawnosc |  |
| slownictwo |  |

