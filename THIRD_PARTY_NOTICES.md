# Third-party notices

SourceVerifier's own code is MIT-licensed. This notice covers the PDF and font
components and selected other shipped or build dependencies; it is not an SBOM.

| Component | License and attribution |
| --- | --- |
| ReportLab | BSD-3-Clause, ReportLab Inc. The package license and Bitstream Vera font license are included with ReportLab. SourceVerifier's Docker and desktop builds omit ReportLab's unused GPL-licensed DarkGarden sample font. An upstream ReportLab wheel installed with pip may still contain it. |
| pypdfium2 and PDFium | pypdfium2 is dual-licensed under BSD-3-Clause or Apache-2.0; the bundled native PDFium library is BSD-3-Clause and incorporates components under additional licenses. See the wheel's `.dist-info/licenses` (including `BUILD_LICENSES`), kept with the distributed runtime. |
| pypdf, RapidFuzz, Pillow | BSD-3-Clause, MIT and MIT-CMU respectively. See each package's license for copyright notices; Pillow's platform wheels can also ship separately licensed libraries. |
| DejaVu Sans (regular and bold, 2.37) | Bitstream Vera font license; DejaVu changes are public domain. The unmodified fonts are from Debian's `fonts-dejavu-core 2.37-6` package. The license and authors are in [backend/report_fonts](backend/report_fonts/). |
| Droid Sans Fallback | Apache-2.0, © Google Corp. and the Android Open Source Project. The unmodified Hangul-capable `DroidSansFallback.ttf` is from Debian's [`fonts-droid-fallback 1:8.1.0r7-1~1.gbp36536b`](https://deb.debian.org/debian/pool/main/f/fonts-android/fonts-droid-fallback_8.1.0r7-1~1.gbp36536b_all.deb). See the [copyright and license](backend/report_fonts/DroidSansFallback-NOTICE.txt). |
| IBM Plex Sans and Serif | SIL Open Font License 1.1, © 2017 IBM Corp. with reserved font name Plex. The full [font license](web-ui/public/IBM-Plex-OFL.txt) is copied into the built web app. |
| tqdm and optional pikepdf | MPL-2.0 AND MIT, and MPL-2.0 respectively. See the distributions' licenses, including pikepdf's notices for bundled native libraries. pikepdf is declared in the full requirements, not the standard Docker or desktop dependency sets. |
| axe-core, @axe-core/playwright and lightningcss | MPL-2.0; development/test/build tools in the npm lockfile, not shipped as tools in the runtime image. |

**Known strong-copyleft transitive dependency:** `acl-anthology` (Apache-2.0)
requires `python-slugify[unidecode]`, which requires Unidecode (GPL-2.0-or-later).
The supported upstream ACL Anthology versions cannot be resolved without this
extra; the normal installations therefore still include Unidecode. SourceVerifier
does not import it directly. The separate `text-unidecode` dependency is available
under the Artistic License as an alternative to GPL. Changing slugify's extras
or ACL Anthology's data access requires an upstream change or an explicit
replacement decision. Do not remove the required dependency from an installed
environment as a substitute for solving it.

The report fonts cover Latin (including Vietnamese), Greek, Cyrillic, common
report symbols, and many Chinese, Japanese and Korean characters. Droid Sans
Fallback is used only where DejaVu Sans lacks coverage. Uncovered characters
(including Thai, Devanagari, and many emoji and supplementary symbols) appear as
`�`. Arabic and Hebrew letters are printed from left to right, and Arabic letters
are not joined, so these scripts are not readable as running text. Use HTML
where full script support is needed. Missing Droid Sans Fallback limits coverage
but does not disable PDF export; missing either DejaVu Sans face disables PDF
export only.
