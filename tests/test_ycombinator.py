import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from scrapers import ycombinator as yc


def posting(job_id=1, **changes):
    return {"id": job_id, "title": "Program Manager", "company_name": "Example",
            "search_path": f"https://www.ycombinator.com/companies/example/jobs/{job_id}-manager",
            "role": "operations", "job_type": "fulltime", "us_visa_required": "possible",
            "locations_for_search": ["US", "CA, US", "San Jose, CA, US"],
            "remote": "no", "created_at": "2026-12-13T12:00:00Z", **changes}


def result(rows, total=None, pages=1, page=0):
    return Mock(status_code=200, json=Mock(return_value={"results": [{
        "hits": rows, "nbHits": len(rows) if total is None else total,
        "nbPages": pages, "page": page}]}))


class YCombinatorTests(unittest.TestCase):
    def test_posting_preserves_employer_link_stable_id_and_specific_location(self):
        job = yc._parse_job(posting())
        self.assertEqual(job['id'], 'ycombinator_1')
        self.assertEqual(job['location'], 'San Jose, CA, US')
        self.assertEqual(job['source'], 'ycombinator_site')
        self.assertEqual(job['company'], 'Example')
        self.assertEqual(job['url'], posting()['search_path'])

    def test_missing_data_and_changed_filters_are_rejected(self):
        for changes in ({'id': None}, {'role': 'eng'}, {'job_type': 'contract'},
                        {'us_visa_required': 'yes'}, {'company_name': ''},
                        {'search_path': 'https://evil.example/jobs/1'},
                        {'locations_for_search': 'US'}):
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                yc._parse_job(posting(**changes))

    def test_remote_location(self):
        self.assertEqual(yc._parse_job(posting(locations_for_search=[], remote='only'))['location'], 'Remote')

    @patch('scrapers.ycombinator.time.sleep')
    def test_complete_pagination_and_exact_filters(self, sleep):
        session = Mock()
        session.request.side_effect = [result([posting(1)], total=2, pages=2),
                                       result([posting(2)], total=2, pages=2, page=1)]
        jobs = yc._search(session, {'app': 'TEST', 'key': 'temporary'}, 'Project Manager')
        self.assertEqual([j['id'] for j in jobs], ['ycombinator_1', 'ycombinator_2'])
        for index, call in enumerate(session.request.call_args_list):
            params = parse_qs(call.kwargs['json']['requests'][0]['params'])
            self.assertEqual(params['query'], ['Project Manager'])
            self.assertEqual(params['filters'], [yc.SEARCH_FILTERS])
            self.assertEqual(params['page'], [str(index)])
            self.assertEqual(params['distinct'], ['false'])
        sleep.assert_called_once_with(1)

    def test_explicit_empty_search_succeeds(self):
        session = Mock()
        session.request.return_value = result([], pages=0)
        self.assertEqual(yc._search(session, {'app': 'TEST', 'key': 'temporary'}, 'Program Manager'), [])

    @patch('scrapers.ycombinator.time.sleep')
    def test_repeated_partial_and_changed_totals_fail(self, sleep):
        scenarios = [
            [result([posting()], total=2)],
            [result([posting()], total=2, pages=2), result([posting()], total=2, pages=2, page=1)],
            [result([posting()], total=2, pages=2), result([posting(2)], total=3, pages=2, page=1)],
        ]
        for responses in scenarios:
            session = Mock()
            session.request.side_effect = responses
            with self.assertRaises(RuntimeError):
                yc._search(session, {'app': 'TEST', 'key': 'temporary'}, 'Program Manager')

    def test_challenge_home_page_or_missing_search_key_are_not_empty_successes(self):
        for text in ('<html>Verify you are human</html>', 'window.AlgoliaOpts = {}',
                     'window.AlgoliaOpts = {"app":"TEST","key":"temporary","tag_filters":"(none)"}'):
            with self.assertRaises(RuntimeError):
                yc._search_credentials(text)

    def test_login_verification_and_errors_do_not_expose_response_secrets(self):
        for data in ({'emailCode': True}, {'errors': {'general': 'private-secret'}},
                     {'redirectTo': 'https://evil.example/'}):
            session = Mock()
            session.request.side_effect = [Mock(status_code=200, text='<meta name="csrf-token" content="token" />'),
                                           Mock(status_code=200, json=Mock(return_value={'mode': 'password', 'ycid': 'canonical-user'})),
                                           Mock(status_code=200, json=Mock(return_value=data))]
            with self.assertRaises(RuntimeError) as raised:
                yc._login(session, {'email': 'test@example.com', 'password': 'private-secret'})
            self.assertNotIn('private-secret', str(raised.exception))
            self.assertEqual(session.request.call_count, 3)
            self.assertEqual(session.request.call_args.kwargs['json']['ycid'], 'canonical-user')

    def test_official_sso_redirect_is_followed(self):
        session = Mock()
        redirect = 'https://sso-auth.workatastartup.com/start_set_auth?token=private-token'
        session.request.side_effect = [Mock(status_code=200, text='<meta name="csrf-token" content="token" />'),
                                       Mock(status_code=200, json=Mock(return_value={'mode': 'password', 'ycid': 'user'})),
                                       Mock(status_code=200, json=Mock(return_value={'redirectTo': redirect})),
                                       Mock(status_code=200)]
        yc._login(session, {'email': 'test@example.com', 'password': 'secret'})
        self.assertEqual(session.request.call_args.args, ('GET', redirect))

    def test_identifier_step_requires_manual_action_without_password_attempt(self):
        session = Mock()
        session.request.side_effect = [Mock(status_code=200, text='<meta name="csrf-token" content="token" />'),
                                       Mock(status_code=200, json=Mock(return_value={'mode': 'magic_link'}))]
        with self.assertRaisesRegex(RuntimeError, 'manual'):
            yc._login(session, {'email': 'test@example.com', 'password': 'secret'})
        self.assertEqual(session.request.call_count, 2)

    @patch('scrapers.ycombinator._request')
    @patch('scrapers.ycombinator._search_credentials', return_value={'app': 'TEST', 'key': 'temporary'})
    @patch('scrapers.ycombinator._search')
    @patch('scrapers.ycombinator._login')
    @patch('supabase_utils.get_ycombinator_credentials', return_value={'email': 'test@example.com', 'password': 'secret'})
    def test_both_searches_deduplicate_ids_with_one_login(self, credentials, login, search, opts, request):
        first, second = yc._parse_job(posting(1)), yc._parse_job(posting(2))
        search.side_effect = [[first], [first, second]]
        self.assertEqual(yc.fetch_jobs(), [first, second])
        login.assert_called_once()
        self.assertEqual([call.args[2] for call in search.call_args_list], list(yc.QUERIES))

    @patch('supabase_utils.get_client')
    def test_vault_reader_uses_fixed_rpc_and_sanitizes_database_errors(self, client):
        from supabase_utils import get_ycombinator_credentials
        client.return_value.rpc.return_value.execute.return_value.data = {'email': 'test@example.com', 'password': 'secret'}
        self.assertEqual(get_ycombinator_credentials()['password'], 'secret')
        client.return_value.rpc.assert_called_once_with('get_ycombinator_credentials', {})
        client.return_value.rpc.side_effect = RuntimeError('private-secret')
        with self.assertRaises(RuntimeError) as raised:
            get_ycombinator_credentials()
        self.assertNotIn('private-secret', str(raised.exception))


if __name__ == '__main__':
    unittest.main()
