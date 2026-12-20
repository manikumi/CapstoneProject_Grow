"""Run the scraper. The code lives in app/scraping/service.py.

Usage: python scripts/scrape_sources.py [documents help schemes] [--limit N] [--refetch]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.scraping.service import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
