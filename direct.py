"""MiraPlay LAN adapter for KazumiWeb."""
import datetime as dt
import ipaddress
import json
import os
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, wait
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

HOST = str(ipaddress.IPv4Address(os.getenv("NAS_IP","192.0.2.10")))
NETWORK = ipaddress.IPv4Network(os.getenv("LAN_CIDR","192.0.2.0/24"))
WEB = os.getenv("WEB", f"http://{HOST}:8333").rstrip("/")
LAN = f"http://{HOST}:8333"
BASE = f"http://{HOST}:8336"
CATEGORIES = ['热门', '今天'] + ['周'+x for x in '一二三四五六日']
pool = ThreadPoolExecutor(10)
slots = threading.BoundedSemaphore(16)
locks = [threading.Lock() for _ in range(64)]

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

def fetch(url, timeout=6, limit=4000000):
    with build_opener(ProxyHandler({}), NoRedirect()).open(url, timeout=timeout) as r:
        body = r.read(limit+1)
        if len(body)>limit:
            raise ValueError('oversize')
        return body

def api(path, timeout=6, **params):
    return json.loads(fetch(WEB+'/api/'+path+('?' + urlencode(params) if params else ''), timeout))

def title(item):
    return (item.get('nameCn') or item['name']).strip()

def normalized(s):
    return ''.join(unicodedata.normalize('NFKC',s).casefold().split())

# Only store recent Web results. On restart an old link is resolved by subject ID.
recent = {}
def remember(items):
    with locks[0]:
        for x in items:
            recent[int(x['id'])] = (time.monotonic(), x)
        while len(recent)>1500:
            recent.pop(next(iter(recent)))

def subject(i):
    stamp,x = recent.get(i,(0,None))
    if x and time.monotonic()-stamp<900:
        return x
    x = api('bangumi/'+str(i),timeout=12)
    if x['id']!=i or x.get('type')!=2:
        raise ValueError('subject')
    remember([x])
    return x

@lru_cache(64)
def listing(path, params, bucket):
    return api(path,timeout=12,**dict(params))

def catalog(word, cat, page):
    if word:
        size=20
        data=listing('bangumi/search',(('keyword',word),('offset',(page-1)*size),('sort','heat')),int(time.time()/120))
    elif cat==1:
        size=24
        data=listing('popular',(('offset',(page-1)*size),),int(time.time()/120))
    else:
        day=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).weekday() if cat==2 else cat-3
        rows=listing('timeline',(),int(time.time()/300))['days'][day]
        return (sorted(rows,key=lambda x:-x.get('votes',0)) if page==1 else []),max(1,len(rows)),False
    rows=data['items']
    return rows,size,data.get('rawCount',len(rows))>=size

@lru_cache(48)
def cover(url):
    if not re.fullmatch(r'https://lain\.bgm\.tv/(?:r/\d+/)?pic/cover/[a-z]/[\w/-]+\.(?:jpg|png|jpeg)',url):
        raise ValueError('cover')
    b=fetch(Request(url,headers={"Referer":"https://bgm.tv/","User-Agent":"Mozilla/5.0"}),8,1000000)
    if b.startswith(b'\xff\xd8\xff'):
        return b,'image/jpeg'
    if b.startswith(b'\x89PNG\r\n\x1a\n'):
        return b,'image/png'
    raise ValueError('image')

def road(episodes):
    result={}
    for e in episodes:
        match=re.fullmatch(r'(?:第)?0*([1-9]\d{0,3})(?:集|话)?(?:完结)?',e['name'].strip())
        if not match:
            continue
        n=int(match[1])
        if n in result or not e['src']:
            return {}
        result[n]=e['src']
    return result

def find(plugin, name):
    items=api('search',plugin=plugin,keyword=name,timeout=4)['items']
    hits={x['src'] for x in items if normalized(x['name'])==normalized(name)}
    if len(hits)!=1:
        return []
    roads=api('episodes',plugin=plugin,src=hits.pop(),timeout=4)['roads']
    return [r for r in (road(x['episodes']) for x in roads) if r]

@lru_cache(128)
def discover(i,name,bucket):
    plugins=listing('plugins',(),int(time.time()/180))
    jobs={p['name']:pool.submit(find,p['name'],name) for p in plugins}
    done,_=wait(jobs.values(),timeout=6)
    sources={}
    for p,job in jobs.items():
        if job in done and not job.exception() and job.result():
            sources[p]=job.result()
        else:
            job.cancel()
    if not sources:
        raise LookupError('no unique match')
    # The longest numbered group defines the episode set. Never merge seasons by position.
    primary=max((r for roads in sources.values() for r in roads),key=len)
    return {p:[r for r in roads if r.keys() <= primary.keys()] for p,roads in sources.items()
            if any(r.keys() <= primary.keys() for r in roads)}

def routes(x):
    i=int(x['id'])
    with locks[1+i%31]:
        return discover(i,title(x),int(time.time()/600))

def row(x, cat, details):
    i=int(x['id'])
    item=dict(vod_id=i,vod_name=title(x),type_id=cat,type_name=CATEGORIES[cat-1],
              vod_pic=BASE+'/cover/'+str(i)+'.jpg',vod_year=(x.get('airDate') or '')[:4],
              vod_time=x.get('airDate',''),vod_remarks=x.get('info','').split(' / ')[0][:24],
              vod_content=x.get('summary') or x.get('info',''),vod_play_from='',vod_play_url='')
    if details:
        try:
            groups=routes(x)
        except (LookupError,OSError):
            item['vod_remarks']='暂未匹配到分集'
            return item
        numbers=sorted({n for roads in groups.values() for r in roads for n in r})
        entries=[f'第{n:02d}集${BASE}/play/{i}/{n}.mp4' for n in numbers]
        item.update(vod_play_url='#'.join(entries),vod_play_from='自动选源')
    return item

play_slot=threading.Lock()
def video_tag(start,total,url):
    # Skip media data using the MP4 box sizes. Read only the beginning of moov.
    pos=0
    for _ in range(12):
        if pos+8>total:
            return None
        if pos+8>len(start):
            end=min(pos+8191,total-1)
            req=Request(url,headers={'Range':f'bytes={pos}-{end}'})
            with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=3) as r:
                if r.status!=206 or r.headers.get('Content-Range')!=f'bytes {pos}-{end}/{total}':
                    return None
                data=r.read(8192)
            if data[4:8]!=b'moov':
                return None
        else:
            data=start[pos:]
        size=int.from_bytes(data[:4],'big')
        if size<8 or pos+size>total:
            return None
        if data[4:8]==b'moov':
            for m in re.finditer(b'stsd',data):
                tag=data[m.start()+16:m.start()+20]
                if tag in (b'avc1',b'avc3',b'hev1',b'hvc1'):
                    return tag
            return None
        pos+=size
    return None

def probe(key,src,timeout=16):
    tag=None
    data=api('resolve',plugin=key,episodeUrl=src,timeout=timeout)
    path=data['playUrl']
    if not re.fullmatch('/proxy/[A-Za-z0-9_=-]+',path):
        raise ValueError
    kind=data.get('streamType')
    if kind not in ('mp4','hls'):
        raise ValueError
    headers={'Range':'bytes=0-1023'} if kind=='mp4' else {}
    req=Request(WEB+path,headers=headers)
    with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=8) as r:
        start=r.read(1024)
        if kind=='mp4':
            m=re.fullmatch(r'bytes 0-1023/([0-9]+)',r.headers.get('Content-Range',''))
            if r.status!=206 or not m or int(m[1])<5000000 or start[4:8]!=b'ftyp':
                raise ValueError
            try:
                tag=video_tag(start,int(m[1]),WEB+path)
            except (OSError,ValueError):
                pass
        elif not start.lstrip().startswith(b'#EXTM3U'):
            raise ValueError
    return LAN+path,tag

