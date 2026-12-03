"""TEMPORARY: save WebUI backend scan logs in backend-logs; remove when requested.

This is backend diagnostic output only; CLI/bulk keep their existing output.
"""

import logging
from datetime import datetime
from pathlib import Path
from typing import Optional


logger = logging.getLogger(__name__)


def start_scan_log(
    check_id: int, paper_source: str, source_type: str
) -> Optional[logging.FileHandler]:
    """Keep every emitted log record, including records from verification workers."""
    try:
        directory = Path(__file__).resolve().parent.parent / "backend-logs"
        directory.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        path = directory / f"refchecker_scan_{check_id}_{timestamp}.txt"
        handler = logging.FileHandler(path, mode="x", encoding="utf-8")
        handler.setFormatter(logging.Formatter(
            "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
        ))
        logging.getLogger().addHandler(handler)
        try:
            from refchecker.utils import provider_diagnostics
            provider_diagnostics.reset()
        except Exception:  # diagnostics only
            pass
        logger.info("Saving backend logs for check %s to %s", check_id, path)
        logger.info("Scan source (%s): %s", source_type, paper_source)
        logger.info(
            "Capturing backend logs during this scan; concurrent scans may appear here."
        )
        return handler
    except OSError:
        logger.warning("Could not save scan logs in backend-logs", exc_info=True)
        return None


def finish_scan_log(handler: Optional[logging.FileHandler]) -> None:
    if handler is not None:
        try:
            try:
                from refchecker.utils import provider_diagnostics
                provider_diagnostics.log_summary(logger)
            except Exception:  # diagnostics only
                logger.debug("Could not write the provider summary", exc_info=True)
            logger.info("Finished backend log capture: %s", handler.baseFilename)
        finally:
            logging.getLogger().removeHandler(handler)
            try:
                handler.close()
            except OSError:
                logger.warning("Could not close scan log file", exc_info=True)
