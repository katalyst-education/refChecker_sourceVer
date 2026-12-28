# Referenzdateien eines Checks

Nutzer hängen die Quellen, die ihr Dokument zitiert, an den Check an: einzelne Dateien oder ein ZIP. Phase 1 umfasst Upload, Verwaltung und die Zuordnung der Dateien zu den Referenzen. **Die Prüfung verwendet die Dateien noch nicht**, die Ergebnisse sind mit und ohne sie gleich. Verifikation gegen die Dateien und Volltextanalyse folgen später.

## Bedienung

- **Startseite:** Zeile „Reference files“ bei „Upload file“ und „Paste text“, nicht bei „Bulk“. Der Dialog nimmt Dateien und ZIPs an, zeigt den Inhalt eines ZIPs vor dem Upload und nennt abgelehnte Dateien mit Grund. Alles, was man in den offenen Dialog zieht, gehört zum Dialog und wird nie das zu prüfende Dokument.
- **Check:** Der Button „Reference files (N)“ öffnet denselben Dialog mit der Spalte „Belongs to reference“. Dateien lassen sich ergänzen, entfernen und anders zuordnen.
- **Angeklickte Referenz:** Ihre Dateien stehen in der rechten Seitenleiste unter der Legende, auf schmalen Seiten unter der Karte. Ohne Datei erscheint nichts. „Open“ gibt es nur für PDF; fremdes HTML soll nicht in der App laufen.

## Zuordnung

`backend/reference_file_matching.py` vergleicht Metadaten und Textanfang der Datei mit den Referenzen, ohne Netz und ohne LLM.

| Ergebnis | Wann |
|---|---|
| zugeordnet | Der Titel der Referenz ist der eigene Titel der Datei, und die DOI oder arXiv-ID passt oder ein Autor steht direkt daneben; kein Jahr neben dem Titel widerspricht (±1 Jahr). Ohne Autoren in der Referenz: Titel und Jahr |
| „Match uncertain“, gilt erst nach Bestätigung | nur die Kennung passt; Titel ohne Autor; Titel mit anderem Jahr oder anderer DOI; der Titel geht weiter („…: a replication“), ist nur ähnlich oder steht erst auf Seite 2, und ein Autor der Referenz kommt vor; die Datei sieht nach Erratum, Kommentar, Rezension oder einzelnem Kapitel aus |
| nicht zugeordnet | keine Referenz passt, mehrere passen, die Datei hat keinen lesbaren Text oder ist beschädigt; der Grund steht an der Datei |

Als eigener Titel zählt, was in den ersten zehn Zeilen ganze Zeilen füllt (Titel unter 20 Zeichen: in den ersten vier). Titel in PDF- und DOCX-Metadaten zählen nur, wenn sie auch auf der ersten Seite stehen, denn sie sind oft veraltet. Bei Webseiten zählen Metadaten und Überschrift, nicht verlinkte Artikel. Steht dieselbe Arbeit in mehreren Fassungen in der Liste (etwa Konferenz und Zeitschrift) und nennt die Datei keine passende DOI oder arXiv-ID, entscheidet der Nutzer. Eine passende DOI allein genügt nicht: Sie kann in der Referenz falsch sein oder zu einer Arbeit gehören, die die Datei nur zitiert.

**Bekannte Grenzen:** Fehlt die richtige Referenz in der Liste, kann der Abgleich eine Datei in diesen Fällen einer ähnlichen zuordnen:

- Ausgaben mit gleichem Titel und Autor und einem Jahr Abstand, oder spätere Auflagen, die ihr Jahr nicht neben dem Titel nennen
- Untertitel auf eigener Zeile ohne Doppelpunkt
- einzelne Kapitel ohne das Wort „Chapter“ oder „Kapitel“ unter dem Buchtitel, oder wenn davor ein Inhaltsverzeichnis steht

Umgekehrt bleiben manche richtigen Dateien unsicher, etwa bei gestörter Textreihenfolge im PDF.

Gespeichert wird nur, was der Nutzer selbst wählt oder leert; das hat immer Vorrang. Die automatische Zuordnung wird bei jedem Lesen aus Datei und aktueller Referenzliste berechnet und kann deshalb nicht veralten. Wird eine Referenz entfernt, ist ihre Datei nicht mehr zugeordnet; „Undo“ stellt beides wieder her.

## Speicherung

- Dateien liegen unter zufälligen Namen in `<Datenordner>/uploads/attachments`, alles andere in der Tabelle `check_attachment`.
- Ein Re-Check übernimmt Dateien und eigene Zuordnungen, ohne die Dateien zu kopieren. Eine eigene Zuordnung gilt weiter, wenn die neue Liste dieselbe Referenz eindeutig enthält (gleicher Titel, kein anderer Autor und kein anderes Jahr, oder gleiche DOI und ähnlicher Titel); sonst ist die Datei nicht zugeordnet. Eine Datei wird gelöscht, sobald kein Check sie mehr verwendet; Reste abgebrochener Uploads verschwinden nach 24 Stunden, beim nächsten Start oder Löschen.
- Zugriff haben nur der Besitzer des Checks und Admins. Wird ein Check mit einem Team geteilt, bleiben die Dateien privat.

## Grenzen

| Variable | Standard | Bedeutung |
|---|---|---|
| `MAX_REFERENCE_FILE_BYTES` | 25 MB | je Datei, auch im ZIP |
| `MAX_REFERENCE_FILES_PER_CHECK` | 100 | Dateien je Check |
| `MAX_REFERENCE_UPLOAD_TOTAL_BYTES` | 500 MB | je Upload, ZIPs entpackt gezählt |
| `MAX_REFERENCE_ARCHIVE_BYTES` | 250 MB | Größe eines ZIPs |

Ein ZIP darf höchstens 2.000 Einträge haben. Verschachtelte ZIPs, passwortgeschützte Einträge und Pfade außerhalb des Archivs werden abgelehnt. Die Startseite rechnet mit den Standardwerten, es entscheidet der Server.

## Schnittstelle

| Aufruf | Zweck |
|---|---|
| `POST /api/check` mit `reference_files`, `reference_skip` | Dateien beim Start mitgeben; `{"1": [0, 2]}` lässt die Einträge 0 und 2 der zweiten Datei (ein ZIP) weg |
| `GET` / `POST /api/check/{id}/attachments` | auflisten / ergänzen |
| `DELETE /api/check/{id}/attachments/{datei}` | entfernen |
| `PUT /api/check/{id}/attachments/{datei}/reference` mit `{"ref_uid": …}` | zuordnen, `null` leert die Zuordnung |
| `GET /api/check/{id}/attachments/{datei}/file?download=true` | herunterladen; ohne `download` zeigt der Browser ein PDF an |
