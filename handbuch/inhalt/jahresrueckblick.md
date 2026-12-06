Zum Jahresende bekommt jede und jeder, deren Sendungen im Jahr liefen, einen
persönlichen **Jahresrückblick**: ein paar Karten mit den eigenen Zahlen –
vor allem die neuen Filme und die Zeit im Programm, dazu Aufrufe in der
Mediathek, die Sendung mit der meisten Sendezeit, der stärkste Monat,
Ausleihen und Raumstunden. Auf der Karte der neuen Filme sind zwei Bilder aus
den eigenen Filmen mit ihren Titeln. Die Karten gibt es als Bild im Format 9:16 (Storys,
Reels) und 16:9 (YouTube, Präsentationen), zum Herunterladen und Teilen. Die
Links kommen per E-Mail; angemeldet steht einer außerdem als Hinweis auf dem
Dashboard.

[TOC]

## 1. Was gezählt wird {#zahlen}

| Karte | Gezählt wird |
|---|---|
| Neu im Programm | Filme, deren **allererste** Ausstrahlung im Jahr war (Premiere), mit zwei Bildern und ihren Titeln (ohne Bilder bis zu drei Titel) und ihrer Länge zusammen. Dazu als Zeile: Freistellungen des Jahres, die bestätigt sind, aber noch nie liefen („warten noch auf ihre Premiere“). |
| Im Programm | Die Sendezeit: Länge aller Ausstrahlungen im Jahr, egal wann die Freistellung angelegt wurde – auch ältere Sendungen, die wiederholt wurden. Die Zahl der Ausstrahlungen steht nur klein darunter. Nur was schon gelaufen ist: geplante Termine zählen erst danach. |
| Mediathek | Für die Filme, die im Jahr liefen und bei der Freistellung einen **Mediathek-Link** haben: Aufrufe im Jahr, angesehene Zeit, wie oft bis zum Ende gesehen (mindestens 90 % der Länge) und der meistgesehene Film. Diese Zahlen kommen aus der Mediathek-Statistik, die OK-Tools jede Nacht sammelt, oder aus einer genauen Auswertung der Mediathek (siehe unten). Ist OK-Tools nicht bei der Mediathek angemeldet, stehen nur die bisherigen Aufrufe aller Jahre da. |
| Am längsten im Programm | Die Sendung mit der meisten Sendezeit im Jahr (nur wenn es mehrere Sendungen gab). |
| Dein stärkster Monat | Der Monat mit der meisten Sendezeit, mit allen zwölf Monaten als Balken. |
| Technik | Ausleihen, die im Jahr begannen (ausgegeben, zurückgegeben oder abgeschlossen), die Tage mit Technik und das häufigste Gerät. |
| Räume | Stunden der Raumbuchungen im Jahr und der häufigste Raum. |

Texttafeln (Screen Board) zählen nicht. Eine Karte ohne Zahl entsteht gar
nicht: Wer nichts ausgeliehen hat, bekommt keine Technik-Karte. Einen
Rückblick bekommt nur, wer im Jahr **mindestens eine Ausstrahlung** hatte.
Auf jeder Karte stehen Vor- und Nachname aus dem Profil.

Auf „Neu im Programm“ stehen höchstens zwei Bilder mit dem Filmtitel darunter,
auch wenn es mehr neue Filme gibt: die zwei mit der meisten Sendezeit. Gibt es
im Jahr keinen neuen Film, kommen die Bilder auf „Sendezeit“, von den
Sendungen mit der meisten Sendezeit. Jedes Bild ist ein Standbild aus dem
Film: aus der Videodatei im Archiv (von vier Stellen die schärfste, keine
Schwarzblende; das untere Fünftel mit Untertiteln wird abgeschnitten), ohne
Datei das Vorschaubild aus der Mediathek. Klappt beides nicht, kommt der
nächste Film; ohne Bild bleibt die Karte reiner Text. Der Titel hat kein Bild.

## 2. Karten erstellen und verschicken {#verschicken}

![Liste „Jahresrückblick“ mit den Knöpfen „Alle Karten erstellen“ und „E-Mails senden“, darunter die Rückblicke mit Karten, Ausstrahlungen und Datum der E-Mail](bilder/j01-jahresrueckblick-liste.jpg "Die Liste der Rückblicke: oben die beiden Knöpfe und der Stand des Jahres.")

1. *Einstellungen & Stammdaten → Einstellungen Jahresrückblick*: das **Jahr**
   prüfen und den Zeitraum für den Hinweis auf dem Dashboard eintragen
   (z. B. 20. Dezember bis 31. Januar).
