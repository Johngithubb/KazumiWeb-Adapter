const fs=require('fs'),http=require('http'),assert=require('assert/strict');
const mock={request(opts,callback){
 assert.equal(opts.hostname,'192.0.2.10');
 return http.request({...opts,hostname:'127.0.0.1',port:Number(process.argv[2]),headers:{...opts.headers,Host:'192.0.2.10:8336'}},callback)
}};
const route=Function('require',fs.readFileSync('index.js','utf8').split('async function start')[0]+';return route')(()=>mock);
(async()=>{
 const play=async id=>(await route('/play',{id})).url[1];
 assert.match(await play('15/1'),/^http:\/\/192\.0\.2\.10:8336\/mira\/local\/[a-f0-9]{40}\.mp4$/);
 assert.equal(await play('15/2'),'http://192.0.2.10:8333/proxy/test');
})().catch(e=>{console.error(e);process.exitCode=1});
