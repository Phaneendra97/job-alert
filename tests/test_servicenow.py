import unittest
from unittest.mock import Mock, patch

from scrapers.servicenow import fetch_jobs


def result_page(job_id, next_page=False):
    html = f'''<div id="js-job-search-results"><div class="card card-job">
      <a class="js-view-job" href="/jobs/{job_id}/manager/">Program Manager</a>
      <ul class="job-meta"><li class="list-inline-item">Santa Clara</li></ul>
      <div class="card-job-actions" data-id="{job_id}"></div>
      </div></div>'''
    if next_page:
        html += '<ul class="pagination"><a rel="next nofollow" href="/jobs/?page=2">Next page</a></ul>'
    return html


class ServiceNowTests(unittest.TestCase):
    @patch('scrapers.servicenow.requests.Session')
    def test_parses_html_and_follows_next_page_without_network_browser_navigation(self, session_class):
        session = session_class.return_value.__enter__.return_value
        session.get.side_effect = [Mock(text=result_page('one', True)), Mock(text=result_page('two'))]
        jobs = fetch_jobs()
        self.assertEqual([j['id'] for j in jobs], ['one', 'two'])
        self.assertEqual(jobs[0]['url'], 'https://careers.servicenow.com/jobs/one/manager/')
        self.assertEqual(session.get.call_args_list[1].args[0], 'https://careers.servicenow.com/jobs/?page=2')

    @patch('scrapers.servicenow.requests.Session')
    def test_security_challenge_is_not_mistaken_for_an_empty_search(self, session_class):
        session = session_class.return_value.__enter__.return_value
        session.get.return_value = Mock(text='<title>Just a moment...</title><body>Security verification</body>', status_code=200)
        with self.assertRaisesRegex(RuntimeError, 'no recognizable job results'):
            fetch_jobs()

    @patch('scrapers.servicenow.requests.Session')
    def test_explicit_no_jobs_returns_empty_results(self, session_class):
        session = session_class.return_value.__enter__.return_value
        session.get.return_value = Mock(text='<body>No jobs found</body>')
        self.assertEqual(fetch_jobs(), [])


if __name__ == '__main__':
    unittest.main()