@lru_cache(128)
def resolve(i,n,bucket,selected=None):
    groups=routes(subject(i))
    # One resolver request at a time. Try the configured preference only if matched by Web.
    preference=os.getenv('PREFERRED_PLUGIN','')
    ordered=[selected] if selected else sorted(groups,key=lambda k:k!=preference)
    deadline=time.monotonic()+30
    candidates=[]
    for key in ordered:
        available=[r[n] for r in groups[key] if n in r]
        if key=='7sefun':
            available.sort(key=lambda src:not re.search(r'/vodplay/\d+-2-\d+\.html$',src))
        candidates.append([(key,src) for src in available[:2]])
    choices=[c[j] for j in range(2) for c in candidates if j<len(c)]
    fallback=None
    while choices:
        if fallback:
            choices.sort(key=lambda pair:pair[0]!='7sefun')
        key,src=choices.pop(0)
        if time.monotonic()>deadline or not play_slot.acquire(timeout=3):
            if fallback:
                return fallback
            raise TimeoutError
        try:
            url,tag=probe(key,src,6 if fallback else 16)
            if tag in (b'avc1',b'avc3'):
                return url
            if fallback:
                continue
            if tag not in (b'hev1',b'hvc1'):
                return url
            fallback=url
            deadline=min(deadline,time.monotonic()+10)
        except (ValueError,OSError,KeyError) as exc:
            print('probe',type(exc).__name__)
        finally:
            play_slot.release()
    if fallback:
        return fallback
    raise LookupError('unavailable')

def response(q):
    p={k:v[0] for k,v in parse_qs(q,max_num_fields=32).items()}
    ids=p.get('ids') or p.get('id') or p.get('vod_id')
    page=int(p.get('pg') or p.get('page') or 1)
    cat=int(p.get('t') or p.get('type') or 1) or 1
    if not 1<=cat<=len(CATEGORIES) or not 1<=page<=1000:
        raise ValueError
    if ids:
        if not re.fullmatch(r'[1-9]\d{0,8}(,[1-9]\d{0,8}){0,23}',ids):
            raise ValueError
        numbers=list(dict.fromkeys(map(int,ids.split(','))))
        if len(numbers)==1:
            items=[subject(numbers[0])]
        else:
            items=[recent[i][1] for i in numbers if i in recent]
        size,page,more=len(numbers),1,False
    else:
        word=(p.get('wd') or p.get('keyword') or '').strip()[:80]
        items,size,more=catalog(word,cat,page)
        remember(items)
    rows=[row(x,cat,bool(ids and len(numbers)==1)) for x in items]
    result=dict(code=1,msg='数据列表',page=page,pagecount=page+int(more),limit=size,
                total=(page-1)*size+len(rows)+int(more),list=rows)
    result['class']=[dict(type_id=i,type_name=name) for i,name in enumerate(CATEGORIES,1)]
    return result

import xml.etree.ElementTree as ET
from urllib.error import HTTPError
from urllib.parse import urljoin
plays={}
plays_lock=threading.Lock()
def played(i,n):
    with plays_lock:
        plays.pop((i,n),None)
        plays[i,n]=(time.monotonic(),title(recent[i][1]) if i in recent else str(i))
        while len(plays)>12:
            plays.pop(next(iter(plays)))

import vod
vod.NAS = WEB

def queue(key,command='recent'):
    return vod.queue_command(key,command)

def legacy(**q):
    return ET.fromstring(vod.inspect_feed('/v5',q)).findall('.//video')

def match_episode(i,n):
    item=subject(i)
    name=title(item)
    if not any(n in r for roads in routes(item).values() for r in roads):
        raise LookupError
    # Resolve title and episode independently with Web and the downloader.
    matches={x['src'] for x in api('search',plugin='7sefun',keyword=name,timeout=10)['items']
             if normalized(x['name'])==normalized(name)}
    if len(matches)!=1:
        raise LookupError
    src=matches.pop()
    m=re.fullmatch(r'(?:https?://www\.7sefun\.top)?/voddetail/([1-9]\d{0,7})\.html',src)
    if not m:
        raise LookupError
    k=m[1]
    def exact(v):
        return v.findtext('id')==k and normalized(v.findtext('name') or '')==normalized(name)
    rows=legacy(ids=k)
    if not rows:
        legacy(wd=name)
        rows=legacy(ids=k)
    if len(rows)!=1 or not exact(rows[0]):
        raise LookupError
    found=[]
    for line in (rows[0].findtext('dl/dd') or '').split('#'):
        label,_,url=line.partition('$')
        if n in road([dict(name=label,src=url)]) and re.fullmatch(re.escape(vod.PUBLIC+'/stream/'+k)+r'-[12]-'+str(n)+r'\.mp4',url):
            found.append(url.rsplit('/',1)[1][:-4])
    if len(found)!=1:
        raise LookupError
    token=found[0]
    roads=api('episodes',plugin='7sefun',src=src,timeout=10)['roads']
    paths=[road(r['episodes']).get(n,'') for r in roads]
    if not any(re.fullmatch(r'(?:https?://www\.7sefun\.top)?/vodplay/'+token+r'\.html',p) for p in paths):
        raise LookupError
    return name,token

def action(key,p):
    state=queue(key)
    if p.get('op')=='subscriptions':
        with follow_lock:ids=list(following)
        return {i:progress_for(i) for i in ids}
    if p.get('op')=='configure':return setup(key,p)
    if p.get('op')=='state':
        with plays_lock:
            rows=[[i,n,name] for (i,n),(t,name) in reversed(plays.items()) if time.monotonic()-t<1800]
        tasks=[]
        for tag,status in state['tasks'].items():
            k,num=tag.split('-')
            tasks.append([state['titles'].get(k,k),num,status])
        return dict(plays=rows,tasks=tasks,auto=setup(key,p))
    if p.get('op') not in ('check','save'):
        raise ValueError
    i,n=int(p['id']),int(p['n'])
    if not (0<i<10**9 and 0<n<=999):
        raise ValueError
    name,token=match_episode(i,n)
    tag=token.split('-')[0]+'-'+str(n)
    if p['op']=='check':
        return dict(name=name,token=token,status=state['tasks'].get(tag,''))
    if p.get('token')!=token or p.get('name')!=name or p.get('confirm') is not True:
        raise LookupError
    return dict(status=queue(key,token)[tag])

import stat,tempfile
from pathlib import Path
storage=os.getenv('KAZUMI_STATE','')
def private_dir():
    folder=Path(storage)
    folder.mkdir(mode=0o700,exist_ok=True)
    st=folder.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.geteuid() or st.st_mode&0o077:
        raise PermissionError('state directory is not private')
    return folder

def persist(value):
    if not storage:
        return
    folder=private_dir()
    file=folder/'watch'
    if value:
        if not re.fullmatch('[A-Fa-f0-9]{48}',value):
            raise ValueError
        with tempfile.NamedTemporaryFile(dir=folder,delete=False) as f:
            temp=Path(f.name)
            try:
                os.fchmod(f.fileno(),0o600)
                f.write(value.encode('ascii'))
                f.flush()
                os.fsync(f.fileno())
                os.replace(temp,file)
            finally:
                temp.unlink(missing_ok=True)
    else:
        file.unlink(missing_ok=True)
    fd=os.open(folder,os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def restore():
    if not storage:
        return ''
    try:
        path=private_dir()/'watch'
        st=path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.geteuid() or st.st_mode&0o077 or st.st_size!=48:
            return ''
        with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW),'rb') as f:
            value=f.read(49).decode('ascii')
        return value if re.fullmatch('[A-Fa-f0-9]{48}',value) else ''
    except FileNotFoundError:
        return ''
    except (OSError,UnicodeError):
        print('watch settings unavailable')
        return ''
