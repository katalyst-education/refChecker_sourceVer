# SourceVerifier: Extraktionsqualität nummerierter PDF-Bibliografien

Stand des Branches `fix/sourceverifier-extraction-quality` (gestapelt auf `feat/sourceverifier-carbon`).
Cache-Version: `refparse-v16` (v14 trug Zwischenstände dieses Branches, v15 auch Listen mit ausgefallenen LLM-Blöcken; beide werden nicht mehr gelesen).
Bereits gespeicherte Prüfergebnisse werden nicht neu geschrieben; neue bzw. neu extrahierte PDFs
nutzen den neuen Stand.

## Messung (nur Extraktion, keine Verifikation)

Werkzeug: `scripts/extraction_probe.py` (siehe Abschnitt
[„Extraction probe“ im README](../README.md#extraction-probe)). Es parst nur die angeforderten
Einträge, läuft ohne `--llm` offline und schreibt Rohbelege (`source_text`) getrennt von den Feldern.

```bash
PYTHONPATH=src:. python scripts/extraction_probe.py paper.pdf --refs 1,2,3 --out regex.json
PYTHONPATH=src:. python scripts/extraction_probe.py paper.pdf --refs 1,2,3 --llm --llm-config <id> --out llm.json
```

Stichprobe: eine 204-seitige Dissertation mit 262 nummerierten Einträgen (42 auffällige Einträge,
Datei nicht im Repo) sowie arXiv 1706.03762 und 1512.03385 (alle nummerierten Einträge).
LLM: lokales vLLM-Modell über die gespeicherte LLM-Konfiguration. Ein Modelllauf je Stand, daher
sind Unterschiede einzelner Zeilen nicht kausal belastbar. Die Codepfade sind über synthetische
Tests abgesichert.

| Quelle | Basis (vor Wrap-Zuordnung) | Zwischenstand | Endstand |
|---|---|---|---|
| Dissertation, LLM-Zeilen übernommen | 23/42 | 39/42 | 41/42 |
| arXiv 1706.03762, LLM-Zeilen übernommen | 37/40 | 40/40 | – |
| arXiv 1512.03385, LLM-Zeilen übernommen | 37/47 | 50/50 (ausgelieferte Zeilen 47 → 50) | – |

Die arXiv-Dokumente wurden auf dem Endstand nicht erneut gemessen; ihre letzte Messung lief auf dem
Zwischenstand.

Hauptursache der früheren Regex-Fallbacks: Das LLM liefert die zusammengesetzte Wortform
(„orchestration“), der gedruckte Text enthält den Zeilenumbruch („orches-\ntration“). Die Zuordnung
verglich nur die gedruckte Form und verwarf die LLM-Zeile. Daneben scheiterten getrennte PDF-Akzente
und TeX-Umlaute (`M"uller`).

Verbliebener Fallback auf dem Endstand (1/42): Das LLM verbindet einen echten Bindestrich am
Zeilenumbruch (Element-Kompositum mit Zwei-Buchstaben-Präfix). Die Zeile fällt auf Regex zurück,
das den Bindestrich korrekt behält. Ein Eintrag, dessen gedruckter Titel ein Zeitschriftenname ist,
wird inzwischen zugeordnet; der Titel entspricht dem Druck.

## Entscheidungen

**C/B Stufe 2/3 (Wrap/Whitespace).** Umgesetzt wurde der Haupthebel, die Zuordnung über belegte
Umbruch- und Akzentvarianten. Diese Varianten dienen nur dem Abgleich und schreiben nie in Felder.
Bei zwei bis vier Umbrüchen in einem Eintrag wird jede Umbruchstelle einzeln verbunden oder
belassen gelesen (höchstens 14 zusätzliche Lesarten); bei mehr Umbrüchen nur alle gemeinsam.
Erfundene Wörter matchen nicht (Gegenproben in `tests/unit/test_numbered_llm_print_variants.py`).
Die Regex-Reparatur bleibt bewusst konservativ:
- Verbunden wird nur mit Belegen im Dokument, also mit einer intakten Gesamtform, oder ab einem
  Vokabular von 2000 Wörtern, wenn kein Fragment ein eigenständiges Wort ist.
- Bei Präfixen, Komposita und Konjunktionen („pre- and post-“) wird nicht verbunden.

Folge: Im Regex-Fallback bleiben einzelne Trennungen sichtbar (z. B. „Berech-nung“). Raten
wäre riskanter als ein sichtbarer Trennstrich.

**A5 Publisher-/Orts-Tail im Venue: offen, nicht umgesetzt.** Im LLM-Pfad sind die beobachteten
Fälle sauber. Im Regex-Pfad hängen noch `. IEEE` bzw. Verlags- und Ortsangaben am Konferenz-Venue.
Ein allgemeines Abschneiden müsste gegen legitime Venue-Bestandteile abgegrenzt werden, etwa
Abkürzungen, Ortsnamen in Konferenztiteln oder Verlagsnamen als Reihentitel. Dafür fehlen belastbare
Gegenproben. Bei einer Fehlentscheidung würde ein korrektes Venue beschädigt, um einen kosmetischen
Anhang zu entfernen. Für eine spätere Umsetzung braucht es eine Liste eindeutig belegter
Tail-Muster mit Gegenproben.

**Typfelder.**
- Thesis, Report, Patent und arXiv werden aus dem gedruckten Tail bzw. dem Titellabel typisiert.
  Bestehende spezifische `type`-Werte bleiben, ein Konflikt landet in `review`.
- Institution einer Thesis oder eines Reports wird nur ein Segment mit Institutionswort (z. B.
  „Univ.“, „Institut“, „Office“, „Amt“). Ein gedrucktes Journal oder Proceedings-Venue, ein Verlag,
  ein Ort oder unklarer Text vor dem Report-Marker wird nicht zur Institution; der Report bleibt
  typisiert, das gelesene Venue bleibt in diesem Fall stehen.
- Bei einem Datenbanktreffer „Thesis gegen Zeitschriftenartikel“ entsteht ein Prüfhinweis statt
  einer automatischen Korrektur.

## Updatelog: Gegenreview zu #35

Offline mit synthetischen Zitaten geprüft; Rohtexte und gespeicherte Prüfergebnisse bleiben unverändert.
Der unveröffentlichte Cache-Stand bleibt `refparse-v15`.

- `7aaba8ce`: Ein arXiv-Jahr braucht eine Grenze nach der vollständigen ID und Version.
- `c9d88401`: Spezifischen Thesis-Typ auch bei vorhandenem Grad prüfen; Diplom und Bachelor
  sind weiterhin zulässige `mastersthesis`-Varianten.
- `f61810fd`: Separat gedrucktes Issue auch bei gleichem Wert wie die Reportnummer erhalten.
  Textausgaben zeigen beide; BibTeX verwendet `number` einmal für die Reportnummer.
- `a747f085`: Typdetails in ReferenceCard und Exporten aus einem einzigen Snapshot:
  `cited_metadata`, sonst `original_reference`, sonst die Legacy-Zeile. Ein leerer
  Snapshot bleibt autoritativ.
- `2ec97b6e`: BibTeX-Import und Re-Export erhalten Reportnummer, Institution und Thesis-Grad.
  `article.number` bleibt das Issue.
- Nachträge aus isoliertem Review: `0df1ce8a` – der Regex-Fallback liest kein Jahr aus den
  Ziffern einer arXiv-ID (z. B. nicht aus `arXiv:1401.2025.`); die dafür gewählte Sperre für jeden
  Eintrag mit `arXiv:` hat die Nachprüfung ersetzt (siehe unten). `f4b9e97b` – BibTeX
  reserviert `number` bei Reports für die Reportnummer und schreibt ein Issue als `issue`, auch
  ohne Reportnummer; der Import liest beides getrennt.
  Ein RIS-Commit liest `publication_type` aus demselben zitierten Snapshot.
- Nachprüfung der Commits `7aaba8ce` bis `3d5a8017`, Folgecommits:
  - `203929b7`, `a4125723`: Die Sperre aus `0df1ce8a` verlor Jahre, die getrennt von der ID
    gedruckt sind („(2025)“ nach den Autoren, ein Jahr im Venue, ein Jahr vor `[Online]` oder DOI),
    und brach `test_parse_no_space_after_period`. Der Fallback überspringt jetzt nur das ID-Token
    selbst (Label `arXiv:`, `arxiv.org`-Link, arXiv-DOI) mit den direkt angeklebten ID-Zeichen.
    Getrennt gedruckte Jahre liest er wie vor #35, auch nach einer fehlerhaften ID
    (`arXiv:2501.012345, 2025.`). Die Tail-Regel für LLM-Zeilen bleibt strenger.
  - `faddf2ec`: Ein BibTeX-Report oder eine BibTeX-Thesis mit arXiv-Link behält `type=arxiv`, weil
    Prefetch, lokale ID-Suche und ID-Prüfung nur für diesen Typ laufen. Institution, Reportnummer
    und Grad werden trotzdem übernommen; der Re-Export schreibt sie für solche Einträge wie zuvor nicht.
  - `217e22b5`: Ein geparstes Issue gleich der Reportnummer bleibt nur, wenn die Quelle genau
    diesen Wert als Issue druckt. Bei „Tech. Rep. 31, no. 4“ wird die wiederholte 31 wie vor #35
    entfernt; das gedruckte Issue 4 steht im Prüfhinweis.
- Bekannte Grenzen aus der Nachprüfung, nicht behoben:
  - Gespeicherte Zeilen mit `issue` gleich `report_number` aus Ständen vor `5d71b972` zeigen in
    Textexporten jetzt beide Angaben, weil die Unterdrückung im Export entfallen ist.
  - `issue` ist kein Standardfeld von `@techreport`. Gängige Stile ignorieren es; der Wert bleibt
    in der Datei und im Re-Import erhalten.
  - Regex-Fallback, unverändert gegenüber vor #35: `arXiv 1706.03762` ohne Doppelpunkt und eine
    Jahreszahl im Titel werden als Jahr gelesen, wenn der Eintrag kein Jahr druckt.
  - BibTeX-Import: Ein gedruckter `type`, der dem Eintragstyp widerspricht (`@phdthesis` mit
    „Master's thesis“), wird ohne Prüfhinweis ignoriert. biblatex-Einträge `@thesis` und `@report`
    liest der Parser wie bisher gar nicht.
- **BibTeX-Escapes behoben (18.12.).** Der Import liest maskierte Zeichen (`\&`, `\%`, `\#`, `\_`, `\$`,
  `\{`, `\}`, `\textbackslash{}`, `\textasciitilde{}`, `\textasciicircum{}`) in Textfeldern und in der
  Reportnummer als Zeichen. Eine maskierte Klammer zählt nicht mehr als Gruppe; ein unbalanciertes `\{`
  verwirft weder den Eintrag noch den folgenden. Bleibt eine Gruppe so offen (`{C:\docs\}`), gilt
  BibTeX' eigene Zählung ohne Rücksicht auf Backslashes. Autoren, URLs, DOIs und übriges LaTeX (Mathematik,
  Befehle, `\\&`) bleiben wie getippt; `raw_text` bleibt unverändert.
- **L4 behoben (18.12.).** Synthetischer Druck `arXiv:2501.01234` und URL mit `2502.05678`:
  Bisher erhielten der ArXiv-Citation-Checker, das Batch-Prefetch und die Semantic-Scholar-Suche die
  fremde ID aus dem Feld `url`. Der gemeinsame Identifier-Abgleich ersetzt den Link jetzt durch die
  eine gedruckte ID (`https://arxiv.org/abs/2501.01234`, Grund `arxiv_identifier_conflict`); druckt der
  Eintrag mehrere IDs und der Link passt zu keiner, bleibt das Feld leer. Der geparste Link steht weiter
  unter `review.url`, `source_text` bleibt unverändert. Ein im Eintrag selbst gedruckter Link gilt nicht
  als Widerspruch; ebenso wenig eine durch Zeilenumbruch gekürzte gedruckte ID, die der Link ergänzt,
  oder eine alte ID mit und ohne Subject-Class (`math.GT/0309136` = `math/0309136`). Auch `/html/`-Links
  werden geprüft. Cache bleibt `refparse-v15` (unveröffentlicht).
- **U5 bleibt offen.** Synthetisches `Daten-\nund Prozessmodelle` wird im Regex-Titel zu
  „Datenund Prozessmodelle“; der ungebrochene Ergänzungsstrich und der Fall „Ein- und Ausgabe“ bleiben
  erhalten. Ein ausnahmsloses Behalten vor „und“ würde aber auch echte Trennungen wie
  `Bef-\nund` beschädigen. Kein Fix ohne stärkere Evidenz aus dem Kontext oder Dokument.

## Grenzen

- Offen (Review-Befund): Bei der LLM-Zuordnung matcht eine LLM-Zeile, die ein umbrochenes
  echtes Kompositum zusammenzieht („cost-\nbenefit“ → „costbenefit“), weiterhin die gedruckte Zeile.
  Ohne Dokumentvokabular in der Zuordnung lässt sich das nicht von einer Silbentrennung
  („tempera-\ntures“) unterscheiden. Eine Lösung braucht Vokabular-Evidenz in der Zuordnung
  (Entwurfsentscheidung).
- Kein Live-Verifikationslauf und kein GROBID-Lauf im Rahmen dieser Messung.
- RIS-Tags `M1`/`M3` für Report-/Patentnummer und Thesis-Typ sind nicht in Zotero/EndNote
  importgeprüft.
- Unquotierte Thesis-Zitate ohne erkennbaren Titel bleiben wie bisher.
