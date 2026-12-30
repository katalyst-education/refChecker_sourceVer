# Referenzdateien eines Checks

Nutzer hängen die Quellen, die ihr Dokument zitiert, an den Check an: einzelne Dateien oder ein ZIP. Phase 1 umfasst Upload, Verwaltung und die Zuordnung der Dateien zu den Referenzen. **Die Prüfung verwendet die Dateien noch nicht**, die Ergebnisse sind mit und ohne sie gleich. Verifikation gegen die Dateien und Volltextanalyse folgen später.

## Bedienung

- **Startseite:** Zeile „Reference files“ bei „Upload file“ und „Paste text“, nicht bei „Bulk“. Der Dialog nimmt Dateien und ZIPs an, zeigt den Inhalt eines ZIPs vor dem Upload und nennt abgelehnte Dateien mit Grund. Alles, was man in den offenen Dialog zieht, gehört zum Dialog und wird nie das zu prüfende Dokument.
- **Check:** Der Button „Reference files (N)“ öffnet denselben Dialog mit der Spalte „Belongs to reference“. Dateien lassen sich ergänzen, entfernen und anders zuordnen.
- **Angeklickte Referenz:** Ihre Dateien stehen rechts unten in der Seitenleiste, auf schmalen Seiten unter der Karte. Bei langen Listen scrollt das Raster der Referenzen für sich, damit die Dateien im Bild bleiben. Ohne Datei erscheint nichts. „Open“ gibt es nur für PDF; fremdes HTML soll nicht in der App laufen.

## Zuordnung

`backend/reference_file_matching.py` vergleicht Metadaten und Textanfang der Datei mit den Referenzen, ohne Netz und ohne LLM.

| Ergebnis | Wann |
|---|---|
| zugeordnet | Der Titel der Referenz ist der eigene Titel der Datei, und die DOI oder arXiv-ID passt oder ein Autor steht direkt daneben; kein Jahr neben dem Titel widerspricht (±1 Jahr). Ohne passende Kennung muss die Datei außerdem wie eine Veröffentlichung aussehen: Jahr der Referenz, Abstract, Einleitung, Verlag, ISBN oder Ähnliches. Ohne Autoren in der Referenz: Titel und Jahr. Bei Ausdrucken von Webseiten stattdessen: Der Dateiname nennt Autor, Jahr und Titel (`Lumitos_2020_Chemisches_Element.pdf`), die Internetadresse aus der Referenz steht im Text und der Titel in einer eigenen Zeile |
| „Match uncertain“, gilt erst nach Bestätigung | nur die Kennung passt; Titel ohne Autor; Titel mit anderem Jahr oder anderer DOI; der Titel geht weiter („…: a replication“), ist nur ähnlich oder steht erst auf Seite 2, und ein Autor der Referenz kommt vor; die Datei sieht nach Supplement, Gutachten, Korrektur, Retraktion, Kommentar, Rezension oder einzelnem Kapitel aus |
| nicht zugeordnet | keine Referenz passt, mehrere passen, die Datei hat keinen lesbaren Text oder ist beschädigt; der Grund steht an der Datei |

**Eine Datei wird nur zugeordnet, wenn sie die zitierte Arbeit selbst ist.** Supplemente, Gutachten, Korrekturen, Buchrezensionen und Inhaltsverzeichnisse tragen denselben Titel und oft dieselben Autoren. Erkannt werden sie an Zeilen über dem Titel und im Titelblock („Supporting Information“, „Peer Review File“, „Correction“, auch deutsch, französisch und spanisch), an Preis und Seitenzahl unter dem Titel (Rezension), an Sätzen wie „In the originally published version …“, an Metadaten und an den Dateinamen der Verlage (`…MOESM1_ESM`, `mmc1`, `….sapp`, `…_si_001`, `…-s001`, `DataSheet1`). Steht das Wort im Titel der Referenz selbst, zählt es nicht. Bei allen anderen Quellen ist ein passender Dateiname nur ein Hinweis („uncertain“), denn Kapitel, Leseproben und Rezensionen heißen oft wie das Buch.

