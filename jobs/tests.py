import base64
import json
import os
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase, modify_settings, override_settings

from jobs.models import ChatMessage, TrackedJob, UserEmailAccount, UserProfile
from jobs.services.user_gmail import decrypt_secret, encrypt_secret, parse_job_alert_email

User = get_user_model()


@override_settings(DEBUG=True)
class MultiUserIsolationAndGatingTests(TestCase):
    def setUp(self):
        env_patcher = patch.dict(os.environ, {'SITE_PASSWORD': ''})
        env_patcher.start()
        self.addCleanup(env_patcher.stop)

        self.owner_profile = UserProfile.objects.create(
            owner=None,
            full_name='Legacy Owner Private',
            email='private.owner@example.com',
            phone='+919999888877',
            target_role='Owner Role',
        )
        self.legacy_job = TrackedJob.objects.create(
            owner=None,
            dedupe_key='secret-corp|staff-ai-engineer',
            title='Staff AI Engineer',
            company='Secret Corp',
            job_location='Remote',
            apply_url='https://linkedin.com/jobs/view/999',
            apply_email='hr@secretcorp.example.com',
            apply_phone='+919876543210',
            source='LinkedIn',
            score=9,
            status='saved',
            reason='From: jobs-noreply@linkedin.com · Private alert',
        )
        self.guest = Client()

    def test_guest_home_and_status_hide_owner_data(self):
        res = self.guest.get('/')
        self.assertEqual(res.status_code, 200)
        html = res.content.decode('utf-8')
        self.assertIn('id="start-auth-screen"', html)
        self.assertNotIn('id="btn-explore-guest"', html)
        self.assertNotIn('id="btn-start-close-x"', html)
        self.assertIn('id="btn-deep-search"', html)
        self.assertIn('id="user-gmail-panel"', html)
        self.assertIn('jd-showcase-card', html)
        self.assertIn('jd-role-chip', html)
        self.assertIn('id="btn-start-theme-toggle"', html)
        self.assertNotIn('private.owner@example.com', html)
        self.assertNotIn('+919999888877', html)

        st = self.guest.get('/api/status/').json()
        self.assertFalse(st['authenticated'])
        self.assertFalse(st['isOwner'])
        self.assertFalse(st['n8nConfigured'])
        self.assertFalse(st['serpapiConfigured'])
        self.assertFalse(st['jsearchConfigured'])
        self.assertFalse(st['adzunaConfigured'])
        self.assertFalse(st['joobleConfigured'])
        self.assertEqual(st['n8nWebhookUrl'], '')
        self.assertEqual(st['careerAssistantUrl'], '')

        prof = self.guest.get('/api/profile/').json()
        self.assertTrue(prof['guestMode'])
        self.assertEqual(prof['profile']['fullName'], 'Guest Explorer')
        self.assertEqual(prof['profile']['email'], '')
        self.assertEqual(prof['profile']['phone'], '')

    def test_guest_cannot_see_legacy_jobs_or_deep_search(self):
        log_res = self.guest.get('/api/jobs/log/').json()
        self.assertTrue(log_res['authRequired'])
        self.assertEqual(log_res['jobs'], [])
        self.assertEqual(log_res['counts']['total'], 0)

        fup_res = self.guest.get('/api/jobs/followups/').json()
        self.assertTrue(fup_res['authRequired'])
        self.assertEqual(fup_res['due'], [])

        # Deep search must return 401 authRequired for Guest
        deep_res = self.guest.get('/api/jobs/search/?q=python&deep=1')
        self.assertEqual(deep_res.status_code, 401)
        self.assertTrue(deep_res.json()['authRequired'])

        # Normal default guest search calls include_deep=False and excludes legacy TrackedJob rows
        mocked_payload = {
            'jobs': [{
                'dedupe_key': 'remotive-co|public-python-role',
                'title': 'Public Python Role',
                'company': 'Remotive Co',
                'job_location': 'Remote',
                'apply_url': 'https://remotive.com/remote-jobs/123',
                'apply_email': '',
                'apply_phone': '',
                'source': 'Remotive',
                'score': 7,
                'reason': 'Public API job',
                'posted_at': '2026-12-24T05:00:00Z',
            }],
            'sources': [{'name': 'Remotive', 'count': 1, 'status': 'ok'}],
            'launchers': [],
            'selectedPlatforms': ['remotive'],
            'deepMode': False,
            'liveKeysConfigured': False,
        }
        with patch('jobs.views.search_all_platforms', return_value=mocked_payload) as mock_search:
            pub_res = self.guest.get('/api/jobs/search/?q=python&deep=0')
        self.assertEqual(pub_res.status_code, 200)
        self.assertFalse(mock_search.call_args.kwargs['include_deep'])
        data = pub_res.json()
        self.assertFalse(data['deepMode'])
        keys = [j['dedupe_key'] for j in data['jobs']]
        self.assertEqual(keys, ['remotive-co|public-python-role'])
        self.assertNotIn('secret-corp|staff-ai-engineer', keys)

    def test_guest_gated_endpoints_return_401(self):
        endpoints = [
            ('post', '/api/jobs/match/', {'job': {'title': 'Dev', 'company': 'X'}}),
            ('post', '/api/jobs/log/', {'title': 'Dev', 'company': 'X'}),
            ('delete', '/api/jobs/log/secret-corp%7Cstaff-ai-engineer/', None),
            ('post', '/api/jobs/parse/', {'text': 'Hiring Python dev'}),
            ('get', '/api/whatsapp/queue/', None),
            ('get', '/api/jobs/export/', None),
            ('post', '/api/apply/email/', {'to': 'hr@x.com', 'subject': 'Hi', 'body': 'Test', 'confirmed': True}),
            ('post', '/api/apply/whatsapp-sent/', {'title': 'Dev', 'company': 'X'}),
            ('post', '/api/profile/', {'fullName': 'Hacker'}),
            ('post', '/api/email/sync/', {}),
            ('post', '/api/assistant/voice/', {'message': 'hi'}),
        ]
        for method, url, payload in endpoints:
            fn = getattr(self.guest, method)
            kwargs = {'content_type': 'application/json'} if payload is not None else {}
            res = fn(url, data=payload, **kwargs)
            self.assertEqual(res.status_code, 401, f'Expected 401 for {method.upper()} {url}, got {res.status_code}')
            self.assertTrue(res.json().get('authRequired'))

        # Guest assistant chat does not persist messages and prompts auth for protected actions
        chat_res = self.guest.post(
            '/api/assistant/chat/',
            data={'message': 'Best job apply karo', 'sessionId': 'guest-s1'},
            content_type='application/json',
        )
        self.assertEqual(chat_res.status_code, 200)
        self.assertEqual(chat_res.json()['clientAction']['type'], 'require_auth')
        self.assertEqual(ChatMessage.objects.filter(session_id='guest-s1').count(), 0)

    def test_user_signup_isolation_deep_search_and_email_send(self):
        # Missing required fields must fail cleanly with 400
        bad_signup = self.guest.post(
            '/api/auth/signup/',
            data={'email': 'onlyemail@example.com', 'password': 'password123'},
            content_type='application/json',
        )
        self.assertEqual(bad_signup.status_code, 400)
        self.assertEqual(bad_signup.json().get('requiredField'), 'fullName')

        # Cannot claim reserved owner username
        reserved_res = self.guest.post(
            '/api/auth/signup/',
            data={
                'username': 'satish166',
                'fullName': 'Stranger User',
                'email': 'stranger@example.com',
                'targetRole': 'Python Developer',
                'location': 'India',
                'skills': 'Python, SQL',
                'password': 'password123',
            },
            content_type='application/json',
        )
        self.assertEqual(reserved_res.status_code, 403)

        # Unregistered check & login condition
        pre_chk = self.guest.get('/api/auth/check-exists/?email=alice.sharma@example.com').json()
        self.assertFalse(pre_chk['exists'])
        unreg_login = self.guest.post(
            '/api/auth/login/',
            data={'username': 'alice.sharma@example.com', 'password': 'password123'},
            content_type='application/json',
        )
        self.assertEqual(unreg_login.status_code, 401)
        self.assertTrue(unreg_login.json().get('notRegistered'))

        # Alice registers with custom profile fields
        alice = Client()
        signup = alice.post(
            '/api/auth/signup/',
            data={
                'fullName': 'Alice Sharma',
                'email': 'alice.sharma@example.com',
                'targetRole': 'React Frontend Developer',
                'location': 'Bengaluru',
                'skills': 'React, TypeScript, Next.js',
                'password': 'password123',
            },
            content_type='application/json',
        )
        self.assertEqual(signup.status_code, 200)
        sdata = signup.json()
        self.assertTrue(sdata['authenticated'])
        self.assertFalse(sdata['isOwner'])
        self.assertEqual(sdata['profile']['targetRole'], 'React Frontend Developer')
        self.assertEqual(sdata['profile']['skills'], ['React', 'TypeScript', 'Next.js'])

        # Alice sees 0 of legacy owner's jobs
        self.assertEqual(alice.get('/api/jobs/log/').json()['counts']['total'], 0)
        self.assertEqual(alice.get('/api/whatsapp/queue/').json()['readyCount'], 0)

        # Alice cannot delete owner's legacy job
        del_legacy = alice.delete('/api/jobs/log/secret-corp%7Cstaff-ai-engineer/')
        self.assertEqual(del_legacy.status_code, 404)
        self.assertTrue(TrackedJob.objects.filter(dedupe_key='secret-corp|staff-ai-engineer').exists())

        # Alice can save her own job and run deep search with include_deep=True
        alice.post(
            '/api/jobs/log/',
            data={'title': 'React Engineer', 'company': 'AliceCo', 'status': 'saved'},
            content_type='application/json',
        )
        self.assertEqual(alice.get('/api/jobs/log/').json()['counts']['total'], 1)

        with patch('jobs.views.search_all_platforms', return_value={
            'jobs': [], 'sources': [], 'launchers': [], 'selectedPlatforms': [], 'deepMode': True, 'liveKeysConfigured': False,
        }) as mock_search:
            ds = alice.get('/api/jobs/search/?deep=1')
        self.assertEqual(ds.status_code, 200)
        self.assertTrue(mock_search.call_args.kwargs['include_deep'])
        self.assertEqual(mock_search.call_args.args[0], 'React Frontend Developer')

        # Non-owner NEVER hits n8n_send_email even when N8N is configured
        with override_settings(N8N_JOB_DHUNDO_API_KEY='fake-key'), patch('jobs.views.n8n_send_email') as mock_n8n_send:
            apply_res = alice.post(
                '/api/apply/email/',
                data={
                    'to': 'recruiter@aliceco.com',
                    'subject': 'Applying',
                    'body': 'Hello team',
                    'confirmed': True,
                    'job': {'title': 'React Engineer', 'company': 'AliceCo'},
                },
                content_type='application/json',
            )
        self.assertEqual(apply_res.status_code, 200)
        mock_n8n_send.assert_not_called()
        self.assertEqual(apply_res.json()['sentVia'], 'mailto_fallback')

        # When Alice connects her own Gmail, email sends through send_via_user_gmail
        alice_user = User.objects.get(username=sdata['username'])
        UserEmailAccount.objects.create(
            user=alice_user,
            provider='app_password',
            email='alice.sharma@gmail.com',
            app_password_enc=encrypt_secret('abcd efgh ijkl mnop'),
            scopes='imap,smtp',
        )
        with patch('jobs.views.send_via_user_gmail', return_value={
            'sent': True, 'via': 'gmail_smtp', 'fromEmail': 'alice.sharma@gmail.com',
        }) as mock_user_send:
            send_res = alice.post(
                '/api/apply/email/',
                data={
                    'to': 'recruiter@aliceco.com',
                    'subject': 'Applying',
                    'body': 'Hello team',
                    'confirmed': True,
                    'job': {'title': 'React Engineer', 'company': 'AliceCo'},
                },
                content_type='application/json',
            )
        self.assertEqual(send_res.status_code, 200)
        mock_user_send.assert_called_once()
        self.assertTrue(send_res.json()['sent'])
        self.assertEqual(send_res.json()['fromEmail'], 'alice.sharma@gmail.com')

        # Duplicate registration check + condition check API
        dup_chk = self.guest.get('/api/auth/check-exists/?email=alice.sharma@example.com').json()
        self.assertTrue(dup_chk['exists'])
        self.assertTrue(dup_chk['emailExists'])
        dup_signup = self.guest.post(
            '/api/auth/signup/',
            data={
                'fullName': 'Alice Clone',
                'email': 'alice.sharma@example.com',
                'targetRole': 'React Developer',
                'location': 'India',
                'skills': 'React, JS',
                'password': 'password123',
            },
            content_type='application/json',
        )
        self.assertEqual(dup_signup.status_code, 409)
        self.assertTrue(dup_signup.json().get('alreadyRegistered'))

        # Non-owner NEVER sees admin status/integrations keys
        alice_status = alice.get('/api/status/').json()
        self.assertFalse(alice_status['isOwner'])
        self.assertFalse(alice_status['n8nConfigured'])
        self.assertFalse(alice_status['serpapiConfigured'])

        # Non-owner Assistant "best job apply karo" drafts strictly using Alice's own profile & isolated chat
        with patch('jobs.views.n8n_chat') as mock_n8n_chat:
            assist_res = alice.post(
                '/api/assistant/chat/',
                data={
                    'message': 'Best job apply karo mere behalf pe',
                    'sessionId': 'alice-chat-1',
                    'contextJobs': [{
                        'title': 'React Engineer',
                        'company': 'AliceCo',
                        'apply_email': 'hr@aliceco.com',
                        'score': 9,
                    }],
                },
                content_type='application/json',
            )
        self.assertEqual(assist_res.status_code, 200)
        mock_n8n_chat.assert_not_called()
        cards = assist_res.json()['assistantMessage']['cards']
        draft_card = [c for c in cards if c.get('type') == 'email_draft'][0]
        self.assertIn('Alice Sharma', draft_card['body'])
        self.assertIn('alice.sharma@example.com', draft_card['body'])
        self.assertNotIn('private.owner@example.com', draft_card['body'])

        # If Alice's Gmail send fails, return 502 error and NEVER fall back to owner's n8n_send_email
        with override_settings(N8N_JOB_DHUNDO_API_KEY='fake-key'), \
             patch('jobs.views.send_via_user_gmail', side_effect=RuntimeError('SMTP auth error')), \
             patch('jobs.views.n8n_send_email') as mock_n8n_fallback:
            fail_send = alice.post(
                '/api/apply/email/',
                data={
                    'to': 'recruiter@aliceco.com',
                    'subject': 'Applying',
                    'body': 'Hello team',
                    'confirmed': True,
                    'job': {'title': 'React Engineer', 'company': 'AliceCo'},
                },
                content_type='application/json',
            )
        self.assertEqual(fail_send.status_code, 502)
        mock_n8n_fallback.assert_not_called()

        # Wrong password condition vs unregistered account
        wrong_pw = self.guest.post(
            '/api/auth/login/',
            data={'username': 'alice.sharma@example.com', 'password': 'wrongpassword'},
            content_type='application/json',
        )
        self.assertEqual(wrong_pw.status_code, 401)
        self.assertTrue(wrong_pw.json().get('wrongPassword'))

        # Bob cannot see Alice's job OR Alice's chat messages even with the same sessionId
        bob = Client()
        bob.post('/api/auth/signup/', data={
            'username': 'bob_dev',
            'fullName': 'Bob Dev',
            'email': 'bob@example.com',
            'targetRole': 'Backend Developer',
            'location': 'India',
            'skills': 'Python, Django',
            'password': 'password123',
        }, content_type='application/json')
        self.assertEqual(bob.get('/api/jobs/log/').json()['counts']['total'], 0)
        bob_chat = bob.get('/api/assistant/chat/?sessionId=alice-chat-1').json()
        self.assertEqual(bob_chat['messages'], [])

    def test_encryption_and_email_alert_parser(self):
        token = encrypt_secret('super-secret-app-pw')
        self.assertTrue(token.startswith('v1:'))
        self.assertEqual(decrypt_secret(token), 'super-secret-app-pw')
        self.assertEqual(decrypt_secret(token[:-2] + 'xx'), '')

        rows = parse_job_alert_email(
            sender='Naukri Alerts <jobalerts@naukri.com>',
            subject='Python Django Developer at CloudTech India',
            plain_text=(
                'Hiring Python Django SQL developer in Bengaluru. '
                'Call HR on +91 9812345678 or email talent@cloudtech.in. '
                'Apply: https://www.naukri.com/job-listings-python-django-12345'
            ),
            html_text='<a href="https://www.naukri.com/unsubscribe">Unsubscribe</a>',
            received_iso='2026-12-24',
            user_email='alice@gmail.com',
            profile={'skills': ['Python', 'Django', 'SQL'], 'location': 'Bengaluru', 'targetRole': 'Python Developer'},
        )
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row['source'], 'Naukri')
        self.assertEqual(row['apply_email'], 'talent@cloudtech.in')
        self.assertEqual(row['apply_phone'], '+919812345678')
        self.assertIn('from: jobalerts@naukri.com', row['reason'].lower())
        self.assertIn('naukri.com/job-listings-python-django-12345', row['apply_url'])

    def test_owner_retains_legacy_access_and_app_password_connect(self):
        # Owner account retains access to legacy jobs & profile
        owner_user = User.objects.create_user(username='satish166', password='ownerpassword')
        owner_client = Client()
        login_res = owner_client.post(
            '/api/auth/login/',
            data={'username': 'satish166', 'password': 'ownerpassword'},
            content_type='application/json',
        )
        self.assertEqual(login_res.status_code, 200)
        self.assertTrue(login_res.json()['isOwner'])
        self.assertEqual(owner_client.get('/api/jobs/log/').json()['counts']['total'], 1)
        self.assertEqual(owner_client.get('/api/profile/').json()['profile']['fullName'], 'Legacy Owner Private')

        # Regular user App Password IMAP verification & disconnect flow
        u_client = Client()
        u_client.post('/api/auth/signup/', data={
            'username': 'priya_dev',
            'fullName': 'Priya Dev',
            'email': 'priya@gmail.com',
            'targetRole': 'Data Analyst',
            'location': 'India',
            'skills': 'Python, SQL',
            'password': 'password123',
        }, content_type='application/json')

        user_obj = User.objects.get(username='priya_dev')
        fake_acct = UserEmailAccount.objects.create(
            user=user_obj,
            provider='app_password',
            email='priya@gmail.com',
            app_password_enc=encrypt_secret('aaaa bbbb cccc dddd'),
            scopes='imap,smtp',
        )
        with patch('jobs.views.test_and_save_app_password', return_value=fake_acct), patch('jobs.views.sync_user_gmail_jobs', return_value=[{'dedupe_key': 'k1'}]):
            conn_res = u_client.post('/api/email/connect-app-password/', data={
                'email': 'priya@gmail.com', 'appPassword': 'aaaa bbbb cccc dddd',
            }, content_type='application/json')
        self.assertEqual(conn_res.status_code, 200)
        self.assertTrue(conn_res.json()['emailAccount']['connected'])
        self.assertEqual(conn_res.json()['syncedCount'], 1)

        disc_res = u_client.post('/api/email/disconnect/', data={}, content_type='application/json')
        self.assertEqual(disc_res.status_code, 200)
        self.assertFalse(disc_res.json()['emailAccount']['connected'])

        # Google OAuth callback attaches user and saves encrypted tokens
        with override_settings(GOOGLE_OAUTH_CLIENT_ID='cid', GOOGLE_OAUTH_CLIENT_SECRET='csec'):
            start_res = self.guest.get('/api/auth/google/start/?intent=login')
            self.assertEqual(start_res.status_code, 302)
            state_val = self.guest.session['google_oauth_state']
            with patch('jobs.views.exchange_google_code', return_value={'access_token': 'at', 'refresh_token': 'rt', 'expires_in': 3600, 'scope': 'openid email gmail.readonly gmail.send'}), \
                 patch('jobs.views.fetch_google_userinfo', return_value={'email': 'neha.oauth@gmail.com', 'name': 'Neha OAuth'}), \
                 patch('jobs.views.sync_user_gmail_jobs', return_value=[]):
                cb_res = self.guest.get(f'/api/auth/google/callback/?code=abc&state={state_val}')
            self.assertEqual(cb_res.status_code, 302)
            self.assertIn('gmail_connected=1', cb_res['Location'])
            neha_me = self.guest.get('/api/auth/me/').json()
            self.assertTrue(neha_me['authenticated'])
            self.assertEqual(neha_me['email'], 'neha.oauth@gmail.com')
            self.assertTrue(neha_me['emailAccount']['connected'])
            self.assertTrue(neha_me['emailAccount']['canSendEmail'])