from collections import OrderedDict
auto_lock=threading.RLock()
auto_pool=ThreadPoolExecutor(1)
policy={'key':'','client':'尚未检测到播放请求'}
traffic=OrderedDict()
notices=OrderedDict()
MIB=1024**2

def setup(key,p):
    with auto_lock:
        if p.get('op')=='configure':
            if p.get('confirm') is not True or p.get('mode') not in ('watch','off'):
                raise ValueError
            new_key=key if p['mode']=='watch' else ''
            persist(new_key)
            policy['key']=new_key
            traffic.clear()
        return dict(stored=bool(storage and policy['key'] and restore()==policy['key']),mode='watch' if policy['key'] else 'off',client=policy['client'],events=list(reversed(notices.values()))[:6])

def television(agent):
    if re.search(r'iphone|ipad|ipod|macintosh|android|windows',agent,re.I):
        return False
    return bool(re.search(r'AppleTV|Apple TV|tvOS|CineChase',agent,re.I))

def watching(i):
    try:
        return any(x.get('type')==1 and x.get('bangumiId')==i for x in api('collect/list',type=1,timeout=2)['items'])
    except Exception:
        return False

def enabled():
    with auto_lock:
        return bool(policy['key'])

def report(i,n,text):
    with auto_lock:
        name=title(recent[i][1]) if i in recent else str(i)
        notices[i,n]=f'{name} · 第 {n} 集 · {text}'
        notices.move_to_end((i,n))
        while len(notices)>12:
            notices.popitem(last=False)

def auto_save(ip,i,n):
    try:
        if not enabled() or not watching(i):
            return
        name,token=match_episode(i,n)
        tag=token.split('-')[0]+'-'+str(n)
        with auto_lock:
            key=policy['key']
        if not key or not enabled():
            return
        state=queue(key)['tasks'].get(tag,'')
        if state and not state.startswith('失败'):
            report(i,n,'已保存或已在队列')
            return
        if enabled() and watching(i):
            queue(key,token)
            report(i,n,'已提交，请查看下载队列')
    except LookupError:
        report(i,n,'无对应下载线路')
    except Exception:
        report(i,n,'未能确认提交，请检查队列')

def record(ip,i,n,start,end,total,now):
    # Count distinct bytes actually written, never add repeated probes twice.
    if not enabled() or end<=start:
        return
    with auto_lock:
        k=(ip,i,n,total)
        first,last,spans,sent=traffic.get(k,(now,now,[],False))
        if sent and now-last<1800:
            return
        if sent or now-last>90:
            first,spans=now,[]
        merged=[]
        for a,b in sorted(spans+[[start,end]]):
            if merged and a<=merged[-1][1]:
                merged[-1][1]=max(merged[-1][1],b)
            else:
                merged.append([a,b])
        merged=merged[-128:]
        trigger=now-first>=12 and sum(b-a for a,b in merged)>=8*MIB
        traffic[k]=(first,now,merged,trigger)
        traffic.move_to_end(k)
        while len(traffic)>96:
            traffic.popitem(last=False)
        if trigger:
            auto_pool.submit(auto_save,ip,i,n)

def serve_media(handler,target,i,n,*,meter=False):
    ip=handler.client_address[0]
    tv=television(handler.headers.get('User-Agent',''))
    with auto_lock:
        policy['client']='最近播放请求 · '+('识别为电视' if tv else '未识别为电视，仅播放')
    if not tv:
        return handler.send(307,b'',location=target)
    if not enabled() or not watching(i):
        return handler.send(307,b'',location=target)
    path=target.removeprefix(LAN)
    if not re.fullmatch(r'/proxy/[A-Za-z0-9_=-]+',path):
        return handler.send(307,b'',location=target)
    rg=handler.headers.get('Range','')
    if rg and not re.fullmatch(r'bytes=(?:\d+-\d*|-\d+)',rg):
        return handler.send(416,{})
    try:
        req=Request(WEB+path,headers={'Range':rg} if rg else {})
        stream=build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=22)
    except OSError:
        return handler.send(307,b'',location=target)
    with stream as r:
        if 'mpegurl' in r.headers.get('Content-Type','').lower():
            report(i,n,'HLS 暂不自动保存')
            return handler.send(307,b'',location=target)
        size=int(r.headers.get('Content-Length','0'))
        cr=r.headers.get('Content-Range','')
        m=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',cr)
        if size<=0 or (rg and not m) or (r.status==206 and not m):
            return handler.send(307,b'',location=target)
        pos,total=(int(m[1]),int(m[3])) if m else (0,size)
        if m and (int(m[2])+1!=pos+size or pos+size>total):
            return handler.send(307,b'',location=target)
        handler.send_response(r.status)
        for k,v in [('Content-Length',str(size)),('Content-Type','video/mp4'),('Cache-Control','no-store'),('Accept-Ranges','bytes')]:
            handler.send_header(k,v)
        if m:
            handler.send_header('Content-Range',cr)
        handler.end_headers()
        try:
            while chunk:=r.read(131072):
                handler.wfile.write(chunk)
                if meter:record(ip,i,n,pos,pos+len(chunk),total,time.monotonic())
                pos+=len(chunk)
        except OSError:
            handler.close_connection=True


import hashlib

def subscription(host):
    script = Path(__file__).with_name("index.js").read_text()
    script = script.replace("192.0.2.10", host).replace(r"192\.0\.2\.10", re.escape(host))
    data = script.encode()
    return {"/jstv/index.js": (data, "application/javascript"),
            "/jstv/index.js.md5": (hashlib.md5(data).hexdigest().encode(), "text/plain")}

JSTV = subscription(HOST)

def mira_key(plugin):
    return hashlib.sha256(plugin.encode()).hexdigest()[:24]

def mira_detail(i):
    result=response(f'ids={i}')
    item=result['list'][0]
    if item['vod_play_url']:
        lines=[]
        groups=routes(subject(i))
        primary={int(entry.rsplit('/',1)[1].split('.')[0]) for entry in item['vod_play_url'].split('#')}
        for plugin,roads in groups.items():
            name=re.sub(r'[$#\r\n]', '_', plugin)
            numbers=sorted(primary.intersection(n for r in roads for n in r))
            if not numbers:
                continue
            key=mira_key(plugin)
            episodes='#'.join(f'第{n:02d}集${i}/{n}/{key}' for n in numbers)
            lines.append(dict(name=name,episodes=episodes))
        item['mira_lines']=lines
    return result

def mira_target(i,n,key,bucket):
    for plugin,roads in routes(subject(i)).items():
        if mira_key(plugin)==key and any(n in r for r in roads):
            return resolve(i,n,bucket,plugin)
    raise LookupError('stale selection')

# Existing queue keys identify the destination. Alternate URLs come exclusively
# from KazumiWeb's exact-title lookup, never from a client-supplied URL.
backup_patterns={
    'AGE':r'https://www\.agedm\.io/play/(\d+)/(\d+)/(\d+)',
    'DM84':r'https://dm84\.top/p/(\d+)-(\d+)-(\d+)\.html',
    'Fantuan':r'https://acgfta\.com/anime/(\d+)/play/(\d+)/(\d+)'
}
download_plans=OrderedDict()
transfer=threading.local()
primary_fetch=vod.fetch_episode

def backup_roads(groups,count):
    result={}
    if not 1<=count<=999:return result
    expected=set(range(1,count+1))
    for plugin,pattern in backup_patterns.items():
        for r in groups.get(plugin,[]):
            if r.keys()!=expected:continue
            matches=[re.fullmatch(pattern,r[n]) for n in range(1,count+1)]
            if not all(m and int(m[3])==n for n,m in enumerate(matches,1)):continue
            if len({m.group(1,2) for m in matches})!=1:continue
            if r not in result.setdefault(plugin,[]):result[plugin].append(r)
            if len(result[plugin])==2:break
    return result

