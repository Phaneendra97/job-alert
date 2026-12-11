import unittest
from unittest.mock import Mock, patch

from scrapers.linkedin import fetch_linkedin_jobs, LinkedInSearchSkipped


class LinkedInTests(unittest.TestCase):
    @patch('scrapers.linkedin.sync_playwright')
    def test_access_blocks_are_skipped_but_server_errors_still_fail(self, playwright):
        browser = playwright.return_value.__enter__.return_value.chromium.launch.return_value
        page = browser.new_context.return_value.new_page.return_value
        for status in (403, 429, 999, 503):
            with self.subTest(status=status):
                page.url = 'https://www.linkedin.com/jobs/search/'
                page.goto.return_value = Mock(status=status)
                if status == 503:
                    with self.assertRaises(RuntimeError) as error:
                        fetch_linkedin_jobs(page.url, 'linkedin_program_manager')
                    self.assertNotIsInstance(error.exception, LinkedInSearchSkipped)
                else:
                    with self.assertRaises(LinkedInSearchSkipped):
                        fetch_linkedin_jobs(page.url, 'linkedin_program_manager')

    @patch('scrapers.linkedin.sync_playwright')
    def test_successful_http_response_redirecting_to_login_is_skipped(self, playwright):
        browser = playwright.return_value.__enter__.return_value.chromium.launch.return_value
        page = browser.new_context.return_value.new_page.return_value
        page.url = 'https://www.linkedin.com/login'
        page.goto.return_value = Mock(status=200)
        with self.assertRaises(LinkedInSearchSkipped):
            fetch_linkedin_jobs('https://www.linkedin.com/jobs/search/', 'linkedin_program_manager')


if __name__ == '__main__':
    unittest.main()