class SiteAccessAndOptionalMiddlewareTests(TestCase):
    @staticmethod
    def _basic_header(username: str, password: str) -> str:
        token = base64.b64encode(f'{username}:{password}'.encode('utf-8')).decode('ascii')
        return f'Basic {token}'

    def test_site_opens_directly_to_login_register_even_when_debug_false(self):
        client = Client()
        with override_settings(DEBUG=False):
            res = client.get('/')
            self.assertEqual(res.status_code, 200)
            self.assertIn('id="start-auth-screen"', res.content.decode('utf-8'))

    @modify_settings(MIDDLEWARE={'append': 'job_dhundo.middleware.SitePasswordMiddleware'})
    def test_optional_site_password_middleware_still_works_when_enabled(self):
        client = Client()
        with patch.dict(os.environ, {'SITE_PASSWORD': 'phase1-secret-pass'}):
            no_auth = client.get('/')
            self.assertEqual(no_auth.status_code, 401)
            self.assertIn('Basic', no_auth.get('WWW-Authenticate', ''))

            wrong_pw = client.get('/', HTTP_AUTHORIZATION=self._basic_header('anyuser', 'wrong-pass'))
            self.assertEqual(wrong_pw.status_code, 401)

            for uname in ('satish', 'admin', ''):
                ok = client.get('/', HTTP_AUTHORIZATION=self._basic_header(uname, 'phase1-secret-pass'))
                self.assertEqual(ok.status_code, 200)

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('SITE_PASSWORD', None)
            with override_settings(DEBUG=False):
                self.assertEqual(client.get('/').status_code, 503)
            with override_settings(DEBUG=True):
                self.assertEqual(client.get('/').status_code, 200)

    def test_seed_jobs_json_has_no_dummy_jobs_and_cleans_legacy_dummy_rows(self):
        seed_path = Path(__file__).resolve().parents[1] / 'data' / 'seed-jobs.json'
        rows = json.loads(seed_path.read_text(encoding='utf-8'))
        self.assertEqual(rows, [])
        TrackedJob.objects.create(
            dedupe_key='dummy-old-stale-job',
            title='Stale Dummy Job',
            company='Fake Co',
        )
        call_command('seed_jobs')
        self.assertEqual(TrackedJob.objects.filter(dedupe_key__startswith='dummy-').count(), 0)


