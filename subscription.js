const fs=require('fs'),http=require('http'),assert=require('assert/strict');
const mock={request(opts,callback){
 assert.equal(opts.hostname,'192.0.2.10');
 return http.request({...opts,hostname:'127.0.0.1',port:Number(process.argv[2]),headers:{...opts.headers,Host:'192.0.2.10:8336'}},callback)
}};
const route=Function('require',fs.readFileSync('index.js','utf8').split('async function start')[0]+';return route')(()=>mock);
(async()=>{
 const menu=async()=>{const d=(await route('/detail',{id:395378})).list[0];assert.equal(d.vod_play_url.split('$$$').length,3);return d.vod_play_url.split('$$$')[2].split('$')[1]};
 const id=await menu();
 assert.match(id,/^follow\/395378\/start\//);
 const home=await route('/home',{});
 assert.deepEqual(home.class.map(x=>x.type_id),['1','10','11','12','2','3','4','5','6','7','8','9']);
 const list=async()=> (await route('/category',{id:'10'})).list;
 assert.deepEqual(await list(),[]);
 const ok=await route('/play',{id});
 assert.equal(ok.action,'toast');
 assert.equal(ok.url,undefined);
 assert.match(ok.opt.message,/已开启/);
 assert.equal((await list())[0].vod_id,'395378');
 assert.match((await route('/play',{id})).msg,/重新/);
 const cancel=await menu();assert.match(cancel,/\/stop\//);
 assert.match((await route('/play',{id:cancel})).opt.message,/已取消/);
 assert.deepEqual(await list(),[]);
 assert.match(await menu(),/\/start\//);
})().catch(e=>{console.error(e);process.exitCode=1});
