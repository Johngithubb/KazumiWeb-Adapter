"""Syncnext compatibility, media delivery and shared download queue."""
import time
import hashlib, json, os, re, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, urlencode, parse_qs
from urllib.request import build_opener, ProxyHandler
from xml.etree import ElementTree as ET

NAS = os.getenv("WEB","http://kazumi-web:8333").rstrip("/")
PUBLIC = "http://internal.invalid".rstrip("/")
PATH = "/api.php/provide/vod/at/xml/"
shows, episodes = {}, {}
lock = threading.Lock()

cache = {}
def api(path, **params):
    key = (path,tuple(params.items()))
    with lock:
        if key in cache and cache[key][0] > time.monotonic():
            return cache[key][1]
    url = NAS + "/api/" + path + "?" + urlencode({"plugin":"AGE", **params})
    with build_opener(ProxyHandler({})).open(url, timeout=35) as r:
        result = json.load(r)
    with lock:
        if len(cache)>=128:
            cache.pop(next(iter(cache)))
        cache[key]=(time.monotonic()+(90 if path=="resolve" else 600),result)
    return result

def register(table, name, url):
    u = urlsplit(url)
    if u.hostname not in ("www.agedm.io","agedm.io") or u.scheme not in ("http","https"):
        raise ValueError("Unrecognized source")
    url = u._replace(scheme="https").geturl()
    key = str(int(hashlib.sha256(url.encode()).hexdigest()[:12],16) % 999999999 + 1)
    with lock:
        if key not in table and len(table)>=8000:
            raise ValueError("Cache full")
        if table.setdefault(key,(name,url))[1]!=url:
            raise ValueError("ID collision")
    return key

def catalog(q):
    ids = q.get("ids","")
    if q.get("_local"):
        keys=[]
    elif ids:
        keys = [i for i in ids.split(",")[:20] if i in shows]
    else:
        word = q.get("wd","").strip()[:60] or "葬送的芙莉莲"
        items = api("search",keyword=word)["items"] if q.get("pg","1") in ("","0","1") else []
        keys = [register(shows,i["name"],i.get("fullUrl") or i["src"]) for i in items[:12]]
    if q.get("_local") or "1000000001" in ids.split(",") or "1000000003" in ids.split(",") or (not ids and not q.get("wd") and q.get("pg","1") in ("","0","1")):
        keys.insert(0,"1000000003")
    root = ET.Element("rss",version="5.1")
    listing = ET.SubElement(root,"list",page="1",pagecount="1",pagesize="18",recordcount=str(len(keys)))
    for key in keys:
        if key=="1000000003":
            test=ET.SubElement(listing,"video")
            for field,value in dict(last="2026-12-19 00:00:00",id=key,name="Apple TV 音画测试",tid="1",type="动漫",pic="",lang="",area="",year="",note="40秒",dt="m3u8",des="NAS 本地彩条与秒表，每秒一声").items():
                ET.SubElement(test,field).text=value
            ET.SubElement(ET.SubElement(test,"dl"),"dd",flag="m3u8").text="第01集$"+PUBLIC+"/lan-test-v3.mp4"
            continue
        name,url=shows[key]
        video=ET.SubElement(listing,"video")
        for k,v in dict(last=time.strftime("%Y-%m-%d %H:%M:%S"),id=key,name=name,tid="1",type="动漫",pic="",lang="",area="",year="",note="AGE",dt="age",des=name).items():
            ET.SubElement(video,k).text=v
        if ids or q.get("ac") in ("videolist","detail"):
            dl=ET.SubElement(video,"dl")
            for n,road in enumerate(api("episodes",src=url)["roads"][:1]):
                lines=[]
                for ep in road["episodes"]:
                    label=ep["name"].replace("$","").replace("#","")
                    eid=register(episodes,label,ep["src"])
                    lines.append(f"{label}${PUBLIC}/play/{eid}")
                ET.SubElement(dl,"dd",flag="age").text="#".join(lines)
    ET.SubElement(ET.SubElement(root,"class"),"ty",id="1").text="动漫"
    return ET.tostring(root,encoding="utf-8",xml_declaration=True,short_empty_elements=False)

