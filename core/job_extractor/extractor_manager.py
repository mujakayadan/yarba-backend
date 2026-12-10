import asyncio
import logging
from urllib.parse import urlparse

from core.models.job_extractor import JobDetails
from core.utils.url import url_has_domain

from .extractors.generic_extractor import GenericExtractor
from .extractors.linkedin_extractor import LinkedInExtractor
from .url_utils import job_posting_url_for_extraction, validate_safe_external_url

# Configure basic logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

logger = logging.getLogger(__name__)


class ExtractorManager:
    """Manages different extractors for various job sites.
    This class is the main entry point for extracting job data from a URL.

    The extraction strategy is:
    1. LinkedIn URLs use the specialized LinkedInExtractor
    2. All other URLs use GenericExtractor (optimized with domain-specific selectors)
    """

    def __init__(
        self,
        headless: bool = True,
        fast_mode: bool = False,
    ):
        """Initialize the ExtractorManager.

        Args:
            headless: Whether to run browsers in headless mode.
            fast_mode: Whether to use faster scraping settings (shorter timeouts).
        """
        self.headless = headless
        self.fast_mode = fast_mode

        # Initialize extractors
        self.linkedin_extractor = LinkedInExtractor(headless=self.headless)
        self.generic_extractor = GenericExtractor(
            headless=self.headless, fast_mode=self.fast_mode
        )

    async def extract(self, job_url: str) -> JobDetails | None:
        """Extract job description from a URL, handling different job sites.

        Args:
            job_url: URL of the job posting.

        Returns:
            JobDetails object with extracted content, or None if extraction fails.
        """
        await asyncio.to_thread(validate_safe_external_url, job_url)
        parsed_url = urlparse(job_url)
        domain = (parsed_url.hostname or "").lower()
        extraction_url = job_posting_url_for_extraction(job_url)
        if extraction_url != job_url:
            await asyncio.to_thread(validate_safe_external_url, extraction_url)
            logger.info("Normalized extraction URL: %s -> %s", job_url, extraction_url)

        logger.info(f"Received job URL: {job_url} (Domain: {domain})")

        # LinkedIn gets special handling due to its specific requirements
        if url_has_domain(job_url, "linkedin.com"):
            logger.info("LinkedIn URL detected. Using LinkedInExtractor...")
            result = await self.linkedin_extractor.scrape_job_posting(job_url)
            if result and result.description:
                return result
            logger.warning(
                "LinkedInExtractor failed for %s; trying GenericExtractor fallback...",
                job_url,
            )

        # For all other domains, use GenericExtractor as the primary extractor
        logger.info(
            f"Using GenericExtractor as primary extractor for domain: {domain}..."
        )
        try:
            result = await self.generic_extractor.scrape_job_posting(extraction_url)
            if result:
                logger.info(f"GenericExtractor successfully extracted from {domain}")
                return result
            else:
                logger.warning(f"GenericExtractor failed for {domain}")

        except Exception as e:
            logger.error(f"GenericExtractor error for {domain}: {e}")

        logger.error(f"All extraction methods failed for {domain}")
        return None
