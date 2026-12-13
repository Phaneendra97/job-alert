import unittest
from datetime import datetime, timezone
from email.utils import format_datetime
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

from scrapers.nvidia import NVIDIA_URL, _fetch_direct as fetch_jobs, _retry_delay, _fetch_firecrawl
from scrapers.nvidia import fetch_jobs as fetch_with_fallback


def posting(job_id):
    return {"bulletFields": [job_id], "title": "Technical Program Manager",
            "externalPath": f"/job/Santa-Clara/Manager_{job_id}",
            "locationsText": "Santa Clara", "postedOn": "Posted Today"}


class NvidiaTests(unittest.TestCase):
    def setUp(self):
        sleeper = patch('scrapers.nvidia.time.sleep')
        self.sleep = sleeper.start()
        self.addCleanup(sleeper.stop)

    @patch('scrapers.nvidia.requests.Session')
    def test_follows_all_pages_and_preserves_each_saved_filter(self, session_class):
        session = session_class.return_value.__enter__.return_value
        session.post.side_effect = [
            Mock(status_code=200, json=Mock(return_value={"total": 2, "jobPostings": [posting('JR1')]})),
            Mock(status_code=200, json=Mock(return_value={"total": 0, "jobPostings": [posting('JR2')]})),
        ]
        jobs = fetch_jobs()
        self.assertEqual([j['id'] for j in jobs], ['JR1', 'JR2'])
        for offset, call in enumerate(session.post.call_args_list):
            self.assertEqual(call.kwargs['json']['appliedFacets'], parse_qs(urlparse(NVIDIA_URL).query))
            self.assertEqual(call.kwargs['json']['offset'], offset)
        self.assertTrue(jobs[0]['url'].endswith('/job/Santa-Clara/Manager_JR1'))
        self.sleep.assert_called_once_with(3)

    @patch('scrapers.nvidia.requests.Session')
    def test_incomplete_and_repeated_pages_raise_instead_of_returning_partial_jobs(self, session_class):
        session = session_class.return_value.__enter__.return_value
        for final_page in ([], [posting('JR1')]):
            session.post.side_effect = [
                Mock(status_code=200, json=Mock(return_value={"total": 2, "jobPostings": [posting('JR1')]})),
                Mock(status_code=200, json=Mock(return_value={"total": 2, "jobPostings": final_page})),
            ]
            with self.assertRaisesRegex(RuntimeError, 'pagination'):
                fetch_jobs()

    @patch('scrapers.nvidia.requests.Session')
    def test_explicit_empty_results_and_invalid_payload_are_distinct(self, session_class):
        session = session_class.return_value.__enter__.return_value
        session.post.return_value.status_code = 200
        session.post.return_value.json.return_value = {"total": 0, "jobPostings": []}
        self.assertEqual(fetch_jobs(), [])
        session.post.return_value.json.return_value = {"error": "blocked"}
        with self.assertRaisesRegex(RuntimeError, 'invalid'):
            fetch_jobs()

    @patch('scrapers.nvidia.requests.Session')
    def test_retry_resumes_same_page_without_losing_preceding_results(self, session_class):
        session = session_class.return_value.__enter__.return_value
        session.post.side_effect = [
            Mock(status_code=200, json=Mock(return_value={'total': 2, 'jobPostings': [posting('JR1')]})),
            Mock(status_code=429, headers={'Retry-After': '40'}),
            Mock(status_code=200, json=Mock(return_value={'total': 0, 'jobPostings': [posting('JR2')]})),
        ]
        jobs = fetch_jobs()
        self.assertEqual([j['id'] for j in jobs], ['JR1', 'JR2'])
        calls = session.post.call_args_list
        self.assertEqual([c.kwargs['json']['offset'] for c in calls], [0, 1, 1])
        self.assertEqual(calls[1], calls[2])
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [3, 40])

    @patch('scrapers.nvidia.requests.Session')
    def test_only_one_retry_per_run_and_never_returns_partial_results(self, session_class):
        session = session_class.return_value.__enter__.return_value
        blocked = Mock(status_code=429, headers={'cf-mitigated': 'challenge'})
        session.post.side_effect = [
            blocked,
            Mock(status_code=200, json=Mock(return_value={'total': 2, 'jobPostings': [posting('JR1')]})),
            blocked,
        ]
        with self.assertRaisesRegex(RuntimeError, 'Cloudflare challenge.*offset 1.*1/2'):
            fetch_jobs()
        self.assertEqual(session.post.call_count, 3)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [30, 3])

    @patch('scrapers.nvidia.requests.Session')
    def test_other_http_errors_are_not_retried(self, session_class):
        session = session_class.return_value.__enter__.return_value
        session.post.return_value = Mock(status_code=503, headers={})
        with self.assertRaisesRegex(RuntimeError, 'HTTP 503'):
            fetch_jobs()
        self.assertEqual(session.post.call_count, 1)
        self.sleep.assert_not_called()

    def test_retry_after_long_wait_is_deferred_and_invalid_header_uses_default(self):
        with self.assertRaisesRegex(RuntimeError, 'deferring'):
            _retry_delay(Mock(headers={'Retry-After': '120'}))
        self.assertEqual(_retry_delay(Mock(headers={'Retry-After': 'invalid'})), 30)

    @patch('scrapers.nvidia.datetime')
    def test_retry_after_http_date_is_honored(self, clock):
        clock.now.return_value = datetime(2026, 12, 11, 18, 0, tzinfo=timezone.utc)
        retry_at = datetime(2026, 12, 11, 18, 0, 45, tzinfo=timezone.utc)
        self.assertEqual(_retry_delay(Mock(headers={'Retry-After': format_datetime(retry_at)})), 45)


