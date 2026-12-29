import base64
import json
import os
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase, override_settings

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
        self.assertIn('id="btn-explore-guest"', html)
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


class SitePasswordMiddlewareTests(TestCase):
    @staticmethod
    def _basic_header(username: str, password: str) -> str:
        token = base64.b64encode(f'{username}:{password}'.encode('utf-8')).decode('ascii')
        return f'Basic {token}'

    def test_401_without_or_wrong_password_and_allows_any_username_with_valid_password(self):
        client = Client()
        with patch.dict(os.environ, {'SITE_PASSWORD': 'phase1-secret-pass'}):
            no_auth = client.get('/')
            self.assertEqual(no_auth.status_code, 401)
            self.assertIn('Basic', no_auth.get('WWW-Authenticate', ''))

            api_no_auth = client.get('/api/status/')
            self.assertEqual(api_no_auth.status_code, 401)

            wrong_pw = client.get('/', HTTP_AUTHORIZATION=self._basic_header('anyuser', 'wrong-pass'))
            self.assertEqual(wrong_pw.status_code, 401)

            bad_scheme = client.get('/', HTTP_AUTHORIZATION='Bearer phase1-secret-pass')
            self.assertEqual(bad_scheme.status_code, 401)

            bad_b64 = client.get('/', HTTP_AUTHORIZATION='Basic !!!not-base64!!!')
            self.assertEqual(bad_b64.status_code, 401)

            no_colon = client.get(
                '/',
                HTTP_AUTHORIZATION='Basic ' + base64.b64encode(b'onlyusername').decode('ascii'),
            )
            self.assertEqual(no_colon.status_code, 401)

            for uname in ('satish', 'admin', 'random_user', ''):
                ok = client.get('/', HTTP_AUTHORIZATION=self._basic_header(uname, 'phase1-secret-pass'))
                self.assertEqual(ok.status_code, 200)

            api_ok = client.get('/api/status/', HTTP_AUTHORIZATION=self._basic_header('guest', 'phase1-secret-pass'))
            self.assertEqual(api_ok.status_code, 200)

        with patch.dict(os.environ, {'SITE_PASSWORD': 'pw:with:colons'}):
            colon_ok = client.get('/', HTTP_AUTHORIZATION=self._basic_header('someone', 'pw:with:colons'))
            self.assertEqual(colon_ok.status_code, 200)

    def test_unset_site_password_allows_only_when_debug_true(self):
        client = Client()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('SITE_PASSWORD', None)
            with override_settings(DEBUG=False):
                blocked = client.get('/')
                self.assertEqual(blocked.status_code, 503)

            with override_settings(DEBUG=True):
                allowed = client.get('/')
                self.assertEqual(allowed.status_code, 200)

    def test_seed_jobs_json_is_dummy_data_and_loads_cleanly(self):
        seed_path = Path(__file__).resolve().parents[1] / 'data' / 'seed-jobs.json'
        rows = json.loads(seed_path.read_text(encoding='utf-8'))
        self.assertGreaterEqual(len(rows), 1)
        for row in rows:
            self.assertTrue(row['dedupe_key'].startswith('dummy-'))
            self.assertIn('example.', row['apply_url'])
            if row['apply_email']:
                self.assertIn('example.', row['apply_email'])
            self.assertEqual(row['apply_phone'], '')
        call_command('seed_jobs')
        self.assertEqual(TrackedJob.objects.filter(dedupe_key__startswith='dummy-').count(), len(rows))
