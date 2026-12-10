import unittest
from unittest.mock import Mock, patch

from scrapers.jobright import fetch_jobs, _parse_jobs, _request


def listing(number=1, company='Example'):
    return {'jobResult': {'jobId': f'{number:024x}', 'jobTitle': 'Program Manager',
                          'jobLocation': 'San Jose, CA', 'publishTimeDesc': '2 hours ago'},
            'companyResult': {'companyName': company}}


class JobrightTests(unittest.TestCase):
    def test_employer_application_url_preserves_required_query_and_fragment(self):
        row = listing()
        row['jobResult'].update(applyLink='https://employer.example/careers?job=123#apply',
                                originalUrl='https://other.example/job/123')
        job = _parse_jobs([row])[0]
        self.assertEqual(job['url'], 'https://employer.example/careers?job=123#apply')
        self.assertEqual(job['id'], 'jobright_' + f'{1:024x}')

    def test_original_posting_used_when_application_link_is_missing_or_invalid(self):
        for invalid in (None, 'javascript:alert(1)', '/jobs/123', 'https://jobright.ai/jobs/info/123'):
            row = listing()
            row['jobResult'].update(applyLink=invalid, originalUrl='https://employer.example/jobs/123')
            self.assertEqual(_parse_jobs([row])[0]['url'], 'https://employer.example/jobs/123')

    def test_jobright_fallback_only_without_a_valid_external_posting(self):
        row = listing()
        row['jobResult'].update(applyLink='https://api.jobright.ai/redirect', originalUrl='not a URL')
        self.assertEqual(_parse_jobs([row])[0]['url'], 'https://jobright.ai/jobs/info/' + f'{1:024x}')

    @patch('supabase_utils.get_jobright_credentials', side_effect=RuntimeError('Vault unavailable'))
    @patch('scrapers.jobright.requests.Session')
    def test_vault_failure_stops_before_login(self, session, credentials):
        with self.assertRaisesRegex(RuntimeError, 'Vault unavailable'):
            fetch_jobs()
        session.assert_not_called()

    @patch('supabase_utils.get_jobright_credentials', new=lambda: {'email': 'test@example.com', 'password': 'test-password'})
    @patch('scrapers.jobright.requests.Session')
    def test_login_pagination_and_employers(self, session_class):
        session = session_class.return_value.__enter__.return_value
        responses = [None, {'jobList': [listing(1)]},
                     {'jobList': [listing(1), listing(2, 'Second employer')]}, {'jobList': []}]
        session.request.side_effect = [Mock(json=Mock(return_value={'success': True, 'result': value}))
                                       for value in responses]
        jobs = fetch_jobs()
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[1]['company'], 'Second employer')
        self.assertEqual(jobs[0]['source'], 'jobright_site')
        calls = session.request.call_args_list
        self.assertEqual(calls[0].args[0], 'POST')
        self.assertTrue(calls[0].args[1].endswith('/swan/auth/login/pwd'))
        self.assertEqual(calls[0].kwargs['json']['password'], 'test-password')
        self.assertEqual([call.kwargs['params']['position'] for call in calls[1:]], [0, 10, 20])
        self.assertEqual([call.kwargs['params']['refresh'] for call in calls[1:]], ['true', 'false', 'false'])

    def test_failed_login_does_not_log_credentials(self):
        session = Mock()
        session.request.return_value.json.return_value = {
            'success': False, 'errorCode': 401, 'errorMsg': 'test-password'}
        with self.assertRaises(RuntimeError) as error:
            _request(session, 'POST', '/swan/auth/login/pwd')
        self.assertNotIn('test-password', str(error.exception))

    def test_transport_errors_are_sanitized(self):
        from curl_cffi.requests.exceptions import RequestException
        session = Mock()
        session.request.side_effect = RequestException('sensitive response test-password')
        with self.assertRaises(RuntimeError) as error:
            _request(session, 'POST', '/swan/auth/login/pwd')
        self.assertNotIn('test-password', str(error.exception))

    @patch('supabase_utils.get_jobright_credentials', new=lambda: {'email': 'test@example.com', 'password': 'test-password'})
    @patch('scrapers.jobright.requests.Session')
    def test_repeated_page_raises_instead_of_returning_partial_results(self, session_class):
        session = session_class.return_value.__enter__.return_value
        session.request.side_effect = [Mock(json=Mock(return_value=value)) for value in [
            {'success': True}, {'success': True, 'result': {'jobList': [listing()]}},
            {'success': True, 'result': {'jobList': [listing()]}}]]
        with self.assertRaisesRegex(RuntimeError, 'pagination'):
            fetch_jobs()

    def test_deleted_and_malformed_jobs(self):
        deleted = listing()
        deleted['jobResult']['isDeleted'] = True
        self.assertEqual(_parse_jobs([deleted]), [])
        with self.assertRaises(ValueError):
            _parse_jobs([{'jobResult': {'jobId': 'bad'}}])

    @patch('supabase_utils.get_jobright_credentials', new=lambda: {'email': 'test@example.com', 'password': 'test-password'})
    @patch('scrapers.jobright.requests.Session')
    def test_valid_empty_search(self, session_class):
        session_class.return_value.__enter__.return_value.request.side_effect = [
            Mock(json=Mock(return_value={'success': True})),
            Mock(json=Mock(return_value={'success': True, 'result': {'jobList': []}}))]
        self.assertEqual(fetch_jobs(), [])


if __name__ == '__main__':
    unittest.main()
