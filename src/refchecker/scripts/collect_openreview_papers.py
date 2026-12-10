"""Collect a venue paper list for reproducible reference-check evaluations."""

import argparse
import os


def prepare_openreview_paper_specs(venue_spec, output_dir='output', status='accepted', output_path=None):
    """Fetch OpenReview conference papers for a shorthand and persist the generated list."""
    from refchecker.checkers.openreview_checker import OpenReviewReferenceChecker

    checker = OpenReviewReferenceChecker()
    venue_info = checker.get_conference_metadata(venue_spec)
    papers = checker.list_conference_papers(venue_spec, status=status)
    if not papers:
        raise ValueError(f"No {status} OpenReview papers found for {venue_info['display_name']}")

    paper_specs = []
    for paper in papers:
        paper_url = (paper.get('forum_url') or '').strip()
        if paper_url:
            paper_specs.append(paper_url)

    if not paper_specs:
        raise ValueError(f"OpenReview returned {status} papers for {venue_info['display_name']}, but none included a forum URL")

    if output_path:
        list_path = output_path
        output_parent = os.path.dirname(list_path)
        if output_parent:
            os.makedirs(output_parent, exist_ok=True)
    else:
        os.makedirs(output_dir, exist_ok=True)
        list_path = os.path.join(output_dir, f"openreview_{venue_info['slug']}_{status}.txt")

    with open(list_path, 'w', encoding='utf-8', newline='\n') as handle:
        handle.write('\n'.join(paper_specs) + '\n')

    return paper_specs, list_path, venue_info


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("venue", help="Venue shorthand, e.g. iclr2024")
    parser.add_argument("--status", choices=["accepted", "submitted"], default="accepted")
    parser.add_argument("--output", help="Path for the generated paper list")
    args = parser.parse_args(argv)

    try:
        papers, path, venue = prepare_openreview_paper_specs(
            args.venue, status=args.status, output_path=args.output
        )
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Error: {exc}\n")

    print(f"Fetched {len(papers)} {args.status} OpenReview papers for {venue['display_name']} into {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
