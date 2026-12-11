import json
import unittest
from unittest.mock import Mock, patch

from scrapers.adobe import fetch_jobs, _is_sorted_search_response, _parse_search_response


def search_response(key='eagerLoadRefineSearch', sort='Most recent'):
    return Mock(url='https://careers.adobe.com/widgets',
                request=Mock(method='POST', post_data=json.dumps({'ddoKey': key, 'sortBy': sort})))


class AdobeTests(unittest.TestCase):
    def test_wait_matches_only_the_sorted_job_search_not_other_widgets(self):
        self.assertTrue(_is_sorted_search_response(search_response()))
        for response in (search_response('canvasGetWidgetTranslations'),
                         search_response('eagerLoadRefineSearchSession'),
                         search_response(sort='')):
            self.assertFalse(_is_sorted_search_response(response))
        invalid = search_response()
        invalid.request.post_data = 'not-json'
        self.assertFalse(_is_sorted_search_response(invalid))

    def test_missing_results_are_distinct_from_an_explicit_empty_search(self):
        self.assertEqual(_parse_search_response({'eagerLoadRefineSearch': {'data': {'jobs': []}}}), {'jobs': []})
        for payload in ({}, [], {'eagerLoadRefineSearch': {'data': {}}}):
            with self.assertRaisesRegex(RuntimeError, 'search'):
                _parse_search_response(payload)

    @patch('scrapers.adobe.sync_playwright')
    @patch('builtins.print')
    def test_response_body_is_read_before_browser_closes(self, printer, playwright):
        browser = playwright.return_value.__enter__.return_value.chromium.launch.return_value
        page = browser.new_context.return_value.new_page.return_value
        response = Mock(status=200)
        events = []
        response.json.side_effect = lambda: events.append('read') or {'eagerLoadRefineSearch': {'data': {'jobs': [
            {'jobId': 'R123', 'title': 'Program Manager', 'location': 'San Jose', 'applyUrl': 'https://example.com/apply'}]}}}
        browser.close.side_effect = lambda: events.append('close')
        page.expect_response.return_value.__enter__.return_value.value = response
        page.eval_on_selector_all.return_value = ['https://careers.adobe.com/us/en/job/R123/program-manager']
        jobs = fetch_jobs()
        self.assertEqual(events, ['read', 'close'])
        self.assertEqual(jobs[0]['id'], 'R123')
        self.assertEqual(jobs[0]['url'], 'https://careers.adobe.com/us/en/job/R123/program-manager')
        page.on.assert_not_called()

    @patch('scrapers.adobe.sync_playwright')
    @patch('builtins.print')
    def test_browser_is_closed_when_search_response_is_invalid(self, printer, playwright):
        browser = playwright.return_value.__enter__.return_value.chromium.launch.return_value
        page = browser.new_context.return_value.new_page.return_value
        response = Mock(status=200, json=Mock(return_value={}))
        page.expect_response.return_value.__enter__.return_value.value = response
        with self.assertRaisesRegex(RuntimeError, 'search results'):
            fetch_jobs()
        browser.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
