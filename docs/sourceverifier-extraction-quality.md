# SourceVerifier: Extraktionsqualität nummerierter PDF-Bibliografien

Stand des Branches `fix/sourceverifier-extraction-quality` (gestapelt auf `feat/sourceverifier-carbon`).
Cache-Version: `refparse-v15` (v14 trug Zwischenstände dieses Branches und wird nicht mehr gelesen).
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
- Nachträge aus isoliertem Review: `0df1ce8a` – der Regex-Fallback liest nach `arXiv:` kein
  Jahr außerhalb der Tail-Regel (z. B. nicht aus `arXiv:1401.2025.`); `f4b9e97b` – BibTeX
  reserviert `number` bei Reports für die Reportnummer und schreibt ein Issue als `issue`, auch
  ohne Reportnummer; der Import liest beides getrennt.
  Ein RIS-Commit liest `publication_type` aus demselben zitierten Snapshot.
- **BibTeX-Escapes bleiben offen** (strikter `xfail`): Der Import behält LaTeX-Quelltext in allen
  Feldern, auch in Titel und Journal (`\&` bleibt `\&`). Ein maskiertes unbalanciertes `\{` ist kein
  gültiges BibTeX und verwirft den Eintrag. Ein Fix gehört in einen gemeinsamen Decoder für alle Felder
  und betrifft auch den Titelabgleich.
- **L4 bleibt offen.** Synthetischer Druck `arXiv:2501.01234` und URL mit `2502.05678`:
  Der Fake-Fetch erhält im regulären ArXiv-Citation-Checker `2502.05678` trotz URL-Prüfhinweis;
  bei geparstem `type=arxiv` erhält das Batch-Prefetch dieselbe falsche ID. Auch die lokale
  und entfernte Semantic-Scholar-Suche leiten IDs aus der URL ab. Die Raw- und Review-Evidenz
  bleibt erhalten. Nur die Typzuweisung oder einen Provider zu ändern, reicht daher nicht. Eine
  gemeinsame Auswahl für Lookup-Ziele muss vom zitierten Link und von der Identitätsprüfung getrennt sein.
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
