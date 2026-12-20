const fs=require('fs'),http=require('http'),assert=require('assert/strict');
const mock={request(opts,callback){
 assert.equal(opts.hostname,'192.0.2.10');
 return http.request({...opts,hostname:'127.0.0.1',port:Number(process.argv[2]),headers:{...opts.headers,Host:'192.0.2.10:8336'}},callback)
}};
const route=Function('require',fs.readFileSync('index.js','utf8').split('async function start')[0]+';return route')(()=>mock);
(async()=>{
 const list=async id=>(await route('/category',{id})).list;
 const detail=async id=>(await route('/detail',{id})).list[0];
 const play=async id=>route('/play',{id});
 assert.equal((await list('11')).length,0);
 const show=await detail('395378');
 assert.match(show.vod_play_from,/自动选源\$\$\$单集下载/);
 const id=show.vod_play_url.split('$$$')[1].split('#')[1].split('$')[1];
 assert.match(id,/^save\//);
 assert.equal((await list('11')).length,0);
 assert.match((await play(id)).opt.message,/加入队列/);
 assert.match((await play(id)).opt.message,/重新进入/);
 let tasks;
 for(let i=0;i<100;i++){
   tasks=await list('11');
   if(tasks.length && tasks[0].vod_remarks==='已保存')break;
   await new Promise(done=>setTimeout(done,10));
 }
 assert.equal(tasks.length,1);
 assert.equal(tasks[0].vod_id,'T29255-2');
 assert.equal(tasks[0].vod_remarks,'已保存');
 const local=await list('12');
 assert.equal(local.length,1);
 const ep=(await detail(local[0].vod_id)).vod_play_url;
 assert.equal(ep,'第02集$disk/29255/2');
 assert.equal((await detail(tasks[0].vod_id)).vod_play_url,ep);
 assert.match((await play(ep.split('$')[1])).url[1],/\/mira\/local\//);
 assert.deepEqual(await list('10'),[]);
})().catch(e=>{console.error(e);process.exitCode=1});
