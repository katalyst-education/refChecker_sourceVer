"""A local title index over the ACL Anthology's metadata.

The Anthology's website search is Google Custom Search, drawn by the browser:
a program that downloads the search page receives no results. The Anthology
publishes its metadata as XML files instead (see ``acl_anthology_reader``). This
module downloads them once (about 70 MB), stores a compact title index, and
answers title lookups from memory. No request is sent per reference. The ``git``
folder of earlier versions is only read when there is no index and no network;
it can be deleted.

Environment:
    REFCHECKER_ACL_ANTHOLOGY_DIR           where the index lives
    REFCHECKER_ACL_ANTHOLOGY_REFRESH_DAYS  age after which the data is updated (default 7)
"""
from __future__ import annotations

import json
import logging
import os
import re
import tarfile
import tempfile
import threading
import time
import unicodedata
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional

from refchecker.utils import acl_anthology_reader

logger = logging.getLogger(__name__)

DIR_ENV = 'REFCHECKER_ACL_ANTHOLOGY_DIR'
REFRESH_ENV = 'REFCHECKER_ACL_ANTHOLOGY_REFRESH_DAYS'
INDEX_FILE = 'refchecker-title-index.json'
INDEX_FORMAT = 1
DEFAULT_REFRESH_DAYS = 7.0
# After a failed load, wait this long before trying again: otherwise every
# reference of a scan would retry a download that just failed.
RETRY_AFTER_SECONDS = 600.0
_FIELDS = ('id', 'title', 'authors', 'year', 'venue', 'url', 'doi')


class AnthologyUnavailable(RuntimeError):
    """The Anthology data cannot be used: the download failed and there is no copy."""


def title_words(text: Any) -> List[str]:
    """Lower-case words of a title, accents folded, punctuation dropped."""
    folded = unicodedata.normalize('NFKD', str(text or ''))
    folded = ''.join(char for char in folded if not unicodedata.combining(char)).casefold()
    return re.findall(r'[a-z0-9]+', folded)


def data_directory() -> Path:
    configured = os.environ.get(DIR_ENV)
    if configured:
        return Path(configured)
    try:
        from platformdirs import user_data_dir
        return Path(user_data_dir('refchecker', appauthor=False)) / 'acl-anthology'
    except Exception:
        return Path.home() / '.refchecker' / 'acl-anthology'


def _refresh_seconds() -> float:
    try:
        return max(0.0, float(os.environ.get(REFRESH_ENV, ''))) * 86400
    except ValueError:
        return DEFAULT_REFRESH_DAYS * 86400


def _downloaded_records(directory: Path) -> List[List[Any]]:
    """Every paper of the current Anthology data. Raises AnthologyUnavailable."""
    try:
        with tempfile.TemporaryFile(dir=directory) as archive:
            acl_anthology_reader.download_archive(archive)
            return acl_anthology_reader.read_archive(archive)
    except (OSError, EOFError, ValueError, tarfile.TarError, zlib.error) as exc:
        raise AnthologyUnavailable(f'the Anthology data could not be downloaded: {exc}') from exc


def _checkout_records(directory: Path) -> List[List[Any]]:
    """Every paper of the Git checkout that earlier versions kept. Raises AnthologyUnavailable."""
    try:
        return acl_anthology_reader.read_checkout(directory / 'git')
    except (OSError, ValueError) as exc:
        raise AnthologyUnavailable(f'there is no usable earlier copy: {exc}') from exc


