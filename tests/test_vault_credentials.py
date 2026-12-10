import unittest
from unittest.mock import Mock, patch

from supabase_utils import get_jobright_credentials


class VaultCredentialTests(unittest.TestCase):
    @patch('supabase_utils.get_client')
    def test_reads_only_fixed_backend_rpc(self, client):
        client.return_value.rpc.return_value.execute.return_value.data = {
            'email': 'test@example.com', 'password': 'test-secret'}
        self.assertEqual(get_jobright_credentials(), {'email': 'test@example.com', 'password': 'test-secret'})
        client.return_value.rpc.assert_called_once_with('get_jobright_credentials', {})

    @patch('supabase_utils.get_client')
    def test_database_errors_do_not_reveal_response_secrets(self, client):
        client.return_value.rpc.side_effect = RuntimeError('decrypted secret: test-secret')
        with self.assertRaises(RuntimeError) as error:
            get_jobright_credentials()
        self.assertNotIn('test-secret', str(error.exception))
        self.assertIsNone(error.exception.__cause__)

    @patch('supabase_utils.get_client')
    def test_missing_or_invalid_credentials_raise_without_values(self, client):
        for data in (None, {}, {'email': 'test@example.com'},
                     {'email': 'test@example.com', 'password': ''},
                     {'email': 'test@example.com', 'password': 123}):
            client.return_value.rpc.return_value.execute.return_value.data = data
            with self.assertRaisesRegex(RuntimeError, 'missing or invalid'):
                get_jobright_credentials()


if __name__ == '__main__':
    unittest.main()