Auch Teile eines Buchs sind nicht das Buch: PDFs mit ISBN und weniger als 49 Seiten oder mit einem Inhaltsverzeichnis, das über die letzte Seite hinausgeht, und die Seite eines Verlags über ein Buch.

Als eigener Titel zählt, was in den ersten zehn Zeilen ganze Zeilen füllt (Titel unter 20 Zeichen: in den ersten vier). Passt die DOI oder arXiv-ID, darf der Titel irgendwo auf der ersten Seite stehen, denn der Text eines PDFs beginnt oft mit Lizenz und Randspalte. Bei Büchern gehören Umschlag und Titelseiten zusammen, und die DOI auf der Seite mit der ISBN gilt als die des Buchs, wenn dort nur eine steht. Nennt die Datei eine spätere Auflage und nicht das Jahr der Referenz, bleibt sie unsicher. Titel in PDF- und DOCX-Metadaten zählen nur, wenn sie auch auf der ersten Seite stehen, denn sie sind oft veraltet. Bei Webseiten zählen Metadaten und Überschrift, nicht verlinkte Artikel. Steht dieselbe Arbeit in mehreren Fassungen in der Liste (etwa Konferenz und Zeitschrift) und nennt die Datei keine passende DOI oder arXiv-ID, entscheidet der Nutzer. Eine passende DOI allein genügt nicht: Sie kann in der Referenz falsch sein oder zu einer Arbeit gehören, die die Datei nur zitiert. Nennen die Metadaten der Datei eine andere eigene DOI, bleibt sie unsicher.

**Messung mit echten Verlagsdateien** (28.12.2026, Open-Access-Archiv von PMC, Referenz aus den Metadaten des Artikels):

| Dateien | Anzahl | automatisch zugeordnet |
|---|---|---|
| Artikel, Referenz mit DOI | 1.685 | 1.530 (91 %), keine an eine falsche Referenz |
| Artikel, Referenz ohne DOI | 1.685 | 1.352 (80 %), keine an eine falsche Referenz |
| Supplemente und Gutachten | 1.293 | 0 |
| Korrekturen und Retraktionen | 325 | 0 (eine Referenz zitierte den Hinweis selbst und bekam ihn) |
| Buchrezensionen und Inhaltsverzeichnisse von Büchern | 442 | 0 |
| Ganze Bücher (ANU Press, Language Science Press) | 47 | 39 |
| Kapitel, Leitseiten und andere Teile dieser Bücher | 279 | 1 |

Die Regeln sind an einem Teil dieser Dateien entwickelt; etwa 1.000 Artikel mit ihren Zusatzdateien kamen erst danach dazu. Tragen die Zusatzdateien keinen sprechenden Namen mehr oder den des Artikels, werden rund 1,5 % zugeordnet; meist sind es Kopien des Artikels selbst.

**Bekannte Grenzen:** Fehlt die richtige Referenz in der Liste, kann der Abgleich eine Datei in diesen Fällen einer ähnlichen zuordnen:

- Ausgaben mit gleichem Titel und Autor und einem Jahr Abstand, oder spätere Auflagen, die ihr Jahr nicht neben dem Titel nennen
- Untertitel auf eigener Zeile ohne Doppelpunkt
- einzelne Kapitel, an denen weder „Chapter“ oder „Kapitel“ noch die ISBN mit einem Inhaltsverzeichnis oder einer kurzen Titelseite steht
- Buchseiten von Verlagen, die sich weder in den Metadaten noch durch eine ISBN am Anfang als Buch ausweisen, und deren PDF-Ausdrucke

Umgekehrt bleiben manche richtigen Dateien unsicher, etwa bei gestörter Textreihenfolge im PDF, alten Texten ohne Jahr und Verlag oder einem Artikeltyp in der Titelzeile („Comment: …“).