class AnthologyIndex:
    """Title lookup over all Anthology papers, held in memory."""

    _instance: Optional['AnthologyIndex'] = None
    _failure: Optional[tuple] = None  # (time, message)
    _lock = threading.Lock()

    def __init__(self, records: List[List[Any]]):
        self.records = records
        self._by_title: Dict[str, List[int]] = {}
        self._by_word: Dict[str, List[int]] = {}
        for position, record in enumerate(records):
            words = title_words(record[1])
            if not words:
                continue
            self._by_title.setdefault(' '.join(words), []).append(position)
            for word in set(words):
                self._by_word.setdefault(word, []).append(position)

    def __len__(self) -> int:
        return len(self.records)

    # --- loading ---------------------------------------------------------------------

    @classmethod
    def get(cls) -> 'AnthologyIndex':
        """The shared index; built on first use. Raises AnthologyUnavailable."""
        if cls._instance is not None:
            return cls._instance
        with cls._lock:
            if cls._instance is not None:
                return cls._instance
            if cls._failure and time.monotonic() - cls._failure[0] < RETRY_AFTER_SECONDS:
                raise AnthologyUnavailable(cls._failure[1])
            try:
                cls._instance = cls._load(data_directory())
                cls._failure = None
            except AnthologyUnavailable as exc:
                cls._failure = (time.monotonic(), str(exc))
                logger.warning('ACL Anthology is unavailable: %s', exc)
                raise
            return cls._instance

    @classmethod
    def reset(cls) -> None:
        with cls._lock:
            cls._instance = None
            cls._failure = None

    @classmethod
    def _read_index_file(cls, path: Path) -> Optional[List[List[Any]]]:
        try:
            payload = json.loads(path.read_text(encoding='utf-8'))
            if payload.get('format') == INDEX_FORMAT and isinstance(payload.get('papers'), list):
                return payload['papers']
        except (OSError, ValueError):
            pass
        return None

    @classmethod
    def _load(cls, directory: Path) -> 'AnthologyIndex':
        index_path = directory / INDEX_FILE
        stored = cls._read_index_file(index_path) if index_path.is_file() else None
        fresh = stored is not None and time.time() - index_path.stat().st_mtime < _refresh_seconds()
        if fresh:
            logger.info('ACL Anthology: loaded %d papers from %s', len(stored), index_path)
            return cls(stored)
        started = time.monotonic()
        logger.info('ACL Anthology: %s the metadata in %s (about 70 MB)',
                    'updating' if stored is not None else 'downloading', directory)
        try:
            directory.mkdir(parents=True, exist_ok=True)
            records = _downloaded_records(directory)
            if stored and len(records) < 0.9 * len(stored):  # The Anthology grows.
                raise AnthologyUnavailable(f'it has only {len(records)} papers instead of {len(stored)}')
        except AnthologyUnavailable as exc:
            if stored is not None:
                logger.warning('ACL Anthology: update failed (%s); using the index of %s', exc,
                               time.strftime('%Y-%m-%d', time.localtime(index_path.stat().st_mtime)))
                return cls(stored)
            try:
                records = _checkout_records(directory)
            except AnthologyUnavailable:
                raise exc
            logger.warning('ACL Anthology: %s; using the existing copy', exc)
        except OSError as exc:
            raise AnthologyUnavailable(f'the data directory {directory} cannot be used: {exc}') from exc
        try:
            temporary = index_path.with_suffix('.tmp')
            temporary.write_text(json.dumps({'format': INDEX_FORMAT, 'papers': records}, ensure_ascii=False),
                                 encoding='utf-8')
            os.replace(temporary, index_path)
        except OSError as exc:
            logger.warning('ACL Anthology: the index could not be saved (%s)', exc)
        logger.info('ACL Anthology: indexed %d papers in %.0f s', len(records), time.monotonic() - started)
        return cls(records)

    # --- lookup ----------------------------------------------------------------------

    def search(self, title: str, limit: int = 5) -> List[Dict[str, Any]]:
        """Papers whose title is closest to ``title``, best first."""
        words = title_words(title)
        if not words:
            return []
        query = set(words)
        candidates = set(self._by_title.get(' '.join(words), ()))
        # A title that agrees in 85 % of its words can miss a few of the query's
        # words, so the rarest few are looked up, not only the rarest one.
        known = sorted((word for word in query if word in self._by_word), key=lambda w: len(self._by_word[w]))
        for word in known[: max(2, len(query) // 6 + 2)]:
            postings = self._by_word[word]
            if len(postings) <= 20000:
                candidates.update(postings)
        scored = []
        for position in candidates:
            other = set(title_words(self.records[position][1]))
            score = len(query & other) / len(query | other)
            if score >= 0.5:
                scored.append((score, position))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [dict(zip(_FIELDS, self.records[position]), score=round(score, 3))
                for score, position in scored[:limit]]


if __name__ == '__main__':  # python -m refchecker.utils.acl_anthology_index
    # Downloads or updates the data ahead of a scan, so the first reference
    # that needs the Anthology does not wait for it.
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    try:
        print(f'ACL Anthology index ready: {len(AnthologyIndex.get())} papers in {data_directory()}')
    except AnthologyUnavailable as error:
        raise SystemExit(f'ACL Anthology is unavailable: {error}')