from xml.sax.saxutils import escape
counts = dict(list=0, detail=0, empty=0, play=0, error=0,local=0,media=0,range=0,complete=0)
def xml(q):
    q = {k.lower():v.strip() for k,v in q.items()}
    q["ids"] = q.get("ids") or q.get("id") or q.get("vod_id") or ""
    detail = bool(q["ids"]) or q.get("ac","").lower() in ("detail","videolist")
    counts["detail" if detail else "list"] += 1
    if detail:
        q["ac"]="videolist"
    root=ET.fromstring(catalog(q))
    listing=root.find("list")
    if not len(listing):
        counts["empty"]+=1
    out=['<?xml version="1.0" encoding="UTF-8"?>\n<rss version="5.1"><list page="1" pagecount="1" pagesize="18" recordcount="%d">' % len(listing)]
    def cd(value):
        return "<![CDATA["+value.replace("]]>","]]]]><![CDATA[>")+"]]>"
    for v in listing:
        out.append("<video>")
        fields="last id tid name type pic lang area year state note actor director dl des" if detail else "last id tid name type dt note"
        for f in fields.split():
            if f=="dl":
                out.append("<dl>")
                for dd in v.findall("dl/dd"):
                    out.append('<dd flag="m3u8">'+cd(dd.text or "")+"</dd>")
                out.append("</dl>")
                continue
            s=v.findtext(f) or ""
            if f=="dt": s="m3u8"
            if f=="name" and v.findtext("id")=="1000000003": s="局域网音画测试 V3"
            value=cd(s) if f in ("name","note","actor","director","des") else escape(s)
            out.append("<"+f+">"+value+"</"+f+">")
        out.append("</video>")
    out.append("</list>")
    if not detail or q.get("_local"):
        out.append('<class><ty id="1">动漫</ty></class>')
    return ("".join(out)+"</rss>").encode()

# V4 routes only use fixed site URLs validated against the installed rule.
from urllib.error import HTTPError
from urllib.request import Request
from urllib.parse import urljoin
site="https://www.7sefun.top"
series={"32644":"葬送的芙莉莲","26976":"葬送的芙莉莲 第二季"}
known=set()
labels={}
route_lock=threading.Lock()
counts.update(v4=0,streams=0,seeks=0,short=0)

def field(value):
    return "<![CDATA["+value.replace("]]>","]]]]><![CDATA[>")+"]]>"

def roads(key,alt=False):
    data=api("episodes", plugin="7sefun",src=f"{site}/voddetail/{key}.html")
    options=[]
    for road in data["roads"]:
        lines=[]
        for ep in road["episodes"]:
            src=urljoin(site,ep["src"])
            part=re.fullmatch(re.escape(site)+r"/vodplay/("+key+r"-([0-9]+)-[0-9]+)\.html",src)
            if not part: continue
            token=part[1]
            label=ep["name"].replace("$","").replace("#","")
            labels[token]=label.strip()
            known.add(token)
            lines.append(f"{label}${PUBLIC}/stream/{token}.mp4")
        if lines:
            options.append((part_id(lines[0]),lines))
    if not options: raise ValueError("No supported episode URLs")
    if alt: return next((lines for rid,lines in options if rid=="1"),[])
    return next((lines for rid,lines in options if rid=="2"),options[0][1])

def part_id(line):
    return line.rsplit("/",1)[-1].split("-")[1]

def seven(q):
    counts["v4"]+=1
    ids=q.get("ids") or q.get("id") or q.get("vod_id") or ""
    detail=bool(ids) or q.get("ac","").lower() in ("detail","videolist")
    counts["detail" if detail else "list"]+=1
    if ids:
        keys=[i.strip() for i in ids.split(",")[:20] if i.strip() in series]
    elif q.get("pg","1") not in ("","0","1"):
        keys=[]
    elif q.get("wd","").strip():
        keys=[]
        for item in api("search",plugin="7sefun",keyword=q["wd"].strip()[:60])["items"][:12]:
            m=re.fullmatch(re.escape(site)+r"/voddetail/([0-9]{1,9})\.html",item["fullUrl"])
            if m and (m[1] in series or len(series)<4000):
                series.setdefault(m[1],item["name"])
                keys.append(m[1])
    else: keys=["32644","26976"]
    if not keys: counts["empty"]+=1
    out=['<?xml version="1.0" encoding="UTF-8"?>\n<rss version="5.1"><list page="1" pagecount="1" pagesize="18" recordcount="%d">'%len(keys)]
    for key in keys:
        name=series[key]
        out.append(f'<video><last>2026-12-19 00:00:00</last><id>{key}</id><tid>1</tid><name>{field(name)}</name><type>动漫</type>')
        if detail:
            lines=roads(key)
            out.append('<pic></pic><lang>日语</lang><area>日本</area><year></year><state></state><note>'+field(str(len(lines))+'集')+'</note><actor></actor><director></director><dl><dd flag="m3u8">'+field('#'.join(lines))+'</dd></dl><des>'+field(name)+'</des>')
        else:
            out.append('<dt>m3u8</dt><note>'+field("7sefun")+'</note>')
        out.append('</video>')
    out.append('</list>')
    if not detail:out.append('<class><ty id="1">动漫</ty></class>')
    return (''.join(out)+'</rss>').encode()