Gespeichert wird nur, was der Nutzer selbst wählt oder leert; das hat immer Vorrang. Die automatische Zuordnung wird bei jedem Lesen aus Datei und aktueller Referenzliste berechnet und kann deshalb nicht veralten. Wird eine Referenz entfernt, ist ihre Datei nicht mehr zugeordnet, auch wenn eine andere Fassung derselben Arbeit in der Liste steht; „Undo“ stellt beides wieder her.

## Speicherung

- Dateien liegen unter zufälligen Namen in `<Datenordner>/uploads/attachments`, alles andere in der Tabelle `check_attachment`.
- Ein Re-Check übernimmt Dateien und eigene Zuordnungen, ohne die Dateien zu kopieren. Eine eigene Zuordnung gilt weiter, wenn die neue Liste dieselbe Referenz eindeutig enthält (gleicher Titel, kein anderer Autor und kein anderes Jahr, oder gleiche DOI und ähnlicher Titel); sonst ist die Datei nicht zugeordnet. Eine Datei wird gelöscht, sobald kein Check sie mehr verwendet; Reste abgebrochener Uploads verschwinden nach 24 Stunden, beim nächsten Start oder Löschen.
- Die Originaldatei bleibt unverändert erhalten. Für die Zuordnung wird nur ein kurzer Auszug gelesen und zwischengespeichert; er ist kein Volltext und kann jederzeit neu entstehen. Eine spätere Fundstellensuche liest Text, Seiten, Positionen, Tabellen und Bilder deshalb direkt aus dem Original.
- Zugriff haben nur der Besitzer des Checks und Admins. Wird ein Check mit einem Team geteilt, bleiben die Dateien privat.

## Grenzen

| Variable | Standard | Bedeutung |
|---|---|---|
| `MAX_REFERENCE_FILE_BYTES` | 0 | je Datei, auch im ZIP |
| `MAX_REFERENCE_FILES_PER_CHECK` | 0 | Dateien je Check |
| `MAX_REFERENCE_UPLOAD_TOTAL_BYTES` | 0 | je Upload, ZIPs entpackt gezählt |
| `MAX_REFERENCE_ARCHIVE_BYTES` | 0 | Größe eines ZIPs |

0 bedeutet: keine Grenze. Drei Regeln schützen den Server trotzdem: Auf dem Datenträger bleibt mindestens 1 GB frei, ein ZIP darf ab 200 MB Inhalt höchstens das 200-Fache seiner Größe ergeben, und sein Inhaltsverzeichnis darf höchstens 2 MB groß sein (rund 20.000 Einträge). Ein einzelner Aufruf nimmt höchstens 1.000 lose Dateien an; mehr gehen in einem ZIP oder nacheinander. Verschachtelte ZIPs, passwortgeschützte oder mit BZIP2 oder LZMA gepackte Einträge (sie ließen sich nur ohne Speichergrenze entpacken) und Pfade außerhalb des Archivs werden abgelehnt. Hat der Betreiber Grenzen gesetzt, kennt die Startseite sie nicht; es entscheidet der Server.

## Schnittstelle

| Aufruf | Zweck |
|---|---|
| `POST /api/check` mit `reference_files`, `reference_skip` | Dateien beim Start mitgeben; `{"1": [0, 2]}` lässt die Einträge 0 und 2 der zweiten Datei (ein ZIP) weg |
| `GET` / `POST /api/check/{id}/attachments` | auflisten / ergänzen |
| `DELETE /api/check/{id}/attachments/{datei}` | entfernen |
| `PUT /api/check/{id}/attachments/{datei}/reference` mit `{"ref_uid": …}` | zuordnen, `null` leert die Zuordnung |
| `GET /api/check/{id}/attachments/{datei}/file?download=true` | herunterladen; ohne `download` zeigt der Browser ein PDF an |
