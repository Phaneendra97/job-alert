import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

from scrapers.nvidia import NVIDIA_URL, fetch_jobs


def posting(job_id):
    return {"bulletFields": [job_id], "title": "Technical Program Manager",
            "externalPath": f"/job/Santa-Clara/Manager_{job_id}",
            "locationsText": "Santa Clara", "postedOn": "Posted Today"}


class NvidiaTests(unittest.TestCase):
    @patch('scrapers.nvidia.requests.Session')
    def test_follows_all_pages_and_preserves_each_saved_filter(self, session_class):
        session = session_class.return_value.__enter__.return_value
        session.post.side_effect = [
            Mock(json=Mock(return_value={"total": 2, "jobPostings": [posting('JR1')]})),
            Mock(json=Mock(return_value={"total": 0, "jobPostings": [posting('JR2')]})),
        ]
        jobs = fetch_jobs()
        self.assertEqual([j['id'] for j in jobs], ['JR1', 'JR2'])
        for offset, call in enumerate(session.post.call_args_list):
            self.assertEqual(call.kwargs['json']['appliedFacets'], parse_qs(urlparse(NVIDIA_URL).query))
            self.assertEqual(call.kwargs['json']['offset'], offset)
        self.assertTrue(jobs[0]['url'].endswith('/job/Santa-Clara/Manager_JR1'))

    @patch('scrapers.nvidia.requests.Session')
    def test_incomplete_and_repeated_pages_raise_instead_of_returning_partial_jobs(self, session_class):
        session = session_class.return_value.__enter__.return_value
        for final_page in ([], [posting('JR1')]):
            session.post.side_effect = [
                Mock(json=Mock(return_value={"total": 2, "jobPostings": [posting('JR1')]})),
                Mock(json=Mock(return_value={"total": 2, "jobPostings": final_page})),
            ]
            with self.assertRaisesRegex(RuntimeError, 'pagination'):
                fetch_jobs()

    @patch('scrapers.nvidia.requests.Session')
    def test_explicit_empty_results_and_invalid_payload_are_distinct(self, session_class):
        session = session_class.return_value.__enter__.return_value
        session.post.return_value.json.return_value = {"total": 0, "jobPostings": []}
        self.assertEqual(fetch_jobs(), [])
        session.post.return_value.json.return_value = {"error": "blocked"}
        with self.assertRaisesRegex(RuntimeError, 'invalid'):
            fetch_jobs()


if __name__ == '__main__':
    unittest.main()