@override_settings(DEBUG=True)
class AssistantMailIntentTests(TestCase):
    def setUp(self):
        env_patcher = patch.dict(os.environ, {'SITE_PASSWORD': ''})
        env_patcher.start()
        self.addCleanup(env_patcher.stop)
        self.user = User.objects.create_user(username='neha_mail', email='neha@example.com', password='Password123!')
        self.client_user = Client()
        self.client_user.force_login(self.user)
        UserProfile.objects.create(
            owner=self.user,
            full_name='Neha Sharma',
            email='neha@example.com',
            target_role='Python Developer',
            skills_csv='Python, Django, SQL',
        )
        UserEmailAccount.objects.create(
            user=self.user,
            provider='app_password',
            email='neha.gmail@gmail.com',
            app_password_enc=encrypt_secret('abcd efgh ijkl mnop'),
        )
        self.db_email_job = TrackedJob.objects.create(
            owner=self.user,
            dedupe_key='acme-corp|qa-automation-engineer',
            title='QA Automation Engineer',
            company='Acme Corp',
            job_location='Remote',
            source='LinkedIn · From Gmail',
            apply_email='hr@acmecorp.example',
            score=6,
            reason='Selenium QA opening · Gmail sender: alerts@linkedin.com',
        )
        self.context_jobs = [
            {
                'dedupe_key': 'yoummday|python-ai-engineer',
                'title': 'Python AI Engineer',
                'company': 'Yoummday',
                'job_location': 'Remote',
                'source': 'Remotive',
                'apply_email': '',
                'apply_url': 'https://jobs.example.com/yoummday',
                'score': 9,
                'matchedSkills': ['Python'],
            },
            {
                'dedupe_key': 'betalabs|django-developer',
                'title': 'Django Developer',
                'company': 'BetaLabs',
                'job_location': 'Bengaluru',
                'source': 'Indeed',
                'apply_email': 'talent@betalabs.example',
                'apply_url': 'https://jobs.example.com/betalabs',
                'score': 8,
                'matchedSkills': ['Python', 'Django'],
            },
        ]

    def _chat(self, message: str):
        res = self.client_user.post(
            '/api/assistant/chat/',
            data=json.dumps({'message': message, 'sessionId': 'mail-qa', 'contextJobs': self.context_jobs}),
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 200)
        return res.json()

    def test_generic_mail_krwao_picks_email_bearing_job_and_opens_modal(self):
        data = self._chat('job mail krwa k dekho')
        ca = data.get('clientAction') or {}
        self.assertEqual(ca.get('type'), 'open_apply_modal')
        self.assertEqual(ca.get('to'), 'talent@betalabs.example')
        self.assertTrue(ca.get('hasEmail'))
        draft_cards = [c for c in data['assistantMessage']['cards'] if c['type'] == 'email_draft']
        self.assertEqual(len(draft_cards), 1)
        self.assertEqual(draft_cards[0]['to'], 'talent@betalabs.example')

    def test_pehli_job_par_mail_apply_not_hijacked_by_email_filter(self):
        data = self._chat('Pehli job par mail apply karo')
        ca = data.get('clientAction') or {}
        self.assertEqual(ca.get('type'), 'open_apply_modal')
        self.assertEqual(ca['job']['company'], 'Yoummday')
        self.assertEqual(ca.get('to'), '')
        self.assertTrue(ca.get('focusTo'))

    def test_named_company_mail_bhejo_with_missing_email_includes_alternatives(self):
        data = self._chat('Yoummday ko mail bhejo')
        ca = data.get('clientAction') or {}
        self.assertEqual(ca.get('type'), 'open_apply_modal')
        self.assertEqual(ca['job']['company'], 'Yoummday')
        self.assertFalse(ca.get('hasEmail'))
        picks = [c for c in data['assistantMessage']['cards'] if c['type'] == 'job_picks']
        self.assertTrue(picks)
        alt_emails = [j.get('apply_email') for j in picks[0]['jobs'] if j.get('apply_email')]
        self.assertIn('talent@betalabs.example', alt_emails)
        self.assertIn('hr@acmecorp.example', alt_emails)

    def test_sirf_email_wali_dikhao_still_filters_contact_email(self):
        data = self._chat('Sirf email wali dikhao')
        ca = data.get('clientAction') or {}
        self.assertEqual(ca.get('type'), 'filter_contact')
        self.assertEqual(ca.get('value'), 'email')

    def test_chat_confirm_apply_sends_via_connected_user_gmail(self):
        draft_res = self._chat('job mail krwa k dekho')
        draft = [c for c in draft_res['assistantMessage']['cards'] if c['type'] == 'email_draft'][0]
        with patch('jobs.views.send_via_user_gmail', return_value={'messageId': 'msg-1', 'fromEmail': 'neha.gmail@gmail.com'}) as mock_send:
            apply_res = self.client_user.post(
                '/api/apply/email/',
                data=json.dumps({
                    'to': draft['to'],
                    'subject': draft['subject'],
                    'body': draft['body'],
                    'confirmed': True,
                    'job': draft['job'],
                }),
                content_type='application/json',
            )
        self.assertEqual(apply_res.status_code, 200)
        body = apply_res.json()
        self.assertTrue(body['sent'])
        self.assertEqual(body['fromEmail'], 'neha.gmail@gmail.com')
        mock_send.assert_called_once()

    def test_conversational_hinglish_chat_does_not_dump_unwanted_jobs(self):
        hi_res = self._chat('Hello')
        self.assertEqual(hi_res['assistantMessage']['cards'], [])
        self.assertIn('Kaise ho', hi_res['assistantMessage']['content'])
        self.assertIn('UniJobHub AI Career Assistant', hi_res['assistantMessage']['content'])

        wellbeing_res = self._chat('kase ho')
        self.assertEqual(wellbeing_res['assistantMessage']['cards'], [])
        self.assertIn('theek hoon', wellbeing_res['assistantMessage']['content'])
        self.assertIn('help karta hoon', wellbeing_res['assistantMessage']['content'])

        resume_res = self._chat('hello apna resume share klrdo me job share kr dunga')
        self.assertEqual(resume_res['assistantMessage']['cards'], [])
        self.assertIn('Target Role', resume_res['assistantMessage']['content'])
        self.assertIn('Neha Sharma', resume_res['assistantMessage']['content'])

        thanks_res = self._chat('Thik hoon, thanks!')
        self.assertEqual(thanks_res['assistantMessage']['cards'], [])
        self.assertIn('ready hoon', thanks_res['assistantMessage']['content'])

        # Actionable mixed greeting + job query still searches jobs!
        search_res = self._chat('Hello, Python jobs dikhao')
        picks = [c for c in search_res['assistantMessage']['cards'] if c['type'] == 'job_picks']
        self.assertTrue(picks)

    def test_unijobhub_brand_and_favicon_rendered(self):
        home = self.client_user.get('/')
        self.assertEqual(home.status_code, 200)
        html = home.content.decode('utf-8')
        self.assertIn('<title>UniJobHub', html)
        self.assertIn('UniJobHub', html)
        self.assertNotIn('Job Dhundo', html)
        self.assertNotIn('job_dhundo', html.split('<script', 1)[0])

        fav = self.client_user.get('/favicon.ico')
        self.assertEqual(fav.status_code, 200)
        self.assertIn('image/svg+xml', fav['Content-Type'])
        self.assertIn('ujh-g-fav', fav.content.decode('utf-8'))
        self.assertIn('id="btn-assistant-resume-upload"', html)
        self.assertIn('id="btn-drawer-resume-upload"', html)
        self.assertIn('id="assistant-resume-input"', html)

    def test_assistant_resume_upload_command_and_chat_persistence(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        cmd_res = self._chat('upload resume pdf')
        ca = cmd_res.get('clientAction') or {}
        self.assertEqual(ca.get('type'), 'open_resume_picker')
        action_cards = [c for c in cmd_res['assistantMessage']['cards'] if c['type'] == 'action_button']
        self.assertTrue(action_cards)
        self.assertEqual(action_cards[0]['action'], 'upload_resume')

        fake_pdf = SimpleUploadedFile('neha_resume.pdf', b'%PDF-1.4 dummy', content_type='application/pdf')
        parsed_mock = {
            'pages': 1,
            'extracted': {
                'fullName': 'Neha Sharma',
                'skills': ['Python', 'Django', 'SQL'],
                'experience': '2 years',
            },
        }
        with patch('jobs.views.extract_profile_from_pdf_bytes', return_value=parsed_mock), \
             patch('jobs.views.search_all_platforms', return_value={'jobs': self.context_jobs}):
            up_res = self.client_user.post(
                '/api/profile/resume-upload/',
                data={'file': fake_pdf, 'sessionId': 'mail-qa'},
            )
        self.assertEqual(up_res.status_code, 200)
        body = up_res.json()
        self.assertTrue(body['ok'])
        self.assertIn('userMessage', body)
        self.assertIn('assistantMessage', body)
        self.assertIn('neha_resume.pdf', body['userMessage']['content'])
        self.assertTrue(any(c['type'] == 'job_picks' for c in body['assistantMessage']['cards']))

    def test_blocks_noreply_and_portal_emails_keeps_only_actual_company_email(self):
        from jobs.services.utils import sanitize_apply_email

        blocked = (
            'jobalerts-noreply@linkedin.com',
            'messages-noreply@linkedin.com',
            'jobs-listings@linkedin.com',
            'noreply@glassdoor.com',
            'alerts@naukri.com',
            'info@alerts.foundit.in',
            'careers-noreply@company.com',
            'notifications@indeed.com',
        )
        for bad in blocked:
            self.assertEqual(sanitize_apply_email(bad), '', f'Expected blocked: {bad}')

        self.assertEqual(sanitize_apply_email('hr@cloudtech.in'), 'hr@cloudtech.in')
        self.assertEqual(sanitize_apply_email('talent@startup.io'), 'talent@startup.io')

        # Glassdoor/LinkedIn alert with NO actual recruiter email returns blank apply_email
        no_hr_rows = parse_job_alert_email(
            sender='Glassdoor Jobs <noreply@glassdoor.com>',
            subject='Python Engineer at DataPulse',
            plain_text='Apply on Glassdoor: https://www.glassdoor.com/job-listing/12345',
            html_text='<a href="https://www.glassdoor.com/job-listing/12345">Python Engineer</a>',
            received_iso='2026-12-30',
            user_email='vandana@gmail.com',
            profile={'skills': ['Python'], 'location': 'India', 'targetRole': 'Python Engineer'},
        )
        self.assertEqual(len(no_hr_rows), 1)
        self.assertEqual(no_hr_rows[0]['apply_email'], '')

        # Multi-job LinkedIn digest extracts mailto: company email ONLY for matching company
        digest_rows = parse_job_alert_email(
            sender='LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>',
            subject='New jobs match your alert',
            plain_text='AlphaTech Hiring Python Dev in Pune. Contact hr@alphatech.in for AlphaTech only. BetaSoft React Dev in Delhi.',
            html_text=(
                '<a href="https://www.linkedin.com/jobs/view/101">Python Developer - AlphaTech</a>'
                '<a href="mailto:hr@alphatech.in">Email AlphaTech HR</a>'
                '<a href="https://www.linkedin.com/jobs/view/102">React Developer - BetaSoft</a>'
            ),
            received_iso='2026-12-30',
            user_email='vandana@gmail.com',
            profile={'skills': ['Python', 'React'], 'location': 'India', 'targetRole': 'Developer'},
        )
        self.assertEqual(len(digest_rows), 2)
        by_company = {r['company']: r for r in digest_rows}
        self.assertEqual(by_company['AlphaTech']['apply_email'], 'hr@alphatech.in')
        self.assertEqual(by_company['BetaSoft']['apply_email'], '')

        # Dirty DB row with info@alerts.foundit.in is sanitized cleanly by TrackedJob.to_dict()
        dirty = TrackedJob.objects.create(
            owner=self.user,
            dedupe_key='foundit-test|backend-dev',
            title='Backend Dev',
            company='Foundit Listing Co',
            source='Foundit',
            apply_email='info@alerts.foundit.in',
            reason='From: jobs-noreply@linkedin.com · New opening',
        )
        d_dict = dirty.to_dict()
        self.assertEqual(d_dict['apply_email'], '')
        self.assertEqual(d_dict['sender_email'], '')
        self.assertTrue(d_dict['fromGmail'])

    def test_rejects_linkedin_messages_and_invitations_as_jobs(self):
        self.assertEqual(
            parse_job_alert_email(
                sender='Nikhil via LinkedIn <messages-noreply@linkedin.com>',
                subject='Nikhil just messaged you',
                plain_text='Nikhil just messaged you on LinkedIn: https://www.linkedin.com/comm/messaging/thread/123',
                html_text='<a href="https://www.linkedin.com/comm/messaging/thread/123">Reply to Nikhil</a>',
                received_iso='2026-12-30',
                user_email='vandana@gmail.com',
                profile={'skills': ['Python'], 'location': 'India', 'targetRole': 'Developer'},
            ),
            [],
        )
        self.assertEqual(
            parse_job_alert_email(
                sender='Muskan via LinkedIn <invitations@linkedin.com>',
                subject='Muskan accepted your invitation, explore their network',
                plain_text='Muskan accepted your invitation, explore their network https://www.linkedin.com/mynetwork/',
                html_text='<a href="https://www.linkedin.com/mynetwork/">Explore network</a>',
                received_iso='2026-12-30',
                user_email='vandana@gmail.com',
                profile={'skills': ['Python'], 'location': 'India', 'targetRole': 'Developer'},
            ),
            [],
        )
        # Valid LinkedIn Job Alert still parses cleanly!
        valid_li = parse_job_alert_email(
            sender='LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>',
            subject='Python Developer jobs for you',
            plain_text='New job opening: Python Backend Developer at CloudScale India.',
            html_text='<a href="https://www.linkedin.com/jobs/view/987654">Python Backend Developer at CloudScale</a>',
            received_iso='2026-12-30',
            user_email='vandana@gmail.com',
            profile={'skills': ['Python'], 'location': 'India', 'targetRole': 'Python Developer'},
        )
        self.assertEqual(len(valid_li), 1)
        self.assertEqual(valid_li[0]['company'], 'CloudScale')

        # Stored social noise rows are hidden from tracker & discover APIs
        TrackedJob.objects.create(
            owner=self.user,
            dedupe_key='linkedin|muskan-accepted',
            title='Muskan accepted your invitation, explore their network',
            company='LinkedIn',
            source='LinkedIn',
            apply_url='https://www.linkedin.com/mynetwork/',
            status='saved',
            reason='From: invitations@linkedin.com · Muskan accepted your invitation',
        )
        log_res = self.client_user.get('/api/jobs/log/').json()
        keys = {j['dedupe_key'] for j in log_res['jobs']}
        self.assertNotIn('linkedin|muskan-accepted', keys)

    def test_contact_enrichment_and_find_contact_endpoint(self):
        from types import SimpleNamespace
        from jobs.services.utils import sanitize_apply_email

        self.assertEqual(sanitize_apply_email('customer-support@yoummday.com'), '')
        self.assertEqual(sanitize_apply_email('invitations@linkedin.com'), '')
        self.assertEqual(sanitize_apply_email('error-lite+32@duckduckgo.com'), '')

        TrackedJob.objects.create(
            owner=self.user,
            dedupe_key='cloudnine-ai|ml-engineer',
            title='ML Engineer',
            company='CloudNine AI',
            source='LinkedIn',
            apply_url='https://www.linkedin.com/jobs/view/555',
            apply_email='',
            apply_phone='',
        )

        def fake_get(url, **kwargs):
            if 'autocomplete.clearbit.com' in url:
                return SimpleNamespace(ok=True, status_code=200, content=b'ok', headers={'Content-Type': 'application/json'}, json=lambda: [{'name': 'CloudNine AI', 'domain': 'cloudnine.ai'}], text='')
            if 'cloudnine.ai/careers' in url:
                html = '<html><body><a href="mailto:careers@cloudnine.ai">Email HR</a> Call +91 9876543210</body></html>'
                return SimpleNamespace(ok=True, status_code=200, content=html.encode(), headers={'Content-Type': 'text/html'}, text=html)
            return SimpleNamespace(ok=False, status_code=404, content=b'', headers={}, text='')

        with patch('jobs.services.contacts.requests.get', side_effect=fake_get):
            res = self.client_user.post(
                '/api/jobs/find-contact/',
                data=json.dumps({
                    'job': {
                        'dedupe_key': 'cloudnine-ai|ml-engineer',
                        'title': 'ML Engineer',
                        'company': 'CloudNine AI',
                        'apply_url': 'https://www.linkedin.com/jobs/view/555',
                    },
                    '_bypassTestGuard': True,
                }),
                content_type='application/json',
            )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body['found'])
        self.assertEqual(body['apply_email'], 'careers@cloudnine.ai')
        self.assertEqual(body['apply_phone'], '+919876543210')

        refreshed = TrackedJob.objects.get(owner=self.user, dedupe_key='cloudnine-ai|ml-engineer')
        self.assertEqual(refreshed.apply_email, 'careers@cloudnine.ai')
        self.assertEqual(refreshed.apply_phone, '+919876543210')

    def test_blocks_svg_assets_domain_mismatch_and_footer_noise(self):
        from jobs.services.contacts import _domain_matches_company
        from jobs.services.user_gmail import is_non_job_social_row
        from jobs.services.utils import sanitize_apply_email

        self.assertEqual(sanitize_apply_email('13x13-dot-dark@3x-wmem1vevpx.svg'), '')
        self.assertEqual(sanitize_apply_email('avatar@2x-cdn.png'), '')
        self.assertEqual(sanitize_apply_email('legal@supabase.com'), '')

        self.assertFalse(_domain_matches_company('coherentmarketinsights.com', 'Cohere'))
        self.assertTrue(_domain_matches_company('cohere.com', 'Cohere'))

        noisy_rows = [
            ('Vandana, your posts got 74 impressions last week', 'LinkedIn Hiring', 'https://www.linkedin.com/feed/'),
            ('\u200b Add pay \u200b', 'BelWo Services (India) Pvt. Ltd.', 'https://in.indeed.com/survey'),
            ('\u200b This is a bad match \u200b', 'BelWo Services (India) Pvt. Ltd.', 'https://in.indeed.com/survey'),
            ('You are a 98% Match! View your Candidate Status', 'Indeed', 'https://in.indeed.com/status'),
            ('New jobs in Una, Himachal Pradesh. Apply Now.', 'Indeed', 'https://in.indeed.com/jobs'),
            ('Still', 'Company', 'https://in.indeed.com/prefs'),
            ('𝗬𝗼𝘂𝗿 𝗖𝗩 𝗶𝘀 𝗶𝗻 𝗵𝗶𝗴𝗵 𝗱𝗲𝗺𝗮𝗻𝗱 for Designer roles in Mohali;', 'Indeed', 'https://in.indeed.com/prefs'),
            ('A new company (Ankit Steels) is hiring;', 'Indeed', 'https://in.indeed.com/cmp'),
            ('Help Centre', 'Indeed', 'https://in.indeed.com/help'),
            ('Pause these emails', 'Indeed', 'https://in.indeed.com/prefs'),
            ('Edit profile', 'Indeed', 'https://in.indeed.com/prefs'),
            ('Confirm your details', 'Foundit', 'https://www.foundit.in/update-profile'),
            ('Privacy Notice', 'Foundit', 'https://www.foundit.in/privacy'),
            ('Terms of Use', 'Foundit', 'https://www.foundit.in/terms'),
            ('View more posts', 'Glassdoor', 'https://www.glassdoor.co.in/Community'),
            ('Big Law Associate Giving notice on Christmas Day? Yay or nay? 17 28 comments', 'Glassdoor', 'https://www.glassdoor.co.in/Community/post'),
            ('Frontend jobs', 'LinkedIn Hiring', 'https://www.linkedin.com/jobs/search'),
            ('Beyond Lead Generation: How AI Turns Conversations Into Conversions', 'LinkedIn', 'https://www.linkedin.com/pulse/beyond-lead-gen'),
        ]
        for t, c, u in noisy_rows:
            self.assertTrue(is_non_job_social_row(t, c, '', u), f'Expected blocked noise row: {t}')

        # Assistant contact search query routes to #0D and targets exact named company even when NOT in contextJobs!
        with patch('jobs.views.enrich_job_contact', return_value={'apply_email': 'careers@gitlab.example', 'apply_phone': ''}) as mock_enrich:
            res = self._chat('GitLab ki company mail search karo')
        mock_enrich.assert_called_once()
        called_job = mock_enrich.call_args[0][0]
        self.assertEqual(called_job['company'].lower(), 'gitlab')
        self.assertIn('Gitlab', res['assistantMessage']['content'])
