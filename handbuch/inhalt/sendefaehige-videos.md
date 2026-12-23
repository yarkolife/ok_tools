OK-Tools vergleicht jede Videodatei mit dem Sendeformat, normalerweise
1920 × 1080 mit 25 Bildern pro Sekunde. Passt etwas nicht, steht es direkt am
Titel. Verboten wird nichts: Ob ein Video trotzdem läuft, entscheiden Sie.

[TOC]

## 1. Wo die Meldung steht {#wo}

![Sendeplan eines Tages: unter den Titeln stehen „Nicht sendefähig“ mit Grund und der Knopf „Für die Sendung umwandeln“](bilder/g01-sendeplan-sendefaehig.jpg "Im Sendeplan steht der Grund unter dem Titel.")

- im **Sendeplan** unter dem Titel, auch gleich beim Hinzufügen einer Nummer,
- in der **Freistellung** beim Video und in der Liste der Freistellungen,
- unter **Videodateien** in der Spalte *Sendeformat*, mit gleichnamigem Filter.

Steht nichts da, passt das Video. Reels und Vorschauen werden nicht geprüft,
Live-Sendungen auch nicht.

## 2. Was die Meldung bedeutet {#bedeutung}

| Meldung | Bedeutung | Was tun |
|---|---|---|
| Nicht sendefähig: 24 statt 25 Bilder pro Sekunde | Falsche Bildrate | Umwandeln |
| Nicht sendefähig: 3840×2160 statt 1920×1080 | Falsche Bildgröße | Umwandeln |
| Nicht sendefähig: Kein Ton | Es gibt keine Tonspur | Nachfragen, ob das so sein soll; Umwandeln ergänzt eine stille Tonspur |
| Nicht sendefähig: Die Datei bricht ab, das Ende fehlt | Die Datei wurde nicht vollständig kopiert | Neu hochladen |
| Nicht sendefähig: Die Datei ist nicht lesbar | Die Datei ist beschädigt | Neu exportieren und hochladen |
| Hinweis: 720×576 statt 1920×1080 | Älteres Video in kleiner Auflösung | Nichts, es kann so laufen |

Ob eine Datei vollständig ist, prüft OK-Tools im Hintergrund. Bei neuen
Dateien dauert das bis zu einer Stunde. Bei MPEG-Dateien (`.mpg`) lässt sich
ein fehlendes Ende nicht erkennen.

## 3. Umwandeln {#umwandeln}

1. **Für die Sendung umwandeln** anklicken. Es steht dann *Wird umgewandelt …*
   da, Sie können weiterarbeiten.
2. Nach dem Neuladen der Seite ist die Meldung weg. Lange Filme brauchen
   länger.

- Neben dem Original entsteht eine neue Version mit `_v1` im Namen. Sie wird
  zur Hauptversion, das Original bleibt erhalten.
- Steht das Video schon in einem gespeicherten Plan ab heute, kommt die neue
  Version von selbst in den Wochenordner.
- Andere Seitenverhältnisse bekommen schwarze Balken. Ein kleines Bild wird
  größer, aber nicht schärfer.
- Der Ton wird dabei auf Sendelautstärke gebracht.

## 4. Benachrichtigungen {#benachrichtigungen}

- **Videoformat muss konvertiert werden**: täglich für neue Dateien.
- **Geplantes Video ist nicht sendefähig**: wenn so ein Video in den nächsten
  drei Tagen im Plan steht. Die Zahl der Tage steht in den
  *Benachrichtigungseinstellungen*.

Beide verschwinden, sobald es eine passende Version gibt.