def known_destination(name):
    with vod.guard:
        matches=[k for k,v in vod.series.copy().items() if normalized(v)==normalized(name)]
        if len(matches)!=1:raise LookupError('ambiguous destination')
        k=matches[0]
        saved=[tag for tag,state in vod.pending.items() if tag.startswith(k+'-') and state=='已保存']
    for tag in saved:
        path=vod.location(k+'-2-'+tag.split('-')[1])
        if not any(p.is_symlink() for p in (path.parent.parent,path.parent,path)) and path.is_file():return k
    raise LookupError('no existing saved episode')

def verified_tokens(i,name):
    item=subject(i)
    if item['id']!=i or not normalized(name) or normalized(title(item))!=normalized(name):raise LookupError
    groups=dict(routes(item))
    matched=re.match(r'^([1-9]\d{0,2})\s*(?:话|集)(?:\s|/|$)',(item.get('info') or '').strip())
    backups=backup_roads(groups,int(matched[1])) if matched else {}
    primary=True
    try:
        if not groups.get('7sefun'):
            groups['7sefun']=find('7sefun',name)
        tokens=primary_tokens(groups,name)
    except (LookupError,OSError,ValueError,ET.ParseError):
        if len(backups)<2:raise
        k=known_destination(name)
        # Never substitute an alternative if the source now identifies another title ID.
        for road_map in groups.get('7sefun',[]):
            for src in road_map.values():
                if not re.fullmatch(r'(?:https?://www\.7sefun\.top)?/vodplay/'+k+r'-\d+-\d+\.html',src):raise LookupError
        primary=False
        tokens=[f'{k}-2-{n}' for n in sorted(next(iter(backups.values()))[0])]
    with follow_lock:
        for token in tokens:
            n=int(token.split('-')[2])
            alternatives=tuple((p,rs[j][n]) for j in range(2) for p,rs in backups.items()
                               if j<len(rs) and n in rs[j])
            download_plans[token]=(time.monotonic()+3600,name,primary,alternatives)
            download_plans.move_to_end(token)
        while len(download_plans)>8192:download_plans.popitem(last=False)
    return tokens

def open_backup(plugin,src):
    if not play_slot.acquire(timeout=3):raise TimeoutError
    try:data=api('resolve',plugin=plugin,episodeUrl=src,timeout=18)
    finally:play_slot.release()
    path=data.get('playUrl','')
    if data.get('streamType')!='mp4' or not re.fullmatch(r'/proxy/[A-Za-z0-9_=-]+',path):raise ValueError
    stream=build_opener(ProxyHandler({}),NoRedirect()).open(WEB+path,timeout=28)
    try:
        length=int(stream.headers.get('Content-Length','0'))
        if (stream.status!=200 or not 20_000_000<=length<=8*1024**3 or
            stream.headers.get('Content-Type','').lower().startswith('text/')):raise ValueError
        return stream
    except Exception:
        stream.close()
        raise

def next_download(token):
    plan=getattr(transfer,'plan',None)
    if not plan or plan[0]!=token:return traced_primary(token)
    _,name,primary,options=plan
    if normalized(vod.series[token.split('-')[0]])!=normalized(name):raise LookupError
    # On a short read vod.commit cleans up the partial file before the next attempt.
    if primary and transfer.first:
        transfer.first=False
        try:return traced_primary(token)
        except (OSError,LookupError,ValueError,EOFError,RuntimeError):pass
    # Bound individual attempts so a failing plugin cannot monopolize the worker.
    for _ in range(min(2,len(options))):
        plugin,src=options.pop(0)
        vod.pending[vod.tagof(token)]='正在换源 · '+plugin
        try:return trace_open(plugin,open_backup,plugin,src)
        except (OSError,LookupError,ValueError,EOFError,RuntimeError,TypeError):continue
    if options:raise LookupError('try next backup')
    if primary:return traced_primary(token)
    raise LookupError('no verified mp4 route')

def run_download(token,tag):
    with follow_lock:plan=download_plans.get(token)
    if not plan or time.monotonic()>plan[0] or not plan[3]:return original_save(token,tag)
    transfer.plan=(token,plan[1],plan[2],list(plan[3]))
    transfer.first=True
    try:return original_save(token,tag)
    finally:transfer.plan=None

# Only the queue worker has a trace. Parallel playback must not alter it.
source_lock=threading.RLock()
source_live={}
source_names={'AGE','7sefun','DM84','Fantuan','未确认'}
base_connect=vod.connect_media
base_commit=vod.commit

def safe_reason(err):
    if isinstance(err,HTTPError):return 'HTTP '+str(int(err.code))
    if isinstance(err,TimeoutError) or isinstance(getattr(err,'reason',None),TimeoutError):return '连接超时'
    if isinstance(err,PermissionError):return '无写入权限'
    if isinstance(err,FileExistsError):return '文件已存在'
    if getattr(err,'errno',None)==28:return '空间不足'
    if isinstance(err,EOFError):return '传输不完整'
    if isinstance(err,ValueError):return '格式、长度或分集校验失败'
    if isinstance(err,LookupError):return '未找到可用线路'
    if isinstance(err,OSError):return '网络或文件读写异常'
    return '下载异常'

def source_file(tag):
    if not storage or not re.fullmatch(r'[0-9]{1,8}-[1-9]\d{0,2}',tag):raise ValueError
    return private_dir()/('source-'+tag+'.json')

def fingerprint(tag):
    k,n=tag.split('-')
    st=vod.location(k+'-2-'+n).lstat()
    if not stat.S_ISREG(st.st_mode):raise ValueError
    return [st.st_ino,st.st_size,st.st_mtime_ns]

def source_read(tag):
    with source_lock:
        if tag in source_live:return dict(source_live[tag])
    if not storage:return {}
    try:
        path=source_file(tag)
        st=path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_size>8192:return {}
        info=json.loads(path.read_text())
        if not isinstance(info,dict) or not isinstance(info.get('steps'),list):return {}
        for site,why in info['steps']:
            if site not in source_names or not isinstance(why,str) or not re.fullmatch(r'[一-龥、 ]{1,32}|HTTP [0-9]{3}',why):return {}
        return info
    except (OSError,ValueError,TypeError,KeyError):return {}

