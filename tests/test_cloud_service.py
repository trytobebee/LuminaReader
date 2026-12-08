from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
import importlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
from unittest import TestCase
from unittest.mock import patch

from cryptography.fernet import Fernet
from src.core.pipelines.novel.configured_client import ClientSettings,ACTIVE_CLIENT,run_with_client,validate_base,invoke
from src.core.pipelines.novel.model_client import model_identity
from src.core.pipelines.novel.usage import UsageMeter,CURRENT


class CloudBoundaryTest(TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.env=patch.dict(os.environ,{'LUMINA_PUBLIC_SERVICE':'1','LUMINA_PUBLIC_ORIGIN':'https://reader.test',
            'LUMINA_DATA_ROOT':str(self.root),'LUMINA_SESSION_SECRET':'synthetic-test-secret-only',
            'LUMINA_KEY_ENCRYPTION_KEY':Fernet.generate_key().decode(),'LUMINA_DB_PATH':str(self.root/'forbidden-shared.db')})
        self.env.start();self.addCleanup(self.env.stop)
        import src.api.app as api
        self.api=importlib.reload(api);self.addCleanup(self.restore_local)
        self.accounts=api.app.extensions['accounts'];self.accounts.mailer.ready # no send on setup
        self.mail=[];self.sender=patch.object(self.accounts.mailer,'send',side_effect=lambda e,t,k:self.mail.append((e,t,k)))
        self.sender.start();self.addCleanup(self.sender.stop)
        self.ready=patch.object(type(self.accounts.mailer),'ready',property(lambda _:True));self.ready.start();self.addCleanup(self.ready.stop)
        self.a=api.app.test_client();self.b=api.app.test_client()

    def restore_local(self):
        self.env.stop();importlib.reload(self.api)

    def call(self,client,path,method='GET',json=None,**kwargs):
        headers={'Origin':'https://reader.test',**kwargs.pop('headers',{})}
        if method not in {'GET','HEAD'} and not path.startswith('/api/auth/'):
            state=client.get('/api/auth/session',base_url='https://reader.test').get_json()
            if state.get('csrf'):headers.setdefault('X-CSRF-Token',state['csrf'])
        return client.open(path,method=method,json=json,headers=headers,base_url='https://reader.test',**kwargs)

    def signup(self,client,email):
        self.assertEqual(self.call(client,'/api/auth/register','POST',{'email':email,'password':'synthetic-password-123'}).status_code,200)
        token=next(t for e,t,k in reversed(self.mail) if e==email and k=='verify')
        self.assertEqual(self.call(client,'/api/auth/verify','POST',{'token':token}).status_code,200)
        self.assertEqual(self.call(client,'/api/auth/login','POST',{'email':email,'password':'synthetic-password-123'}).status_code,200)
        return self.call(client,'/api/auth/session').get_json()['user']['id']

    def test_unverified_account_cannot_login_and_verification_is_single_use(self):
        self.call(self.a,'/api/auth/register','POST',{'email':'a@example.test','password':'synthetic-password-123'})
        self.assertNotEqual(self.call(self.a,'/api/auth/login','POST',{'email':'a@example.test','password':'synthetic-password-123'}).status_code,200)
        token=self.mail[-1][1]
        self.assertEqual(self.call(self.a,'/api/auth/verify','POST',{'token':token}).status_code,200)
        self.assertEqual(self.call(self.a,'/api/auth/verify','POST',{'token':token}).status_code,400)
        with closing(self.accounts.connect()) as c:
            self.assertNotEqual(c.execute('SELECT password FROM users').fetchone()[0],'synthetic-password-123')

    def test_private_libraries_and_no_shared_default_book(self):
        self.signup(self.a,'a@example.test');self.signup(self.b,'b@example.test')
        self.assertEqual(self.call(self.a,'/api/documents').get_json(),[])
        result=self.call(self.a,'/api/documents','POST',data={'file':(BytesIO('第1章 开始\n顾青走进村子。'.encode()),'private.txt')},content_type='multipart/form-data')
        self.assertEqual(result.status_code,201);identity=result.get_json()['id']
        self.assertEqual(len(self.call(self.a,'/api/documents').get_json()),1)
        self.assertEqual(self.call(self.b,'/api/documents').get_json(),[])
        self.assertEqual(self.call(self.b,'/api/chapters?document_id='+identity).status_code,404)
        self.assertEqual(self.call(self.a,'/api/chapters?document_id='+identity).status_code,200)
        self.assertEqual(self.call(self.a,'/api/chapters?document_id=default').status_code,404)

    def test_profile_keys_are_encrypted_never_echoed_and_isolated(self):
        user=self.signup(self.a,'a@example.test');self.signup(self.b,'b@example.test')
        payload={'provider':'deepseek','model':'deepseek-chat','protocol':'chat_completions',
            'base_url':'https://api.deepseek.com/v1','api_key':'synthetic-private-key-A'}
        response=self.call(self.a,'/api/profile','PUT',payload)
        self.assertEqual(response.status_code,200);self.assertNotIn(payload['api_key'],response.get_data(as_text=True))
        with closing(self.accounts.connect()) as c:
            encrypted=c.execute('SELECT secret FROM profiles WHERE user=?',(user,)).fetchone()[0]
        self.assertNotIn(payload['api_key'].encode(),encrypted)
        self.assertEqual(self.accounts.profile(user,secret=True).api_key,payload['api_key'])
        self.assertFalse(self.call(self.b,'/api/profile').get_json()['configured'])
        self.assertEqual(self.call(self.b,'/api/model').get_json()['provider'],'unconfigured')
        version=response.get_json()['revision'];payload['api_key']=''
        self.assertNotEqual(self.call(self.a,'/api/profile','PUT',payload).get_json()['revision'],version)
        payload.update(provider='openai',base_url='https://api.openai.com/v1')
        self.assertEqual(self.call(self.a,'/api/profile','PUT',payload).status_code,400)

    def test_workspace_and_usage_are_per_user(self):
        a=self.signup(self.a,'a@example.test');self.signup(self.b,'b@example.test')
        self.call(self.a,'/api/workspace','PUT',{'sessions':[{'title':'only-A'}]})
        self.assertEqual(self.call(self.b,'/api/workspace').get_json(),{})
        from src.core.pipelines.novel.spending import Spending
        Spending(self.accounts.default_database(a)).update('test','test','test',{'known_cost_usd':.123,'total_tokens':25},'completed')
        self.assertEqual(self.call(self.a,'/api/usage').get_json()['known_cost_usd'],.123)
        self.assertEqual(self.call(self.b,'/api/usage').get_json()['known_cost_usd'],0)

    def test_csrf_origin_https_and_anonymous_access(self):
        self.assertEqual(self.call(self.a,'/api/documents').status_code,401)
        self.signup(self.a,'a@example.test')
        r=self.a.put('/api/workspace',json={},base_url='https://reader.test',headers={'Origin':'https://reader.test'})
        self.assertEqual(r.status_code,403)
        self.assertEqual(self.call(self.a,'/api/workspace','PUT',{},headers={'Origin':'https://evil.test'}).status_code,403)
        self.assertEqual(self.a.post('/api/auth/login',json={},base_url='http://reader.test',headers={'Origin':'https://reader.test'}).status_code,403)

    def test_reset_revokes_old_sessions_and_keyless_chat_has_no_fallback(self):
        self.signup(self.a,'a@example.test')
        self.assertEqual(self.call(self.a,'/api/chat','POST',{'message':'test'}).status_code,409)
        self.call(self.a,'/api/auth/forgot','POST',{'email':'a@example.test'})
        token=next(t for _,t,k in reversed(self.mail) if k=='reset')
        self.assertEqual(self.call(self.a,'/api/auth/reset','POST',{'token':token,'password':'synthetic-new-password-456'}).status_code,200)
        self.assertEqual(self.call(self.a,'/api/documents').status_code,401)

    def test_expired_links_and_rate_limits(self):
        self.call(self.a,'/api/auth/register','POST',{'email':'a@example.test','password':'synthetic-password-123'})
        token=self.mail[-1][1]
        with closing(self.accounts.connect()) as c:c.execute('UPDATE tokens SET expires=0');c.commit()
        self.assertEqual(self.call(self.a,'/api/auth/verify','POST',{'token':token}).status_code,400)
        for _ in range(10):self.accounts.limit('test','same',10,900)
        with self.assertRaises(OverflowError):self.accounts.limit('test','same',10,900)

    def test_even_identical_books_do_not_share_answer_jobs(self):
        a=self.signup(self.a,'a@example.test');b=self.signup(self.b,'b@example.test')
        ids=[]
        for client in [self.a,self.b]:
            r=self.call(client,'/api/documents','POST',data={'file':(BytesIO('第1章\n同一份测试文本。'.encode()),'same.txt')},content_type='multipart/form-data')
            ids.append(r.get_json()['id'])
        self.assertEqual(*ids)
        from src.core.pipelines.novel.chat_runtime import directory
        db=self.root/'tenants'/a/'library'/ids[0]/'book.db';target=directory(db);target.mkdir(parents=True,exist_ok=True)
        identity='a'*32;(target/(identity+'.json')).write_text(json.dumps({'status':'completed','response':'A-only'}))
        url='/api/chat/jobs/'+identity+'?document_id='+ids[0]
        self.assertEqual(self.call(self.a,url).get_json()['response'],'A-only')
        self.assertEqual(self.call(self.b,url).status_code,404)

    def test_chat_uses_owner_profile_without_server_model_fallback(self):
        self.signup(self.a,'a@example.test')
        self.call(self.a,'/api/profile','PUT',{'provider':'deepseek','model':'private-model','base_url':'https://api.deepseek.com/v1','api_key':'synthetic-own-key'})
        result=self.call(self.a,'/api/documents','POST',data={'file':(BytesIO('第1章\n文本。'.encode()),'own.txt')},content_type='multipart/form-data')
        identity=result.get_json()['id'];observed=[]
        def start(*args,**kwargs):observed.append(ACTIVE_CLIENT.get());return {'status':'running','job_id':'a'*32}
        with patch.object(self.api.chat_runtime,'start',side_effect=start):
            response=self.call(self.a,'/api/chat?document_id='+identity,'POST',{'message':'测试问题'})
        self.assertEqual(response.status_code,202);self.assertEqual(observed[0].model,'private-model')
        self.assertEqual(observed[0].api_key,'synthetic-own-key');self.assertIsNone(ACTIVE_CLIENT.get())


class ConfiguredClientTest(TestCase):
    def test_private_url_redirect_credentials_and_unapproved_hosts_are_rejected(self):
        for url in ['http://api.deepseek.com','https://127.0.0.1/v1','https://169.254.169.254','https://user:pass@api.openai.com/v1','https://api.openai.com.evil.test/v1','https://api.deepseek.com:8443/v1']:
            with self.assertRaises(ValueError):validate_base(url)

    def test_concurrent_clients_never_share_keys_models_or_cache_identity(self):
        barrier=threading.Barrier(2)
        def probe():barrier.wait();return ACTIVE_CLIENT.get().api_key,model_identity()
        a=ClientSettings('deepseek','model-A','https://api.deepseek.com/v1',api_key='synthetic-A',revision='A')
        b=ClientSettings('qwen','model-B','https://dashscope.aliyuncs.com/compatible-mode/v1',api_key='synthetic-B',revision='B')
        with ThreadPoolExecutor(max_workers=2) as pool:
            x=pool.submit(run_with_client,a,probe);y=pool.submit(run_with_client,b,probe)
            self.assertEqual(x.result(),('synthetic-A',['deepseek','model-A','default','profile:A']))
            self.assertEqual(y.result(),('synthetic-B',['qwen','model-B','default','profile:B']))
        self.assertIsNone(ACTIVE_CLIENT.get());self.assertNotIn('synthetic-A',repr(a))

    def test_chat_adapter_and_custom_prices_use_real_receipt_fields(self):
        cfg=ClientSettings('qwen','my-model','https://dashscope.aliyuncs.com/compatible-mode/v1',api_key='synthetic-key',pricing={'input':1,'cached':.1,'cache_write':1.2,'output':2})
        receipt={'choices':[{'message':{'content':'{"answer":"ok"}'},'finish_reason':'stop'}],'usage':{'prompt_tokens':100,'completion_tokens':10,'total_tokens':110}}
        response=BytesIO(json.dumps(receipt).encode());meter=UsageMeter();token=CURRENT.set(meter)
        try:
            with patch('src.core.pipelines.novel.configured_client.public_destination'),patch('src.core.pipelines.novel.configured_client.build_opener') as opener:
                opener.return_value.open.return_value=response
                value=invoke(cfg,[{'role':'user','content':'JSON'}],500,{'type':'json_object'},ValueError)
                request=opener.return_value.open.call_args.args[0];payload=json.loads(request.data)
                self.assertFalse(payload['enable_thinking']);self.assertEqual(payload['response_format']['type'],'json_object')
            self.assertEqual(value,'{"answer":"ok"}');self.assertEqual(meter.summary()['total_tokens'],110)
            self.assertAlmostEqual(meter.summary()['known_cost_usd'],.00012)
        finally:CURRENT.reset(token)

    def test_responses_adapter_and_unpriced_provider_receipts(self):
        cfg=ClientSettings('openai','my-model','https://api.openai.com/v1',protocol='responses',api_key='synthetic-key',reasoning='medium')
        response=BytesIO(json.dumps({'status':'completed','output':[{'type':'message','content':[{'type':'output_text','text':'JSON'}]}],
            'usage':{'input_tokens':100,'output_tokens':10}}).encode())
        meter=UsageMeter();token=CURRENT.set(meter)
        try:
            with patch('src.core.pipelines.novel.configured_client.public_destination'),patch('src.core.pipelines.novel.configured_client.build_opener') as opener:
                opener.return_value.open.return_value=response
                self.assertEqual(invoke(cfg,[{'role':'user','content':'JSON'}],500,{'type':'json_object'},ValueError),'JSON')
                req=opener.return_value.open.call_args.args[0];payload=json.loads(req.data)
                self.assertTrue(req.full_url.endswith('/v1/responses'));self.assertIn('input',payload)
                self.assertEqual(payload['reasoning'],{'effort':'medium'})
            self.assertIsNone(meter.summary()['estimated_cost_usd']);self.assertEqual(meter.summary()['unpriced_requests'],1)
        finally:CURRENT.reset(token)
