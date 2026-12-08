"""Request-scoped BYOK adapters. Secrets never participate in cache identities."""
from contextvars import ContextVar
from dataclasses import dataclass,field
import ipaddress
import json
import os
import socket
import time
from urllib.error import HTTPError,URLError
from urllib.parse import urlsplit
from urllib.request import Request,build_opener

from .usage import request_started,record_usage,output_limit


@dataclass(frozen=True)
class ClientSettings:
    provider:str
    model:str
    base_url:str
    protocol:str='chat_completions'
    api_key:str=field(default='',repr=False)
    reasoning:str=''
    revision:str=''
    pricing:dict|None=None


ACTIVE_CLIENT=ContextVar('reader_client',default=None)


def run_with_client(settings,fn,*args):
    token=ACTIVE_CLIENT.set(settings)
    try:return fn(*args)
    finally:ACTIVE_CLIENT.reset(token)
HOSTS={'api.openai.com','api.deepseek.com','dashscope.aliyuncs.com','dashscope-intl.aliyuncs.com',
    'dashscope-us.aliyuncs.com','api.siliconflow.cn','api.moonshot.cn'}


def validate_base(value):
    parsed=urlsplit(value)
    allowed=HOSTS|{s.strip() for s in os.getenv('LUMINA_ALLOWED_API_HOSTS','').split(',') if s.strip()}
    if (parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None,443)
        or parsed.query or parsed.fragment or len(value)>240
        or not (parsed.hostname in allowed or parsed.hostname.endswith('.maas.aliyuncs.com'))):
        raise ValueError('API地址必须为允许的服务商HTTPS地址；自定义域名需管理员加入允许列表。')
    return value.rstrip('/')


def public_destination(base):
    for row in socket.getaddrinfo(urlsplit(base).hostname,443,type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(row[4][0]).is_global:raise ValueError('API地址解析到非公网地址，已拒绝连接。')


def invoke(settings,messages,tokens,response_format,length_error):
    from .model_client import NoRedirect
    if not settings.api_key or settings.provider=='unconfigured':raise ValueError('请先配置自己的模型API。')
    base=validate_base(settings.base_url);public_destination(base)
    if settings.protocol=='responses':
        payload={'model':settings.model,'input':messages,'max_output_tokens':output_limit(tokens+6000),'store':False}
        if settings.reasoning:payload['reasoning']={'effort':settings.reasoning}
        if response_format:payload['text']={'format':{'type':'json_schema',**response_format['json_schema']} if response_format['type']=='json_schema' else response_format}
        endpoint=base+'/responses'
    else:
        payload={'model':settings.model,'messages':messages,'max_tokens':output_limit(tokens),'stream':False}
        if response_format:payload['response_format']={'type':'json_object'}
        if settings.provider=='qwen':payload['enable_thinking']=False
        endpoint=base+'/chat/completions'
    req=Request(endpoint,data=json.dumps(payload,ensure_ascii=False).encode(),
        headers={'Authorization':'Bearer '+settings.api_key,'Content-Type':'application/json'})
    for attempt in range(2):
        request_started()
        try:
            with build_opener(NoRedirect()).open(req,timeout=180) as response:data=json.load(response)
            break
        except HTTPError as error:
            code=error.code;error.close()
            if attempt or code not in {429,500,502,503,504}:raise OSError(f'模型服务返回HTTP {code}，请检查配置或稍后重试。') from None
            time.sleep(1)
        except (URLError,TimeoutError,ConnectionError):
            if attempt:raise OSError('模型服务连接失败，请稍后重试。') from None
            time.sleep(1)
    usage=dict(data.get('usage') or {})
    if 'prompt_cache_hit_tokens' in usage and not usage.get('prompt_tokens_details'):
        usage['prompt_tokens_details']={'cached_tokens':usage['prompt_cache_hit_tokens']}
    if settings.pricing:usage['_lumina_pricing']=settings.pricing
    else:usage['_lumina_unpriced']=True
    record_usage(data.get('model',settings.model),usage,data.get('service_tier','default'))
    if settings.protocol=='responses':
        if data.get('status')=='incomplete':raise length_error('模型输出达到长度上限')
        text='\n'.join(p.get('text','') for item in data.get('output',[]) if item.get('type')=='message'
            for p in item.get('content',[]) if p.get('type')=='output_text')
    else:
        choice=(data.get('choices') or [{}])[0]
        if choice.get('finish_reason')=='length':raise length_error('模型输出达到长度上限')
        text=choice.get('message',{}).get('content')
    if not isinstance(text,str) or not text.strip():raise ValueError('模型未返回可用正文。')
    return text