from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor
home={"29255":"迷宫饭","29322":"药屋少女的呢喃","29624":"间谍过家家",**series,"29530":"孤独摇滚！","29638":"奇巧计程车","31909":"紫罗兰永恒花园","29626":"轻音少女","31659":"夏目友人帐"}
series.update(home)
groups={"1":("精选",list(home)),"2":("奇幻冒险",["29255","32644","26976","31659"]),"3":("推理与剧情",["29322","29638","31909"]),"4":("日常喜剧",["29624","29530","29626"]),"5":("备用线路",["32644","29255","29322","29624","29638"])}
covers={}
pool=ThreadPoolExecutor(3)
from html import unescape
from urllib.request import HTTPRedirectHandler,Request
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args):return None
def read_feed(url,size=2000000):
    with build_opener(ProxyHandler({}),NoRedirect()).open(Request(url,headers={'Referer':'https://movie.douban.com/'} if '.doubanio.com/' in url else {}),timeout=8) as f:
        b=f.read(size+1)
        if len(b)>size:raise ValueError()
        return b
trusted=set()
def image_ok(url):
    if re.fullmatch(r'https://lain\.bgm\.tv/(?:r/[0-9]+/)?pic/cover/[a-z]/[a-f0-9]{2}/[a-f0-9]{2}/[A-Za-z0-9_]+\.jpg',url):return True
    return re.fullmatch(r'https://(?:p\.qpic\.cn|img\.dytt-tupian\.com|img[0-9]?\.doubanio\.com|p[01]\.meituan\.net|bgmimg\.anibt\.net|gd1\.alicdn\.com|lz\.sinaimg\.cn|puui\.qpic\.cn|y\.gtimg\.cn|img\.feifeiimg\.vip|vod\.xiguazyimg\.com|img\.pan\.kg)/[a-zA-Z0-9_./%?&=+-]{1,400}',url)
def cards(page):
    rows={}
    for k,url,name in re.findall(r'href="/voddetail/([0-9]{1,8})\.html">\s*<img class="videoimg" src="([^"]+)"\s+alt="([^"]+)"',page):
        url=unescape(url).replace('http://','https://',1)
        name=' '.join(unescape(name).split())[:110]
        if name and not re.search(r'[\x00-\x1f]',name):rows[k]=[name,url if image_ok(url) else '']
    return rows
import datetime
days='一二三四五六日'
snapshot={}
counts.update(catalog_time=0,catalog_errors=0,weekly_time=0)
def today():
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
def ingest(rows):
    for k,(name,url) in rows.items():
        if k not in series and len(series)>=4000:continue
        series.setdefault(k,name)
        if url and image_ok(url) and k not in trusted:covers[k]=url
def install(data):
    global snapshot
    for rows in data.values():ingest(rows)
    snapshot=data
seed_rank={}
def listing(page):
    rows={}
    for k,u,n in re.findall(r'href="/voddetail/([0-9]{1,8})\.html">\s*<img class="videoimg" src="([^"]+)"[^>]*>\s*</a>\s*<div class="video-by">\s*</div>\s*<div class="video-name">([^<]+)</div>',page):
        u=unescape(u).replace('http://','https://',1)
        n=' '.join(unescape(n).split())[:110]
        if n and not re.search(r'[\x00-\x1f]',n):rows[k]=[n,u if image_ok(u) else '']
    return rows
def norm(s):
    return re.sub(r'[^\w]','',s.casefold())
def match(rows,entries):
    idx={}
    for k,(name,url) in rows.items():idx.setdefault(norm(name),[]).append(k)
    out={}
    for e in entries:
        if e.get('nsfw') or e.get('type',2)!=2:continue
        for s in [e.get('name_cn'),e.get('name')]:
            if not s or not norm(s):continue
            ids=idx.get(norm(s),[])
            if len(ids)!=1:continue
            k=ids[0]
            n,u=rows[k]
            pic=(e.get('images') or {}).get('common','')
            if pic:pic=pic.replace('http://lain.bgm.tv/','https://lain.bgm.tv/')
            if not u and pic and image_ok(pic):u=pic
            out[k]=[n,u]
            break
    return out
def bgm(path):
    req=Request('https://api.bgm.tv/'+path,headers={'User-Agent':'KazumiLAN/0.9 (personal catalog)'})
    with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=12) as f:return json.loads(f.read(2000000))
