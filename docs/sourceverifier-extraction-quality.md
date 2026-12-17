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
