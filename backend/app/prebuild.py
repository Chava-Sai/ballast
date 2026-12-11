"""Build the demo corpus's search index at image-build time.

    python -m app.prebuild

Run inside the image (same settings and paths as at runtime). On a cold start the container then
finds every document unchanged (same content hash) and skips re-embedding, so startup only loads
the models: the hosted demo's cold start drops from ~20 s to a few seconds.
"""

from __future__ import annotations

import asyncio

from app.config import get_settings
from app.container import Container


async def main() -> None:
    settings = get_settings()
    container = await Container.create(settings)
    try:
        reports = await container.ingestor.seed(settings.corpus_dir)
        chunks = sum(r.chunks_total for r in reports)
        print(f"prebuilt index: {len(reports)} documents, {chunks} chunks")
    finally:
        await container.close()


if __name__ == "__main__":
    asyncio.run(main())