def more(data):
    data.setdefault("9",seed_rank)
    rows={}
    for i in range(1,7):
        try:
            block=listing(read_feed(site+'/vodshow/1--------%d---.html'%i).decode())
            if len(block)>=8:data[str(40+i)]=block
            else:counts['index_errors']+=1
        except Exception:counts['index_errors']+=1
        rows.update(data.get(str(40+i),{}))
        time.sleep(.5)
    if rows:data['8']=rows
    counts['library_size']=len(rows)
    allrows={k:[n,covers.get(k,'')] for k,n in home.items()}
    for i in ['6','7','8']:allrows.update(data.get(i,{}))
    try:
        calendar=bgm('calendar')
        fresh={str(19+day['weekday']['id']):match(allrows,day['items']) for day in calendar}
        if len(fresh)==7 and any(fresh.values()):
            data.update(fresh)
            counts['calendar_matches']=sum(map(len,fresh.values()))
            counts['calendar_time']=int(time.time())
        else:counts['index_errors']+=1
    except Exception:counts['index_errors']+=1
    try:
        ranked=bgm('v0/subjects?type=2&sort=rank&limit=50')['data']
        allrows.update(data.get('9',{}))
        allrows.update(seed_rank)
        # Rotate through a small slice to discover newly ranked titles without a request burst.
        start=int(time.time()/1800)*3
        for j in range(min(3,len(ranked))):
            e=ranked[(start+j)%len(ranked)]
            title=e.get('name_cn')
            if not title or len(title)>40 or e.get('nsfw') or match(allrows,[e]):continue
            try:allrows.update(match(search_pics(title,int(time.time()/86400)),[e]))
            except Exception:pass
        found=match(allrows,ranked)
        if found:
            data['9']=found
            counts['rank_matches']=len(found)
            counts['rank_time']=int(time.time())
        else:counts['index_errors']+=1
    except Exception:counts['index_errors']+=1
counts.update(index_errors=0,library_size=0,calendar_matches=0,rank_matches=0,failovers=0)

def menu():
    items=snapshot
    result={'1':groups['1']}
    def add(i,title):
        if items.get(i):result[i]=(title,[k for k in items[i] if k in series])
    day=today().weekday()
    source=items.get(str(20+day)) or items.get(str(10+day)) or {}
    result['30']=('今日放送',[k for k in source if k in series])
    add('8','最近更新 · 全部')
    add('9','高分精选')
    for j in range(7):
        add(str(20+j),'Bangumi · 周'+days[j])
    result['31']=('跨站备用',list(mirrors))
    result.update(groups)
    for i,label in [('6','热门推荐'),('7','TV 番剧更新')]+[(str(10+j),'片源周表 · 周'+d) for j,d in enumerate(days)]:
        if items.get(i):result[i]=(label,[k for k in items[i] if k in series][:12])
    for j in range(1,7):add(str(40+j),'最近更新 · 第%d页'%j)
    return result
def sync_catalog():
    data=snapshot.copy()
    try:
        sections=read_feed(site+'/').decode().split('<div class="small-header anim"')
        hot,tv=sections[1:3]
        if '热门推荐' not in hot[:150] or 'TV番剧' not in tv[:150]:raise ValueError()
        a,b=cards(hot),cards(tv)
        if min(len(a),len(b))<3:raise ValueError()
        data.update({'6':a,'7':b})
        counts['catalog_time']=int(time.time())
    except Exception:counts['catalog_errors']+=1
    try:
        week=read_feed(site+'/label/week/').decode()
        for d,block in re.findall(r'<h3>周([一二三四五六日])</h3>(.*?)(?=<h3>|\Z)',week,re.S):
            rows=cards(block)
            if rows:data[str(10+days.index(d))]=rows
        if not all(str(i) in data for i in range(10,17)):raise ValueError()
        counts['weekly_time']=int(time.time())
    except Exception:counts['catalog_errors']+=1
    install(data.copy())
    more(data)
    install(data)
    if data:
        with tempfile.NamedTemporaryFile(dir=ROOT,delete=False,mode='w') as f:json.dump(data,f)
        os.replace(f.name,ROOT/'.kazumi-catalog.json')
def start_catalog(refresh=True):
    try:
        file=ROOT/'.kazumi-catalog.json'
        if file.is_file() and not file.is_symlink() and file.stat().st_size<500000:
            data=json.loads(file.read_text())
            if all(re.fullmatch('[0-9]{1,8}',k) and isinstance(n,str) and isinstance(u,str) for v in data.values() for k,(n,u) in v.items()):install(data)
    except Exception:pass
    def loop():
        while True:
            before=counts['catalog_errors']
            try:sync_catalog()
            except Exception:counts['catalog_errors']+=1
            time.sleep(1800 if counts['catalog_errors']==before else 300)
    if refresh:threading.Thread(target=loop,daemon=True).start()
