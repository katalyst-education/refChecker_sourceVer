"""Version stamp for the reference-checking logic.

The WebUI caches whole verification results in the ``verified_reference_identity``
table and replays them for any reference it has seen before. That cache is keyed
purely on the reference's *identity* (DOI / arXiv ID / title+year), so it has no
way to notice that the code which produced the stored verdict has since been
fixed. The practical effect is that a bug fix never reaches a reference anyone
has already checked — the stale verdict is replayed forever, and even the
"Re-verify" button replays it.

Bumping this constant invalidates every cached verdict produced by older logic.
Entries are not deleted (the Seen References library keeps showing them); they
simply stop being used to short-circuit verification, so the next check
re-verifies the reference and overwrites the row with a current result.

**Bump this whenever a change alters the verdict, errors, warnings or severity
that checking can produce for an unchanged reference.** Do not bump it for
presentation-only changes, performance work, or new fields that don't affect
existing verdicts — the cache saves a great deal of network and LLM traffic, so
invalidate it deliberately rather than routinely.

History:
    1 - implicit; every result written before the stamp existed.
    2 - missing venue downgraded from error to warning; author lists that
        differ only in order accepted; citation tail no longer stored as the
        venue; a blocked URL no longer reported as a content mismatch.
    3 - post-parse field fixups now run on the WebUI path too. They were only
        ever applied by the CLI/bulk wrapper, so WebUI verdicts were produced
        against uncorrected venue/title/author fields.
    4 - the cached-verification (fuzzy Seen-Refs hit) path now compares titles
        with the shared scorer and the shared acceptance threshold instead of a
        private token-Jaccard with its own cut-offs, so a reference is judged
        the same whether it was verified fresh or replayed from cache.
    5 - optional Springer Nature publisher metadata is part of the shared
        verification cascade, and BookReview records are no longer accepted as
        title-only matches for the underlying book.
    6 - Springer Nature title fallback uses Basic-plan-compatible general-text
        phrases instead of Premium-only title/name constraints.
    7 - authentication interstitials are reported as access-required instead
        of being compared with cited title/author metadata, and authenticated
        browser retries use the same shared webpage verifier.
    8 - inaccessible scholarly URLs are unverified and authentication
        findings survive the database search fallback.
   11 - inspect access screens before trusting redirected HTML or PDF responses.
   12 - verify structured journal locators during Crossref search fallback.
   13 - compare the cited book edition and its publication dates.
   14 - preserve cited publication/preprint versions and guard cached verdicts.
   15 - accept years confirmed by the arXiv submission history.
   16 - verify DataCite DOIs and recognize Unicode author-list ellipses.
   17 - preserve bare numeric BibTeX fields; explicit cited years must not
        disappear or be replaced by an inferred preprint year.
   18 - report a known arXiv copy as preprint evidence when the publication DOI is unverified.
   19 - preserve specific webpage transport and HTTP failure reasons across checking paths.
   20 - preserve nested quoted titles and literal author accents during citation extraction.
   21 - validate extracted citation fields against bibliography sources in every extraction mode.
   22 - recover journal-coordinate matches across author/year errors and audit publication coordinates.
   23 - compare edition, publisher, and series fields with manifestation-safe corrections.
   24 - preserve contributor roles when comparing authors and proposing corrections.
   25 - report complete author-list differences and preserve author-list uncertainty.
   26 - enforce candidate identity across routes, fingerprint complete cited inputs,
        and share supported correction patches across application and exports.
   27 - validate unfinished citations, parse unquoted books, and compare chapters
        with their containing book and edition evidence.
   28 - preserve printed chapter fields, contributor identities and identifier
        aliases, and enforce supported corrections through edits and exports.
   29 - reconcile encoded identifiers and native provider contributors, retain
        chapter evidence, and guard correction aliases and browser exports.
   30 - distinguish institutional report citations from individual credits and
        confirm institutional authorship from the report's recommended citation.
   31 - keep exact-title records across a wrong year and one-letter spelling
        variants, name the work at cited journal coordinates, require a shared
        author for catalogue title-segment matches, tolerate combined volumes
        and adjacent edition years, repair PDF-glued citation text, and never
        cache or accept an empty provider answer as "not found".
   32 - select the matched record in a fixed source order (registries first
        for articles, catalogues first for books) instead of arrival order.
   33 - let catalogues decide early exits for books, and search Crossref
        without its field list when Crossref rejects that list.
   34 - reject a journal article or review as the match for a cited book,
        note a lone database's different spelling of an author instead of
        reporting an error, ask subject databases only when the general ones
        found nothing, and ask Crossref by DOI once the work is identified.
   35 - treat a reference whose venue is only a publishing house as a book
        when choosing between databases, stop asking Crossref for a field
        its search does not offer, send every Semantic Scholar request
        through one queue, and skip its follow-up searches once two other
        databases agree on the work.
   36 - space every Semantic Scholar request by the configured delay without
        the pause for all callers that stalled a check under 35, send the
        card-detail and publication-year lookups with the check's key through
        the same queue, and ask Semantic Scholar only when the other
        databases do not verify a reference cleanly with at least two matches.
   37 - accept a cited venue that differs from the record only by a
        volume/issue tail, a proceedings wrapper, edition year or acronym, a
        'Vol. N CCIS/LNCS' series label, an LNAI/LNBI subseries of LNCS or a
        named publishing house; replay cached matches with the same strict
        venue comparison as the fresh Crossref check; and keep a
        parsed title instead of a volume fragment after an organisation name
        inside a venue was read as part of the author list.
   38 - keep all deposited Crossref container titles and accept a citation
        that names both its proceedings and its series.
   39 - do not store the DOI, arXiv ID or PubMed ID of an earlier match as
        the identifier of the citation when a new search finds another work.
   40 - check a chapter or paper cited with the DOI of its book or
        proceedings against its own record instead of the editors, keep a DOI
        finding unless an ISBN or DOI proves that it belongs to that book,
        report it as unverified when only the book is found, and repair
        OpenAlex author names whose UTF-8 was read as Latin-1.
   41 - accept a volume of CCIS, LNCS, LNAI or LNBI in the cited venue also
        without 'Vol.' ('2694 CCIS') and after the name of its own series, and
        mark a match without a common author for a cited web page of an
        organization as possibly another work.
"""

VERIFICATION_LOGIC_VERSION = 41

__all__ = ["VERIFICATION_LOGIC_VERSION"]