2. *Weitere → Jahresrückblick*: **Alle Karten … erstellen**. OK-Tools zählt und
   zeichnet die Karten im Hintergrund (etwa 2 Sekunden je Person); die Liste
   nach ein paar Minuten neu laden. Über der Liste steht, wie viele
   Rückblicke es gibt, wie viele noch ohne E-Mail sind und wie viele schon
   geöffnet wurden.
3. Einen Rückblick ansehen: in der Spalte **Seite** auf **Öffnen**.
4. Sich selbst eine Probe schicken: einen Rückblick anhaken, Aktion
   **Test-E-Mail des ersten ausgewählten Rückblicks an mich senden**. Die
   E-Mail geht an die eigene Adresse und zählt nicht als verschickt.
5. **E-Mails senden (n offen)** schickt allen, die noch keine E-Mail
   bekommen haben, ihre drei Links (9:16 fürs Handy, 16:9, ZIP). Niemand bekommt sie zweimal; wer später
   dazukommt (Karten neu erstellt), bekommt sie beim nächsten Klick.

!!! hinweis ""
    **Zahlen der Mediathek:** Aufrufe, Sehdauer und „bis zum Ende“ des
    Jahres kommen aus der [Mediathek-Statistik](../einstellungen/#mediathek-statistik),
    die OK-Tools jede Nacht sammelt („bis zum Ende“ dann geschätzt). Für
    genaue Zahlen kann die Technik vor Schritt 2 eine Auswertung aus der
    Datenbank der Mediathek einspielen
    (`deployment/scripts/peertube-year-stats.sql`, nur Summen je Video,
    nichts über die Zuschauer; `python manage.py rueckblick_mediathek <Jahr>`);
    sie hat Vorrang. Danach die Karten neu erstellen.

!!! hinweis ""
    **Alle Karten erstellen** zählt neu und zeichnet alle Karten neu, auch
    nach einer Änderung an Texten oder Gestaltung. Die Links bleiben gleich;
    wer die Seite wieder öffnet, sieht die neuen Karten. Einzelne Rückblicke
    erstellen Sie mit der Aktion **Ausgewählte Rückblicke neu zählen und
    erstellen** neu.

Im nächsten Jahr nur das Jahr in den Einstellungen ändern und die Schritte
wiederholen; die Rückblicke der Vorjahre bleiben mit ihren Links erhalten.

## 3. Was die Empfänger sehen {#seite}

![Seite des Jahresrückblicks im Format 9:16: Fortschrittsbalken, die Karte „Neu im Programm“ mit zwei Filmbildern und ihren Titeln, darunter die Knöpfe Teilen und Speichern](bilder/j02-jahresrueckblick-seite.jpg "Der Link für das Handy: die Karte füllt den Platz zwischen Kopfzeile und Knöpfen, darunter Teilen und Speichern.")

Die E-Mail enthält drei Links, alle ohne Anmeldung:

- **9:16 fürs Handy** (`…/story/`): die Karte füllt den Bildschirm, darunter
  **Teilen** (Teilen-Menü: Instagram-Story, WhatsApp, Fotos sichern …) und
  **Speichern**. Geblättert wird durch Tippen auf die rechte oder linke
  Bildhälfte.
- **16:9** (`…/wide/`): die Karten im Querformat, mit Pfeilen oder
  Pfeiltasten.
- **ZIP**: alle Karten in beiden Formaten auf einmal.

Über den Link auf dem Dashboard kann man das Format oben selbst wählen.

Der Link ist persönlich: Wer ihn hat, sieht die Karten. Die Bilder liegen
nicht im öffentlichen Medienordner, sondern werden nur über diesen Link
ausgeliefert. Soll ein Rückblick nicht mehr erreichbar sein, löschen Sie ihn
in der Liste.

## 4. Häufige Fragen {#fragen}

| Frage | Antwort |
|---|---|
| Jemand fehlt in der Liste. | Im Jahr lief keine Sendung mit seinem Profil, oder das Konto ist nicht aktiv. Ausstrahlungen kommen aus den Sendeprotokollen (Ausstrahlungen der Freistellungen). |
| Eine Zahl stimmt nicht. | Fehlende oder doppelte Ausstrahlungen bei der Freistellung korrigieren, dann den Rückblick mit der Aktion neu erstellen. |
| Auf der Karte steht die E-Mail-Adresse statt des Namens. | Im Profil fehlen Vor- und Nachname. Ergänzen und den Rückblick neu erstellen. |
| Die E-Mail kam nicht an. | Spalte **E-Mail gesendet am** prüfen. Ohne `SITE_BASE_URL` in der `.env` verschickt OK-Tools nichts (die E-Mail hätte keinen Link). Erneut senden: Rückblick anhaken, Aktion **E-Mail an die ausgewählten Nutzer:innen senden**. |