@lru_cache(maxsize=60)
def search_pics(word,period):
    return cards(read_feed(site+'/vodsearch/-------------.html?'+urlencode({'wd':word})).decode())
def folder_name(k):
    if k in home:return '葬送的芙莉莲' if k=='26976' else home[k]
    return re.sub(r'[^\w ！·-]',' ',series[k]).strip()[:45]+' - '+k
def safe_road(pair):
    if pair[1]==3:return mirror_lines(pair[0])
    try:return roads(*pair)
    except Exception:
        if not pair[1] and pair[0] in mirrors:return mirror_lines(pair[0])
        counts["detail_fail"]+=1
        return []

counts.update(v5=0,detail_fail=0,poster_fail=0,http_errors=0)
counts.update(cover_get=0,cover_head=0,cover_sent=0,cover_test=0)
def picture_test(q):
    counts['cover_test']+=1
    # Use independent numeric IDs so existing title cache cannot mask a result.
    tests=[("本地普通","29255"),("本地 CDATA","29322"),("外部普通","29624"),("外部 CDATA","26976"),("本地多字段","29530"),("外部多字段","29638"),("本地标准顺序","31909"),("外部标准顺序","29626"),("本地带分集","31659")]
    ids=(q.get('ids') or q.get('id') or q.get('vod_id') or '').split(',')
    rows=[]
    for n,(label,k) in enumerate(tests,1):
        vid=str(810000000+n)
        if ids!=[''] and vid not in ids:continue
        if ids==[''] and q.get('pg','1') not in ('','1','0'):continue
        external=n in (3,4,6,8)
        pic=covers.get(k,"") if external else PUBLIC+f'/testcover/{n}/{k}.jpg'
        picval=field(pic) if n in (2,4) else escape(pic)
        name=field(f'{n:02d} {label}')
        info=f'<name>{name}</name><tid>1</tid><type>封面测试</type>'
        more=f'<vod_pic>{picval}</vod_pic><cover>{picval}</cover><image>{picval}</image><poster>{picval}</poster>' if n in (5,6) else ''
        detail=ids!=[''] or q.get('ac') in ('videolist','detail') or n==9
        dd='<dl><dd flag="m3u8">'+field('测试片$'+PUBLIC+'/lan-test-v3.mp4')+'</dd></dl>' if detail else ''
        dt='<dt>m3u8</dt><note>'+field(label)+'</note>'
        fields=dt+f'<pic>{picval}</pic>' if n in (7,8) else f'<pic>{picval}</pic>'+dt
        rows.append(f'<video><last>{today():%Y-%m-%d 00:00:00}</last><id>{vid}</id>{info}{fields}{more}{dd}</video>')
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="5.1"><list page="1" pagecount="1" pagesize="18" recordcount="%d">'%len(rows)+''.join(rows)+'</list><class><ty id="1">封面测试</ty></class></rss>').encode()
# Nine-digit namespace outside the upstream 1-8 digit IDs and legacy 9000/9100 variants.
FRESH_ID="820029255"
def five(q,fresh=False):
    groups=menu()
    counts["v5"]+=1
    ids=q.get("ids") or q.get("id") or q.get("vod_id") or ""
    detail=bool(ids) or q.get("ac","").lower() in ("detail","videolist")
    cat=q.get("t") or q.get("type") or "1"
    if cat not in groups:cat="1"
    word=q.get("wd","").strip()[:60]
    if ids:
        normalized=dict.fromkeys("29255" if i.strip()==FRESH_ID else i.strip() for i in ids.split(",")[:40] if i.strip())
        ids=",".join(normalized)
        pairs=[(i[4:],3) if i.startswith("9100") and len(i)==9 else (i[4:],True) if i.startswith("9000") and len(i)==9 else (i,False) for i in ids.split(",")[:20]]
        pairs=[(k,a) for k,a in pairs if k in series and (k in mirrors if a==3 else not a or k in groups["5"][1])]
    elif word:
        word=word.translate(str.maketrans("宮飯藥間諜過蓮輕樂搖滾奇計車貓","宫饭药间谍过莲轻乐摇滚奇计车猫"))
        hits=[k for k in series.copy() if word in series[k]]
        try:
            for item in api("search",plugin="7sefun",keyword=word)["items"][:60]:
                m=re.fullmatch(re.escape(site)+r"/voddetail/([0-9]{1,9})\.html",item["fullUrl"])
                if m and (m[1] in series or len(series)<4000):
                    series.setdefault(m[1],item["name"])
                    if m[1] not in hits:hits.append(m[1])
        except Exception:
            if not hits:raise
        if any(k not in covers for k in hits[:12]):
            try:ingest({k:v for k,v in search_pics(word,int(time.time()/1800)).items() if k in hits})
            except Exception:pass
        pairs=[(k,False) for k in hits[:60]]
    elif not (q.get("t") or q.get("type")) :
        extra=groups.get("7",("",[]))[1][:4]+groups.get("6",("",[]))[1][:4]
        pairs=[(k,False) for k in dict.fromkeys([*home,*extra])]
    else:pairs=[(k,3 if cat=="31" else cat=="5") for k in groups[cat][1]]
    page=q.get("pg") or q.get("page") or "1"
    page=1 if ids or not re.fullmatch('[0-9]{1,5}',page) else max(1,int(page))
    total=len(pairs)
    size=20
    pages=max(1,(total+size-1)//size)
    pairs=pairs[(page-1)*size:page*size]
    rows=[]
    for (k,alt),lines in zip(pairs,pool.map(safe_road,pairs) if detail else [None]*len(pairs)):
        if detail and not lines:continue
        name=series[k]+(" · DM84" if alt==3 else " · 备用线路 1" if alt else "")
        vid="9100"+k if alt==3 else "9000"+k if alt else k
        if fresh and vid=="29255":vid=FRESH_ID
        tid="31" if alt==3 else "5" if alt else cat if cat not in ("5","31") else "1"
        pic=PUBLIC+"/cover7/"+k+".jpg" if k in covers else ""
        note=str(len(lines))+"集" if lines else groups[tid][0]
        row=f'<video><last>{today():%Y-%m-%d 00:00:00}</last><id>{vid}</id><tid>{tid}</tid><name>{field(name)}</name><type>{groups[tid][0]}</type><pic>{escape(pic)}</pic><dt>m3u8</dt><note>{field(note)}</note>'
        if detail:
            row+='<lang></lang><area></area><year></year><state></state><actor></actor><director></director><dl><dd flag="m3u8">'+field('#'.join(lines))+'</dd></dl><des>'+field(name)+'</des>'
        rows.append(row+'</video>')
    # Syncnext flattens multiple dd blocks. Keep one list and accept legacy route IDs.
    cats='' if detail else '<class>'+''.join(f'<ty id="{i}">{v[0]}</ty>' for i,v in groups.items() if i not in ('5','31'))+'</class>'
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="5.1"><list page="%d" pagecount="%d" pagesize="%d" recordcount="%d">'%(page,pages,size,total)+''.join(rows)+'</list>'+cats+'</rss>').encode()

from pathlib import Path
import shutil,tempfile,secrets,hmac
ROOT=Path('/library')
KEY=''
pending={}
jobs=ThreadPoolExecutor(1)
def destination(root,title,season,episode):
    if not re.fullmatch(r'[\w ！·！-]{1,65}',title) or not 1<=season<=99 or not 1<=episode<=9999:
        raise ValueError('invalid name')
    folder=root
    for part in (title,f'Season {season:02}'):
        folder=folder/part
        if folder.is_symlink():raise ValueError('link')
        folder.mkdir(exist_ok=True)
    return folder/f'{title} - S{season:02}E{episode:02}.mp4'

import stat
guard=threading.RLock()
active=set()
recent={}
delays=(4,15)
def parts(token):
    m=re.fullmatch(r'([0-9]{1,8})-([123])-([1-9][0-9]{0,2})',token)
    if not m or m[1] not in series:raise ValueError('episode')
    if m[2]=="3" and (m[1] not in mirrors or int(m[3])>mirrors[m[1]][1]):raise ValueError("mirror")
    return m.groups()
def location(token,create=False):
    k,r,e=parts(token)
    title=folder_name(k)
    season=2 if k=='26976' else 1
    if create:return destination(ROOT,title,season,int(e))
    return ROOT/title/f'Season {season:02}'/f'{title} - S{season:02}E{int(e):02}.mp4'
def tagof(token):
    k,r,e=parts(token)
    return k+'-'+e
def journal():
    with tempfile.NamedTemporaryFile(dir=ROOT,prefix='.queue-',delete=False,mode='w') as f:
        try:
            json.dump(list(active),f)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name,ROOT/'.kazumi-queue.json')
        finally:Path(f.name).unlink(missing_ok=True)