def source_write(tag,info):
    if not storage:return
    try:
        path=source_file(tag)
        with tempfile.NamedTemporaryFile(dir=path.parent,mode='w',delete=False) as f:
            tmp=Path(f.name)
            try:
                json.dump(info,f,ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
                os.replace(tmp,path)
            finally:tmp.unlink(missing_ok=True)
    except (ValueError,OSError):print('source history unavailable')

def begin_source(tag):
    old=source_read(tag)
    steps=old.get('steps',[]) if not old.get('file') else []
    transfer.trace=tag
    with source_lock:source_live[tag]={'steps':steps[-12:]}

def trace_step(site,why,replace=False,stamp=None):
    tag=getattr(transfer,'trace',None)
    if not tag:return
    with source_lock:
        info=source_live[tag]
        steps=info['steps']
        if replace and steps:steps=steps[:-1]
        info['steps']=(steps+[[site,why]])[-16:]
        if stamp:info['file']=stamp
        snapshot=dict(info)
    if why!='连接中':source_write(tag,snapshot)

def finish_source(tag):
    try:
        with source_lock:info=source_live.pop(tag,{})
        if not info.get('file') and info.get('steps'):source_write(tag,info)
    finally:transfer.trace=None

def trace_open(site,op,*args):
    if not getattr(transfer,'trace',None):return op(*args)
    trace_step(site,'连接中')
    try:stream=op(*args)
    except Exception as err:
        trace_step(site,safe_reason(err),True)
        raise
    trace_step(site,'传输中',True)
    return stream

def traced_connect(token,r):
    return trace_open('DM84' if token.split('-')[1]=='3' else '7sefun',base_connect,token,r)

def traced_primary(token):
    tag=getattr(transfer,'trace',None)
    if not tag:return primary_fetch(token)
    before=source_live[tag]['steps']
    try:return primary_fetch(token)
    except Exception as err:
        if before is source_live[tag]['steps']:
            trace_step('DM84' if token.split('-')[1]=='3' else '7sefun',safe_reason(err))
        raise

def traced_commit(src,target,tag,*args,**kwargs):
    if getattr(transfer,'trace',None)!=tag:return base_commit(src,target,tag,*args,**kwargs)
    steps=source_live[tag]['steps']
    current=bool(steps and steps[-1][1]=='传输中')
    site=steps[-1][0] if current else '未确认'
    try:result=base_commit(src,target,tag,*args,**kwargs)
    except Exception as err:
        trace_step(site,safe_reason(err),current)
        raise
    try:stamp=fingerprint(tag)
    except (OSError,ValueError,KeyError):return result
    trace_step(site,'已保存',current,stamp)
    return result

def source_text(tag,state):
    info=source_read(tag)
    steps=info.get('steps',[])
    if state=='已保存':
        try:
            if not steps or steps[-1][1]!='已保存' or info.get('file')!=fingerprint(tag):return '',state+' · 来源未记录'
        except (OSError,ValueError,KeyError):return '',state+' · 来源未记录'
    elif info.get('file') or not steps:return '',state
    sites=list(dict.fromkeys(s for s,_ in steps if s!='未确认'))
    mode='已换源' if len(sites)>1 else '同站重试' if len(steps)>1 else '未换源'
    site=steps[-1][0]
    if site=='未确认':return '',state+' · 来源未记录'
    trail=' → '.join(s+' '+why for s,why in steps[-5:])
    return site,f'{state} · {site} · {mode}\n{trail}'

action_keys=OrderedDict()
action_lock=threading.Lock()
job_tokens={}
cover_ids={'迷宫饭':395378,'FX战士久留美':622288}
original_save=vod.save_job

def record_job(token,tag):
    with vod.guard:job_tokens[tag]=token
    begin_source(tag)
    try:return run_download(token,tag)
    finally:
        finish_source(tag)
        try:persist_failures()
        except OSError:print('failure history not saved')

def grant(ip,kind,identity):
    key=secrets.token_hex(20)
    with action_lock:
        action_keys[key]=(ip,kind,identity,time.monotonic()+1800)
        while len(action_keys)>8192:action_keys.popitem(last=False)
    return f'{kind}/{key}'

def single_menu(row,ip):
    if not enabled():return
    i=int(row['vod_id'])
    urls=row.get('vod_play_url','').split('#')
    entries=[]
    for entry in urls:
        m=re.fullmatch(re.escape(f'{BASE}/play/{i}/')+r'([1-9]\d{0,2})\.mp4',entry.partition('$')[2])
        if m:
            n=int(m[1])
            entries.append(f'第{n:02d}集$'+grant(ip,'save',(i,n,row['vod_name'])))
    if entries:
        row.setdefault('mira_lines',[]).append(dict(name='单集下载 · 仅保存',episodes='#'.join(entries)))

def perform(ip,action):
    if not isinstance(action,str) or not re.fullmatch(r'(save|retry)/[a-f0-9]{40}',action):return '操作无效'
    kind,key=action.split('/')
    with action_lock:
        info=action_keys.get(key)
        if not info or info[:2]!=(ip,kind) or info[3]<=time.monotonic():return '请重新进入详情页'
        action_keys.pop(key)
    if not enabled():return '下载已关闭'
    try:
        if kind=='save':
            i,n,name=info[2]
            with follow_lock:cached=follow_cache.get(i)
            tokens=cached[1] if cached and cached[0]>time.monotonic() else verified_tokens(i,name)
            matches=[t for t in tokens if t.endswith('-'+str(n))]
            if len(matches)!=1:return '没有匹配的下载线路'
            token=matches[0]
        else:token=info[2]
        tag=vod.tagof(token)
        with auto_lock,vod.guard:
            if not policy['key']:return '下载已关闭'
            if kind=='retry' and (job_tokens.get(tag)!=token or '失败' not in vod.pending.get(tag,'')):
                return '任务状态已改变，请刷新'
            if any(vod.tagof(t)==tag for t in vod.active):return '已在下载队列'
            path=vod.location(token)
            if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink():return '目标路径不可用'
            if path.is_file():return '已保存，无需重复下载'
            queue(policy['key'],token)
            if kind=='save':cover_ids[name]=i
            return '已加入队列，进度见下载管理'
    except HTTPError as err:return '队列已满，稍后重试' if err.code==429 else '下载服务暂不可用'
    except (ValueError,LookupError,TypeError,RuntimeError,OSError):return '未能核对片源或访问存储，请稍后重试'

def task_snapshot():
    with vod.guard:
        states=vod.pending.copy()
        active={vod.tagof(t) for t in vod.active}
    groups={}
    tasks={}
    for tag,state in states.items():
        k,n=tag.split('-')
        token=k+'-2-'+n
        try:
            f=vod.location(token)
            saved=not (f.parent.parent.is_symlink() or f.parent.is_symlink() or f.is_symlink()) and f.is_file()
        except (ValueError,OSError):continue
        if saved:
            groups.setdefault(k,[]).append(int(n))
            state='已保存'
        elif tag not in active and '失败' not in state:continue
        tasks[tag]=state
    return groups,tasks

def media_row(k,identity,label,content=''):
    name=vod.series[k]
    with follow_lock:
        i=next((sid for sid,v in following.items() if v==name),cover_ids.get(name))
    return dict(vod_id=identity,vod_name=name,vod_remarks=label,vod_content=content or label,
                vod_pic=f'{BASE}/cover/{i}.jpg' if i else '',vod_play_from='',vod_play_url='')

def manage_page(cat,page):
    groups,tasks=task_snapshot()
    if cat=='11':
        keys=sorted(reversed(list(tasks)),key=lambda t:2 if tasks[t]=='已保存' else 1 if '失败' in tasks[t] else 0)
    else:keys=sorted(groups,key=lambda k:vod.series[k])
    rows=[]
    for key in keys[(page-1)*24:page*24]:
        if cat=='11':
            k,n=key.split('-')
            state=tasks[key]
            match=re.search(r'下载中 (\d+%)',state)
            label=match[1] if match else state
            if '失败' in state:label=state.replace('失败 · ','失败 ')
            site,summary=source_text(key,state)
            if site and state=='已保存':label+=' · '+site
            row=media_row(k,'T'+key,label,summary)
            row['vod_name']+=f' · 第{int(n):02d}集'
        else:row=media_row(key,'L'+key,f'已存 {len(groups[key])} 集')
        rows.append(row)
    return dict(code=1,page=page,pagecount=max(1,(len(keys)+23)//24),limit=24,total=len(keys),list=rows)

def manage_detail(identity,ip):
    groups,tasks=task_snapshot()
    k,_,n=identity[1:].partition('-')
    if n:
        tag=k+'-'+n
        if tag not in tasks:raise LookupError
        state=tasks[tag]
        site,summary=source_text(tag,state)
        row=media_row(k,identity,state,summary)
        row['vod_name']+=f' · 第{int(n):02d}集'
        nums=[int(n)] if state=='已保存' else []
        if '失败' in state and enabled():
            with vod.guard:token=job_tokens.get(tag)
            if token:row.update(vod_play_from='重试下载',vod_play_url='重试下载$'+grant(ip,'retry',token))
    else:
        nums=sorted(groups[k])
        summary='、'.join(f'E{ep:02d}' for ep in nums[:24])+('…' if len(nums)>24 else '')
        row=media_row(k,identity,f'已存 {len(nums)} 集','群晖已保存 '+summary)
    if nums:
        entries=[f'第{ep:02d}集$disk/{k}/{ep}' for ep in nums]
        row.update(vod_play_from='本地播放',vod_play_url='#'.join(entries))
    return dict(code=1,page=1,pagecount=1,limit=1,total=1,list=[row])

def manage_api(h,query):
    if (h.command!='GET' or h.headers.get('Host')!=urlsplit(BASE).netloc or h.headers.get('Origin')
        or h.headers.get('X-Mira-Manage')!='v1'):return h.send(403,{})
    m=re.fullmatch(r'cat=(11|12)&pg=([1-9]\d{0,3})',query)
    if m:return h.send(200,manage_page(m[1],int(m[2])))
    m=re.fullmatch(r'id=(L[1-9]\d{0,7}|T[1-9]\d{0,7}-[1-9]\d{0,2})',query)
    if m:
        try:return h.send(200,manage_detail(m[1],h.client_address[0]))
        except LookupError:return h.send(404,dict(list=[]))
    m=re.fullmatch(r'disk=([1-9]\d{0,7})/([1-9]\d{0,2})',query)
    if m:
        if int(m[2]) not in task_snapshot()[0].get(m[1],[]):return h.send(404,{})
        link=token_link(m[1]+'-2-'+m[2])
        return h.send(200,dict(link=link)) if link else h.send(404,{})
    return h.send(400,{})

def persist_failures():
    if not storage:return
    with vod.guard:
        data={t:vod.pending[tag] for tag,t in job_tokens.items() if '失败' in vod.pending.get(tag,'')}
    folder=private_dir()
    with tempfile.NamedTemporaryFile(dir=folder,mode='w',delete=False) as f:
        tmp=Path(f.name)
        try:
            json.dump(data,f,ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
            os.replace(tmp,folder/'failed.json')
        finally:tmp.unlink(missing_ok=True)

def load_failures():
    if not storage:return
    try:
        p=private_dir()/'failed.json'
        if not p.is_file() or p.is_symlink() or p.stat().st_size>4000000:return
        items=json.loads(p.read_text())
        if not isinstance(items,dict):return
        with vod.guard:
            for t,msg in items.items():
                try:tag=vod.tagof(t)
                except (ValueError,KeyError):continue
                if tag not in vod.pending and isinstance(msg,str) and '失败' in msg:
                    vod.pending[tag]=msg
                    job_tokens[tag]=t
    except (ValueError,OSError):print('failure history unavailable')

import stat

media_links=OrderedDict()
media_lock=threading.Lock()

def episode_token(i,n):
    if not 1<=n<=999:return
    with follow_lock:
        cached=follow_cache.get(i)
        if cached:
            return next((t for t in cached[1] if t.endswith('-'+str(n))),None)
    # For previously saved shows outside the watchlist, require exact source and title.
    item=subject(i)
    name=normalized(title(item))
    keys=set()
    for road_map in routes(item).get('7sefun',[]):
        m=re.fullmatch(r'(?:https?://www\.7sefun\.top)?/vodplay/([1-9]\d{0,7})-[12]-'+str(n)+r'\.html',road_map.get(n,''))
        if m:keys.add(m[1])
    if len(keys)==1:
        k=keys.pop()
        if name and normalized(vod.series.get(k,''))==name:return f'{k}-1-{n}'

def open_saved(token):
    path=vod.location(token)
    parts=path.relative_to(vod.ROOT).parts
    if len(parts)!=3 or '..' in parts:raise ValueError
    flags=os.O_RDONLY|os.O_NOFOLLOW
    parent=os.open(vod.ROOT,flags|os.O_DIRECTORY)
    try:
        for folder in parts[:-1]:
            child=os.open(folder,flags|os.O_DIRECTORY,dir_fd=parent)
            os.close(parent)
            parent=child
        fd=os.open(parts[-1],flags|os.O_NONBLOCK,dir_fd=parent)
    finally:os.close(parent)
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size<1000000 or os.pread(fd,4,4)!=b'ftyp':
            raise ValueError
        return os.fdopen(fd,'rb'),info.st_size
    except Exception:
        os.close(fd)
        raise

def saved_link(i,n):
    try:
        token=episode_token(i,n)
        return token_link(token)
    except (ValueError,LookupError,OSError,TypeError,AttributeError,RuntimeError):
        return

def token_link(token):
    if not token:return
    try:
        stream,_=open_saved(token)
        stream.close()
    except (ValueError,LookupError,OSError,TypeError,AttributeError,RuntimeError):
        return
    key=secrets.token_hex(20)
    with media_lock:
        media_links[key]=(time.monotonic()+21600,token)
        while len(media_links)>1024:media_links.popitem(last=False)
    return BASE+'/mira/local/'+key+'.mp4'

def serve_saved(h,key):
    with media_lock:
        expires,token=media_links.get(key,(0,None))
    if time.monotonic()>=expires or not token:return h.send(404,{})
    try:stream,size=open_saved(token)
    except (ValueError,LookupError,OSError):return h.send(404,{})
    with stream:
        start,end=0,size-1
        rg=h.headers.get('Range')
        if rg is not None:
            match=re.fullmatch(r'bytes=(\d{0,19})-(\d{0,19})',rg.strip())
            if match and match[1]:
                start=int(match[1])
                if match[2]:end=min(end,int(match[2]))
            elif match and match[2]:start=max(0,size-int(match[2]))
            else:start=size
            if start>end:
                h.send_response(416)
                h.send_header('Content-Range',f'bytes */{size}')
                h.send_header('Content-Length','0')
                h.end_headers()
                return
        h.send_response(206 if rg else 200)
        h.send_header('Content-Type','video/mp4')
        h.send_header('Accept-Ranges','bytes')
        h.send_header('Cache-Control','private, no-store')
        if rg:h.send_header('Content-Range',f'bytes {start}-{end}/{size}')
        left=end-start+1
        h.send_header('Content-Length',str(left))
        h.end_headers()
        if h.command=='HEAD':return
        try:
            stream.seek(start)
            while left:
                chunk=stream.read(min(left,256*1024))
                if not chunk:break
                h.wfile.write(chunk)
                left-=len(chunk)
        except OSError:h.close_connection=True

def local_detail(i):
    try:
        result=mira_detail(i)
        if result['list'][0]['vod_play_url']:return result
    except (OSError,LookupError,ValueError,RuntimeError):
        result=None
    with follow_lock:
        name=following.get(i)
        cached=follow_cache.get(i)
    entries=[]
    if name and cached:
        for token in cached[1]:
            try:
                stream,_=open_saved(token)
                stream.close()
            except (OSError,LookupError,ValueError):continue
            n=int(token.rsplit('-',1)[1])
            entries.append(f'第{n:02d}集${BASE}/play/{i}/{n}.mp4')
    if not entries:
        if result is None:raise LookupError
        return result
    if result is None:
        result=dict(code=1,page=1,pagecount=1,limit=1,total=1,list=[row(dict(id=i,name=name),1,False)])
    result['list'][0].update(vod_play_from='自动选源',vod_play_url='#'.join(entries),
                             vod_content='在线列表暂不可用，仅显示已保存的集数。')
    return result

def progress_for(i):
    # Use actual files for completed counts. The queue may remember removed files.
    with follow_lock:
        cached=follow_cache.get(i)
        note=follow_notes.get(i,'等待核对')
        if i not in following:return ''
    if not enabled():return '已暂停'
    if not cached:return note
    tokens=cached[1]
    with vod.guard:
        active={vod.tagof(t) for t in vod.active}
        statuses=vod.pending.copy()
    done=0
    current=''
    missing=[]
    for token in tokens:
        path=vod.location(token)
        if path.is_file() and not path.is_symlink():
            done+=1
            continue
        tag=vod.tagof(token)
        state=statuses.get(tag,'')
        if tag in active:
            ep=token.rsplit('-',1)[1]
            pct=re.search(r'下载中 (\d+%)',state)
            stage=pct[1] if pct else ('重试中' if '重' in state else '连接中')
            if state=='排队中':stage=state
            current=f'第{ep}集 {stage}'
        else:missing.append(state)
    count=f'{done}/{len(tokens)}'
    if current:return count+' · '+current
    if done==len(tokens):return count+' · 已存齐'
    if any('空间不足' in x for x in missing):return count+' · 空间不足'
    if any('无写入权限' in x for x in missing):return count+' · 无写入权限'
    if note in ('等待核对','等待下载器') or note.startswith(('下载第','已保存')):
        note='排队中' if active else '等待下一集'
    return count+' · '+note

def follow_page(page):
    with follow_lock:
        items=list(reversed(list(following.items())))
    size=24
    rows=[]
    for i,name in items[(page-1)*size:page*size]:
        note=progress_for(i)
        if not note:continue
        rows.append(dict(vod_id=str(i),vod_name=name,vod_pic=f'{BASE}/cover/{i}.jpg',
            vod_remarks=re.sub(r' · 第\d+集 (\d+%)$',r' · \1',note),vod_content='已追番 · '+note,type_id=10,type_name='我的追番',
            vod_play_url='',vod_play_from=''))
    return dict(code=1,page=page,limit=size,total=len(items),pagecount=max(1,(len(items)+size-1)//size),list=rows)

def warm_status():
    # The downloader may have resumed an episode before the catalog was cached.
    with follow_lock:
        ids=list(following.items())
    for i,name in ids:
        if not enabled():return
        try:
            tokens=verified_tokens(i,name)
            with follow_lock:
                if following.get(i)==name:
                    follow_cache.setdefault(i,(time.monotonic()+1800,tokens))
        except Exception:
            continue

# The home LAN is trusted. Never put the library credential in a client.
import secrets
follow_lock=threading.RLock()
follow_wake=threading.Event()
following={}
tickets=OrderedDict()
follow_notes={}
follow_due={}
follow_ready=False
follow_cache={}
follow_fail={}

def load_follows():
    global follow_ready
    if not storage:return
    with follow_lock:
        file=private_dir()/'subscriptions.json'
        if file.is_symlink():raise ValueError
        data=json.loads(file.read_text()) if file.exists() else {}
        if not isinstance(data,dict) or any(not re.fullmatch('[1-9][0-9]{0,8}',k) or
                not isinstance(name,str) or not name for k,name in data.items()):raise ValueError
        following.clear()
        following.update({int(k):v for k,v in data.items()})
        tickets.clear()
        follow_ready=True

def commit_follows(data):
    folder=private_dir()
    with tempfile.NamedTemporaryFile(dir=folder,mode='w',delete=False) as f:
        tmp=Path(f.name)
        try:
            os.fchmod(f.fileno(),0o600)
            json.dump(data,f,ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
            os.replace(tmp,folder/'subscriptions.json')
        finally:tmp.unlink(missing_ok=True)
    following.clear()
    following.update(data)
    fd=os.open(folder,os.O_RDONLY)
    try:os.fsync(fd)
    finally:os.close(fd)

def follow_menu(row,ip):
    i=int(row['vod_id'])
    with follow_lock:
        if not follow_ready:return
        on=i in following
        if not on and (not enabled() or not row.get('vod_play_url')):return
        kind='stop' if on else 'start'
        ticket=secrets.token_hex(20)
        tickets[ticket]=(ip,i,kind,row['vod_name'],time.monotonic()+1800)
        while len(tickets)>512:tickets.popitem(last=False)
        note=progress_for(i) if on else ''
        if on:
            row['vod_remarks']='已追番 · '+note
            row['vod_content']=row['vod_remarks']+'\n'+(row.get('vod_content') or '')
        label='取消追番 · '+note if on else '开启自动追番 · 保存全集'
        row['follow']={'label':label,'id':f'follow/{i}/{kind}/{ticket}'}

def change_follow(ip,action):
    with follow_lock:
        if not isinstance(action,str) or not re.fullmatch(r'follow/[1-9][0-9]{0,8}/(start|stop)/[0-9a-f]{40}',action):return False
        _,sid,kind,ticket=action.split('/')
        i=int(sid)
        info=tickets.get(ticket)
        if not follow_ready or not info or info[:3]!=(ip,i,kind) or time.monotonic()>info[4]:return False
        if (i in following)!=(kind=='stop'):return False
        current=dict(following)
        if kind=='start':
            if not enabled():return False
            current[i]=info[3]
        else:current.pop(i)
        commit_follows(current)
        for token,entry in list(tickets.items()):
            if entry[1]==i:tickets.pop(token)
        follow_cache.pop(i,None)
        follow_notes.pop(i,None)
        follow_due[i]=time.monotonic()+15
        follow_wake.set()
        return True

def follow_post(h):
    if (h.headers.get('Host')!=urlsplit(BASE).netloc or h.headers.get('Origin')
        or h.headers.get('X-Mira-Action')!='follow-v1' or h.headers.get('Content-Type')!='application/json'
        or h.headers.get('Transfer-Encoding') or not slots.acquire(False)):
        return h.send(403,{})
    try:
        length=int(h.headers.get('Content-Length','0'))
        if not 1<=length<=256:raise ValueError
        obj=json.loads(h.rfile.read(length))
        if h.path=='/mira/manage' and isinstance(obj,dict):
            return h.send(200,dict(message=perform(h.client_address[0],obj.get('action'))))
        if not isinstance(obj,dict) or not change_follow(h.client_address[0],obj.get('action')):
            return h.send(409,{'ok':False})
        return h.send(200,{'ok':True})
    except (TypeError,ValueError):return h.send(400,{})
    except OSError:return h.send(503,{})
    finally:slots.release()

def primary_tokens(groups,name):
    candidates={n for r in groups.get('7sefun',[]) for n in r if 1<=n<=999}
    if not candidates:raise LookupError
    # Fetch the downloader list once, then cross-check every number and source.
    hits={x['src'] for x in api('search',plugin='7sefun',keyword=name,timeout=10)['items']
          if normalized(x['name'])==normalized(name)}
    if len(hits)!=1:raise LookupError
    m=re.fullmatch(r'(?:https?://www\.7sefun\.top)?/voddetail/([1-9]\d{0,7})\.html',hits.pop())
    if not m:raise LookupError
    k=m[1]
    rows=legacy(ids=k)
    if not rows:
        legacy(wd=name)
        rows=legacy(ids=k)
    if len(rows)!=1 or rows[0].findtext('id')!=k or normalized(rows[0].findtext('name') or '')!=normalized(name):
        raise LookupError
    results={}
    for line in (rows[0].findtext('dl/dd') or '').split('#'):
        label,_,url=line.partition('$')
        match=re.fullmatch(re.escape(vod.PUBLIC+'/stream/'+k)+r'-([12])-([1-9]\d{0,2})\.mp4',url)
        if not match:continue
        n=int(match[2])
        token=f'{k}-{match[1]}-{n}'
        if n not in candidates or n not in road([dict(name=label,src=url)]):continue
        if not any(re.fullmatch(r'(?:https?://www\.7sefun\.top)?/vodplay/'+token+r'\.html',r.get(n,'')) for r in groups['7sefun']):continue
        if n in results:raise LookupError
        results[n]=token
    if not results:raise LookupError
    return [results[n] for n in sorted(results)]

def follow_one(i):
    with follow_lock:
        if i not in following or not enabled():return
        name=following[i]
        cached=follow_cache.get(i)
        revision=follow_due.get(i)
    now=time.monotonic()
    if cached and now<cached[0]:
        tokens=cached[1]
    else:
        tokens=verified_tokens(i,name)
    with follow_lock:
        if following.get(i)!=name or follow_due.get(i)!=revision:return
        follow_cache[i]=(now+1800,tokens)
        with auto_lock,vod.guard:
            key=policy['key']
            if not key:return
            if vod.active:
                follow_due[i]=time.monotonic()+20
                follow_notes[i]='等待下载器'
                return
            missing=[t for t in tokens if not vod.location(t).is_file()]
            ready=[t for t in missing if follow_fail.get(t,0)<=time.monotonic()]
            note=f'已保存 {len(tokens)-len(missing)}/{len(tokens)}'
            if ready:
                token=ready[0]
                queue(key,token)
                follow_fail[token]=time.monotonic()+3600
                note='下载第'+token.split('-')[2]+'集'
            elif missing:note='等待重试'
            follow_notes[i]=note
            follow_due[i]=time.monotonic()+(20 if ready else 1800)

def follow_loop():
    warm_status()
    while True:
        follow_wake.wait(10)
        follow_wake.clear()
        if not enabled():continue
        with follow_lock:
            ids=sorted(following,key=lambda i:follow_due.get(i,0))
        for i in ids:
            with follow_lock:
                if time.monotonic()<follow_due.get(i,0):continue
            with vod.guard:
                if vod.active:break
            try:follow_one(i)
            except Exception as err:
                print('subscription deferred',i,type(err).__name__)
                with follow_lock:
                    if i in following:
                        follow_notes[i]='暂未匹配，稍后重试'
                        follow_due[i]=time.monotonic()+900

def start_follows():
    try:load_follows()
    except Exception:
        print('subscriptions unavailable')
        return
    if follow_ready:threading.Thread(target=follow_loop,daemon=True).start()

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path in ("/mira/follow","/mira/manage"):return follow_post(self)
        return self.send(404,{})

    def log_message(self,*args):
        pass

    def send(self,status,body,mime='application/json; charset=utf-8',location=None):
        if not isinstance(body,bytes):
            body=json.dumps(body,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','public, max-age=3600' if mime.startswith('image/') else 'no-store')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        if location:
            self.send_header('Location',location)
        self.end_headers()
        if self.command!='HEAD':
            self.wfile.write(body)

    def do_GET(self):
        u=urlsplit(self.path)
        path=re.sub('/+','/',u.path).rstrip('/')
        if path in JSTV:
            print('jstv',self.command,path)
            return self.send(200,*JSTV[path])
        if path=='/healthz':
            return self.send(200,dict(ok=True,version='miraplay-1.8-preview',ports=[8336]))
        if not slots.acquire(False):
            return self.send(503,{})
        try:
            if path=='/mira/manage':return manage_api(self,u.query)
            local=re.fullmatch(r'/mira/local/([a-f0-9]{40})\.mp4',path)
            if local:return serve_saved(self,local[1])
            auto=re.fullmatch(r'/play/([1-9]\d{0,8})/([1-9]\d{0,3})\.mp4',path)
            if (auto and self.command=='HEAD' and self.headers.get('X-Mira-Local')=='v1'
                and not self.headers.get('Origin') and self.headers.get('Host')==urlsplit(BASE).netloc):
                link=saved_link(int(auto[1]),int(auto[2]))
                if link:return self.send(307,b'',location=link)
            if path=='/mira/following':
                if (self.command!='GET' or self.headers.get('Host')!=urlsplit(BASE).netloc or
                    self.headers.get('Origin') or self.headers.get('X-Mira-Client')!='follow-v1'):
                    return self.send(403,{})
                if not re.fullmatch(r'pg=[1-9][0-9]{0,3}',u.query):return self.send(400,{})
                return self.send(200,follow_page(int(u.query[3:])))
            if path=='/mira/detail':
                if not re.fullmatch(r'ids=[1-9]\d{0,8}',u.query):
                    return self.send(400,{})
                detail_fn=local_detail if self.headers.get('X-Mira-Local')=='v1' else mira_detail
                result=detail_fn(int(u.query[4:]))
                if (self.command=='GET' and self.headers.get('Host')==urlsplit(BASE).netloc
                    and not self.headers.get('Origin') and self.headers.get('X-Mira-Client')=='follow-v1'):
                    follow_menu(result['list'][0],self.client_address[0])
                    if self.headers.get('X-Mira-Manage')=='v1':single_menu(result['list'][0],self.client_address[0])
                return self.send(200,result)
            m=re.fullmatch(r'/mira/play/([1-9]\d{0,8})/([1-9]\d{0,3})/([0-9a-f]{24})\.mp4',path)
            if m:
                i,n=int(m[1]),int(m[2])
                with locks[32+(i+n)%32]:
                    target=mira_target(i,n,m[3],int(time.time()/600))
                return self.send(307,b'',location=target)
            if path in ('/api.php/provide/vod','/api.php/provide/vod/at/json'):
                d=response(u.query)
                print('catalog',len(d['list']),sum(bool(x['vod_play_url']) for x in d['list']))
                return self.send(200,d)
            m=re.fullmatch(r'/cover/([1-9]\d{0,8})\.jpg',path)
            if m:
                images=subject(int(m[1]))['images']
                return self.send(200,*cover(images.get('common') or images['large']))
            m=re.fullmatch(r'/play/([1-9]\d{0,8})/([1-9]\d{0,3})\.mp4',path)
            if m:
                i,n=int(m[1]),int(m[2])
                with locks[32+(i+n)%32]:
                    target=resolve(i,n,int(time.time()/600))
                if self.command=='GET':
                    played(i,n)
                    return serve_media(self,target,i,n)
                return self.send(307,b'',location=target)
            self.send(404,{})
        except (BrokenPipeError,ConnectionResetError):
            pass
        except ValueError:
            self.send(400,{})
        except Exception as e:
            print(type(e).__name__)
            self.send(502,dict(code=0,msg='暂时无法获取'))
        finally:
            slots.release()
    do_HEAD=do_GET

class Server(ThreadingHTTPServer):
    request_queue_size=32
    def verify_request(self,request,address):
        request.settimeout(30)
        return address[0]=="127.0.0.1" or ipaddress.ip_address(address[0]) in NETWORK


def initialize():
    if not storage or not os.getenv("NAS_IP") or not os.getenv("LAN_CIDR"):
        raise RuntimeError("Set KAZUMI_STATE, NAS_IP and LAN_CIDR")
    private = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
    if not any(NETWORK.subnet_of(n) for n in private) or ipaddress.IPv4Address(HOST) not in NETWORK:
        raise RuntimeError("Use a private LAN subnet containing NAS_IP")
    private_dir()
    policy["key"] = ""
    vod.KEY = ""
    if os.getenv("ALLOW_DOWNLOADS") == "1":
        key = secrets.token_hex(24)
        vod.KEY = hashlib.sha256(key.encode()).hexdigest()
        policy["key"] = key

def run():
    initialize()
    with Server(('0.0.0.0',8336),Handler) as server:
        if not vod.ROOT.is_dir() or (enabled() and not os.access(vod.ROOT,os.W_OK)):
            raise RuntimeError('Library volume unavailable')
        vod.start_catalog(refresh=enabled())
        vod.connect_media=traced_connect
        vod.commit=traced_commit
        vod.fetch_episode=next_download
        vod.save_job=record_job
        vod.restore(resume=enabled())
        load_failures()
        start_follows()
        print('ready: unified adapter 8336')
        server.serve_forever()

if __name__=='__main__':
    run()
