import runpy
import smtplib
import os
import unittest
from datetime import datetime, timezone, date
from pathlib import Path
from unittest.mock import Mock, patch

import email_utils
import monitoring


CONFIG = {"dev_email": "dev@example.com", "report_timezone": "America/Los_Angeles",
          "reporting_started_at": "2026-12-09T18:00:00+00:00"}


class MonitoringTests(unittest.TestCase):
    @patch('monitoring.email_utils.send_failure_email')
    @patch('monitoring.db.log_error', side_effect=RuntimeError('database down'))
    def test_failure_email_survives_database_outage(self, log, send):
        monitoring.notify_failure('linkedin_project_manager', RuntimeError('scrape failed'), CONFIG)
        send.assert_called_once()
        self.assertEqual(send.call_args.args[:2], ('dev@example.com', 'linkedin_project_manager'))
        self.assertIn('database down', send.call_args.args[2])

    @patch('monitoring.email_utils.send_failure_email', side_effect=RuntimeError('SMTP down'))
    @patch('monitoring.db.log_error')
    def test_failure_email_does_not_recurse(self, log, send):
        monitoring.notify_failure('hiringcafe_site', RuntimeError('failure'), CONFIG)
        send.assert_called_once()
        self.assertEqual(log.call_count, 2)

    @patch('monitoring.db.finish_daily_report')
    @patch('monitoring.email_utils.send_daily_report_email')
    @patch('monitoring.db.daily_job_email_totals', return_value={'linkedin_project_manager': 12, 'hiringcafe_site': 3})
    @patch('monitoring.db.claim_daily_report', return_value='token')
    @patch('monitoring.db.latest_report_date', return_value=None)
    def test_daily_totals_use_pacific_date_and_include_zero_sources(self, latest, claim, totals, send, finish):
        monitoring.send_due_daily_reports(CONFIG, ['linkedin_project_manager', 'hiringcafe_site', 'amazon_site'],
                                         datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc))
        claim.assert_called_once_with(date(2026, 12, 9), 'America/Los_Angeles')
        self.assertEqual(send.call_args.args[2], {'LinkedIn project manager': 12, 'Hiring cafe': 3, 'Amazon': 0})
        finish.assert_called_once_with('token', sent=True)

    @patch('monitoring.db.claim_daily_report')
    @patch('monitoring.db.latest_report_date', return_value=None)
    def test_no_report_before_local_midnight(self, latest, claim):
        monitoring.send_due_daily_reports(CONFIG, [], datetime(2026, 12, 10, 7, 59, tzinfo=timezone.utc))
        claim.assert_not_called()

    @patch('monitoring.email_utils.send_daily_report_email')
    @patch('monitoring.db.claim_daily_report', return_value=None)
    @patch('monitoring.db.latest_report_date', return_value=None)
    def test_other_run_claim_prevents_duplicate_report(self, latest, claim, send):
        monitoring.send_due_daily_reports(CONFIG, [], datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc))
        send.assert_not_called()

    @patch('monitoring.db.finish_daily_report')
    @patch('monitoring.email_utils.send_daily_report_email', side_effect=RuntimeError('SMTP failed'))
    @patch('monitoring.db.daily_job_email_totals', return_value={})
    @patch('monitoring.db.claim_daily_report', return_value='token')
    @patch('monitoring.db.latest_report_date', return_value=None)
    def test_report_email_failure_releases_claim_for_retry(self, latest, claim, totals, send, finish):
        with self.assertRaises(RuntimeError):
            monitoring.send_due_daily_reports(CONFIG, [], datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc))
        finish.assert_called_once_with('token', sent=False)


class EmailTests(unittest.TestCase):
    @patch.dict(os.environ, {'EMAIL_ADDRESS': 'sender@example.com', 'EMAIL_PASSWORD': 'test-password'})
    @patch('email_utils.smtplib.SMTP')
    def test_smtp_failure_propagates(self, smtp):
        smtp.return_value.__enter__.return_value.sendmail.side_effect = smtplib.SMTPException('delivery failed')
        with self.assertRaises(smtplib.SMTPException):
            email_utils.send_job_alert_email([{'title': 'PM', 'location': 'CA', 'url': 'https://example.com'}], 'Example')

    @patch('email_utils._send_email')
    def test_report_format(self, send):
        email_utils.send_daily_report_email('dev@example.com', date(2026, 12, 9),
                                           {'LinkedIn project manager': 12, 'Hiring cafe': 3},
                                           'America/Los_Angeles', '2026-12-09T18:00:00Z')
        self.assertIn('LinkedIn project manager: 12\nHiring cafe: 3', send.call_args.args[2])
        self.assertIn('Total: 15', send.call_args.args[2])
        self.assertEqual(send.call_args.args[0], 'dev@example.com')