def commit(src,target,tag,minimum=2000000):
    size=int(src.headers.get('Content-Length','0'))
    if src.status!=200 or not minimum<=size<=8*1024**3:raise ValueError('invalid')
    if shutil.disk_usage(target.parent).free<size+1024**3:raise OSError(28,'space')
    tmp=target.with_name('.'+target.name+'.kazumi.part')
    # Only the single queue worker owns this reserved temporary path.
    if tmp.is_symlink():raise ValueError('link')
    if tmp.exists():
        if not stat.S_ISREG(tmp.lstat().st_mode):raise ValueError('invalid')
        tmp.unlink()
    with tmp.open('xb') as f:
        try:
            first=src.read(32)
            if first[4:8]!=b'ftyp':raise ValueError('invalid')
            f.write(first)
            while chunk:=src.read(262144):
                if f.tell()+len(chunk)>size:raise ValueError('excess')
                f.write(chunk)
                pending[tag]=f'下载中 {min(99,100*f.tell()//size)}% · {f.tell()/1e6:.1f} / {size/1e6:.1f} MB'
            if f.tell()!=size:raise EOFError()
            f.flush()
            os.fchmod(f.fileno(),0o644)
            os.fsync(f.fileno())
            os.link(tmp,target)
        finally:tmp.unlink(missing_ok=True)