def fallback_result(pages):
    return {'ok': True, 'query': {'appliedFacets': parse_qs(urlparse(NVIDIA_URL).query),
                                'limit': 20, 'searchText': ''}, 'pages': pages}


class NvidiaFallbackTests(unittest.TestCase):
    @patch('scrapers.nvidia._fetch_firecrawl')
    @patch('scrapers.nvidia._fetch_direct', return_value=[])
    def test_successful_empty_direct_search_does_not_spend_firecrawl_credits(self, direct, fallback):
        self.assertEqual(fetch_with_fallback(), [])
        direct.assert_called_once()
        fallback.assert_not_called()

    @patch('scrapers.nvidia._fetch_firecrawl', return_value=[{'id': 'JR2'}])
    @patch('scrapers.nvidia._fetch_direct', side_effect=RuntimeError('HTTP 429 at offset 20'))
    def test_failed_direct_search_uses_fallback_once(self, direct, fallback):
        self.assertEqual(fetch_with_fallback(), [{'id': 'JR2'}])
        direct.assert_called_once()
        fallback.assert_called_once()

    @patch('scrapers.nvidia._fetch_firecrawl', side_effect=RuntimeError('Firecrawl API returned HTTP 402'))
    @patch('scrapers.nvidia._fetch_direct', side_effect=RuntimeError('HTTP 429'))
    def test_both_failures_remain_reportable(self, direct, fallback):
        with self.assertRaisesRegex(RuntimeError, 'direct scrape failed: HTTP 429;.*HTTP 402'):
            fetch_with_fallback()
        fallback.assert_called_once()

    @patch('scrapers.nvidia.FirecrawlClient')
    def test_remote_pages_use_shared_job_ids_and_zero_subsequent_workday_totals(self, client_class):
        client = client_class.return_value.__enter__.return_value
        client.execute_javascript.return_value = fallback_result([
            {'offset': 0, 'payload': {'total': 2, 'jobPostings': [posting('JR1')]}},
            {'offset': 1, 'payload': {'total': 0, 'jobPostings': [posting('JR2')]}},
        ])
        jobs = _fetch_firecrawl()
        self.assertEqual([j['id'] for j in jobs], ['JR1', 'JR2'])
        self.assertEqual(jobs[0]['source'], 'nvidia_site')
        self.assertEqual(client.execute_javascript.call_args.args[0], NVIDIA_URL)
        client.execute_javascript.assert_called_once()

    @patch('scrapers.nvidia.FirecrawlClient')
    def test_partial_repeated_and_altered_query_results_are_rejected(self, client_class):
        client = client_class.return_value.__enter__.return_value
        partial = fallback_result([{'offset': 0, 'payload': {'total': 2, 'jobPostings': [posting('JR1')]}}])
        repeated = fallback_result([
            {'offset': 0, 'payload': {'total': 2, 'jobPostings': [posting('JR1')]}},
            {'offset': 1, 'payload': {'total': 0, 'jobPostings': [posting('JR1')]}},
        ])
        altered = {**partial, 'query': {}}
        for result in (partial, repeated, altered, {'ok': False, 'status': 429}):
            client.execute_javascript.return_value = result
            with self.assertRaises(RuntimeError):
                _fetch_firecrawl()


if __name__ == '__main__':
    unittest.main()