class PipelineTests(unittest.TestCase):
    def test_linkedin_access_skip_does_not_notify_failure_and_still_retries_pending_email(self):
        from scrapers.linkedin import LinkedInSearchSkipped
        scope = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'main.py'))
        state = scope['main'].__globals__
        job = {'id': 'pending', 'title': 'Program Manager', 'source': 'linkedin_program_manager',
               'company': 'Example', 'location': 'CA', 'url': 'https://example.com'}
        state.update(SCRAPERS=[('linkedin_program_manager', Mock(side_effect=LinkedInSearchSkipped('HTTP 429')))],
                     load_config=Mock(return_value=CONFIG), send_due_daily_reports=Mock(),
                     ensure_playwright_browser_installed=Mock(), get_pending_jobs=Mock(return_value=[job]),
                     insert_new_jobs=Mock(), send_job_alert_email=Mock(),
                     record_job_email_delivery=Mock(), notify_failure=Mock())
        scope['main']()
        state['notify_failure'].assert_not_called()
        state['insert_new_jobs'].assert_not_called()
        state['send_job_alert_email'].assert_called_once_with([job], 'Example')
        state['record_job_email_delivery'].assert_called_once_with([job], 'linkedin_program_manager', 'Example')

    def test_failed_email_is_not_counted_and_next_company_still_runs(self):
        scope = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'main.py'))
        state = scope['main'].__globals__
        jobs = [{'id': str(i), 'title': 'Program Manager', 'source': 'hiringcafe_site',
                 'company': company, 'location': 'CA', 'url': 'https://example.com'}
                for i, company in enumerate(['First', 'Second'])]
        state.update(SCRAPERS=[('hiringcafe_site', lambda: [])], load_config=Mock(return_value=CONFIG),
                     send_due_daily_reports=Mock(), ensure_playwright_browser_installed=Mock(),
                     get_pending_jobs=Mock(return_value=jobs), insert_new_jobs=Mock(),
                     send_job_alert_email=Mock(side_effect=[RuntimeError('SMTP failed'), None]),
                     record_job_email_delivery=Mock(), notify_failure=Mock())
        scope['main']()
        state['record_job_email_delivery'].assert_called_once_with([jobs[1]], 'hiringcafe_site', 'Second')
        state['notify_failure'].assert_called_once()

    def test_scrape_failure_still_retries_pending_emails(self):
        scope = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'main.py'))
        state = scope['main'].__globals__
        job = {'id': 'pending', 'title': 'Program Manager', 'source': 'hiringcafe_site',
               'company': 'Example', 'location': 'CA', 'url': 'https://example.com'}
        state.update(SCRAPERS=[('hiringcafe_site', Mock(side_effect=RuntimeError('scraper down')))],
                     load_config=Mock(return_value=CONFIG), send_due_daily_reports=Mock(),
                     ensure_playwright_browser_installed=Mock(), get_pending_jobs=Mock(return_value=[job]),
                     insert_new_jobs=Mock(), send_job_alert_email=Mock(),
                     record_job_email_delivery=Mock(), notify_failure=Mock())
        scope['main']()
        state['notify_failure'].assert_called_once()
        state['send_job_alert_email'].assert_called_once_with([job], 'Example')
        state['record_job_email_delivery'].assert_called_once_with([job], 'hiringcafe_site', 'Example')

    @patch('scrapers.paypal.requests.get')
    def test_scraper_http_failure_is_not_hidden_as_no_jobs(self, get):
        from scrapers.paypal import fetch_jobs
        get.return_value.raise_for_status.side_effect = RuntimeError('HTTP 503')
        with self.assertRaisesRegex(RuntimeError, 'PayPal scraper failed'):
            fetch_jobs()


if __name__ == '__main__':
    unittest.main()