def fetch_episode(token):
    k,r,e=parts(token)
    if not any(line.endswith('/'+token+'.mp4') for line in (mirror_lines(k) if r=='3' else roads(k,r=='1'))):raise ValueError('episode')
    return open_media(token,'')
def save_job(token,tag):
    result='下载失败，请重试'
    try:
        for attempt in range(len(delays)+1):
            try:
                pending[tag]='正在连接' if not attempt else f'第 {attempt} 次重试'
                target=location(token,True)
                if target.exists() or target.is_symlink():
                    result='已存在，未覆盖'
                    break
                with fetch_episode(token) as src:commit(src,target,tag)
                result='已保存'
                break
            except Exception as ex:
                if isinstance(ex,PermissionError):result='失败 · 无写入权限';break
                if getattr(ex,'errno',None)==28:result='失败 · 空间不足';break
                if isinstance(ex,FileExistsError):result='已存在，未覆盖';break
                if attempt==len(delays):result='失败 · '+type(ex).__name__;break
                pending[tag]=f'连接中断或源不可用，{delays[attempt]} 秒后重新下载'
                with lock:
                    for key in list(cache):
                        if key[0]=='resolve' and (token+'.html' in str(key) or (token.split('-')[1]=='3' and dm_url(token.split('-')[0],token.split('-')[2]) in str(key))):cache.pop(key,None)
                time.sleep(delays[attempt])
    finally:
        with guard:
            pending[tag]=result
            active.discard(token)
            journal()
def enqueue(token):
    tag=tagof(token)
    with guard:
        if any(tagof(t)==tag for t in active):return pending[tag]
        if location(token).is_file():
            pending[tag]='已保存'
            return pending[tag]
        if len(active)>=5:return '队列已满'
        active.add(token)
        try:
            if token.split('-')[0] not in home:
                with tempfile.NamedTemporaryFile(dir=ROOT,delete=False,mode='w') as f:
                    json.dump({k:series[k] for k in series.copy() if k not in home},f)
                os.replace(f.name,ROOT/'.kazumi-names.json')
            journal()
        except OSError:
            active.remove(token)
            raise
        pending[tag]='排队中'
        jobs.submit(save_job,token,tag)
        return pending[tag]
def restore(resume=True):
    if not ROOT.is_dir():return
    names=ROOT/'.kazumi-names.json'
    if names.is_file() and not names.is_symlink() and names.stat().st_size<4000000:
        for k,v in json.loads(names.read_text()).items():
            if re.fullmatch('[0-9]{1,8}',k) and isinstance(v,str):series.setdefault(k,v)
    for k in series.copy():
        p=location(k+'-2-1').parent
        if p.is_symlink() or p.parent.is_symlink():continue
        for file in p.glob('*.mp4'):
            m=re.search(r'E([0-9]{2,3})\.mp4$',file.name)
            if m and int(m[1]) and file==location(k+'-2-'+str(int(m[1]))) and not file.is_symlink():
                pending[k+'-'+str(int(m[1]))]='已保存'
    if not resume:return
    path=ROOT/'.kazumi-queue.json'
    if path.is_symlink() or not path.exists() or path.stat().st_size>1024:return
    tokens=json.loads(path.read_text())
    if not isinstance(tokens,list) or len(tokens)>5:return
    with guard:
        for token in tokens:
            tag=tagof(token)
            if tag not in pending:
                active.add(token)
                pending[tag]='排队中'
        journal()
        for t in tokens:
            if t in active:jobs.submit(save_job,t,tagof(t))
def remember(token):
    try:parts(token)
    except ValueError:return
    with guard:
        recent.pop(token,None)
        recent[token]=time.monotonic()
        if len(recent)>6:recent.pop(next(iter(recent)))

