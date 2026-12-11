import runpy
import json
import sys
import unittest
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from types import ModuleType
from unittest.mock import Mock, patch

from scrapers.hiringcafe import _parse_hits, _parse_page, fetch_jobs, SEARCH_STATE


def make_hit(job_id, company='Google'):
    return {'requisition_id': job_id, 'apply_url': f'https://example.com/jobs/{job_id}',
            'job_information': {'title': 'Program Manager'},
            'v5_processed_job_data': {'company_name': company,
                                      'formatted_workplace_location': 'San Jose'}}


def make_page(hits, number=0, last=True, total=None, state=None):
    props = {'ssrHits': hits, 'ssrPage': number, 'ssrIsLastPage': last,
             'ssrTotalCount': len(hits) if total is None else total,
             'initialSearchState': SEARCH_STATE if state is None else state}
    return '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(
        {'props': {'pageProps': props}}) + '</script>'


class HiringCafeTests(unittest.TestCase):
    def test_relative_application_redirect_becomes_a_usable_link(self):
        hit = make_hit('one')
        hit['apply_url'] = '/applyclick/0/one'
        self.assertEqual(_parse_hits([hit])[0]['url'], 'https://hiringcafe.com/applyclick/0/one')

    def test_rejects_altered_filters_and_wrong_page(self):
        altered = {**SEARCH_STATE, 'roleYoeRange': [0, 10]}
        with self.assertRaisesRegex(ValueError, 'filters'):
            _parse_page(make_page([], state=altered), SEARCH_STATE, 0)
        with self.assertRaisesRegex(ValueError, 'wrong results page'):
            _parse_page(make_page([], number=1), SEARCH_STATE, 0)

    def test_rejects_challenge_or_partial_payload(self):
        with self.assertRaises(ValueError):
            _parse_page('<html>Just a moment</html>', SEARCH_STATE, 0)
        with self.assertRaises(ValueError):
            _parse_page(make_page([], total=3), SEARCH_STATE, 0)

    @patch('scrapers.hiringcafe.FirecrawlClient')
    def test_paginates_with_exact_filters_and_deduplicates(self, session_class):
        session = session_class.return_value.__enter__.return_value
        first = make_page([make_hit('one')], last=False, total=2)
        second = make_page([make_hit('one'), make_hit('two')], number=1, total=2)
        session.scrape_html.side_effect = [first, second]
        with patch('builtins.print'):
            jobs = fetch_jobs()
        self.assertEqual([j['id'] for j in jobs], ['hiringcafe_one', 'hiringcafe_two'])
        for number, call in enumerate(session.scrape_html.call_args_list):
            query = parse_qs(urlparse(call.args[0]).query)
            self.assertEqual(json.loads(query['searchState'][0]), SEARCH_STATE)
            self.assertEqual(query['page'], [str(number)])

    @patch('scrapers.hiringcafe.FirecrawlClient')
    def test_explicit_empty_results(self, session_class):
        session = session_class.return_value.__enter__.return_value
        session.scrape_html.return_value = make_page([])
        with patch('builtins.print'):
            self.assertEqual(fetch_jobs(), [])

    @patch('scrapers.hiringcafe.FirecrawlClient')
    def test_http_failures_are_not_reported_as_empty_searches(self, session_class):
        session = session_class.return_value.__enter__.return_value
        session.scrape_html.side_effect = RuntimeError('HTTP 403')
        with self.assertRaisesRegex(RuntimeError, 'HTTP 403'):
            fetch_jobs()

    @patch.dict('os.environ', {'HIRINGCAFE_MAX_PAGES': '1'})
    @patch('scrapers.hiringcafe.FirecrawlClient')
    def test_page_budget_stops_before_an_extra_billed_request(self, client_class):
        client = client_class.return_value.__enter__.return_value
        client.scrape_html.return_value = make_page([make_hit('one')], last=False, total=2)
        with self.assertRaisesRegex(RuntimeError, 'MAX_PAGES'):
            fetch_jobs()
        self.assertEqual(client.scrape_html.call_count, 1)

    def test_missing_employer_is_not_silently_mislabeled(self):
        with self.assertRaises(ValueError):
            _parse_hits([{'requisition_id': 'test', 'job_information': {'title': 'Program Manager'}}])

    def test_pipeline_preserves_multiple_employers(self):
        database = ModuleType('supabase_utils')
        database.insert_new_jobs = Mock(side_effect=lambda jobs, source, company: jobs)
        database.log_error = Mock()
        database.get_pending_jobs = Mock()
        database.record_job_email_delivery = Mock()
        mail = ModuleType('email_utils')
        mail.send_job_alert_email = Mock()
        monitor = ModuleType('monitoring')
        monitor.load_config = Mock(return_value=None)
        monitor.notify_failure = Mock()
        monitor.send_due_daily_reports = Mock()
        monitor.DEFAULT_CONFIG = {}
        with patch.dict(sys.modules, {'supabase_utils': database, 'email_utils': mail, 'monitoring': monitor}):
            scope = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'main.py'))
        jobs = _parse_hits([
            make_hit(str(i), company)
            for i, company in enumerate(['Google', 'Nextracker', 'Google'])
        ])
        globals_ = scope['main'].__globals__
        database.get_pending_jobs.return_value = jobs
        globals_['SCRAPERS'] = [('hiringcafe_site', lambda: jobs)]
        globals_['ensure_playwright_browser_installed'] = Mock()
        with patch('builtins.print'):
            scope['main']()
        database.log_error.assert_not_called()
        monitor.notify_failure.assert_not_called()
        self.assertEqual(database.insert_new_jobs.call_count, 2)
        for call in database.insert_new_jobs.call_args_list:
            group, source, company = call.args
            self.assertTrue(all(job['company'] == company for job in group))
            self.assertEqual(source, 'hiringcafe_site')
        self.assertEqual([call.args[1] for call in mail.send_job_alert_email.call_args_list],
                         ['Google', 'Nextracker'])


if __name__ == '__main__':
    unittest.main()
