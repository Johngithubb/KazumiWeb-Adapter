'use strict';
const http = require('http');
const nas='192.0.2.10', prefix='/spider/kazumi/3';
const site={key:'nodejs_kazumi',name:'Kazumi · 我的追番',type:3,api:prefix,searchable:1,quickSearch:1};
let server;
function read(path,head=false,action=null){
 return new Promise((resolve,reject)=>{
  const req=http.request({hostname:nas,port:8336,path,method:action?'POST':head?'HEAD':'GET',
    headers:action?{'Content-Type':'application/json','X-Mira-Action':'follow-v1','Content-Length':Buffer.byteLength(action)}:{'X-Mira-Manage':'v1','X-Mira-Client':'follow-v1',...((head&&path.startsWith('/play/'))||path.startsWith('/mira/detail?')?{'X-Mira-Local':'v1'}:{})}},r=>{
   if(head){r.resume();const loc=r.headers.location||'';
    if(r.statusCode===307 && loc.startsWith('http://'+nas+':8333/proxy/'))return resolve(loc);
    const local='http://'+nas+':8336/mira/local/';
    if(r.statusCode===307 && path.startsWith('/play/') && loc.startsWith(local) && /^[a-f0-9]{40}\.mp4$/.test(loc.slice(local.length)))return resolve(loc);
    return reject(Error('media'))}
   let s='';r.setEncoding('utf8');r.on('data',c=>s+=c);r.on('end',()=>{try{resolve(JSON.parse(s))}catch(e){reject(e)}});r.on('error',reject)
  });req.setTimeout(35000,()=>req.destroy(Error('timeout')));req.on('error',reject);req.end(action||undefined)
 })
}
async function route(path,b){
 if(path==='/config')return {video:{sites:[site],danmuSearchUrl:''}};
 const op=path.split('/').pop();
 if(op==='init')return {};
 if(op==='home')return {class:['热门','我的追番','下载管理','本地媒体库','今天','周一','周二','周三','周四','周五','周六','周日'].map((name,i)=>({type_id:String([1,10,11,12,2,3,4,5,6,7,8,9][i]),type_name:name})),filters:{}};
 const id=String(b.id||''), page=Math.min(1000,Math.max(1,parseInt(b.page)||1));
 if(op==='play'){
  if(/^(save|retry)\/[0-9a-f]{40}$/.test(id)){
   const result=await read('/mira/manage',false,JSON.stringify({action:id}));
   return {code:1,action:'toast',opt:{message:result.message||'请刷新下载管理核对',duration:3}};
  }
  if(/^disk\/[1-9]\d{0,7}\/[1-9]\d{0,2}$/.test(id)){
   const result=await read('/mira/manage?disk='+id.slice(5));
   if(!/^http:\/\/192\.0\.2\.10:8336\/mira\/local\/[a-f0-9]{40}\.mp4$/.test(result.link))throw Error('local');
   return {parse:0,url:['本地',result.link],header:{}};
  }
  if(/^follow\/[1-9]\d{0,8}\/(start|stop)\/[0-9a-f]{40}$/.test(id)){
   const result=await read('/mira/follow',false,JSON.stringify({action:id}));
   if(!result.ok)return {parse:0,url:[],msg:'请重新进入详情页核对追番状态'};
   const message=id.includes('/start/')?'已开启追番，进度见我的追番':'已取消追番，已保存的文件会保留';
   return {code:1,action:'toast',opt:{message,duration:2}};
  }
  const choice=/^([1-9]\d{0,8}\/[1-9]\d{0,3}\/[0-9a-f]{24})$/.exec(id);
  if(choice){
   const url=await read('/mira/play/'+choice[1]+'.mp4',true);
   return {parse:0,url:['原画',url],header:{}}
  }
  if(!/^[1-9]\d{0,8}\/[1-9]\d{0,3}$/.test(id))throw Error('episode');
  const url=await read('/play/'+id+'.mp4',true);
  return {parse:0,url:['原画',url],header:{}}
 }
 let q='pg='+page;
 if(op==='category' && /^(11|12)$/.test(id))return await read('/mira/manage?cat='+id+'&'+q);
 if(op==='detail' && /^(L[1-9]\d{0,7}|T[1-9]\d{0,7}-[1-9]\d{0,2})$/.test(id))return await read('/mira/manage?id='+id);
 if(op==='category' && id==='10')return await read('/mira/following?'+q);
 if(op==='category')q+='&t='+( /^[1-9]$/.test(id)?id:1);
 else if(op==='search')q+='&wd='+encodeURIComponent(String(b.wd||b.keyword||'').slice(0,80));
 else if(op==='detail' && /^[1-9]\d{0,8}$/.test(id))q='ids='+id;
 else if(op!=='homeVod' && op!=='homevod')return {};
 const data=await read((op==='detail'?'/mira/detail?':'/api.php/provide/vod/?ac=detail&')+q);
 for(const item of data.list){
  item.vod_id=String(item.vod_id);
  if(op==='detail'){
    const follow=item.follow;
    delete item.follow;
    if(!item.vod_play_url){
     if(follow){item.vod_play_from=follow.label;item.vod_play_url=follow.label+'$'+follow.id}
     continue;
    }
    const lines=item.mira_lines||[];
    delete item.mira_lines;
    const auto=item.vod_play_url.replace(/http:\/\/192\.0\.2\.10:8336\/play\/(\d+\/\d+)\.mp4/g,'$1');
    if(follow)lines.push({name:follow.label,episodes:follow.label+'$'+follow.id});
    item.vod_play_from=['自动选源',...lines.map(x=>x.name)].join('$$$');
    item.vod_play_url=[auto,...lines.map(x=>x.episodes)].join('$$$');
  }
 }
 return data
}
async function start(){
 if(server)return;
 const handle=(req,res)=>{
  let body='';req.setEncoding('utf8');req.on('data',c=>{if(body.length<65536)body+=c});
  req.on('end',async()=>{
   res.setHeader('Content-Type','application/json; charset=utf-8');
   try{const url=new URL(req.url,'http://localhost');
    const data=await route(url.pathname.replace(/\/$/,''),body?JSON.parse(body):Object.fromEntries(url.searchParams));
    res.end(JSON.stringify(data))
   }catch(e){res.end(JSON.stringify({list:[],msg:'群晖接口暂不可用'}))}
  })
 };
 server=typeof globalThis.catServerFactory==='function'?globalThis.catServerFactory(handle):http.createServer(handle);
 await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(Number(process.env.DEV_HTTP_PORT||0),'127.0.0.1',resolve)})
}
async function stop(){if(server)server.close();server=null}
module.exports={start,stop};