chosen={}
def connect_media(token,r):
    k,line,n=token.split('-')
    if line=='3':
        info=api("resolve",plugin="DM84",episodeUrl=dm_url(k,n))
    else:
        with route_lock:
            info=api("resolve",plugin="7sefun",episodeUrl=f"{site}/vodplay/{token}.html")
    proxy=info["playUrl"]
    if not proxy.startswith("/proxy/") or info["streamType"]!="mp4":raise ValueError()
    req=Request(NAS+proxy,headers={"Range":r} if r else {})
    src=build_opener(ProxyHandler({})).open(req,timeout=28)
    total=src.headers.get("Content-Range",src.headers.get("Content-Length","")).split("/")[-1]
    if line=='3' and (not total.isdigit() or int(total)<20000000 or (r and not r.startswith('bytes=-') and not src.headers.get('Content-Range','').startswith('bytes '+r[6:].split('-')[0]+'-'))):
        src.close()
        raise ValueError('mirror response')
    if (total.isdigit() and int(total)<2_000_000) or (r and src.status!=206) or src.headers.get('Content-Type','').startswith('text/'):
        src.close()
        raise ValueError()
    return src
mirrors={'29255': ['4547', 24], '31659': ['3472', 13]}
counts.update(mirror_ok=0,mirror_fail=0)
def dm_url(k,n):
    sid,count=mirrors[k]
    if not 1<=int(n)<=count:raise ValueError('episode')
    return f'https://dm84.top/p/{sid}-1-{n}.html'
def mirror_lines(k):
    sid,count=mirrors[k]
    result=[]
    for n in range(1,count+1):
        token=f'{k}-3-{n}'
        known.add(token)
        result.append(f'第{n:02d}集${PUBLIC}/stream/{token}.mp4')
    return result
def permit_mirror(token):
    k,line,n=token.split('-')
    if line not in ('1','2') or k not in mirrors:return False
    label=labels.get(token,'')
    return int(n)<=mirrors[k][1] and re.fullmatch(r'第0*'+n+r'集',label) is not None
def open_media(token,r):
    now=time.monotonic()
    k,line,n=token.split('-')
    prev,until=chosen.get(token,(token,0))
    seek=bool(r and not r.startswith('bytes=0-'))
    current=prev if until>now or seek else token
    options=[current]
    if not seek and line=='2':
        options.append(token)
        alt=k+'-1-'+n
        if alt in known and labels.get(token) and labels.get(token)==labels.get(alt):options.append(alt)
    if not seek and permit_mirror(token):options.append(k+'-3-'+n)
    for candidate in dict.fromkeys(options):
        try:src=connect_media(candidate,r)
        except Exception as exc:
            failure=exc
            if '-3-' in candidate:counts['mirror_fail']+=1
            continue
        if '-3-' in candidate:counts['mirror_ok']+=1
        if candidate!=current:counts['failovers']+=1
        if len(chosen)>2048:chosen.pop(next(iter(chosen),''),None)
        chosen[token]=(candidate,now+14400)
        return src
    raise failure
def inspect_feed(path,q):
    # Count requests and response shape only. No titles, queries or device identifiers in stats.
    key=path.strip("/")
    target=q.get('ids') or q.get('id') or q.get('vod_id') or ''
    kind="detail" if target or q.get('ac','').lower() in ('detail','videolist') else "list"
    metric=key+"_"+kind
    with lock:counts[metric]=counts.get(metric,0)+1
    body=five(q,fresh=path=="/v13")
    if kind=="detail":
        for v in ET.fromstring(body).findall('list/video'):
            if v.findtext('id') not in ('29255',FRESH_ID):continue
            lines=v.findall('dl/dd')
            eps=[ep for d in lines for ep in (d.text or '').split('#') if ep]
            with lock:
                counts[key+'_target']=counts.get(key+'_target',0)+1
                counts[key+'_lines']=len(lines)
                counts[key+'_episodes']=len(eps)
                counts[key+'_unique']=len({ep.partition('$')[0] for ep in eps})
    return body

def authorized(key):
    return hmac.compare_digest(hashlib.sha256(key.encode()).hexdigest(),KEY)

def queue_command(key,token):
    if not authorized(key):
        raise HTTPError('/save',403,'Forbidden',{},None)
    if token=='recent':
        with guard:
            return dict(titles=series.copy(),recent=[t for t in reversed(recent) if time.monotonic()-recent[t]<1800],tasks=pending.copy())
    if token:
        if not ROOT.is_dir() or not os.access(ROOT,os.W_OK):
            raise HTTPError('/save',503,'Storage unavailable',{},None)
        if enqueue(token)=='队列已满':
            raise HTTPError('/save',429,'Busy',{},None)
    return pending.copy()
