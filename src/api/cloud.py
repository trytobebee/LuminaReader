"""Opt-in public-service boundary. Local V1 behavior remains available."""
import hmac
import os
from pathlib import Path
import shutil

from flask import g,request,jsonify
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from .accounts import Accounts
from src.core.pipelines.novel.configured_client import ACTIVE_CLIENT,ClientSettings


def install(app):
    enabled=os.getenv('LUMINA_PUBLIC_SERVICE')=='1';app.config['PUBLIC_SERVICE']=enabled
    if not enabled:
        @app.get('/api/auth/session')
        def local_session():return jsonify({'mode':'local'})
        return
    origin=os.environ['LUMINA_PUBLIC_ORIGIN'].rstrip('/')
    if not origin.startswith('https://'):raise ValueError('Public origin must use HTTPS')
    accounts=Accounts(os.environ['LUMINA_DATA_ROOT'],os.environ['LUMINA_SESSION_SECRET'],os.environ['LUMINA_KEY_ENCRYPTION_KEY'],origin)
    app.extensions['accounts']=accounts
    app.wsgi_app=ProxyFix(app.wsgi_app,x_for=1,x_proto=1,x_host=0)
    public={'/api/auth/session','/api/auth/register','/api/auth/login','/api/auth/verify',
        '/api/auth/resend','/api/auth/forgot','/api/auth/reset','/api/healthz'}

    @app.before_request
    def authorize():
        if not request.path.startswith('/api/'):return
        maximum=4*1024*1024 if request.path=='/api/workspace' else (64*1024*1024 if request.path=='/api/documents' else 16384)
        if request.content_length and request.content_length>maximum:return jsonify({'error':'请求内容过大。'}),413
        token=request.cookies.get('__Host-lumina_session','');g.session_token=token;g.user=accounts.session(token)
        if request.method not in {'GET','HEAD','OPTIONS'}:
            if not request.is_secure:return jsonify({'error':'请通过HTTPS访问。'}),403
            if request.headers.get('Origin')!=origin:return jsonify({'error':'请求来源无效。'}),403
        if request.path in public:return
        if not g.user:return jsonify({'error':'请先登录。'}),401
        if request.method not in {'GET','HEAD','OPTIONS'} and not hmac.compare_digest(request.headers.get('X-CSRF-Token',''),accounts.csrf(token)):
            return jsonify({'error':'会话校验失败，请刷新页面。'}),403
        g.tenant_database=accounts.default_database(g.user['id'])
        client=accounts.profile(g.user['id'],secret=True) or ClientSettings('unconfigured','','',revision='unset')
        g.client_context=ACTIVE_CLIENT.set(client)
        if request.path in {'/api/comparison','/api/index-ablation','/api/compact/status'}:return jsonify({'error':'不存在'}),404

    @app.teardown_request
    def clear_context(error):
        if hasattr(g,'client_context'):ACTIVE_CLIENT.reset(g.client_context)

    @app.after_request
    def secure_headers(response):
        response.headers['Cache-Control']='no-store';response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):return jsonify({'error':error.description}),error.code

    @app.errorhandler(ValueError)
    def validation(error):return jsonify({'error':str(error)}),400

    @app.errorhandler(OverflowError)
    def throttled(error):return jsonify({'error':str(error)}),429

    @app.get('/api/healthz')
    def health():return jsonify({'status':'ok','registration_ready':accounts.mailer.ready})

    @app.get('/api/auth/session')
    def session():return jsonify({'mode':'cloud','user':g.user,'csrf':accounts.csrf(g.session_token) if g.user else None,'registration_ready':accounts.mailer.ready})

    def mail_action(kind,register=False):
        data=request.get_json(silent=True) or {};email=data.get('email','')
        if not isinstance(email,str):raise ValueError('邮箱格式无效。')
        accounts.limit('mail-ip',request.remote_addr or '',5,3600);accounts.limit('mail-email',email.casefold(),3,3600)
        if not accounts.mailer.ready:return jsonify({'error':'验证邮件服务尚未就绪，请稍后注册。'}),503
        try:
            if register:accounts.register(email,data.get('password'))
            else:accounts.send_token(email,kind)
        except OSError:return jsonify({'error':'邮件暂时无法发送，请稍后重试。'}),503
        return jsonify({'message':'如果邮箱可用，验证或重置链接已发送，请检查收件箱。'})

    app.add_url_rule('/api/auth/register','register',lambda:mail_action('verify',True),methods=['POST'])
    app.add_url_rule('/api/auth/resend','resend',lambda:mail_action('verify'),methods=['POST'])
    app.add_url_rule('/api/auth/forgot','forgot',lambda:mail_action('reset'),methods=['POST'])

    @app.post('/api/auth/verify')
    def verify():
        accounts.limit('verify',request.remote_addr or '',30,900)
        accounts.consume((request.get_json(silent=True) or {}).get('token'),'verify')
        return jsonify({'message':'邮箱已验证，请登录。'})

    @app.post('/api/auth/reset')
    def reset():
        accounts.limit('reset',request.remote_addr or '',10,900);data=request.get_json(silent=True) or {}
        accounts.consume(data.get('token'),'reset',data.get('password'))
        return jsonify({'message':'密码已更新，请重新登录。'})

    @app.post('/api/auth/login')
    def login():
        data=request.get_json(silent=True) or {};email=data.get('email','')
        accounts.limit('login-ip',request.remote_addr or '',30,900)
        accounts.limit('login-email',email if isinstance(email,str) else '',10,900)
        token=accounts.login(email,data.get('password'))
        if g.session_token:accounts.logout(g.session_token)
        response=jsonify({'message':'登录成功'})
        response.set_cookie('__Host-lumina_session',token,max_age=7*86400,secure=True,httponly=True,samesite='Lax')
        return response

    @app.post('/api/auth/logout')
    def logout():
        accounts.logout(g.session_token);response=jsonify({'message':'已退出'})
        response.delete_cookie('__Host-lumina_session',secure=True,httponly=True,samesite='Lax');return response

    @app.route('/api/profile',methods=['GET','PUT','DELETE'])
    def profile():
        if request.method=='PUT':accounts.save_profile(g.user['id'],request.get_json(silent=True) or {})
        if request.method=='DELETE':accounts.delete_profile(g.user['id'])
        return jsonify(accounts.profile(g.user['id']) or {'configured':False})

    @app.route('/api/workspace',methods=['GET','PUT'])
    def workspace():
        if request.method=='PUT':accounts.workspace(g.user['id'],request.get_json(silent=True) or {})
        return jsonify(accounts.workspace(g.user['id']) or {})
