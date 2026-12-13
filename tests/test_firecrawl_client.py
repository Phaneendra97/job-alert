import unittest
from unittest.mock import Mock, patch

import requests
from scrapers.firecrawl_client import FirecrawlClient


@patch.dict('os.environ', {'FIRECRAWL_API_KEY': 'test-secret'})
class FirecrawlTests(unittest.TestCase):
    @patch('scrapers.firecrawl_client.requests.Session')
    def test_javascript_actions_return_structured_query_results(self, session_class):
        session = session_class.return_value
        session.post.return_value = Mock(status_code=200, json=Mock(return_value={
            'success': True, 'data': {'actions': {'javascriptReturns': [
                {'type': 'object', 'value': {'ok': True, 'pages': []}}]}}}))
        with FirecrawlClient() as client:
            self.assertEqual(client.execute_javascript('https://example.com', '({ok: true})'),
                             {'ok': True, 'pages': []})
        body = session.post.call_args.kwargs['json']
        self.assertEqual(body['actions'], [{'type': 'executeJavascript', 'script': '({ok: true})'}])
        self.assertEqual(body['proxy'], 'enhanced')

    @patch('scrapers.firecrawl_client.requests.Session')
    def test_missing_action_result_is_not_accepted_as_success(self, session_class):
        session_class.return_value.post.return_value = Mock(status_code=200, json=Mock(return_value={
            'success': True, 'data': {'rawHtml': '<html>Security check</html>'}}))
        with FirecrawlClient() as client:
            with self.assertRaisesRegex(RuntimeError, 'no JavaScript query result'):
                client.execute_javascript('https://example.com', '({ok: true})')

    @patch('scrapers.firecrawl_client.requests.Session')
    def test_fetches_fresh_raw_html_with_enhanced_proxy_and_closes_session(self, session_class):
        session = session_class.return_value
        session.post.return_value = Mock(status_code=200, json=Mock(return_value={
            'success': True, 'data': {'rawHtml': '<html>jobs</html>', 'metadata': {'statusCode': 200}}}))
        with FirecrawlClient() as client:
            self.assertEqual(client.scrape_html('https://example.com/jobs'), '<html>jobs</html>')
        body = session.post.call_args.kwargs['json']
        self.assertEqual(body['proxy'], 'enhanced')
        self.assertEqual(body['formats'], ['rawHtml'])
        self.assertEqual(body['maxAge'], 0)
        self.assertFalse(body['onlyMainContent'])
        session.close.assert_called_once()

    @patch('scrapers.firecrawl_client.requests.Session')
    def test_errors_never_expose_api_response_or_request_details(self, session_class):
        session = session_class.return_value
        with FirecrawlClient() as client:
            for response in [
                Mock(status_code=402),
                Mock(status_code=200, json=Mock(return_value={'success': False, 'error': 'test-secret'})),
                Mock(status_code=200, json=Mock(return_value={'success': True, 'data': {
                    'metadata': {'statusCode': 403}, 'rawHtml': 'challenge'}})),
                Mock(status_code=200, json=Mock(return_value={'success': True, 'data': {
                    'metadata': {'statusCode': 200}}})),
            ]:
                session.post.return_value = response
                with self.assertRaises(RuntimeError) as error:
                    client.scrape_html('https://example.com/jobs')
                self.assertNotIn('test-secret', str(error.exception))
            session.post.side_effect = requests.RequestException('test-secret')
            with self.assertRaises(RuntimeError) as error:
                client.scrape_html('https://example.com/jobs')
            self.assertNotIn('test-secret', str(error.exception))

    @patch('scrapers.firecrawl_client.load_dotenv')
    @patch.dict('os.environ', {'FIRECRAWL_API_KEY': ''})
    @patch('scrapers.firecrawl_client.requests.Session')
    def test_missing_key_stops_before_network_access(self, session, dotenv):
        with self.assertRaisesRegex(RuntimeError, 'FIRECRAWL_API_KEY'):
            FirecrawlClient()
        session.assert_not_called()


if __name__ == '__main__':
    unittest.main()
